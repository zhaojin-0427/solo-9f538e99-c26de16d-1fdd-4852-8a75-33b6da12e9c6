#!/usr/bin/env python3
"""End-to-end self-check for the ICU proofreading demo over HTTP.

Usage:
    python scripts/e2e_check.py [BASE_URL]

Default BASE_URL is http://127.0.0.1:8000.  The script resets the demo data
at start and at end so a running server returns to the seeded scenario.
It uses only the Python standard library.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
FAILURES: list[str] = []
CHECKS = 0


def call(method: str, path: str, body=None, expect: int | None = None):
    global CHECKS
    url = BASE + path
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8")
            status = resp.status
    except urllib.error.HTTPError as exc:
        status = exc.code
        raw = exc.read().decode("utf-8", errors="replace")
    try:
        parsed = json.loads(raw) if raw else None
    except json.JSONDecodeError:
        parsed = {"_raw": raw[:500]}
    CHECKS += 1
    if expect is not None and status != expect:
        FAILURES.append(f"{method} {path}: expected HTTP {expect}, got {status}: {raw[:300]}")
    return status, parsed


def check(name: str, condition: bool, detail: str = ""):
    global CHECKS
    CHECKS += 1
    mark = "PASS" if condition else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail and not condition else ""))
    if not condition:
        FAILURES.append(f"{name}: {detail}")


def main() -> int:
    print(f"== ICU proofreader e2e against {BASE} ==")

    status, health = call("GET", "/api/health", expect=200)
    check("health endpoint", status == 200 and health.get("ok") is True)

    call("POST", "/api/reset", expect=200)
    status, state = call("GET", "/api/state", expect=200)
    cur = state["current"]
    seed_ru = cur["ru"]
    report = state["report"]
    check("seed has 3 diff groups", report["summary"]["groups"] == 3,
          f"groups={report['summary']['groups']}")
    headline = next((g for g in report["groups"]
                     if g["state"] == "replay" and g["example_n"] == 1), None)
    check("headline group: replay n=1 missing replayUrl",
          headline is not None and headline["missing"] == ["replayUrl"],
          json.dumps(headline and headline["missing"], ensure_ascii=False))
    extra_group = next((g for g in report["groups"]
                        if g["state"] == "live" and g["extra"] == ["hostName"]), None)
    check("second group: live branch extra hostName", extra_group is not None)

    status, r = call("POST", "/api/render", {"state": "replay", "n": 1}, expect=200)
    ru1 = r["render"]["columns"]["ru"]["text"]
    zh1 = r["render"]["columns"]["zh"]["text"]
    check("buggy RU replay n=1 has no replay URL", "http" not in ru1, ru1.strip()[:120])
    check("ZH replay n=1 has replay URL", "https://demo.example/replay/" in zh1)

    status, r21 = call("POST", "/api/render", {"state": "replay", "n": 21}, expect=200)
    check("buggy RU replay n=21 also missing link",
          "http" not in r21["render"]["columns"]["ru"]["text"])

    status, big = call("POST", "/api/analyze",
                       {"zh": cur["zh"], "ru": seed_ru, "max_count": 100_000_000}, expect=200)
    check("max count 100,000,000 accepted", big["report"]["max_count"] == 100_000_000)
    status, _ = call("POST", "/api/analyze",
                      {"zh": cur["zh"], "ru": seed_ru, "max_count": 100_000_001}, expect=400)
    check("max count over 100m rejected", status == 400)
    status, _ = call("POST", "/api/render", {"state": "live", "n": 100_000_001}, expect=400)
    check("trial count over cap rejected", status == 400)

    # --- =n special-case exploit: patch only sampled witness counts --------
    exploit = seed_ru
    for n in (1, 21, 31, 41, 51, 61, 71, 81):
        exploit = exploit.replace(
            "      few {",
            f"      ={n} {{Запись эфира уже посмотрел # зритель. "
            "Ссылка на запись: {replayUrl}}\n      few {", 1)
    check("exploit mutation applied", exploit != seed_ru)
    status, rev = call("POST", "/api/revisions",
                       {"ru": exploit, "author": "译员-=n特例", "tab_id": "tab-e2e-eq"}, expect=200)
    eq_id = rev["revision"]["id"]
    check("=n exploit pre-check already rejects",
          rev["revision"]["gate"]["accepted"] is False)
    status, rejected = call("POST", f"/api/revisions/{eq_id}/accept", expect=422)
    gate = rejected.get("gate", {})
    partial = [e for e in rejected.get("revision", {}).get("examples", [])
               if e.get("type") == "partially_fixed_group"]
    check("accept rejects partial group fix with example",
          rejected.get("code") == "GATE_REJECTED" and bool(partial),
          json.dumps(rejected.get("gate", {}).get("reasons"), ensure_ascii=False)[:200])
    ex0 = partial[0] if partial else {}
    check("example carries state, a still-broken count and both RU snapshots",
          ex0.get("state") in ("live", "replay") and ex0.get("n") is not None
          and bool(ex0.get("base_template")) and bool(ex0.get("candidate_template"))
          and bool(ex0.get("zh_template")))
    check("full-range coverage reported by gate",
          gate.get("coverage", {}).get("representative_counts", 0) > 0
          and gate["coverage"]["max_count"] == cur["max_count"])
    status, state_eq = call("GET", "/api/state", expect=200)
    check("current draft unchanged after =n exploit rejection",
          state_eq["current"]["ru"] == seed_ru)
    # unsampled same-class count still missing the link in the active draft
    status, rr = call("POST", "/api/render", {"state": "replay", "n": 101}, expect=200)
    check("active draft n=101 still missing link (bug preserved, not silently changed)",
          "http" not in rr["render"]["columns"]["ru"]["text"])
    # snapshot-backed comparison endpoint
    status, cmp1 = call("POST", f"/api/revisions/{eq_id}/example_render",
                        {"state": ex0.get("state", "replay"), "n": ex0.get("n", 101)}, expect=200)
    check("example render returns three snapshot columns",
          set(cmp1.get("columns", {})) == {"zh", "base_ru", "candidate_ru"}
          and bool(cmp1.get("snapshot_at")))
    bad_input = call("POST", f"/api/revisions/{eq_id}/example_render",
                     {"state": "mars", "n": 1}, expect=400)
    check("example render validates state", bad_input[0] == 400)

    # --- bad revision: touches an originally good branch -------------------
    bad_ru = seed_ru.replace("# зрителя. Ссылка", "# зрителя! Ссылка")
    check("bad revision mutation applied", bad_ru != seed_ru)
    status, rev = call("POST", "/api/revisions",
                       {"ru": bad_ru, "author": "译员-坏例子", "tab_id": "tab-e2e-bad"}, expect=200)
    bad_id = rev["revision"]["id"]
    status, rejected = call("POST", f"/api/revisions/{bad_id}/accept", expect=422)
    gate = rejected.get("gate", {})
    check("good-branch edit blocked at accept",
          rejected.get("code") == "GATE_REJECTED" and len(gate.get("violations", [])) >= 1,
          json.dumps(gate.get("reasons"), ensure_ascii=False)[:300])
    check("rejection carries example input", bool(rejected.get("revision", {}).get("examples")))
    status, state2 = call("GET", "/api/state", expect=200)
    check("current draft unchanged after blocked accept",
          state2["current"]["ru"] == seed_ru)
    status, rr = call("POST", "/api/render", {"state": "replay", "n": 2}, expect=200)
    check("current draft still trial-renderable after rejection",
          "https://demo.example/replay/" in rr["render"]["columns"]["ru"]["text"])

    # --- identical revision: fixes nothing ---------------------------------
    status, rev = call("POST", "/api/revisions",
                       {"ru": seed_ru, "author": "译员-原样", "tab_id": "tab-e2e-same"}, expect=200)
    same_id = rev["revision"]["id"]
    status, rejected = call("POST", f"/api/revisions/{same_id}/accept", expect=422)
    check("identical revision rejected (no fix)",
          "至少修好一组" in rejected.get("message", ""), rejected.get("message", "")[:200])

    # --- minimal surgical fix: headline group only -------------------------
    minimal = seed_ru.replace(
        "one {Запись эфира уже посмотрел # зритель.}",
        "one {Запись эфира уже посмотрел # зритель. Ссылка на запись: {replayUrl}}",
    )
    check("minimal fix mutation applied", minimal != seed_ru)
    status, rev = call("POST", "/api/revisions",
                       {"ru": minimal, "author": "译员-标签页A",
                        "note": "只补 replay one 分支链接", "tab_id": "tab-e2e-A"}, expect=200)
    min_id = rev["revision"]["id"]
    check("submit preview says acceptable", rev["revision"]["gate"]["accepted"] is True)
    status, accepted = call("POST", f"/api/revisions/{min_id}/accept", expect=200)
    check("minimal fix accepted", accepted.get("ok") is True)
    check("minimal fix repairs both replay one groups",
          len(accepted["gate"]["fixed_groups"]) == 2,
          json.dumps([g["id"] for g in accepted["gate"]["fixed_groups"]]))
    check("remaining diff groups == 1 (hostName)",
          accepted["report"]["summary"]["groups"] == 1,
          f"groups={accepted['report']['summary']['groups']}")
    status, r = call("POST", "/api/render", {"state": "replay", "n": 1}, expect=200)
    check("accepted draft now renders replay link at n=1",
          "https://demo.example/replay/" in r["render"]["columns"]["ru"]["text"])

    # --- full fix from another tab -----------------------------------------
    full = minimal.replace("Ведёт эфир {hostName}. ", "")
    check("full fix removes extra hostName", "{hostName}" not in full)
    status, rev = call("POST", "/api/revisions",
                       {"ru": full, "author": "译员-标签页B", "tab_id": "tab-e2e-B"}, expect=200)
    full_id = rev["revision"]["id"]
    status, accepted = call("POST", f"/api/revisions/{full_id}/accept", expect=200)
    check("full fix accepted and report all green",
          accepted["report"]["summary"]["groups"] == 0
          and accepted["report"]["summary"]["failing"] == 0,
          json.dumps(accepted["report"]["summary"]))

    # the rejected =n revision's snapshot must stay reviewable after the
    # active draft has since been replaced by the fully fixed text
    status, cmp2 = call("POST", f"/api/revisions/{eq_id}/example_render",
                        {"state": ex0.get("state", "replay"), "n": ex0.get("n", 101)}, expect=200)
    check("snapshot render unchanged after draft replacement",
          cmp2["columns"]["candidate_ru"]["text"] == cmp1["columns"]["candidate_ru"]["text"]
          and cmp2["columns"]["base_ru"]["text"] == cmp1["columns"]["base_ru"]["text"]
          and "http" not in cmp2["columns"]["candidate_ru"]["text"])

    # --- manual reject with reason -----------------------------------------
    status, rev = call("POST", "/api/revisions",
                       {"ru": full, "author": "译员-待退", "tab_id": "tab-e2e-C"}, expect=200)
    rej_id = rev["revision"]["id"]
    status, _ = call("POST", f"/api/revisions/{rej_id}/reject", {"reason": "   "}, expect=400)
    status, rej = call("POST", f"/api/revisions/{rej_id}/reject",
                       {"reason": "译文语气需要调整，暂不入账"}, expect=200)
    check("manual reject records reason",
          rej["revision"]["status"] == "rejected" and "语气" in rej["revision"]["reason"])

    # --- cross-tab visibility + ledger -------------------------------------
    status, state3 = call("GET", "/api/state", expect=200)
    ids = {x["id"] for x in state3["revisions"]}
    check("all tab submissions visible in shared state",
          {bad_id, same_id, min_id, full_id, rej_id, eq_id} <= ids)
    kinds = [e["kind"] for e in state3["ledger"]]
    check("ledger records submit/accept/reject",
          {"revision_submitted", "revision_accepted", "revision_rejected"} <= set(kinds))

    # Restore the pristine seeded scenario for the next demo user.
    call("POST", "/api/reset", expect=200)
    status, final_state = call("GET", "/api/state", expect=200)
    check("reset restores seed groups", final_state["report"]["summary"]["groups"] == 3)

    print(f"\n== {CHECKS} checks, {len(FAILURES)} failure(s) ==")
    if FAILURES:
        print("FAILED:")
        for f in FAILURES:
            print(" -", f)
        return 1
    print("ALL E2E CHECKS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
