"""Claude Code (CLI, IDE extensions and the Claude desktop app's Code tab).

Two inputs:
  1. feeds/claude-code/<session>.json - the official statusLine JSON, captured by our statusLine
     wrapper (`context-hud setup claude-code`). Exact context window, used tokens and the 5-hour /
     7-day plan windows with reset times. Only interactive terminal sessions run a status line.
  2. ~/.claude/projects/*/*.jsonl transcripts - fallback for sessions without a status line (e.g. the
     desktop app): context used from the last assistant message's usage. The window size is learned
     from status-line data for the same model, else assumed (marked as an estimate).
Plan windows are account-wide, so one reading is applied to every session: the freshest of the
status line and Hermes' Anthropic usage reading (only when Hermes borrows Claude Code's login, i.e.
the same account), else the desktop app's own plan-usage-history.json (percentages, no resets).
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from agent_context_hud import paths
from agent_context_hud.model import Limit, Snapshot, num, parse_iso

# Labels follow Claude's own Settings › Usage page ("Current session", "Weekly").
_RATE_LABELS = (("five_hour", "Session"), ("seven_day", "Week"), ("seven_day_opus", "Opus wk"),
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
    result: Optional[dict] = None
    peak = 0
    prompt_ts: Optional[float] = None
    for raw in reversed(lines):
        if prompt_ts is None and b'"type":"user"' in raw:
            prompt_ts = _prompt_time(raw)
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
        peak = max(peak, used)  # keep scanning: an earlier peak > 200K proves a 1M window after compaction
        if result is None:
            result = {
                "model": msg.get("model") or "?",
                "used": used,
                "ts": parse_iso(o.get("timestamp")),
                "entrypoint": o.get("entrypoint") or meta.get("entrypoint") or "",
                "cwd": o.get("cwd") or meta.get("cwd") or "",
                "session_id": o.get("sessionId") or path.stem,
            }
    if result is not None:
        result["peak"] = peak
        if not result["entrypoint"] and meta.get("entrypoint"):
            result["entrypoint"] = meta["entrypoint"]
        if not result["cwd"] and meta.get("cwd"):
            result["cwd"] = meta["cwd"]
        if prompt_ts is None:  # your last message is older than the tail we read: use its start as a bound
            prompt_ts = _first_ts(lines)
        result["prompt_ts"] = prompt_ts
    return result


def _prompt_time(raw: bytes) -> Optional[float]:
    """Timestamp of a transcript line if it is a message you typed (not a tool result or a
    system-injected note), else None."""
    try:
        o = json.loads(raw)
    except ValueError:
        return None
    if o.get("type") != "user" or o.get("isSidechain") or o.get("isMeta") or o.get("isCompactSummary"):
        return None
    content = (o.get("message") or {}).get("content")
    if isinstance(content, list):
        if any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content):
            return None
    elif not isinstance(content, str):
        return None
    return parse_iso(o.get("timestamp"))


def _first_ts(lines: List[bytes]) -> Optional[float]:
    for raw in lines[:50]:
        try:
            ts = parse_iso(json.loads(raw).get("timestamp"))
        except (ValueError, AttributeError):
            continue
        if ts:
            return ts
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
    raw_inferred = paths.read_json(feed / "_models_inferred.json")
    inferred: Dict[str, int] = ({k: int(v) for k, v in raw_inferred.items() if num(v)}
                                if isinstance(raw_inferred, dict) else {})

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
        cached = _transcript_cache.get(str(path))
        if cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
            t = cached[2]
        else:
            try:
                t = _parse_transcript(path, st.st_size)
            except OSError:
                t = None
            _transcript_cache[str(path)] = (st.st_mtime, st.st_size, t)
        if have and t:
            have.prompt_at = t.get("prompt_ts")  # the status line doesn't say when you last typed
        if have and have.updated_at >= st.st_mtime - 10:
            continue  # the status line already has this reply
        if not t:
            continue
        model = str(t["model"])
        if have:  # status line is older than the transcript: keep its window, refresh the count
            have.context_used = int(t["used"])
            have.updated_at = st.st_mtime
            have.compact_at = None
            continue
        learned_size = windows.get(model)
        size = learned_size or inferred.get(model) or (1_000_000 if "[1m]" in model else 0)
        if not size and int(t.get("peak") or t["used"]) > 200_000:
            size = 1_000_000  # this session already went past 200K, so the model runs with the 1M window
        if int(t.get("peak") or t["used"]) > 200_000 and not learned_size and inferred.get(model) != 1_000_000:
            inferred[model] = 1_000_000  # remember it: after a compaction usage drops below 200K again
            try:
                paths.write_json_atomic(feed / "_models_inferred.json", inferred)
            except OSError:
                pass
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
            prompt_at=t.get("prompt_ts"),
        )

    # Plan windows are account-wide: take the freshest reading that has reset times, else the
    # desktop app's percentage-only history.
    rate_time, rate = newest_rate
    options = []
    if rate:
        options.append((rate_time, _limits_from(rate, now)))
    options.append(_hermes_account_limits(now))
    options = [o for o in options if o[1]]
    as_of, limits = max(options, key=lambda o: o[0]) if options else _desktop_history_limits(now)
    for s in snaps.values():
        s.limits = list(limits)
        s.limits_as_of = as_of or None
        if not s.limits:
            s.limits_note = "Plan limits show after a Claude Code CLI reply"
    return list(snaps.values())


# ----------------------------------------------------------------------------- other limit sources

_HERMES_LABELS = {"Current session": "Session", "Current week": "Week"}


def _hermes_home_for(profile: str) -> Path:
    root = Path(os.environ.get("HERMES_ROOT") or (Path.home() / ".hermes"))
    return root if profile in ("", "default") else root / "profiles" / profile


def _hermes_borrows_claude_code_login(home: Path) -> bool:
    """True when this Hermes profile has no Anthropic login of its own, so Hermes uses Claude Code's
    (Keychain / ~/.claude/.credentials.json) and its usage reading is the same account as Claude Code."""
    root = home.parent.parent if home.parent.name == "profiles" else home
    if (home / ".anthropic_oauth.json").exists() or (root / ".anthropic_oauth.json").exists():
        return False  # its own `hermes login` to Anthropic: possibly another account
    auth = paths.read_json(home / "auth.json")
    pool = auth.get("credential_pool") if isinstance(auth, dict) else None
    entries = pool.get("anthropic") if isinstance(pool, dict) else None
    if isinstance(entries, list):
        for e in entries:
            if isinstance(e, dict) and str(e.get("source") or "") != "claude_code":
                return False
    return True


def _hermes_account_limits(now: float) -> Tuple[float, List[Limit]]:
    """Newest Anthropic subscription reading the Hermes plugin recorded, if Hermes borrows Claude
    Code's login. It's the same data as Claude's Settings › Usage page, reset times included."""
    base = paths.feeds("hermes")
    homes: Dict[str, Path] = {}
    for p in (base / "sessions").glob("*.json"):
        d = paths.read_json(p)
        if isinstance(d, dict) and d.get("hermes_home"):
            homes[str(d.get("profile") or "")] = Path(str(d["hermes_home"]))
    best: Tuple[float, List[Limit]] = (0.0, [])
    for p in (base / "usage").glob("*.json"):
        d = paths.read_json(p)
        if not isinstance(d, dict) or d.get("provider") != "anthropic" or d.get("source") != "oauth_usage_api":
            continue
        profile = str(d.get("profile") or "")
        if not _hermes_borrows_claude_code_login(homes.get(profile) or _hermes_home_for(profile)):
            continue
        fetched = num(d.get("fetched_at")) or num(d.get("written_at")) or 0.0
        limits = []
        for w in d.get("windows") or []:
            if not isinstance(w, dict):
                continue
            resets = num(w.get("reset_at"))
            if resets and resets <= now:
                continue
            label = str(w.get("label") or "")
            limits.append(Limit(_HERMES_LABELS.get(label, label), num(w.get("used_percent")), resets))
        if limits and fetched > best[0]:
            best = (fetched, limits)
    return best


def _desktop_history_path() -> Path:
    if paths.IS_MAC:
        base = Path.home() / "Library" / "Application Support"
    elif paths.IS_WINDOWS:
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return base / "Claude" / "plan-usage-history.json"


def _desktop_history_limits(now: float) -> Tuple[float, List[Limit]]:
    """The Claude desktop app samples the account's 5-hour/weekly usage every ~15 min while it's
    open (percentages only, no reset times)."""
    d = paths.read_json(_desktop_history_path())
    samples = d.get("samples") if isinstance(d, dict) else None
    if not isinstance(samples, list):
        return 0.0, []
    samples = [x for x in samples if isinstance(x, dict) and num(x.get("t"))]
    if not samples:
        return 0.0, []
    last = max(samples, key=lambda x: num(x.get("t")) or 0)
    at = (num(last.get("t")) or 0) / 1000.0
    if now - at > 7 * 86400:
        return 0.0, []
    u = last.get("u") or {}
    limits = []
    if now - at < 5 * 3600 and num(u.get("fh")) is not None:  # the 5-hour window has surely reset after 5h
        limits.append(Limit("Session", num(u.get("fh")), None))
    if num(u.get("sd")) is not None:
        limits.append(Limit("Week", num(u.get("sd")), None))
    return at, limits
