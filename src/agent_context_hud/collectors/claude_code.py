"""Claude Code (CLI, IDE extensions and the Claude desktop app's Code tab).

Two inputs:
  1. feeds/claude-code/<session>.json - the official statusLine JSON, captured by our statusLine
     wrapper (`context-hud setup claude-code`). Exact context window, used tokens and the 5-hour /
     7-day plan windows with reset times. Only interactive terminal sessions run a status line.
  2. ~/.claude/projects/*/*.jsonl transcripts - fallback for sessions without a status line (e.g. the
     desktop app): context used from the last assistant message's usage. The window size is learned
     from status-line data for the same model, else assumed (marked as an estimate).
Plan windows are account-wide, so the newest status-line reading is applied to every session.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from agent_context_hud import paths
from agent_context_hud.model import Limit, Snapshot, num, parse_iso

_RATE_LABELS = (("five_hour", "5h"), ("seven_day", "Week"), ("seven_day_opus", "Opus wk"),
                ("seven_day_sonnet", "Sonnet wk"), ("spend_limit", "Spend"))
_transcript_cache: Dict[str, Tuple[float, int, Optional[dict]]] = {}
_listing: Dict[str, object] = {"at": 0.0, "files": []}


def _limits_from(rate: dict, now: float) -> List[Limit]:
    out: List[Limit] = []
    for key, label in _RATE_LABELS:
        w = rate.get(key)
        if not isinstance(w, dict):
            continue
        resets = num(w.get("resets_at"))
        if resets and resets <= now:
            continue  # Claude Code drops a window once it has reset
        out.append(Limit(label, num(w.get("used_percentage")), resets))
    return out


def _from_feed(d: dict) -> Optional[Snapshot]:
    p = d.get("payload")
    if not isinstance(p, dict):
        return None
    cw = p.get("context_window") or {}
    model = p.get("model") or {}
    used = int(num(cw.get("total_input_tokens")) or 0)
    size = int(num(cw.get("context_window_size")) or 0)
    if not used:
        cu = cw.get("current_usage") or {}
        used = int(sum(num(cu.get(k)) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")))
    pct = num(cw.get("used_percentage"))
    compact_at = None
    # used_percentage is measured against the auto-compact window (v2.1.336+): back that window out
    # when the reading is precise enough; equal to the full window means auto-compact is off.
    if pct and pct >= 5 and used:
        guess = int(used * 100 / pct)
        if size and guess < size * 0.98:
            compact_at = guess
    ws = p.get("workspace") or {}
    cwd = str(ws.get("current_dir") or p.get("cwd") or "")
    return Snapshot(
        source="claude-code",
        session_id=str(p.get("session_id") or ""),
        model=str(model.get("display_name") or model.get("id") or "?"),
        context_used=used,
        context_max=size,
        updated_at=num(d.get("received_at")) or 0.0,
        provider="anthropic",
        surface="cli",
        title=str(p.get("session_name") or (os.path.basename(cwd.rstrip("/\\")) if cwd else "")),
        cwd=cwd,
        compact_at=compact_at,
        compact_estimated=compact_at is not None,
    )


def _list_transcripts(root: Path) -> List[Path]:
    now = time.time()
    if now - float(_listing["at"]) < 10 and _listing.get("root") == str(root):  # type: ignore[arg-type]
        return list(_listing["files"])  # type: ignore[arg-type]
    files = list(root.glob("*/*.jsonl")) if root.is_dir() else []
    _listing.update(at=now, files=files, root=str(root))
    return files


def _parse_transcript(path: Path, size: int) -> Optional[dict]:
    chunk = min(size, 512 * 1024)
    with open(path, "rb") as fh:
        fh.seek(size - chunk)
        data = fh.read(chunk)
    lines = data.split(b"\n")
    if chunk < size:
        lines = lines[1:]
    meta: dict = {}
    for raw in reversed(lines):
        if b'"assistant"' not in raw or b'"usage"' not in raw:
            if not meta and b'"entrypoint"' in raw:
                try:
                    o = json.loads(raw)
                    meta = {"entrypoint": o.get("entrypoint"), "cwd": o.get("cwd")}
                except ValueError:
                    pass
            continue
        try:
            o = json.loads(raw)
        except ValueError:
            continue
        if o.get("type") != "assistant" or o.get("isSidechain"):
            continue
        msg = o.get("message") or {}
        u = msg.get("usage") or {}
        used = sum(int(num(u.get(k)) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        if not used:
            continue
        return {
            "model": msg.get("model") or "?",
            "used": used,
            "ts": parse_iso(o.get("timestamp")),
            "entrypoint": o.get("entrypoint") or meta.get("entrypoint") or "",
            "cwd": o.get("cwd") or meta.get("cwd") or "",
            "session_id": o.get("sessionId") or path.stem,
        }
    return None


def _surface(entrypoint: str) -> str:
    e = (entrypoint or "").lower()
    return {"claude-desktop": "desktop", "cli": "cli", "sdk-cli": "sdk", "claude-vscode": "vscode"}.get(e, e or "?")


def collect(cutoff: float) -> List[Snapshot]:
    now = time.time()
    feed = paths.feeds("claude-code")
    snaps: Dict[str, Snapshot] = {}
    newest_rate: Tuple[float, Optional[dict]] = (0.0, None)
    windows: Dict[str, int] = {}
    learned = paths.read_json(feed / "_models.json")
    if isinstance(learned, dict):
        windows.update({k: int(v) for k, v in learned.items() if num(v)})

    for p in feed.glob("*.json"):
        if p.name.startswith("_"):
            continue
        d = paths.read_json(p)
        if not isinstance(d, dict):
            continue
        received = num(d.get("received_at")) or 0.0
        rate = (d.get("payload") or {}).get("rate_limits")
        if isinstance(rate, dict) and rate and received > newest_rate[0]:
            newest_rate = (received, rate)
        if received < cutoff:
            continue
        s = _from_feed(d)
        if s and s.session_id:
            snaps[s.session_id] = s
            if s.context_max:
                windows.setdefault(s.model, s.context_max)

    # Transcript fallback / freshness check.
    for path in _list_transcripts(paths.claude_dir() / "projects"):
        try:
            st = path.stat()
        except OSError:
            continue
        if st.st_mtime < cutoff:
            continue
        sid = path.stem
        have = snaps.get(sid)
        if have and have.updated_at >= st.st_mtime - 10:
            continue  # the status line already has this reply
        cached = _transcript_cache.get(str(path))
        if cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
            t = cached[2]
        else:
            try:
                t = _parse_transcript(path, st.st_size)
            except OSError:
                t = None
            _transcript_cache[str(path)] = (st.st_mtime, st.st_size, t)
        if not t:
            continue
        model = str(t["model"])
        if have:  # status line is older than the transcript: keep its window, refresh the count
            have.context_used = int(t["used"])
            have.updated_at = st.st_mtime
            have.compact_at = None
            continue
        learned_size = windows.get(model)
        size = learned_size or (1_000_000 if "[1m]" in model else 0)
        if not size and int(t["used"]) > 200_000:
            size = 1_000_000  # already past 200K, so this model runs with the 1M window
        cwd = str(t.get("cwd") or "")
        snaps[sid] = Snapshot(
            source="claude-code",
            session_id=sid,
            model=model,
            context_used=int(t["used"]),
            context_max=size or 200_000,
            context_estimated=not learned_size,
            updated_at=st.st_mtime,
            provider="anthropic",
            surface=_surface(str(t.get("entrypoint") or "")),
            title=os.path.basename(cwd.rstrip("/\\")) if cwd else "",
            cwd=cwd,
        )

    rate_time, rate = newest_rate
    for s in snaps.values():
        if rate:
            s.limits = _limits_from(rate, now)
            s.limits_as_of = rate_time
        if not s.limits:
            s.limits_note = ("Plan limits appear after a reply in a Claude Code terminal session"
                             if not rate else "")
    return list(snaps.values())
