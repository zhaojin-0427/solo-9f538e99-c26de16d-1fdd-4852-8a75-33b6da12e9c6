"""Revision acceptance gate (入账校验).

Every acceptance is evaluated against the *current active draft* (现用稿),
re-read at accept time.  A candidate Russian revision may be posted only if:

  1. it parses as ICU MessageFormat;
  2. at least one group of inputs that was wrong under the current draft is
     fully repaired by the candidate — *every* count in 0..max_count inside
     that group (both live and replay states) must reach parameter parity
     with Chinese;
  3. for every input that already matched under the current draft, the
     resolved Russian body template (text + placeholders, ``#`` normalised)
     is byte-for-byte identical in the candidate.  Rewording an already good
     branch is therefore rejected and the offending example is attached.

Coverage is symbolic rather than a per-count trial run: plural selection of
the supported locales repeats modulo 100 and explicit ``=n`` branches only
override individual counts, so a small branch-complete representative set
(one clean witness per residue 0..99 plus every in-range explicit value)
covers every reachable branch across the whole 0..max_count range (the cap
is 100,000,000).  Nested ``select`` options reuse the existing capped
Cartesian combo rule.  This closes the "add ``=n`` branches for the sampled
witness counts while leaving the keyword branch broken" bypass.

Failures produce human-readable reasons plus concrete examples (state,
count, branch, Chinese / current-RU / candidate-RU template snapshots) so
the caller can 退回 with evidence that stays reviewable even after the
active draft changes later.
"""
from __future__ import annotations

import json
from typing import Any

from .analysis import (
    STATE_LABELS,
    build_full_contexts,
    resolve_state_config,
    evaluate_message,
)
from .icu import safe_parse

# How many concrete examples at most are persisted on a rejected revision.
EXAMPLE_CAP = 12
# Long "all affected counts" lists are capped inside each example payload.
EXAMPLE_COUNTS_CAP = 50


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
            tuple(row["base_missing"]),
            tuple(row["base_extra"]),
        )
        if key not in buckets:
            order.append(key)
            buckets[key] = {
                "state": row["state"],
                "state_label": STATE_LABELS[row["state"]],
                "missing": list(row["base_missing"]),
                "extra": list(row["base_extra"]),
                "zh_label": row["zh"]["label"],
                "ru_label": row["base_ru"]["label"],
                "zh_template": row["zh"]["template"],
                "ru_template": row["base_ru"]["template"],
                "zh_params": list(row["zh"]["params"]),
                "base_params": list(row["base_ru"]["params"]),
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


def _unfixed_example(g: dict[str, Any]) -> dict[str, Any]:
    """Snapshot evidence for a baseline group the candidate did not repair."""
    counts: list[int] = g["counts"]
    fixed_n: list[int] = g.get("_fixed_n", [])
    broken_n: list[int] = g.get("_broken_n", [])
    example_n = broken_n[0] if broken_n else g["example_n"]
    example_row = next((r for r in g["rows"] if r["n"] == example_n), g["rows"][0])
    example = {
        "type": "partially_fixed_group" if fixed_n else "unfixed_group",
        "state": g["state"],
        "state_label": g["state_label"],
        # Prefer a still-broken count as the headline example so the missing
        # link is visible immediately.
        "n": example_n,
        "kind": g["kind"],
        "missing": list(g["missing"]),
        "extra": list(g["extra"]),
        "combo": example_row["combo"],
        "zh_branch": g["zh_label"],
        "ru_branch": g["ru_label"],
        "zh_template": g["zh_template"],
        # Current active draft's Russian text at the example input.
        "base_template": g["ru_template"],
        # Candidate Russian text at the same input.
        "candidate_template": example_row["cand_ru"]["template"],
        "zh_params": list(g["zh_params"]),
        "base_params": list(g["base_params"]),
        "candidate_params": list(example_row["cand_ru"]["params"]),
        "counts": counts[:EXAMPLE_COUNTS_CAP],
        "counts_total": len(counts),
        "counts_truncated": len(counts) > EXAMPLE_COUNTS_CAP,
        "reason": "现用稿中该组在这些人数下仍有缺参/多参，修订未对组内全部人数修复",
    }
    if fixed_n:
        example["fixed_counts"] = fixed_n[:EXAMPLE_COUNTS_CAP]
        example["broken_counts"] = broken_n[:EXAMPLE_COUNTS_CAP]
        example["reason"] = (
            "修订只修好了组内部分人数（典型 =n 特例写法），同一复数分支在其余人数仍缺/多参；"
            "请直接修改对应的 one/few/many/other 分支正文，而不是只为个别人数添加 =n 特例。"
        )
    return example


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
        "coverage": {
            "mode": "full_range_symbolic",
            "max_count": max_count,
            "representative_counts": 0,
            "scenarios": 0,
            "note": "按复数余数周期（模100）与全部 =n 特例符号化覆盖 0..上限 的每一类分支，"
                    "嵌套 select 沿用既有上限组合规则，无需逐人数试跑。",
        },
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
    # Full-range symbolic coverage: every plural branch region reachable in
    # 0..max_count is exercised, so =n special cases cannot mask a broken
    # keyword branch at an un-sampled count.
    contexts = build_full_contexts(zh_ast, base_ast, max_count, cfg)  # type: ignore[arg-type]
    result["coverage"]["representative_counts"] = len({c["n"] for c in contexts})
    result["coverage"]["scenarios"] = len(contexts)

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
            # Candidate-relative diffs (what is still wrong after the revision).
            "missing": sorted(zh_params - cand_params),
            "extra": sorted(cand_params - zh_params),
            # Baseline-relative diffs (what is wrong under the current draft);
            # these define baseline groups independently of the candidate so
            # an =n special case cannot split one original group into a
            # "fixed" sub-group and an un-fixed remainder.
            "base_missing": sorted(zh_params - base_params),
            "base_extra": sorted(base_params - zh_params),
            "base_ok": base_ok, "cand_ok": cand_ok,
        })

    if eval_errors:
        for err in eval_errors[:5]:
            result["reasons"].append(
                f"修订在 {STATE_LABELS[err['state']]} 状态、人数 {err['n']} 下无法取文案：{err['error']}"
            )
            result["examples"].append({"type": "render_error", **err})
        result["examples"].extend(eval_errors[:EXAMPLE_CAP])
        return result

    baseline_groups = _aggregate_rows(rows)
    result["baseline_group_count"] = len(baseline_groups)

    fixed_groups: list[dict[str, Any]] = []
    fixed_scenario_count = 0
    unfixed: list[dict[str, Any]] = []
    partial: list[dict[str, Any]] = []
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
                "counts": g["counts"][:EXAMPLE_COUNTS_CAP],
                "counts_total": len(g["counts"]),
                "counts_truncated": len(g["counts"]) > EXAMPLE_COUNTS_CAP,
                "zh_label": g["zh_label"],
                "ru_label": g["ru_label"],
            })
            fixed_scenario_count += len(g["rows"])
        elif fixed_rows:
            # Some counts of one original discrepancy group were repaired but
            # others remain wrong — the signature of the =n special-case
            # bypass; it must block acceptance with concrete evidence.
            g["_fixed_n"] = sorted({r["n"] for r in fixed_rows})
            g["_broken_n"] = sorted({r["n"] for r in g["rows"] if not r["cand_ok"]})
            partial.append(g)
        else:
            unfixed.append(g)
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
                "zh_branch": r["zh"]["label"],
                "zh_template": r["zh"]["template"],
                "base_template": r["base_ru"]["template"],
                "candidate_template": r["cand_ru"]["template"],
                "zh_params": list(r["zh"]["params"]),
                "base_params": list(r["base_ru"]["params"]),
                "candidate_params": list(r["cand_ru"]["params"]),
                "missing": list(r["missing"]),
                "extra": list(r["extra"]),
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
        examples.extend(violations[:EXAMPLE_CAP])

    if not fixed_groups:
        reasons.append(
            "修订没有完整修好任何一组原来有错的分支（入账要求至少修好一组原错误输入；"
            "仅改字面、改了但仍缺/多参，或只修好组内部分人数（例如只补了被采样到的 =n 特例，"
            "同一复数类别的其余人数仍漏链接）都不算）。"
        )
        examples.extend(_unfixed_example(g) for g in unfixed[:EXAMPLE_CAP - len(examples)])

    if partial:
        reasons.append(
            f"有 {len(partial)} 组原错误只修好了组内部分人数：修订像是只为个别人数加了 =n 特例，"
            "同一复数分支在 0–上限 内的其余人数仍缺/多参。请修改对应的 one/few/many/other 分支正文，"
            "使组内全部人数（直播与回放两状态）都与中文参数一致；附例给出了仍有问题的状态与人数。"
        )
        examples.extend(_unfixed_example(g) for g in partial[:EXAMPLE_CAP - len(examples)])

    if fixed_groups and unfixed and not partial:
        # At least one baseline group was fully repaired, so the revision can
        # be accepted; untouched groups are surfaced for a follow-up revision.
        result["remaining_groups"] = [_unfixed_example(g) for g in unfixed]

    result["reasons"] = reasons
    result["examples"] = examples[:EXAMPLE_CAP]
    result["accepted"] = not reasons
    return result
