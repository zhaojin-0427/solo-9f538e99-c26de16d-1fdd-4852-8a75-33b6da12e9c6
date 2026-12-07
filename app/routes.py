"""HTTP routes for the ICU proofreading page."""
from __future__ import annotations

from flask import Blueprint, current_app, jsonify, render_template, request

from .analysis import (
    MAX_COUNT,
    CountRangeError,
    analyze_texts,
    render_for_input,
)
from .gate import gate_check
from .icu import ICUError, safe_parse
from .seed import now_iso

bp = Blueprint("main", __name__)


def _store():
    return current_app.config["STORE"]


def _json_body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _parse_max(raw, default: int = 100_000) -> int:
    if raw is None:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise CountRangeError("人数上限必须是整数")
    if value < 0 or value > MAX_COUNT:
        raise CountRangeError(f"人数上限需在 0 到 {MAX_COUNT:,}（一亿）之间")
    return value


def _state_cfg(body: dict):
    cfg = body.get("state_cfg")
    return cfg if isinstance(cfg, dict) else None


# ------------------------------------------------------------------ pages
@bp.get("/")
def index():
    return render_template("index.html")


# ------------------------------------------------------------------ health
@bp.get("/api/health")
def health():
    return jsonify({"ok": True, "service": "icu-proofreader", "time": now_iso()})


# ------------------------------------------------------------------ state
@bp.get("/api/state")
def get_state():
    store = _store()
    snap = store.snapshot()
    cur = snap["current"]
    try:
        report = analyze_texts(cur["zh"], cur["ru"], cur["max_count"], cur.get("state"))
    except CountRangeError as exc:
        report = {"error": str(exc)}
    return jsonify({"ok": True, **snap, "report": report})


# ------------------------------------------------------------------ current draft
@bp.put("/api/current")
def put_current():
    body = _json_body()
    zh = body.get("zh")
    ru = body.get("ru")
    if not isinstance(zh, str) or not isinstance(ru, str):
        return jsonify({"ok": False, "error": "zh 与 ru 都必须是字符串"}), 400
    try:
        max_count = _parse_max(body.get("max_count"))
    except CountRangeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    _, zh_errors = safe_parse(zh)
    _, ru_errors = safe_parse(ru)
    if zh_errors or ru_errors:
        return jsonify({
            "ok": False,
            "error": "现用稿存在 ICU 语法错误，请修正后再保存",
            "parse_errors": {"zh": zh_errors, "ru": ru_errors},
        }), 400

    actor = str(body.get("actor") or "校稿页").strip()[:40]
    current = _store().save_current(zh, ru, max_count, _state_cfg(body), actor=actor)
    report = analyze_texts(zh, ru, max_count, current.get("state"))
    return jsonify({"ok": True, "current": current, "report": report})


# ------------------------------------------------------------------ analyze
@bp.post("/api/analyze")
def post_analyze():
    body = _json_body()
    zh = body.get("zh")
    ru = body.get("ru")
    if not isinstance(zh, str) or not isinstance(ru, str):
        return jsonify({"ok": False, "error": "请同时提供 zh 与 ru 两份文案"}), 400
    try:
        max_count = _parse_max(body.get("max_count"), default=100_000)
        report = analyze_texts(zh, ru, max_count, _state_cfg(body))
    except CountRangeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, "report": report})


# ------------------------------------------------------------------ trial render
@bp.post("/api/render")
def post_render():
    body = _json_body()
    store = _store()
    current = store.get_current()
    zh = body.get("zh") if isinstance(body.get("zh"), str) else current["zh"]
    ru = body.get("ru") if isinstance(body.get("ru"), str) else current["ru"]
    state = body.get("state", "live")
    if state not in ("live", "replay"):
        return jsonify({"ok": False, "error": "state 只能是 live 或 replay"}), 400
    try:
        n = _parse_max(body.get("n"), default=0)
    except CountRangeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    state_cfg = _state_cfg(body)
    if state_cfg is None:
        state_cfg = current.get("state")
    values = body.get("values") if isinstance(body.get("values"), dict) else None
    try:
        result = render_for_input(zh, ru, state, n, state_cfg, values)
    except (CountRangeError, ICUError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, "render": result})


# ------------------------------------------------------------------ revisions
@bp.post("/api/revisions")
def post_revision():
    body = _json_body()
    ru = body.get("ru")
    if not isinstance(ru, str) or not ru.strip():
        return jsonify({"ok": False, "error": "俄文修订内容不能为空"}), 400
    _, errors = safe_parse(ru)
    if errors:
        return jsonify({"ok": False, "error": "俄文修订不是合法的 ICU MessageFormat",
                        "parse_errors": errors}), 400

    store = _store()
    current = store.get_current()
    try:
        max_count = _parse_max(body.get("max_count"), default=current["max_count"])
    except CountRangeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    preview = gate_check(
        current["zh"], current["ru"], ru, max_count, current.get("state")
    )
    rev = store.add_revision(
        ru=ru,
        author=str(body.get("author") or "匿名译员").strip()[:60],
        note=str(body.get("note") or "").strip()[:500],
        tab_id=str(body.get("tab_id") or "").strip()[:32],
        preview=preview,
    )
    return jsonify({"ok": True, "revision": rev})


@bp.get("/api/revisions/<revision_id>")
def get_revision(revision_id: str):
    rev = _store().get_revision(revision_id)
    if rev is None:
        return jsonify({"ok": False, "error": "修订不存在"}), 404
    return jsonify({"ok": True, "revision": rev})


@bp.post("/api/revisions/<revision_id>/accept")
def accept_revision(revision_id: str):
    store = _store()
    rev = store.get_revision(revision_id)
    if rev is None:
        return jsonify({"ok": False, "error": "修订不存在"}), 404
    if rev["status"] != "pending":
        return jsonify({"ok": False, "error": f"该修订已处理（{rev['status']}），不能重复入账",
                        "revision": rev}), 409

    current = store.get_current()
    gate = gate_check(
        current["zh"], current["ru"], rev["ru"],
        current["max_count"], current.get("state"),
    )
    # Freeze the active draft at decision time: rejected-card examples must
    # stay comparable even if the active draft changes later.
    decision_snapshot = {
        "zh": current["zh"],
        "base_ru": current["ru"],
        "candidate_ru": rev["ru"],
        "max_count": current["max_count"],
        "state_cfg": current.get("state"),
        "decided_at": now_iso(),
    }
    if gate["accepted"]:
        new_current = store.set_current_ru(
            rev["ru"], revision_id, actor=rev.get("author") or "译员"
        )
        decided = store.decide_revision(
            revision_id, "accepted", reason="通过入账校验：已修复至少一组原错误输入，"
                                            "且原先合格分支原样保留。", gate=gate,
            snapshot=decision_snapshot,
        )
        report = analyze_texts(
            new_current["zh"], new_current["ru"],
            new_current["max_count"], new_current.get("state"),
        )
        return jsonify({"ok": True, "revision": decided, "current": new_current,
                        "gate": gate, "report": report})

    reason_text = "；".join(gate["reasons"]) or "未通过入账校验"
    decided = store.decide_revision(
        revision_id, "rejected", reason=reason_text,
        examples=gate["examples"], gate=gate, snapshot=decision_snapshot,
    )
    return jsonify({"ok": False, "code": "GATE_REJECTED", "message": reason_text,
                    "gate": gate, "revision": decided}), 422


@bp.post("/api/revisions/<revision_id>/reject")
def reject_revision(revision_id: str):
    body = _json_body()
    reason = str(body.get("reason") or "").strip()
    if not reason:
        return jsonify({"ok": False, "error": "退回必须说明原因"}), 400
    store = _store()
    rev = store.get_revision(revision_id)
    if rev is None:
        return jsonify({"ok": False, "error": "修订不存在"}), 404
    if rev["status"] != "pending":
        return jsonify({"ok": False, "error": f"该修订已处理（{rev['status']}）"}), 409
    examples = body.get("examples") if isinstance(body.get("examples"), list) else None
    current = store.get_current()
    decision_snapshot = {
        "zh": current["zh"],
        "base_ru": current["ru"],
        "candidate_ru": rev["ru"],
        "max_count": current["max_count"],
        "state_cfg": current.get("state"),
        "decided_at": now_iso(),
    }
    decided = store.decide_revision(revision_id, "rejected", reason=reason[:1000],
                                    examples=examples, snapshot=decision_snapshot)
    return jsonify({"ok": True, "revision": decided})


@bp.post("/api/revisions/<revision_id>/example_render")
def revision_example_render(revision_id: str):
    """Re-render a rejected-card example against the frozen decision snapshot.

    Body: ``{"state": "live|replay", "n": <int>}``.  The two Russian columns
    are the active draft and the candidate revision as they were at decision
    time, plus the Chinese source; later changes to the active draft do not
    affect the result.
    """
    body = _json_body()
    state = body.get("state", "replay")
    if state not in ("live", "replay"):
        return jsonify({"ok": False, "error": "state 只能是 live 或 replay"}), 400
    rev = _store().get_revision(revision_id)
    if rev is None:
        return jsonify({"ok": False, "error": "修订不存在"}), 404
    snapshot = rev.get("snapshot")
    if not snapshot:
        return jsonify({"ok": False, "error": "该修订没有入账时的现用稿快照，无法复看"}), 409
    try:
        n = _parse_max(body.get("n"), default=0)
    except CountRangeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    if n > int(snapshot.get("max_count", 0)):
        return jsonify({"ok": False,
                        "error": f"人数 {n} 超出该修订入账时的上限 {snapshot['max_count']}"}), 400
    try:
        result = render_for_input(
            snapshot["zh"], snapshot["base_ru"], state, n,
            snapshot.get("state_cfg"),
        )
        candidate = render_for_input(
            snapshot["zh"], snapshot["candidate_ru"], state, n,
            snapshot.get("state_cfg"),
        )
    except (CountRangeError, ICUError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({
        "ok": True,
        "state": state,
        "state_label": result["state_label"],
        "n": n,
        "snapshot_at": snapshot.get("decided_at"),
        "columns": {
            "zh": result["columns"]["zh"],
            "base_ru": result["columns"]["ru"],
            "candidate_ru": candidate["columns"]["ru"],
        },
    })


# ------------------------------------------------------------------ demo reset
@bp.post("/api/reset")
def reset_demo():
    snap = _store().reset()
    cur = snap["current"]
    report = analyze_texts(cur["zh"], cur["ru"], cur["max_count"], cur.get("state"))
    return jsonify({"ok": True, **snap, "report": report})
