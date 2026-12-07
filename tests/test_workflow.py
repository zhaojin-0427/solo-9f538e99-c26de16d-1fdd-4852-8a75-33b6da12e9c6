import json
import os
import tempfile
import unittest

from app import create_app
from app.seed import SEED_RU_FIXED, SEED_RU_MINIMAL_FIX, SEED_RU


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="icu-test-")
        self.app = create_app(data_dir=self.tmp)
        self.client = self.app.test_client()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_index_and_assets(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        for needle in ("校稿台", "直播", "回放", "俄文", "修订"):
            self.assertIn(needle, html)
        for path in ("/static/app.js", "/static/styles.css"):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200, path)
            resp.close()
        self.assertEqual(self.client.get("/api/health").get_json()["ok"], True)

    def test_seed_state_has_headline_defect(self):
        j = self.client.get("/api/state").get_json()
        self.assertTrue(j["ok"])
        self.assertIn("replayUrl", j["current"]["zh"])
        self.assertIn("hostName", j["current"]["ru"])
        self.assertEqual(j["report"]["summary"]["groups"], 3)

    def test_analyze_endpoint_range_and_parse(self):
        r = self.client.post("/api/analyze", json={
            "zh": "{a}", "ru": "{a}", "max_count": 100_000_000})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(r.get_json()["report"]["summary"]["groups"], 0)

        r = self.client.post("/api/analyze", json={"zh": "{a}", "ru": "{a}", "max_count": 100_000_001})
        self.assertEqual(r.status_code, 400)

        r = self.client.post("/api/analyze", json={"zh": "{bad", "ru": "{a}"})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.get_json()["report"]["parse"]["zh"]["ok"])

    def test_render_endpoint_uses_current_and_validates(self):
        r = self.client.post("/api/render", json={"state": "replay", "n": 1})
        self.assertEqual(r.status_code, 200)
        render = r.get_json()["render"]
        self.assertNotIn("http", render["columns"]["ru"]["text"])
        self.assertIn("https://demo.example/replay/", render["columns"]["zh"]["text"])

        r = self.client.post("/api/render", json={"state": "mars", "n": 1})
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/api/render", json={"state": "live", "n": 999_999_999})
        self.assertEqual(r.status_code, 400)

    def test_full_accept_flow_minimal_then_full(self):
        # Submit the minimal surgical fix from a second "tab" client.
        tab_b = self.app.test_client()
        r = tab_b.post("/api/revisions", json={
            "ru": SEED_RU_MINIMAL_FIX, "author": "译员-测试", "note": "补 one 分支链接",
            "tab_id": "tab-test-b",
        })
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        rev = r.get_json()["revision"]
        self.assertTrue(rev["gate"]["accepted"])
        self.assertEqual(len(rev["gate"]["fixed_groups"]), 2)

        # The original tab sees the submission via shared server state.
        seen = self.client.get("/api/state").get_json()
        self.assertTrue(any(x["id"] == rev["id"] for x in seen["revisions"]))

        r = self.client.post(f"/api/revisions/{rev['id']}/accept")
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        body = r.get_json()
        self.assertEqual(body["revision"]["status"], "accepted")
        self.assertIn("Ссылка на запись: {replayUrl}", body["current"]["ru"])
        # D2 (extra hostName) remains: exactly one group left.
        self.assertEqual(body["report"]["summary"]["groups"], 1)

        # Double accept is a conflict.
        r = self.client.post(f"/api/revisions/{rev['id']}/accept")
        self.assertEqual(r.status_code, 409)

        # Now submit and accept the complete fix from another tab.
        tab_c = self.app.test_client()
        r = tab_c.post("/api/revisions", json={"ru": SEED_RU_FIXED, "tab_id": "tab-test-c"})
        rid2 = r.get_json()["revision"]["id"]
        r = tab_c.post(f"/api/revisions/{rid2}/accept")
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertEqual(r.get_json()["report"]["summary"]["groups"], 0)

        state = self.client.get("/api/state").get_json()
        self.assertEqual(state["current"]["ru"], SEED_RU_FIXED)
        kinds = [e["kind"] for e in state["ledger"]]
        self.assertIn("revision_submitted", kinds)
        self.assertIn("revision_accepted", kinds)
        self.assertIn("accepted_into_current", kinds)

    def test_bad_revision_is_rejected_with_examples_and_current_unchanged(self):
        before = self.client.get("/api/state").get_json()["current"]["ru"]
        bad = SEED_RU.replace("# зрителя. Ссылка", "# зрителя! Ссылка")
        r = self.client.post("/api/revisions", json={"ru": bad, "tab_id": "tab-bad"})
        rid = r.get_json()["revision"]["id"]
        r = self.client.post(f"/api/revisions/{rid}/accept")
        self.assertEqual(r.status_code, 422)
        body = r.get_json()
        self.assertEqual(body["code"], "GATE_REJECTED")
        self.assertTrue(body["gate"]["violations"])
        self.assertTrue(body["revision"]["examples"])
        self.assertEqual(body["revision"]["status"], "rejected")

        after = self.client.get("/api/state").get_json()
        self.assertEqual(after["current"]["ru"], before)
        # Current draft still trial-renderable.
        r = self.client.post("/api/render", json={"state": "replay", "n": 2})
        self.assertEqual(r.status_code, 200)
        self.assertIn("https://demo.example/replay/", r.get_json()["render"]["columns"]["ru"]["text"])

    def test_identical_revision_rejected_for_no_fix(self):
        r = self.client.post("/api/revisions", json={"ru": SEED_RU})
        rid = r.get_json()["revision"]["id"]
        r = self.client.post(f"/api/revisions/{rid}/accept")
        self.assertEqual(r.status_code, 422)
        self.assertIn("至少修好一组", r.get_json()["message"])

    def test_malformed_revision_rejected_at_submission(self):
        r = self.client.post("/api/revisions", json={"ru": "{c, plural, one {"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("parse_errors", r.get_json())

    def test_manual_reject_requires_reason(self):
        r = self.client.post("/api/revisions", json={"ru": SEED_RU_MINIMAL_FIX})
        rid = r.get_json()["revision"]["id"]
        r = self.client.post(f"/api/revisions/{rid}/reject", json={"reason": "   "})
        self.assertEqual(r.status_code, 400)
        r = self.client.post(f"/api/revisions/{rid}/reject",
                             json={"reason": "语气不符合品牌要求，请重译"})
        self.assertEqual(r.status_code, 200)
        rev = self.client.get(f"/api/revisions/{rid}").get_json()["revision"]
        self.assertEqual(rev["status"], "rejected")
        self.assertIn("语气", rev["reason"])

    def test_current_save_validation_and_persistence(self):
        r = self.client.put("/api/current", json={
            "zh": "{a}", "ru": "{a}", "max_count": 12345})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["current"]["max_count"], 12345)
        # A fresh app instance on the same data dir reads persisted state.
        app2 = create_app(data_dir=self.tmp)
        c2 = app2.test_client()
        j = c2.get("/api/state").get_json()
        self.assertEqual(j["current"]["max_count"], 12345)
        self.assertEqual(j["current"]["zh"], "{a}")

        r = self.client.put("/api/current", json={"zh": "{bad", "ru": "{a}"})
        self.assertEqual(r.status_code, 400)

    def test_reset_restores_seed(self):
        self.client.put("/api/current", json={"zh": "x", "ru": "y", "max_count": 1})
        r = self.client.post("/api/reset")
        self.assertEqual(r.status_code, 200)
        j = r.get_json()
        self.assertIn("scene", j["current"]["zh"])
        self.assertEqual(j["report"]["summary"]["groups"], 3)


if __name__ == "__main__":
    unittest.main()
