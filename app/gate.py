"""Revision acceptance gate (入账校验).

Every acceptance is evaluated against the *current active draft* (现用稿),
re-read at accept time.  A candidate Russian revision may be posted only if:

  1. it parses as ICU MessageFormat;
  2. at least one group of inputs that was wrong under the current draft is
     fully repaired by the candidate (every scenario in that baseline group
     becomes parameter-parity with Chinese);
  3. for every input that already matched under the current draft, the
     resolved Russian body template (text + placeholders, ``#`` normalised)
     is byte-for-byte identical in the candidate.  Rewording an already good
     branch is therefore rejected and the offending example is attached.

Failures produce human-readable reasons plus concrete examples (state, count,
before/after templates) so the caller can 退回 with evidence.
"""
from __future__ import annotations

import json
from typing import Any

from .analysis import (
    STATE_LABELS,
    build_contexts,
    collect_witnesses,  # noqa: F401  (kept for API symmetry)
    resolve_state_config,
    evaluate_message,
)
from .icu import safe_parse


def _combo_key(combo: dict[str, str]) -> str:
    return json.dumps(combo or {}, ensure_ascii=False, sort_keys=True)


def _aggregate_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    buckets: dict[tuple, dict[str, Any]] = {}
    order: list[tuple] = []
    for row in rows:
        if row["base_ok"]:
            continue
        key = (
            row["state"],
            row["zh"]["signature"],
            row["base_ru"]["signature"],
            tuple(row["missing"]),
            tuple(row["extra"]),
        )
        if key not in buckets:
            order.append(key)
            buckets[key] = {
                "state": row["state"],
                "state_label": STATE_LABELS[row["state"]],
                "missing": list(row["missing"]),
                "extra": list(row["extra"]),
                "zh_label": row["zh"]["label"],
                "ru_label": row["base_ru"]["label"],
                "zh_template": row["zh"]["template"],
                "ru_template": row["base_ru"]["template"],
                "counts": [],
                "rows": [],
            }
        g = buckets[key]
        g["counts"].append(row["n"])
        g["rows"].append(row)
    groups = []
    for i, key in enumerate(order, start=1):
        g = buckets[key]
        counts = sorted(set(g["counts"]))
        g["id"] = f"BASE-G{i:02d}"
        g["example_n"] = min(counts)
        g["counts"] = counts
        kind = "missing" if g["missing"] and not g["extra"] else (
            "extra" if g["extra"] and not g["missing"] else "mixed"
        )
        g["kind"] = kind
        groups.append(g)
    state_rank = {"replay": 0, "live": 1}
    groups.sort(key=lambda g: (state_rank.get(g["state"], 9), g["example_n"]))
    for i, g in enumerate(groups, start=1):
        g["id"] = f"BASE-G{i:02d}"
    return groups


def gate_check(zh_text: str, base_ru: str, candidate_ru: str,
               max_count: int, state_cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {
        "accepted": False,
        "reasons": [],
        "examples": [],
        "fixed_groups": [],
        "fixed_scenario_count": 0,
        "violations": [],
        "baseline_group_count": 0,
        "candidate_failing_groups": 0,
    }

    zh_ast, zh_errors = safe_parse(zh_text or "")
    base_ast, base_errors = safe_parse(base_ru or "")
    cand_ast, cand_errors = safe_parse(candidate_ru or "")

    if cand_errors:
        result["reasons"].append(
            "俄文修订不是合法的 ICU MessageFormat：" + cand_errors[0]["message"]
        )
        result["examples"].append({
            "type": "parse_error", "column": "ru",
            "message": cand_errors[0]["message"], "pos": cand_errors[0].get("pos"),
        })
        return result
    if zh_errors or base_errors:
        errs = zh_errors or base_errors
        result["reasons"].append("现用稿本身解析失败，无法以现用稿为基准入账：" + errs[0]["message"])
        return result

    cfg = resolve_state_config(state_cfg, zh_ast, base_ast)  # type: ignore[arg-type]
    contexts = build_contexts(zh_ast, base_ast, max_count, cfg)  # type: ignore[arg-type]

    rows: list[dict[str, Any]] = []
    eval_errors: list[dict[str, Any]] = []
    for ctx in contexts:
        try:
            ze = evaluate_message(zh_ast, ctx["zh_ctx"], cfg["zh"]["locale"])  # type: ignore[arg-type]
            be = evaluate_message(base_ast, ctx["ru_ctx"], cfg["ru"]["locale"])  # type: ignore[arg-type]
            ce = evaluate_message(cand_ast, ctx["ru_ctx"], cfg["ru"]["locale"])  # type: ignore[arg-type]
        except Exception as exc:  # a candidate that breaks resolution is a rejection
            eval_errors.append({"state": ctx["state"], "n": ctx["n"], "error": str(exc)})
            continue
        zh_params, base_params, cand_params = set(ze["params"]), set(be["params"]), set(ce["params"])
        base_ok = zh_params == base_params
        cand_ok = zh_params == cand_params
        rows.append({
            "state": ctx["state"], "n": ctx["n"], "combo": ctx["combo"],
            "combo_key": _combo_key(ctx["combo"]),
            "zh": ze, "base_ru": be, "cand_ru": ce,
            "missing": sorted(zh_params - cand_params),
            "extra": sorted(cand_params - zh_params),
            "base_ok": base_ok, "cand_ok": cand_ok,
        })

    if eval_errors:
        for err in eval_errors[:5]:
            result["reasons"].append(
                f"修订在 {STATE_LABELS[err['state']]} 状态、人数 {err['n']} 下无法取文案：{err['error']}"
            )
            result["examples"].append({"type": "render_error", **err})
        result["examples"].extend(eval_errors[:10])
        return result

    baseline_groups = _aggregate_rows(rows)
    result["baseline_group_count"] = len(baseline_groups)

    fixed_groups: list[dict[str, Any]] = []
    fixed_scenario_count = 0
    for g in baseline_groups:
        fixed_rows = [r for r in g["rows"] if r["cand_ok"]]
        if len(fixed_rows) == len(g["rows"]):
            fixed_groups.append({
                "id": g["id"],
                "state": g["state"],
                "state_label": g["state_label"],
                "kind": g["kind"],
                "missing": g["missing"],
                "extra": g["extra"],
                "example_n": g["example_n"],
                "counts": g["counts"][:12],
                "zh_label": g["zh_label"],
                "ru_label": g["ru_label"],
            })
            fixed_scenario_count += len(g["rows"])
    result["fixed_groups"] = fixed_groups
    result["fixed_scenario_count"] = fixed_scenario_count

    # Preservation: every baseline-good scenario must keep the exact RU template.
    violations: list[dict[str, Any]] = []
    for r in rows:
        if not r["base_ok"]:
            continue
        if r["cand_ru"]["template"] != r["base_ru"]["template"]:
            violations.append({
                "type": "preservation_violation",
                "state": r["state"],
                "state_label": STATE_LABELS[r["state"]],
                "n": r["n"],
                "combo": r["combo"],
                "branch": r["base_ru"]["label"],
                "base_template": r["base_ru"]["template"],
                "candidate_template": r["cand_ru"]["template"],
                "reason": "原先合格的输入命中的俄文正文/占位符被改动，须原样保留",
            })
    result["violations"] = violations[:20]

    # Candidate remaining failing group count (for the response/report).
    cand_bad = [r for r in rows if not r["cand_ok"]]
    cand_keys = {
        (r["state"], r["zh"]["signature"], r["cand_ru"]["signature"],
         tuple(r["missing"]), tuple(r["extra"]))
        for r in cand_bad
    }
    result["candidate_failing_groups"] = len(cand_keys)

    # ------------------------------------------------------------- decision
    reasons: list[str] = []
    examples: list[dict[str, Any]] = []

    if violations:
        reasons.append(
            f"有 {len(violations)} 个原先合格的 (状态, 人数) 输入，其俄文正文或占位符"
            "在修订稿中被改动；按规则这些命中分支必须原样保留，请只修改原来有错的分支。"
        )
        examples.extend(violations[:10])

    if not fixed_groups:
        reasons.append(
            "修订没有完整修好任何一组原来有错的分支（入账要求至少修好一组原错误输入；"
            "仅改字面、改了但仍缺/多参，或只修好组内部分人数都不算）。"
        )
        for g in baseline_groups[:6]:
            examples.append({
                "type": "unfixed_group",
                "state": g["state"],
                "state_label": g["state_label"],
                "n": g["example_n"],
                "counts": g["counts"][:10],
                "kind": g["kind"],
                "missing": g["missing"],
                "extra": g["extra"],
                "zh_branch": g["zh_label"],
                "ru_branch": g["ru_label"],
                "zh_template": g["zh_template"],
                "ru_template": g["ru_template"],
                "reason": "现用稿中该组仍有缺参/多参，修订未修复",
            })

    result["reasons"] = reasons
    result["examples"] = examples[:20]
    result["accepted"] = not reasons
    return result
