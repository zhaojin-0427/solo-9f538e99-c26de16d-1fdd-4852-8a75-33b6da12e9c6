"""Regression tests for full-range symbolic coverage and the =n gate bypass.

The original gate sampled a fixed witness set of counts, so a revision that
added explicit ``=n`` branches for the sampled counts passed the pre-check
and the acceptance gate while the same plural keyword branch stayed broken
for every other count in 0..max.  These tests pin the fix:

* full_range_counts is branch-complete (exhaustive cross-check);
* the =n special case is rejected both at pre-check and at accept time, for
  every count the group covers in both live and replay states;
* a genuinely complete =n-based fix at a small enough cap is accepted;
* accepted revisions keep the originally-good Russian text and placeholders;
* rejected revisions carry snapshot-backed examples that can be re-rendered
  against the frozen decision draft even after the active draft changes.
"""
import tempfile
import unittest

from app import create_app
from app.analysis import (
    build_full_contexts,
    evaluate_message,
    full_range_counts,
    resolve_state_config,
    safe_parse,
)
from app.gate import gate_check
from app.seed import SEED_RU, SEED_RU_FIXED, SEED_RU_MINIMAL_FIX, SEED_ZH


# --------------------------------------------------------------------- helpers
def add_explicit_branches(base_ru: str, counts) -> str:
    """Insert =n replay-one-style branches (with the replay link) before few."""
    ru = base_ru
    insert = "".join(
        f"      ={n} {{Запись эфира уже посмотрел # зритель. "
        "Ссылка на запись: {replayUrl}}\n"
        for n in counts
    )
    return ru.replace("      few {", insert + "      few {", 1)


def assert_replay_link(self, client, n: int):
    r = client.post("/api/render", json={"state": "replay", "n": n})
    self.assertEqual(r.status_code, 200)
    return "http" in r.get_json()["render"]["columns"]["ru"]["text"]


class FullRangeCoverageTests(unittest.TestCase):
    def test_representatives_are_small_even_at_cap(self):
        zh_ast, _ = safe_parse(SEED_ZH)
        ru_ast, _ = safe_parse(SEED_RU)
        reps = full_range_counts(zh_ast, ru_ast, 100_000_000)
        self.assertLessEqual(len(reps), 200)
        self.assertIn(0, reps)
        self.assertIn(100_000_000, reps)
        self.assertIn(99_999_999, reps)

    def test_every_branch_of_exhaustive_scan_is_covered(self):
        zh_ast, _ = safe_parse(SEED_ZH)
        ru_ast, _ = safe_parse(SEED_RU)
        cfg = resolve_state_config(None, zh_ast, ru_ast)
        for max_n in (21, 30, 99, 100, 150, 300, 1000):
            ctxs = build_full_contexts(zh_ast, ru_ast, max_n, cfg)
            symbolic = {
                (c["state"], evaluate_message(ru_ast, c["ru_ctx"], "ru")["signature"])
                for c in ctxs
            }
            truth = set()
            for state in ("live", "replay"):
                for n in range(max_n + 1):
                    rctx = {cfg["ru"]["var"]: cfg["ru"][state], "viewerCount": n}
                    truth.add((state, evaluate_message(ru_ast, rctx, "ru")["signature"]))
            self.assertEqual(truth, symbolic, f"max={max_n}")

    def test_explicit_values_always_represented(self):
        zh_ast, _ = safe_parse(SEED_ZH)
        ru_ast, _ = safe_parse(SEED_RU)
        reps = full_range_counts(zh_ast, ru_ast, 100_000)
        for explicit in (0, 1):  # seed explicit branches
            self.assertIn(explicit, reps)


class EqualsSpecialCaseGateTests(unittest.TestCase):
    EXPLOIT_COUNTS = (1, 21, 31, 41, 51, 61, 71, 81)

    def setUp(self):
        self.exploit = add_explicit_branches(SEED_RU, self.EXPLOIT_COUNTS)

    def test_precheck_rejects_partial_eqn_fix(self):
        gate = gate_check(SEED_ZH, SEED_RU, self.exploit, 100_000)
        self.assertFalse(gate["accepted"])
        partial = [e for e in gate["examples"] if e["type"] == "partially_fixed_group"]
        self.assertTrue(partial, gate["examples"])
        ex = partial[0]
        self.assertEqual(ex["state"], "replay")
        # the headline example must be a count that is still broken
        self.assertIn(ex["n"], ex["broken_counts"])
        self.assertGreaterEqual(ex["counts_total"], 2)
        # both Russian snapshots and the Chinese source are attached
        self.assertTrue(ex["zh_template"])
        self.assertTrue(ex["base_template"])
        self.assertTrue(ex["candidate_template"])

    def test_unsampled_one_class_count_is_named_as_broken(self):
        gate = gate_check(SEED_ZH, SEED_RU, self.exploit, 100_000)
        ex = next(e for e in gate["examples"] if e["type"] == "partially_fixed_group")
        self.assertIn(101, ex["counts"])  # same plural class, not an explicit =n
        self.assertIn(101, ex["broken_counts"])
        # within this group the sampled one-class counts were "fixed", the
        # rest of the keyword region stays broken
        self.assertEqual([21, 31, 41, 51, 61, 71, 81], ex["fixed_counts"])
        # the other replay group (n=1 vs the Chinese =1 branch) is fully fixed
        accepted_groups = {(g["state"], g["example_n"]) for g in gate["fixed_groups"]}
        self.assertIn(("replay", 1), accepted_groups)

    def test_complete_eqn_fix_at_small_cap_is_accepted(self):
        # At max=21 the only one-class counts in range are 1 and 21, so the
        # same explicit set is a genuinely complete repair.
        gate = gate_check(SEED_ZH, SEED_RU, self.exploit, 21)
        self.assertTrue(gate["accepted"])
        self.assertEqual(len(gate["fixed_groups"]), 2)

    def test_canonical_keyword_fix_still_accepted_at_cap(self):
        gate = gate_check(SEED_ZH, SEED_RU, SEED_RU_MINIMAL_FIX, 100_000_000)
        self.assertTrue(gate["accepted"])
        self.assertEqual(len(gate["fixed_groups"]), 2)
        gate_full = gate_check(SEED_ZH, SEED_RU, SEED_RU_FIXED, 100_000_000)
        self.assertTrue(gate_full["accepted"])

    def test_good_branches_preserved_verbatim(self):
        # Russian text/placeholders of originally-good inputs must survive.
        gate = gate_check(SEED_ZH, SEED_RU, SEED_RU_MINIMAL_FIX, 100_000)
        self.assertEqual(gate["violations"], [])
        tampered = SEED_RU.replace("# зрителя. Ссылка", "# зрителя! Ссылка")
        gate2 = gate_check(SEED_ZH, SEED_RU, tampered, 100_000)
        self.assertFalse(gate2["accepted"])
        self.assertTrue(gate2["violations"])
        v = gate2["violations"][0]
        self.assertTrue(v["zh_template"] and v["base_template"] and v["candidate_template"])

    def test_nested_select_combo_rule_kept(self):
        # The inner mode=hd branch carries a Russian plural whose `one`
        # keyword region (n=1,21,31,41 under max=50) all miss {url}.
        zh = """{scene, select,
          live {{mode, select, hd {HD {url}} sd {SD {url}}}}
          replay {{mode, select, hd {HD replay {url}} sd {SD replay {url}}}}
        }"""
        ru = """{scene, select,
          live {{mode, select, hd {HD {url}} sd {SD {url}}}}
          replay {{mode, select,
            hd {{viewerCount, plural,
              one {one replay no link}
              other {HD replay {url}}
            }}
            sd {SD replay {url}}
          }}
        }"""
        # identical revision fixes nothing
        self.assertFalse(gate_check(zh, ru, ru, 50)["accepted"])
        # =1-only patch: n=1 is repaired but 21/31/41 (same `one` class) are not
        patch = ru.replace(
            "one {one replay no link}",
            "=1 {one replay {url}}\n      one {one replay no link}")
        gate = gate_check(zh, ru, patch, 50)
        self.assertFalse(gate["accepted"])
        self.assertTrue(any(e["type"] == "partially_fixed_group"
                            for e in gate["examples"]))
        # repairing the keyword branch itself fixes every count of the group
        full = ru.replace("one {one replay no link}",
                          "one {one-class replay {url}}")
        self.assertTrue(gate_check(zh, ru, full, 50)["accepted"])


class EqualsSpecialCaseWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="icu-eqtest-")
        self.app = create_app(data_dir=self.tmp)
        self.client = self.app.test_client()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _submit(self, ru):
        r = self.client.post("/api/revisions", json={"ru": ru, "tab_id": "tab-eq"})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        return r.get_json()["revision"]

    def test_exploit_blocked_precheck_and_accept_current_kept(self):
        exploit = add_explicit_branches(SEED_RU, (1, 21, 31, 41, 51, 61, 71, 81))
        rev = self._submit(exploit)
        self.assertFalse(rev["gate"]["accepted"])
        before = self.client.get("/api/state").get_json()["current"]["ru"]

        r = self.client.post(f"/api/revisions/{rev['id']}/accept")
        self.assertEqual(r.status_code, 422)
        body = r.get_json()
        self.assertEqual(body["code"], "GATE_REJECTED")
        self.assertEqual(body["revision"]["status"], "rejected")
        # active draft untouched and still trial-renderable
        after = self.client.get("/api/state").get_json()["current"]["ru"]
        self.assertEqual(after, before)
        # a still-broken count is named on the card
        types = [e["type"] for e in body["revision"]["examples"]]
        self.assertIn("partially_fixed_group", types)
        ex = next(e for e in body["revision"]["examples"]
                  if e["type"] == "partially_fixed_group")
        self.assertFalse(assert_replay_link(self, self.client, ex["n"]))

    def test_snapshot_example_render_survives_later_draft_change(self):
        exploit = add_explicit_branches(SEED_RU, (1, 21, 31))
        rev = self._submit(exploit)
        r = self.client.post(f"/api/revisions/{rev['id']}/accept")
        self.assertEqual(r.status_code, 422)
        rid = r.get_json()["revision"]["id"]
        ex = next(e for e in r.get_json()["revision"]["examples"]
                  if e["type"] == "partially_fixed_group")
        n, state = ex["n"], ex["state"]

        # snapshot render before any draft change
        r1 = self.client.post(f"/api/revisions/{rid}/example_render",
                              json={"state": state, "n": n})
        self.assertEqual(r1.status_code, 200)
        payload1 = r1.get_json()
        self.assertEqual(set(payload1["columns"]),
                         {"zh", "base_ru", "candidate_ru"})
        self.assertTrue(payload1["snapshot_at"])

        # now promote the real fix into the active draft
        good = self._submit(SEED_RU_MINIMAL_FIX)
        self.assertEqual(self.client.post(f"/api/revisions/{good['id']}/accept").status_code, 200)

        # the rejected card's comparison still reflects the old snapshot
        r2 = self.client.post(f"/api/revisions/{rid}/example_render",
                              json={"state": state, "n": n})
        self.assertEqual(r2.status_code, 200)
        payload2 = r2.get_json()
        self.assertEqual(payload1["columns"]["base_ru"]["text"],
                         payload2["columns"]["base_ru"]["text"])
        self.assertEqual(payload1["columns"]["candidate_ru"]["text"],
                         payload2["columns"]["candidate_ru"]["text"])
        # and it still exposes the missing link, unlike the new active draft
        self.assertNotIn("http", payload2["columns"]["candidate_ru"]["text"])
        self.assertTrue(assert_replay_link(self, self.client, n))

    def test_manual_reject_keeps_current_and_stores_snapshot(self):
        rev = self._submit(SEED_RU_MINIMAL_FIX)
        before = self.client.get("/api/state").get_json()["current"]["ru"]
        r = self.client.post(f"/api/revisions/{rev['id']}/reject",
                             json={"reason": "人工复核暂不入账"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.get("/api/state").get_json()["current"]["ru"], before)
        detail = self.client.get(f"/api/revisions/{rev['id']}").get_json()["revision"]
        self.assertTrue(detail["snapshot"]["base_ru"])
        r2 = self.client.post(f"/api/revisions/{rev['id']}/example_render",
                              json={"state": "replay", "n": 21})
        self.assertEqual(r2.status_code, 200)
        self.assertIn("base_ru", r2.get_json()["columns"])

    def test_example_render_validates_inputs(self):
        rev = self._submit(SEED_RU_MINIMAL_FIX)
        self.client.post(f"/api/revisions/{rev['id']}/reject",
                         json={"reason": "x"})
        self.assertEqual(
            self.client.post(f"/api/revisions/{rev['id']}/example_render",
                             json={"state": "mars", "n": 1}).status_code, 400)
        self.assertEqual(
            self.client.post(f"/api/revisions/{rev['id']}/example_render",
                             json={"state": "replay", "n": 100_000_001}).status_code,
            400)

    def test_original_seed_groups_repaired_for_all_counts(self):
        # The canonical minimal fix must repair BOTH original replay/one
        # discrepancy groups for every represented count in both states.
        rev = self._submit(SEED_RU_MINIMAL_FIX)
        self.assertTrue(rev["gate"]["accepted"])
        r = self.client.post(f"/api/revisions/{rev['id']}/accept")
        self.assertEqual(r.status_code, 200)
        # one-class counts across the whole range now carry the replay link
        for n in (1, 21, 31, 101, 99_991):
            self.assertTrue(assert_replay_link(self, self.client, n), f"n={n}")
        # D2 remains as its own group
        self.assertEqual(r.get_json()["report"]["summary"]["groups"], 1)


if __name__ == "__main__":
    unittest.main()
