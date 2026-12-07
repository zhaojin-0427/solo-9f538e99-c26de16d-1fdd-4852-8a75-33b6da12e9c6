import unittest

from app.analysis import (
    MAX_COUNT,
    analyze_texts,
    evaluate_message,
    render_for_input,
    resolve_state_config,
    build_contexts,
)
from app.icu import parse_message, safe_parse
from app.seed import SEED_RU, SEED_RU_FIXED, SEED_RU_MINIMAL_FIX, SEED_ZH


class SeedReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = analyze_texts(SEED_ZH, SEED_RU, 100_000)

    def test_seed_parses(self):
        self.assertTrue(self.report["parse"]["zh"]["ok"], self.report["parse"]["zh"])
        self.assertTrue(self.report["parse"]["ru"]["ok"], self.report["parse"]["ru"])

    def test_state_auto_detected(self):
        cfg = self.report["resolved_state"]
        self.assertEqual(cfg["zh"]["var"], "scene")
        self.assertEqual(cfg["zh"]["live"], "live")
        self.assertEqual(cfg["zh"]["replay"], "replay")
        self.assertEqual(cfg["ru"]["locale"], "ru")

    def test_three_expected_groups(self):
        s = self.report["summary"]
        self.assertEqual(s["groups"], 3)
        self.assertEqual(s["missing_groups"], 2)  # replay one vs =1 and vs other
        self.assertEqual(s["extra_groups"], 1)     # live other hostName
        groups = self.report["groups"]
        replay_missing = [g for g in groups if g["state"] == "replay" and g["missing"] == ["replayUrl"]]
        self.assertEqual(len(replay_missing), 2)
        headline = next(g for g in replay_missing if g["example_n"] == 1)
        self.assertEqual(headline["ru"]["trail"][-1]["choice"], "one")
        extra = [g for g in groups if g["state"] == "live" and g["extra"] == ["hostName"]]
        self.assertEqual(len(extra), 1)

    def test_headline_bug_renders_without_replay_link_at_n1(self):
        out = render_for_input(SEED_ZH, SEED_RU, "replay", 1)
        ru_text = out["columns"]["ru"]["text"]
        self.assertNotIn("http", ru_text)
        self.assertIn("зритель", ru_text)
        zh_text = out["columns"]["zh"]["text"]
        self.assertIn("https://demo.example/replay/", zh_text)

    def test_fixed_copy_renders_link_at_n1(self):
        out = render_for_input(SEED_ZH, SEED_RU_FIXED, "replay", 1)
        self.assertIn("https://demo.example/replay/", out["columns"]["ru"]["text"])
        # n=21 also hits the repaired Russian one branch
        out21 = render_for_input(SEED_ZH, SEED_RU_FIXED, "replay", 21)
        self.assertIn("https://demo.example/replay/", out21["columns"]["ru"]["text"])

    def test_minimal_fix_leaves_only_extra_group(self):
        rep = analyze_texts(SEED_ZH, SEED_RU_MINIMAL_FIX, 100_000)
        self.assertEqual(rep["summary"]["groups"], 1)
        self.assertEqual(rep["groups"][0]["extra"], ["hostName"])

    def test_full_fix_is_all_green(self):
        rep = analyze_texts(SEED_ZH, SEED_RU_FIXED, 100_000)
        self.assertEqual(rep["summary"]["groups"], 0)
        self.assertEqual(rep["summary"]["failing"], 0)


class RangeTests(unittest.TestCase):
    def test_max_boundary_100_million_accepted(self):
        rep = analyze_texts("{a}", "{a}", MAX_COUNT)
        self.assertEqual(rep["max_count"], MAX_COUNT)
        self.assertEqual(rep["summary"]["groups"], 0)

    def test_max_over_limit_rejected(self):
        from app.analysis import CountRangeError
        with self.assertRaises(CountRangeError):
            analyze_texts("{a}", "{a}", MAX_COUNT + 1)

    def test_negative_max_rejected(self):
        from app.analysis import CountRangeError
        with self.assertRaises(CountRangeError):
            analyze_texts("{a}", "{a}", -1)

    def test_render_accepts_huge_count(self):
        out = render_for_input("{n, plural, other {#}}", "{n, plural, other {#}}",
                               "live", 100_000_000)
        self.assertIn("100000000", out["columns"]["zh"]["text"])

    def test_render_rejects_count_above_max(self):
        from app.analysis import CountRangeError
        with self.assertRaises(CountRangeError):
            render_for_input("{a}", "{a}", "live", 100_000_001)


class HashEquivalenceTests(unittest.TestCase):
    def test_hash_counts_as_plural_variable(self):
        zh = "{c, plural, =1 {{c} item} other {{c} items}}"
        ru = "{c, plural, one {# штука} few {# штуки} many {# штук} other {#}}"
        rep = analyze_texts(zh, ru, 50)
        # Every branch pair references exactly {c} on both sides.
        self.assertEqual(rep["summary"]["groups"], 0, rep["groups"])

    def test_hash_vs_named_placeholder_compare_equal(self):
        zh = "{viewerCount, plural, one {{viewerCount} viewer} other {{viewerCount} viewers}}"
        ru = "{viewerCount, plural, one {# зритель} other {# зрителей}}"
        rep = analyze_texts(zh, ru, 10)
        self.assertEqual(rep["summary"]["groups"], 0)


class NestedSelectTests(unittest.TestCase):
    def test_nested_select_option_branches_are_checked(self):
        zh = """{scene, select,
          live {{mode, select, hd {HD {url}} sd {SD {url}}}}
          replay {{mode, select, hd {HD replay {url}} sd {SD replay {url}}}}
        }"""
        ru_bad = """{scene, select,
          live {{mode, select, hd {HD {url}} sd {SD {url}}}}
          replay {{mode, select, hd {HD replay} sd {SD replay {url}}}}
        }"""
        rep = analyze_texts(zh, ru_bad, 5)
        # replay + hd nested branch misses {url}
        self.assertTrue(any(
            g["state"] == "replay" and g["missing"] == ["url"]
            and "mode=hd" in g["ru"]["signature"]
            for g in rep["groups"]
        ), rep["groups"])

    def test_explicit_eqn_beyond_range_marked_not_coverable(self):
        zh = "{c, plural, =999 {big {u}} other {small}}"
        ru = "{c, plural, =999 {big {u}} other {small}}"
        rep = analyze_texts(zh, ru, 10)
        self.assertEqual(rep["summary"]["groups"], 0)
        self.assertNotIn(999, rep["witnesses"])


class BruteForceCoverageTests(unittest.TestCase):
    """Symbolic branch-complete witness set must not miss any parity class."""

    def test_seed_classes_match_exhaustive_scan(self):
        max_n = 300
        rep = analyze_texts(SEED_ZH, SEED_RU, max_n)
        symbolic_keys = {
            (g["state"], g["zh"]["signature"], g["ru"]["signature"],
             tuple(g["missing"]), tuple(g["extra"]))
            for g in rep["groups"]
        }
        zh_ast, _ = safe_parse(SEED_ZH)
        ru_ast, _ = safe_parse(SEED_RU)
        cfg = resolve_state_config(None, zh_ast, ru_ast)
        missed = []
        for state in ("live", "replay"):
            for n in range(0, max_n + 1):
                zctx = {cfg["zh"]["var"]: cfg["zh"][state], "viewerCount": n}
                rctx = {cfg["ru"]["var"]: cfg["ru"][state], "viewerCount": n}
                ze = evaluate_message(zh_ast, zctx, "zh")
                re_ = evaluate_message(ru_ast, rctx, "ru")
                missing = tuple(p for p in ze["params"] if p not in re_["params"])
                extra = tuple(p for p in re_["params"] if p not in ze["params"])
                if missing or extra:
                    key = (state, ze["signature"], re_["signature"], missing, extra)
                    if key not in symbolic_keys:
                        missed.append((n, key))
        self.assertEqual(missed, [], f"symbolic coverage missed classes: {missed[:5]}")

    def test_contexts_cover_every_seed_branch(self):
        zh_ast, _ = safe_parse(SEED_ZH)
        ru_ast, _ = safe_parse(SEED_RU)
        cfg = resolve_state_config(None, zh_ast, ru_ast)
        ctxs = build_contexts(zh_ast, ru_ast, 100_000, cfg)
        # The explicit ZH replay =1 branch must appear in some context.
        seen_zh = {c["n"] for c in ctxs if c["state"] == "replay"}
        self.assertIn(1, seen_zh)
        # Russian one branch witness 21 must be present.
        self.assertIn(21, seen_zh)


if __name__ == "__main__":
    unittest.main()
