"""Hermes Agent: reads the snapshots the bundled `context-hud` Hermes plugin writes after every reply
(feeds/hermes/sessions/*.json) plus the provider plan windows (feeds/hermes/usage/*.json)."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from agent_context_hud import paths
from agent_context_hud.model import Limit, Snapshot, num

_LABELS = {"Current session": "Session", "Current week": "Week"}
# sessions.source in state.db: "local" = the Hermes desktop app's chats, "cli" = a terminal session.
_SURFACES = {"local": "desktop", "desktop": "desktop", "cli": "cli", "tui": "cli"}
_titles: Dict[Tuple[str, str], Tuple[Optional[str], Optional[str], float]] = {}


def _session_info(hermes_home: str, session_id: str) -> Tuple[Optional[str], Optional[str]]:
    """(title, source) from Hermes' own session database."""
    if not hermes_home or not session_id:
        return None, None
    key = (hermes_home, session_id)
    hit = _titles.get(key)
    if hit and time.time() - hit[2] < 30:
        return hit[0], hit[1]
    title = source = None
    db = Path(hermes_home) / "state.db"
    if db.exists():
        try:
            con = sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True, timeout=0.2)
            try:
                row = con.execute("SELECT title, source FROM sessions WHERE id = ?", (session_id,)).fetchone()
                if row:
                    title = (row[0] or "").strip() or None
                    source = (row[1] or "").strip() or None
            finally:
                con.close()
        except Exception:
            title = source = None
    _titles[key] = (title, source, time.time())
    return title, source


_prompts: Dict[Tuple[str, str], Tuple[Optional[float], float]] = {}


def _last_prompt(hermes_home: str, session_id: str) -> Optional[float]:
    """When you last sent a message in this session (Hermes' messages table). Rows Hermes adds
    itself (process/delegation notices) don't count; mid-turn steering messages do."""
    if not hermes_home or not session_id:
        return None
    key = (hermes_home, session_id)
    hit = _prompts.get(key)
    if hit and time.time() - hit[1] < 2:
        return hit[0]
    ts: Optional[float] = None
    db = Path(hermes_home) / "state.db"
    if db.exists():
        try:
            con = sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True, timeout=0.2)
            try:
                row = con.execute(
                    "SELECT MAX(timestamp) FROM messages WHERE session_id = ? AND role = 'user'"
                    " AND (display_kind IS NULL OR display_kind = '' OR display_kind = 'steer')",
                    (session_id,)).fetchone()
                ts = num(row[0]) if row else None
            except sqlite3.OperationalError:  # older Hermes without display_kind
                row = con.execute("SELECT MAX(timestamp) FROM messages WHERE session_id = ? AND role = 'user'",
                                  (session_id,)).fetchone()
                ts = num(row[0]) if row else None
            finally:
                con.close()
        except Exception:
            ts = None
    _prompts[key] = (ts, time.time())
    return ts


def collect(cutoff: float) -> List[Snapshot]:
    base = paths.feeds("hermes")
    usage: Dict[Tuple[str, str], dict] = {}
    for p in (base / "usage").glob("*.json"):
        d = paths.read_json(p)
        if isinstance(d, dict):
            usage[(str(d.get("profile") or ""), str(d.get("provider") or ""))] = d

    out: List[Snapshot] = []
    for p in (base / "sessions").glob("*.json"):
        d = paths.read_json(p)
        if not isinstance(d, dict) or (d.get("kind") or "interactive") != "interactive":
            continue
        updated = num(d.get("updated_at")) or 0.0
        if updated < cutoff:
            continue
        profile = str(d.get("profile") or "")
        provider = str(d.get("provider") or "")
        sid = str(d.get("session_id") or p.stem)
        title, source = _session_info(str(d.get("hermes_home") or ""), sid)
        platform = _SURFACES.get(source or "", source) or str(d.get("platform") or "")
        snap = Snapshot(
            source="hermes",
            session_id=sid,
            model=str(d.get("model") or "?"),
            context_used=int(num(d.get("context_used")) or 0),
            context_max=int(num(d.get("context_max")) or 0),
            updated_at=updated,
            provider=provider,
            surface=" · ".join(x for x in (profile, platform) if x),
            title=title or "",
            cwd=str(d.get("cwd") or ""),
            compact_at=int(num(d.get("compact_at"))) if num(d.get("compact_at")) else None,
            compact_estimated=bool(d.get("compact_at_estimated")),
            prompt_at=_last_prompt(str(d.get("hermes_home") or ""), sid),
        )
        u = usage.get((profile, provider))
        if u:
            for w in u.get("windows") or []:
                label = str(w.get("label") or "")
                snap.limits.append(Limit(_LABELS.get(label, label), num(w.get("used_percent")), num(w.get("reset_at"))))
            snap.limits_as_of = num(u.get("fetched_at"))
            if not snap.limits:
                if u.get("supported") is False:
                    snap.limits_note = f"No plan limits reported by {provider or 'this provider'}"
                elif u.get("unavailable_reason"):
                    snap.limits_note = str(u["unavailable_reason"])
                elif u.get("details"):  # e.g. OpenRouter reports a credit balance, not windows
                    snap.limits_note = str(u["details"][0])
        out.append(snap)
    return out
