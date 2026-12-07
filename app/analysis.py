"""Cross-language branch comparison for ICU messages.

The checker evaluates the Chinese and Russian messages with the *same*
``(state, viewer_count)`` input.  Because a count of up to 100,000,000 cannot
be rendered one-by-one, branch coverage is computed symbolically:

  * every explicit ``=n`` branch contributes its exact n (inside [0, max]);
  * every cardinal ``one/two/few/many/zero/other`` branch contributes concrete
    witnesses found by scanning the periodic plural classes (Russian classes
    repeat modulo 100, Chinese only has ``other`` for integers);
  * the boundary counts 0 / max / max-1 and a set of large anchors are added;
  * nested ``select`` options are combined into a small Cartesian set.

Every branch reachable in the declared range is therefore exercised by at least
one scenario.  The UI groups scenarios that hit the same branch pair and shows
one clickable example count per group; the trial-render endpoint accepts any
count in the full range.
"""
from __future__ import annotations

import itertools
from typing import Any

from .icu import (
    Hash,
    ICUError,
    Placeholder,
    Select,
    Text,
    Plural,
    iter_plurals,
    iter_selects,
    parse_message,
    safe_parse,
    serialize_resolved,
)

MAX_COUNT = 100_000_000
STATES = ("live", "replay")
STATE_LABELS = {"live": "直播", "replay": "回放"}

# Keys that may denote the live / replay dimension inside a select.
_STATE_ALIASES: dict[str, tuple[str, ...]] = {
    "live": (
        "live", "living", "onair", "on_air", "on-air", "ongoing", "streaming",
        "broadcast", "broadcasting", "livestream", "live_stream", "zhubo",
        "直播", "正在直播", "直播中", "开播", "1",
    ),
    "replay": (
        "replay", "playback", "recording", "record", "rerun", "huifang",
        "回放", "回放中", "录播", "重播", "2",
    ),
}

_RULE_TEXT = {
    "ru": {
        "zero": "俄语零类（整数通常不产生）",
        "one": "n % 10 == 1 且 n % 100 != 11",
        "few": "n % 10 ∈ {2,3,4} 且 n % 100 ∉ {12,13,14}",
        "many": "n % 10 == 0 或 n % 10 ∈ {5,6,7,8,9} 或 n % 100 ∈ {11..14}",
        "other": "其余整数（俄语整数实际不落入）",
    },
    "zh": {
        "other": "中文整数复数规则只有 other",
        "one": "中文规则不产生 one（除非使用 =n 显式分支）",
    },
    "en": {
        "one": "n == 1",
        "other": "n != 1",
    },
}

_ANCHOR_COUNTS = [
    0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 20, 21, 22,
    23, 24, 25, 30, 40, 50, 100, 101, 110, 111, 112, 113, 114, 115, 120,
    200, 999, 1000, 1001, 10000, 100000, 1000000, 10000000,
]

MAX_COMBOS = 16
WITNESS_SCAN_LIMIT = 299  # plural categories repeat within 0..99 for ru/en/zh


class CountRangeError(ValueError):
    pass


# ---------------------------------------------------------------- plural rules
def plural_category(locale: str, n: int) -> str:
    n = int(n)
    if locale == "ru":
        mod10 = n % 10
        mod100 = n % 100
        if mod10 == 1 and mod100 != 11:
            return "one"
        if 2 <= mod10 <= 4 and not (12 <= mod100 <= 14):
            return "few"
        if mod10 == 0 or 5 <= mod10 <= 9 or 11 <= mod100 <= 14:
            return "many"
        return "other"
    if locale in ("zh", "ja", "ko", "vi"):
        return "other"
    # English-like default
    return "one" if n == 1 else "other"


def keyword_matches(keyword: str, locale: str, n: int) -> bool:
    return plural_category(locale, n) == keyword


def select_plural_branch(node: Plural, n: int, locale: str):
    """Return ``(key, body, explicit, how)`` selected for *n*.

    Explicit ``=k`` branches win over cardinal keyword branches; if the
    locale's category has no matching keyword branch, ICU falls back to
    ``other``.  Returns ``None`` when no branch can be selected.
    """
    for key, body, explicit in node.branches:
        if explicit is not None and explicit == n:
            return key, body, explicit, "explicit"
    category = plural_category(locale, n)
    for key, body, explicit in node.branches:
        if explicit is None and key == category:
            return key, body, explicit, "category"
    for key, body, explicit in node.branches:
        if key == "other":
            how = "category" if category == "other" else "other-fallback"
            return key, body, explicit, how
    return None


def select_option(node: Select, value: Any):
    wanted = "" if value is None else str(value)
    for key, body in node.options:
        if key == wanted:
            return key, body
    for key, body in node.options:
        if key == "other":
            return key, body
    return None


# ---------------------------------------------------------------- evaluation
def resolve_flat(nodes, ctx: dict[str, Any], locale: str, trail: list[dict] | None = None):
    """Resolve all branch nodes for *ctx*, returning flat template nodes + trail."""
    if trail is None:
        trail = []
    flat: list[Any] = []
    for node in nodes:
        if isinstance(node, (Text, Placeholder, Hash)):
            flat.append(node)
        elif isinstance(node, Select):
            chosen = select_option(node, ctx.get(node.name))
            if chosen is None:
                raise ICUError(f"select {{{node.name}}} 没有匹配分支且缺少 other")
            key, body = chosen
            trail.append({
                "kind": "select", "arg": node.name, "choice": key,
                "how": "exact" if key == str(ctx.get(node.name)) else "other-fallback",
            })
            inner, _ = resolve_flat(body, ctx, locale, trail)
            flat.extend(inner)
        elif isinstance(node, Plural):
            n = ctx.get(node.name, 0)
            try:
                n_int = int(n)
            except (TypeError, ValueError):
                raise ICUError(f"plural 参数 {{{node.name}}} 需要整数人数，收到 {n!r}")
            chosen = select_plural_branch(node, n_int, locale)
            if chosen is None:
                raise ICUError(
                    f"plural {{{node.name}}} 在 n={n_int} 时没有匹配分支且缺少 other"
                )
            key, body, explicit, how = chosen
            trail.append({
                "kind": "plural", "arg": node.name, "choice": key,
                "explicit": explicit,
                "explicit_set": [e for _, _, e in node.branches if e is not None],
                "locale": locale,
                "how": how,
            })
            inner, _ = resolve_flat(body, ctx, locale, trail)
            flat.extend(inner)
    return flat, trail


def param_names(flat: list[Any]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for node in flat:
        name = None
        if isinstance(node, Placeholder):
            name = node.name
        elif isinstance(node, Hash):
            name = node.name
        if name is not None and name not in seen:
            seen.add(name)
            out.append(name)
    return out


def evaluate_message(ast, ctx: dict[str, Any], locale: str) -> dict[str, Any]:
    flat, trail = resolve_flat(ast, ctx, locale)
    params = param_names(flat)
    template = serialize_resolved(flat)
    signature = "|".join(
        f"{t['kind']}:{t['arg']}={t['choice']}" for t in trail
    )
    label = " › ".join(
        (f"{t['arg']}={t['choice']}" if t["kind"] == "select"
         else f"{t['arg']}.plural:{t['choice']}")
        for t in trail
    ) or "（无分支）"
    return {"template": template, "params": params, "trail": trail,
            "signature": signature, "label": label}


def render_text(ast, ctx: dict[str, Any], values: dict[str, Any], locale: str) -> str:
    flat, _ = resolve_flat(ast, ctx, locale)
    parts: list[str] = []
    for node in flat:
        if isinstance(node, Text):
            parts.append(node.value)
        elif isinstance(node, Hash):
            n = ctx.get(node.name, values.get(node.name, 0))
            parts.append(str(int(n)))
        elif isinstance(node, Placeholder):
            if node.name in values and values[node.name] is not None:
                parts.append(str(values[node.name]))
            elif node.name in ctx:
                parts.append(str(ctx[node.name]))
            else:
                parts.append("{" + node.name + "}")
    return "".join(parts)


def sample_value(name: str, n: int, state: str) -> str:
    low = name.lower()
    if "url" in low or "link" in low or "href" in low or "uri" in low or "链接" in name:
        if "replay" in low or "playback" in low or "回放" in name:
            return f"https://demo.example/replay/{400_000 + n}"
        if "live" in low or "直播" in name or "onair" in low:
            return f"https://demo.example/live/{8_000 + n}"
        return "https://demo.example/link"
    if any(k in low for k in ("host", "anchor", "author", "nick", "name", "title")) or "主播" in name:
        return "示例主播 DemoHost"
    if any(k in low for k in ("count", "num", "total", "viewer", "viewers", "people")) or "人数" in name:
        return str(n)
    if name in ("state", "scene", "status", "type", "mode"):
        return STATE_LABELS.get(state, state)
    return f"示例值·{name}"


def build_sample_values(params: list[str], n: int, state: str) -> dict[str, str]:
    return {name: sample_value(name, n, state) for name in params}


# ---------------------------------------------------------------- state config
def detect_state(ast) -> dict[str, str] | None:
    """Find a select whose keys cover both live and replay aliases."""
    best: tuple[int, Select, dict[str, str]] | None = None
    for depth, sel in enumerate(iter_selects(ast)):
        keys = [k for k, _ in sel.options]
        lowered = {k.lower(): k for k in keys}
        mapping: dict[str, str] = {}
        for state, aliases in _STATE_ALIASES.items():
            hit = None
            for alias in aliases:
                if alias in lowered:
                    hit = lowered[alias]
                    break
                for k_low, k_orig in lowered.items():
                    if alias in k_low:
                        hit = k_orig
                        break
                if hit is not None:
                    break
            if hit is not None:
                mapping[state] = hit
        if "live" in mapping and "replay" in mapping:
            candidate = (depth, sel, mapping)
            if best is None or depth < best[0]:
                best = candidate
    if best is None:
        return None
    _, sel, mapping = best
    return {"var": sel.name, "live": mapping["live"], "replay": mapping["replay"]}


def resolve_state_config(cfg: dict[str, Any] | None, zh_ast, ru_ast) -> dict[str, dict[str, str]]:
    """Return per-column state mapping.  Explicit cfg wins; otherwise detect."""
    out: dict[str, dict[str, str]] = {}
    for col, ast, default_locale in (("zh", zh_ast, "zh"), ("ru", ru_ast, "ru")):
        supplied = (cfg or {}).get(col) if isinstance(cfg, dict) else None
        if isinstance(supplied, dict) and supplied.get("var") and supplied.get("live") and supplied.get("replay"):
            out[col] = {
                "var": str(supplied["var"]),
                "live": str(supplied["live"]),
                "replay": str(supplied["replay"]),
                "locale": str(supplied.get("locale") or default_locale),
            }
        else:
            detected = detect_state(ast)
            if detected:
                out[col] = {**detected, "locale": default_locale}
            else:
                out[col] = {"var": "state", "live": "live", "replay": "replay",
                            "locale": default_locale, "auto": "fallback"}
    return out


# ---------------------------------------------------------------- witnesses
def _keyword_witnesses(node: Plural, locale: str, max_n: int) -> list[int]:
    values: list[int] = []
    limit = min(max_n, WITNESS_SCAN_LIMIT)
    by_key: dict[str, list[int]] = {}
    for n in range(0, limit + 1):
        chosen = select_plural_branch(node, n, locale)
        if chosen is None:
            continue
        key = chosen[0]
        bucket = by_key.setdefault(key, [])
        if len(bucket) < 8:
            bucket.append(n)
    for key, _, explicit in node.branches:
        if explicit is not None:
            continue
        values.extend(by_key.get(key, []))
    return values


def collect_witnesses(zh_ast, ru_ast, max_n: int) -> list[int]:
    vals: set[int] = set()
    for anchor in _ANCHOR_COUNTS:
        if 0 <= anchor <= max_n:
            vals.add(anchor)
    vals.add(0)
    vals.add(max_n)
    if max_n - 1 >= 0:
        vals.add(max_n - 1)
    for ast, locale in ((zh_ast, "zh"), (ru_ast, "ru")):
        for node in iter_plurals(ast):
            for key, _, explicit in node.branches:
                if explicit is not None and 0 <= explicit <= max_n:
                    vals.add(explicit)
            for w in _keyword_witnesses(node, locale, max_n):
                vals.add(w)
    return sorted(vals)


# ---------------------------------------------------------------- full range
# Plural selection for the supported locales (zh/ja/ko/vi, en-like, ru) is
# periodic modulo 100 plus explicit ``=k`` overrides.  Enumerating one clean
# representative per residue 0..min(max,99), plus every in-range explicit
# value, therefore covers *every* plural-branch region in 0..max (including
# other-fallback) without rendering up to 100,000,000 counts one by one.
FULL_RANGE_PERIOD = 100


def _explicit_values_in_range(ast, max_n: int) -> set[int]:
    values: set[int] = set()
    for node in iter_plurals(ast):
        for _, _, explicit in node.branches:
            if explicit is not None and 0 <= explicit <= max_n:
                values.add(explicit)
    return values


def full_range_counts(zh_ast, ru_ast, max_n: int) -> list[int]:
    """Branch-complete representative counts for the whole ``0..max_n`` range.

    Every reachable plural branch (explicit ``=k``, keyword category and
    ``other`` fallback) is selected by at least one returned count.  The set
    is intentionally small (≤ ~200 entries even at the 1e8 cap).
    """
    explicit = _explicit_values_in_range(zh_ast, max_n) | _explicit_values_in_range(ru_ast, max_n)
    counts: set[int] = {0, max_n}
    if max_n - 1 >= 0:
        counts.add(max_n - 1)
    counts.update(explicit)
    # One clean (non-explicit) representative per reachable residue so that
    # keyword/fallback regions are exercised even when every small matching
    # count has been shadowed by an explicit =n branch.
    for residue in range(0, min(max_n, FULL_RANGE_PERIOD - 1) + 1):
        counts.add(residue)
        candidate = residue
        while candidate in explicit and candidate + FULL_RANGE_PERIOD <= max_n:
            candidate += FULL_RANGE_PERIOD
        if candidate <= max_n:
            counts.add(candidate)
    return sorted(counts)


def build_nested_combos(zh_ast, ru_ast, cfg: dict) -> tuple[list[dict[str, str]], list[str]]:
    """Cartesian product of non-state select option values (capped)."""
    nested: dict[str, list[str]] = {}
    warnings: list[str] = []
    for col, ast in (("zh", zh_ast), ("ru", ru_ast)):
        state_var = cfg[col]["var"]
        for sel in iter_selects(ast):
            if sel.name == state_var:
                continue
            bucket = nested.setdefault(sel.name, [])
            for key, _ in sel.options:
                if key not in bucket:
                    bucket.append(key)
    if not nested:
        return [{}], warnings
    names = list(nested)
    key_sets = [nested[name] for name in names]
    total = 1
    for ks in key_sets:
        total *= max(1, len(ks))
    combos: list[dict[str, str]] = []
    for picked in itertools.product(*key_sets):
        combos.append(dict(zip(names, picked)))
        if len(combos) >= MAX_COMBOS:
            break
    if total > MAX_COMBOS:
        warnings.append(
            f"嵌套 select 组合共 {total} 种，演示报告覆盖前 {MAX_COMBOS} 种；"
            "试显仍可输入任意具体人数与状态。"
        )
    return combos, warnings


def build_contexts(zh_ast, ru_ast, max_count: int, cfg: dict) -> list[dict[str, Any]]:
    witnesses = collect_witnesses(zh_ast, ru_ast, max_count)
    combos, warnings = build_nested_combos(zh_ast, ru_ast, cfg)
    contexts: list[dict[str, Any]] = []
    for state in STATES:
        zmap, rmap = cfg["zh"], cfg["ru"]
        for combo in combos:
            for n in witnesses:
                zctx: dict[str, Any] = {zmap["var"]: zmap[state]}
                rctx: dict[str, Any] = {rmap["var"]: rmap[state]}
                for p in iter_plurals(zh_ast):
                    zctx.setdefault(p.name, n)
                for p in iter_plurals(ru_ast):
                    rctx.setdefault(p.name, n)
                for key, value in combo.items():
                    zctx.setdefault(key, value)
                    rctx.setdefault(key, value)
                contexts.append({
                    "state": state, "n": n, "combo": dict(combo),
                    "zh_ctx": zctx, "ru_ctx": rctx,
                    "warnings": warnings,
                })
    return contexts


def build_full_contexts(zh_ast, ru_ast, max_count: int, cfg: dict) -> list[dict[str, Any]]:
    """Full-range contexts: same nested-select combo rules as build_contexts,
    but the count representatives branch-cover the entire 0..max_count range
    instead of a sampled witness set.  Used by the acceptance gate so an
    explicit ``=n`` special case can never hide a still-broken keyword branch.
    """
    counts = full_range_counts(zh_ast, ru_ast, max_count)
    combos, warnings = build_nested_combos(zh_ast, ru_ast, cfg)
    contexts: list[dict[str, Any]] = []
    for state in STATES:
        zmap, rmap = cfg["zh"], cfg["ru"]
        for combo in combos:
            for n in counts:
                zctx: dict[str, Any] = {zmap["var"]: zmap[state]}
                rctx: dict[str, Any] = {rmap["var"]: rmap[state]}
                for p in iter_plurals(zh_ast):
                    zctx.setdefault(p.name, n)
                for p in iter_plurals(ru_ast):
                    rctx.setdefault(p.name, n)
                for key, value in combo.items():
                    zctx.setdefault(key, value)
                    rctx.setdefault(key, value)
                contexts.append({
                    "state": state, "n": n, "combo": dict(combo),
                    "zh_ctx": zctx, "ru_ctx": rctx,
                    "warnings": warnings,
                })
    return contexts


# ---------------------------------------------------------------- count hints
def describe_count_hint(hit: dict[str, Any] | None, max_n: int) -> dict[str, Any] | None:
    if not hit:
        return None
    arg = hit["arg"]
    choice = hit["choice"]
    locale = hit.get("locale", "ru")
    explicit_set = set(hit.get("explicit_set") or [])
    if hit.get("how") == "explicit" and hit.get("explicit") is not None:
        k = int(hit["explicit"])
        in_range = 0 <= k <= max_n
        return {
            "arg": arg, "branch": f"={k}", "kind": "explicit",
            "total": 1 if in_range else 0,
            "examples": [k] if in_range else [],
            "text": f"显式分支 ={k}：仅人数 n={k} 命中"
                    + ("" if in_range else f"（超出所填上限 {max_n}，范围内不可达）"),
        }
    keyword = choice
    rule = _RULE_TEXT.get(locale, {}).get(keyword, f"{locale} 复数类别 {keyword}")

    if hit.get("how") == "other-fallback":
        explicit_set = set(hit.get("explicit_set") or [])
        in_range_explicit = [e for e in explicit_set if 0 <= e <= max_n]
        total = max_n + 1 - len(in_range_explicit)
        examples = [n for n in range(0, min(max_n, 20) + 1) if n not in explicit_set][:8]
        return {
            "arg": arg, "branch": "other（回落）", "kind": "fallback-other",
            "total": total, "examples": examples,
            "text": f"{arg} 未提供当前人数类别对应的专属分支，全部非 =n 人数回落到 other；"
                    f"0–{max_n} 范围内约 {total} 人命中（显式分支 {sorted(in_range_explicit)} 除外）",
        }

    def pred(n: int) -> bool:
        return keyword_matches(keyword, locale, n)

    total = 0
    examples: list[int] = []
    for residue in range(0, 100):
        if residue > max_n:
            continue
        if not pred(residue):
            continue
        count = (max_n - residue) // 100 + 1
        for e in explicit_set:
            if 0 <= e <= max_n and e % 100 == residue and pred(e):
                count -= 1  # explicit branch overrides the keyword
        total += count
        n = residue
        while n <= max_n and len(examples) < 8:
            if n not in explicit_set and pred(n):
                examples.append(n)
            n += 100
    examples = sorted(set(examples))
    return {
        "arg": arg, "branch": keyword, "kind": "keyword",
        "total": total, "examples": examples,
        "text": f"{arg} 的 {keyword} 分支：{rule}；0–{max_n} 范围内约 {total} 人命中",
    }


# ---------------------------------------------------------------- grouping
def _group_id(index: int) -> str:
    return f"G{index:02d}"


def analyze_texts(zh_text: str, ru_text: str, max_count: int = 100_000,
                  state_cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        max_count = int(max_count)
    except (TypeError, ValueError):
        raise CountRangeError("人数上限必须是整数")
    if max_count < 0 or max_count > MAX_COUNT:
        raise CountRangeError(f"人数上限需在 0 到 {MAX_COUNT:,}（一亿）之间")

    zh_ast, zh_errors = safe_parse(zh_text or "")
    ru_ast, ru_errors = safe_parse(ru_text or "")

    report: dict[str, Any] = {
        "max_count": max_count,
        "max_allowed": MAX_COUNT,
        "parse": {
            "zh": {"ok": not zh_errors, "errors": zh_errors},
            "ru": {"ok": not ru_errors, "errors": ru_errors},
        },
        "resolved_state": None,
        "witnesses": [],
        "coverage_warnings": [],
        "scenarios": [],
        "groups": [],
        "summary": {"scenarios": 0, "ok": 0, "failing": 0, "groups": 0,
                    "missing_groups": 0, "extra_groups": 0, "mixed_groups": 0},
    }
    if zh_errors or ru_errors:
        return report

    assert zh_ast is not None and ru_ast is not None
    cfg = resolve_state_config(state_cfg, zh_ast, ru_ast)
    report["resolved_state"] = cfg
    witnesses = collect_witnesses(zh_ast, ru_ast, max_count)
    report["witnesses"] = witnesses
    _, combo_warnings = build_nested_combos(zh_ast, ru_ast, cfg)
    report["coverage_warnings"] = combo_warnings

    contexts = build_contexts(zh_ast, ru_ast, max_count, cfg)
    scenarios: list[dict[str, Any]] = []
    for idx, ctx in enumerate(contexts, start=1):
        sid = f"S{idx:04d}"
        try:
            ze = evaluate_message(zh_ast, ctx["zh_ctx"], cfg["zh"]["locale"])
            re_ = evaluate_message(ru_ast, ctx["ru_ctx"], cfg["ru"]["locale"])
            eval_error = None
        except ICUError as exc:
            scenarios.append({
                "id": sid, "state": ctx["state"], "state_label": STATE_LABELS[ctx["state"]],
                "n": ctx["n"], "combo": ctx["combo"], "ok": False,
                "missing": [], "extra": [], "eval_error": exc.to_dict(),
                "zh_signature": None, "ru_signature": None,
            })
            continue
        missing = [p for p in ze["params"] if p not in re_["params"]]
        extra = [p for p in re_["params"] if p not in ze["params"]]
        scenarios.append({
            "id": sid,
            "state": ctx["state"],
            "state_label": STATE_LABELS[ctx["state"]],
            "n": ctx["n"],
            "combo": ctx["combo"],
            "ok": not missing and not extra,
            "missing": missing,
            "extra": extra,
            "zh": _compact_eval(ze),
            "ru": _compact_eval(re_),
            "zh_signature": ze["signature"],
            "ru_signature": re_["signature"],
        })

    groups = _aggregate_groups(scenarios, max_count)
    ok_count = sum(1 for s in scenarios if s.get("ok"))
    missing_g = sum(1 for g in groups if g["kind"] in ("missing", "mixed"))
    extra_g = sum(1 for g in groups if g["kind"] in ("extra", "mixed"))
    report["scenarios"] = [_scenario_public(s) for s in scenarios]
    report["groups"] = groups
    report["summary"] = {
        "scenarios": len(scenarios),
        "ok": ok_count,
        "failing": len(scenarios) - ok_count,
        "groups": len(groups),
        "missing_groups": missing_g,
        "extra_groups": extra_g,
        "mixed_groups": sum(1 for g in groups if g["kind"] == "mixed"),
    }
    return report


def _compact_eval(ev: dict[str, Any]) -> dict[str, Any]:
    return {
        "template": ev["template"],
        "params": ev["params"],
        "signature": ev["signature"],
        "label": ev["label"],
        "trail": ev["trail"],
    }


def _scenario_public(s: dict[str, Any]) -> dict[str, Any]:
    if "zh" in s:
        return {
            "id": s["id"], "state": s["state"], "state_label": s["state_label"],
            "n": s["n"], "combo": s["combo"], "ok": s["ok"],
            "missing": s["missing"], "extra": s["extra"],
            "zh_signature": s["zh_signature"], "ru_signature": s["ru_signature"],
        }
    return s


def _aggregate_groups(scenarios: list[dict[str, Any]], max_n: int) -> list[dict[str, Any]]:
    buckets: dict[tuple, dict[str, Any]] = {}
    order: list[tuple] = []
    for s in scenarios:
        if s.get("ok") or s.get("eval_error"):
            continue
        key = (
            s["state"],
            s.get("zh_signature") or "",
            s.get("ru_signature") or "",
            tuple(s["missing"]),
            tuple(s["extra"]),
        )
        if key not in buckets:
            order.append(key)
            ze = s.get("zh") or {}
            re_ = s.get("ru") or {}
            buckets[key] = {
                "state": s["state"],
                "state_label": STATE_LABELS[s["state"]],
                "missing": list(s["missing"]),
                "extra": list(s["extra"]),
                "zh": _branch_view(ze),
                "ru": _branch_view(re_),
                "scenario_ids": [],
                "counts": [],
            }
        g = buckets[key]
        g["scenario_ids"].append(s["id"])
        g["counts"].append(s["n"])

    groups: list[dict[str, Any]] = []
    for i, key in enumerate(order, start=1):
        g = buckets[key]
        counts = sorted(set(g["counts"]))
        missing, extra = g["missing"], g["extra"]
        kind = "missing" if missing and not extra else "extra" if extra and not missing else "mixed"
        # Prefer the target (Russian) plural branch for the count-range hint;
        # fall back to the Chinese one.
        ru_plural = _last_plural_hit(g["ru"].get("trail"))
        zh_plural = _last_plural_hit(g["zh"].get("trail"))
        hint = describe_count_hint(ru_plural or zh_plural, max_n)
        example_n = min(counts)
        groups.append({
            "id": _group_id(i),
            "kind": kind,
            "state": g["state"],
            "state_label": g["state_label"],
            "missing": missing,
            "extra": extra,
            "example_n": example_n,
            "counts": counts[:24],
            "counts_total": len(counts),
            "count_hint": hint,
            "zh": g["zh"],
            "ru": g["ru"],
            "scenario_ids": g["scenario_ids"],
        })
    # Sort: replay first (the headline bug), then state order, then smallest n.
    state_rank = {"replay": 0, "live": 1}
    groups.sort(key=lambda g: (state_rank.get(g["state"], 9), g["example_n"], g["id"]))
    for i, g in enumerate(groups, start=1):
        g["id"] = _group_id(i)
    return groups


def _branch_view(ev: dict[str, Any]) -> dict[str, Any]:
    return {
        "label": ev.get("label", ""),
        "template": ev.get("template", ""),
        "params": ev.get("params", []),
        "signature": ev.get("signature", ""),
        "trail": ev.get("trail", []),
    }


def _last_plural_hit(trail: list[dict] | None) -> dict[str, Any] | None:
    if not trail:
        return None
    for entry in reversed(trail):
        if entry.get("kind") == "plural":
            return entry
    return None


# ---------------------------------------------------------------- exact render
def render_for_input(zh_text: str, ru_text: str, state: str, n: int,
                     state_cfg: dict[str, Any] | None = None,
                     values: dict[str, Any] | None = None) -> dict[str, Any]:
    """Render both columns at one concrete (state, n) for trial display."""
    if state not in STATES:
        raise CountRangeError(f"状态必须是 live 或 replay，收到 {state!r}")
    n = int(n)
    if not (0 <= n <= MAX_COUNT):
        raise CountRangeError(f"人数必须在 0 到 {MAX_COUNT:,} 之间")
    zh_ast, zh_err = safe_parse(zh_text or "")
    ru_ast, ru_err = safe_parse(ru_text or "")
    if zh_err:
        raise ICUError("中文文案解析失败：" + zh_err[0]["message"], zh_err[0].get("pos"))
    if ru_err:
        raise ICUError("俄文文案解析失败：" + ru_err[0]["message"], ru_err[0].get("pos"))
    cfg = resolve_state_config(state_cfg, zh_ast, ru_ast)  # type: ignore[arg-type]
    out: dict[str, Any] = {"state": state, "state_label": STATE_LABELS[state], "n": n,
                           "resolved_state": cfg, "columns": {}}
    for col, ast, text in (("zh", zh_ast, zh_text), ("ru", ru_ast, ru_text)):
        cmap = cfg[col]
        ctx = {cmap["var"]: cmap[state]}
        for p in iter_plurals(ast):  # type: ignore[arg-type]
            ctx.setdefault(p.name, n)
        ev = evaluate_message(ast, ctx, cmap["locale"])  # type: ignore[arg-type]
        sample = build_sample_values(ev["params"], n, state)
        if values:
            sample.update({k: v for k, v in values.items() if v is not None})
        rendered = render_text(ast, ctx, sample, cmap["locale"])  # type: ignore[arg-type]
        out["columns"][col] = {
            "text": rendered,
            "template": ev["template"],
            "params": ev["params"],
            "label": ev["label"],
            "signature": ev["signature"],
            "values_used": sample,
        }
    return out
