"""JSON-file persistence for current drafts, revision inbox and ledger.

A single process (gunicorn with 1 worker / Flask dev server) owns the file;
a re-entrant lock serialises mutations and writes are atomic
(temp file + os.replace).  A bind-mounted ``data/`` directory keeps state
across ``docker compose restart`` / container recreation when the same host
directory is mounted.
"""
from __future__ import annotations

import copy
import json
import os
import threading
import uuid
from typing import Any

from .seed import initial_data, now_iso


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


class Store:
    def __init__(self, path: str):
        self.path = path
        self.lock = threading.RLock()
        self._data: dict[str, Any] | None = None
        self._load()

    # ------------------------------------------------------------- persistence
    def _load(self) -> None:
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as fh:
                    self._data = json.load(fh)
                if not isinstance(self._data, dict) or "current" not in self._data:
                    raise ValueError("store file missing 'current'")
                return
            except (json.JSONDecodeError, ValueError, OSError):
                # Keep a broken file aside instead of silently destroying it.
                backup = self.path + ".broken." + new_id("bak")
                try:
                    os.replace(self.path, backup)
                except OSError:
                    pass
        self._data = initial_data()
        self._save_locked()

    def _save_locked(self) -> None:
        directory = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(directory, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self._data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return copy.deepcopy(self._data)

    # ------------------------------------------------------------------ ledger
    def add_ledger(self, kind: str, detail: dict[str, Any]) -> dict[str, Any]:
        entry = {"id": new_id("L"), "ts": now_iso(), "kind": kind, "detail": detail}
        self._data["ledger"].append(entry)
        self._save_locked()
        return entry

    # ----------------------------------------------------------------- current
    def get_current(self) -> dict[str, Any]:
        with self.lock:
            return copy.deepcopy(self._data["current"])

    def save_current(self, zh: str, ru: str, max_count: int,
                      state_cfg: dict[str, Any] | None, actor: str = "editor") -> dict[str, Any]:
        with self.lock:
            ts = now_iso()
            self._data["current"] = {
                "zh": zh,
                "ru": ru,
                "max_count": int(max_count),
                "state": state_cfg,
                "updated_at": ts,
                "updated_by": actor,
            }
            self.add_ledger(
                "current_saved",
                {"actor": actor, "max_count": int(max_count),
                 "zh_chars": len(zh), "ru_chars": len(ru)},
            )
            return copy.deepcopy(self._data["current"])

    def set_current_ru(self, ru: str, revision_id: str, actor: str) -> dict[str, Any]:
        """Promote an accepted Russian revision to the active draft."""
        with self.lock:
            ts = now_iso()
            self._data["current"]["ru"] = ru
            self._data["current"]["updated_at"] = ts
            self._data["current"]["updated_by"] = actor
            self.add_ledger(
                "accepted_into_current",
                {"revision_id": revision_id, "actor": actor, "ru_chars": len(ru)},
            )
            return copy.deepcopy(self._data["current"])

    # --------------------------------------------------------------- revisions
    def add_revision(self, ru: str, author: str, note: str, tab_id: str,
                     preview: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            rev = {
                "id": new_id("rev"),
                "tab_id": tab_id or "",
                "author": author or "匿名译员",
                "note": note or "",
                "ru": ru,
                "created_at": now_iso(),
                "status": "pending",  # pending | accepted | rejected
                "decided_at": None,
                "reason": "",
                "examples": [],
                "gate": preview,
            }
            self._data["revisions"].append(rev)
            self.add_ledger(
                "revision_submitted",
                {"revision_id": rev["id"], "author": rev["author"],
                 "tab_id": rev["tab_id"], "ru_chars": len(ru),
                 "preview_accepted": bool(preview.get("accepted"))},
            )
            return copy.deepcopy(rev)

    def get_revision(self, revision_id: str) -> dict[str, Any] | None:
        with self.lock:
            for rev in self._data["revisions"]:
                if rev["id"] == revision_id:
                    return copy.deepcopy(rev)
        return None

    def list_revisions(self) -> list[dict[str, Any]]:
        with self.lock:
            return copy.deepcopy(self._data["revisions"])

    def decide_revision(self, revision_id: str, status: str, reason: str = "",
                       examples: list[dict[str, Any]] | None = None,
                       gate: dict[str, Any] | None = None,
                       snapshot: dict[str, Any] | None = None) -> dict[str, Any] | None:
        with self.lock:
            for rev in self._data["revisions"]:
                if rev["id"] == revision_id:
                    rev["status"] = status
                    rev["decided_at"] = now_iso()
                    rev["reason"] = reason
                    if examples is not None:
                        rev["examples"] = examples
                    if gate is not None:
                        rev["gate"] = gate
                    if snapshot is not None:
                        # Frozen copy of the active draft at decision time; the
                        # example re-render endpoint reads this so the evidence
                        # stays reviewable even after later draft changes.
                        rev["snapshot"] = copy.deepcopy(snapshot)
                    self.add_ledger(
                        "revision_" + status,
                        {"revision_id": revision_id, "reason": reason[:500],
                         "examples": len(examples or [])},
                    )
                    return copy.deepcopy(rev)
        return None

    def reset(self) -> dict[str, Any]:
        with self.lock:
            self._data = initial_data()
            self._save_locked()
            return copy.deepcopy(self._data)
