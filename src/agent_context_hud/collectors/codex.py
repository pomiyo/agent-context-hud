"""OpenAI Codex (CLI, IDE extension and Codex desktop): reads the rollout logs Codex writes to
$CODEX_HOME/sessions/YYYY/MM/DD/rollout-*.jsonl. Each reply logs a `token_count` event carrying the
last request's token usage, the model's effective context window and the account's rate-limit
windows with reset times, so nothing needs to be installed for Codex."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from agent_context_hud import paths
from agent_context_hud.model import Limit, Snapshot, num, parse_iso

_cache: Dict[str, Tuple[float, int, Optional[dict]]] = {}
_models: Dict[str, str] = {}
_listing: Dict[str, object] = {"at": 0.0, "files": []}


def _list(root: Path) -> List[str]:
    now = time.time()
    if now - float(_listing["at"]) < 10 and _listing.get("root") == str(root):  # type: ignore[arg-type]
        return list(_listing["files"])  # type: ignore[arg-type]
    files: List[str] = []
    if root.is_dir():
        for dirpath, _dirs, names in os.walk(root):
            files.extend(os.path.join(dirpath, n) for n in names if n.startswith("rollout-") and n.endswith(".jsonl"))
    _listing.update(at=now, files=files, root=str(root))
    return files


def _window_label(minutes: Optional[float]) -> str:
    if not minutes:
        return "Limit"
    m = int(minutes)
    named = {300: "5h", 1440: "Day", 10080: "Week", 43200: "Month"}
    if m in named:
        return named[m]
    return f"{m // 60}h" if m < 1440 else f"{m // 1440}d"


def _limits(rate: dict, event_ts: Optional[float]) -> List[Limit]:
    out: List[Limit] = []
    for key in ("primary", "secondary"):
        w = rate.get(key)
        if not isinstance(w, dict):
            continue
        resets = num(w.get("resets_at"))
        if not resets:
            rel = num(w.get("resets_in_seconds"))
            resets = (event_ts or time.time()) + rel if rel is not None else None
        out.append(Limit(_window_label(num(w.get("window_minutes"))), num(w.get("used_percent")), resets))
    return out


def _model_full_scan(path: str) -> Optional[str]:
    model = None
    with open(path, "rb") as fh:
        for raw in fh:
            if b'"turn_context"' in raw[:160]:
                try:
                    model = (json.loads(raw).get("payload") or {}).get("model") or model
                except ValueError:
                    pass
    return model


def _parse(path: str, size: int) -> Optional[dict]:
    with open(path, "rb") as fh:
        head = fh.readline(4_000_000)
        chunk = min(size, 2 * 1024 * 1024)
        fh.seek(size - chunk)
        data = fh.read(chunk)
    meta = {}
    try:
        first = json.loads(head)
        if first.get("type") == "session_meta":
            meta = first.get("payload") or {}
    except ValueError:
        pass
    lines = data.split(b"\n")
    if chunk < size:
        lines = lines[1:]
    info = rate = model = None
    info_ts = rate_ts = prompt_ts = None
    for raw in reversed(lines):
        if info is not None and rate is not None and model is not None and prompt_ts is not None:
            break
        prefix = raw[:300]
        if prompt_ts is None and (b'"user_message"' in prefix or b'"task_started"' in prefix):
            # your own message: CLI logs user_message; Codex Desktop logs task_started from the composer
            try:
                o = json.loads(raw)
                p = o.get("payload") or {}
                trigger = str(((p.get("turn_attribution") or {}).get("turn_trigger")) or "")
                if o.get("type") == "event_msg" and (p.get("type") == "user_message" or (
                        p.get("type") == "task_started" and trigger in _USER_TRIGGERS)):
                    prompt_ts = parse_iso(o.get("timestamp"))
            except ValueError:
                pass
            continue
        if b'"token_count"' in prefix:
            try:
                o = json.loads(raw)
            except ValueError:
                continue
            p = o.get("payload") or {}
            if p.get("type") != "token_count":
                continue
            ts = parse_iso(o.get("timestamp"))
            if info is None and p.get("info"):
                info, info_ts = p["info"], ts
            if rate is None and isinstance(p.get("rate_limits"), dict):
                rate, rate_ts = p["rate_limits"], ts
        elif model is None and b'"turn_context"' in prefix:
            try:
                model = (json.loads(raw).get("payload") or {}).get("model")
            except ValueError:
                pass
    if info is None:
        return None
    if prompt_ts is None:  # your last message is older than the chunk we read: use its start as a bound
        prompt_ts = _first_ts(lines)
    if model is None:
        model = _models.get(path) or _model_full_scan(path)
        if model:
            _models[path] = model
    return {"meta": meta, "info": info, "info_ts": info_ts, "rate": rate, "rate_ts": rate_ts, "model": model,
            "prompt_ts": prompt_ts}


_USER_TRIGGERS = {"", "composer", "user", "user_input", "cli", "tui"}  # not automations / sub-agents


def _first_ts(lines: List[bytes]) -> Optional[float]:
    for raw in lines[:50]:
        try:
            ts = parse_iso(json.loads(raw).get("timestamp"))
        except (ValueError, AttributeError):
            continue
        if ts:
            return ts
    return None


def _surface(originator: str) -> str:
    o = (originator or "").lower()
    if "desktop" in o:
        return "desktop"
    if "vscode" in o:
        return "vscode"
    if "cli" in o or "exec" in o:
        return "cli"
    return o or "?"


def collect(cutoff: float) -> List[Snapshot]:
    out: List[Snapshot] = []
    newest: Tuple[float, Optional[dict], Optional[float]] = (0.0, None, None)
    for path in _list(paths.codex_dir() / "sessions"):
        try:
            st = os.stat(path)
        except OSError:
            continue
        if st.st_mtime < cutoff:
            continue
        cached = _cache.get(path)
        if cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
            parsed = cached[2]
        else:
            try:
                parsed = _parse(path, st.st_size)
            except OSError:
                parsed = None
            _cache[path] = (st.st_mtime, st.st_size, parsed)
        if not parsed:
            continue
        info, meta = parsed["info"], parsed["meta"]
        if isinstance(meta.get("source"), dict) or meta.get("parent_thread_id"):
            continue  # sub-agents (e.g. Codex Desktop's auto-review "guardian") are not your session
        last = info.get("last_token_usage") or {}
        used = int(num(last.get("total_tokens")) or 0)  # Codex's own "tokens in context window"
        rate_ts = parsed.get("rate_ts") or 0.0
        if parsed.get("rate") and rate_ts >= newest[0]:
            newest = (rate_ts, parsed["rate"], parsed.get("rate_ts"))
        cwd = str(meta.get("cwd") or "")
        out.append(Snapshot(
            source="codex",
            session_id=str(meta.get("id") or Path(path).stem),
            model=str(parsed.get("model") or "?"),
            context_used=used,
            context_max=int(num(info.get("model_context_window")) or 0),
            updated_at=st.st_mtime,
            provider=str(meta.get("model_provider") or "openai"),
            surface=_surface(str(meta.get("originator") or "")),
            title=os.path.basename(cwd.rstrip("/\\")) if cwd else "",
            cwd=cwd,
            prompt_at=parsed.get("prompt_ts"),
        ))
    _ts, rate, rate_event_ts = newest
    for s in out:
        if rate:
            s.limits = _limits(rate, rate_event_ts)
            s.limits_as_of = rate_event_ts
            plan = rate.get("plan_type")
            if plan and not s.limits:
                s.limits_note = f"{plan} plan"
        if not s.limits:
            s.limits_note = s.limits_note or "No rate-limit data in the Codex log yet"
    return out
