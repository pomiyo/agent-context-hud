"""Agent Context HUD feeder for Hermes Agent (installed by `context-hud setup hermes`).

After every main-loop model reply (``post_api_request``) this plugin writes one JSON file per
session to ``~/.agent-context-hud/feeds/hermes/sessions/`` (``$AGENT_CONTEXT_HUD_HOME`` overrides
the root) with:

  * context_used  - prompt tokens the provider billed for the reply (input + cache read/write),
                    i.e. what currently sits in the context window
  * context_max   - the window Hermes is actually enforcing for this model/provider (the live
                    compressor value, so config overrides and clamps are included)
  * compact_at    - where Hermes will auto-compact (summarise) the conversation

and one file per profile+provider to ``.../usage/`` with the provider's plan usage windows
(e.g. Claude "Current session" / "Current week") and their reset times, taken from Hermes's own
account-usage cache (refreshed at most every 2 minutes, the same cadence Hermes uses itself).

The plugin never sends anything anywhere; it only writes local files. Every hook is fail-open.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import time
from contextvars import copy_context
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

_ROOT = Path(os.environ.get("AGENT_CONTEXT_HUD_HOME") or (Path.home() / ".agent-context-hud")).expanduser()
OUT_DIR = _ROOT / "feeds" / "hermes"
SESS_DIR = OUT_DIR / "sessions"
USAGE_DIR = OUT_DIR / "usage"
SCHEMA = 1
STALE_SESSION_FILE_S = 7 * 24 * 3600

_lock = threading.Lock()
_subagent_sessions: set[str] = set()
_usage_inflight: set[str] = set()
_usage_last_write: dict[str, float] = {}


# ----------------------------------------------------------------------------- helpers

def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(name or ""))[:160] or "unknown"


def _home() -> Path:
    try:
        from hermes_constants import get_hermes_home

        return Path(get_hermes_home())
    except Exception:
        return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes")


def _profile() -> str:
    home = _home()
    return home.name if home.parent.name == "profiles" else "default"


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, separators=(",", ":"), default=str), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> Optional[dict]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _session_path(profile: str, session_id: str) -> Path:
    return SESS_DIR / f"{_safe(profile)}__{_safe(session_id)}.json"


def _int(value: Any) -> Optional[int]:
    try:
        if value is None or isinstance(value, bool):
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _find_live_agent(session_id: str) -> Any:
    """The AIAgent serving *session_id* in this process, if the TUI/Desktop gateway hosts it.

    Only looks at modules that are already imported, never imports gateway code itself."""
    if not session_id:
        return None
    srv = sys.modules.get("tui_gateway.server")
    sessions = getattr(srv, "_sessions", None) if srv is not None else None
    if not isinstance(sessions, dict):
        return None
    try:
        for entry in list(sessions.values()):
            agent = entry.get("agent") if isinstance(entry, dict) else None
            if agent is not None and getattr(agent, "session_id", None) == session_id:
                return agent
    except Exception:
        return None
    return None


def _estimate_compact_at(context_max: int, model: str, provider: str) -> Optional[int]:
    """Hermes's default compaction trigger for this window, from the same helpers it uses."""
    try:
        from hermes_cli.config import load_config_readonly

        cfg = (load_config_readonly() or {}).get("compression") or {}
        if cfg.get("enabled") is False:
            return None
        from agent.context_compressor import ContextCompressor, resolve_model_threshold

        pct = float(cfg.get("threshold", 0.50))
        pct = resolve_model_threshold(model, cfg.get("model_thresholds") or {}, pct, provider)
        pct = ContextCompressor._effective_threshold_percent(context_max, pct)
        reserve = None  # the provider's implicit output reservation, as agent_init uses it
        try:
            from providers import get_provider_profile

            prof = get_provider_profile(provider or "")
            if prof is not None:
                reserve = prof.implicit_max_output_tokens(model=model, base_url="")
        except Exception:
            reserve = None
        tokens = int(ContextCompressor._compute_threshold_tokens(context_max, pct, reserve))
        cap = _int(cfg.get("threshold_tokens"))
        if cap and cap > 0:
            tokens = min(tokens, cap, context_max)
        return tokens
    except Exception:
        return None


def _fallback_context_length(model: str, base_url: str, provider: str) -> Optional[int]:
    try:
        from agent.model_metadata import get_model_context_length

        return _int(get_model_context_length(model, base_url=base_url or "", provider=provider or ""))
    except Exception:
        return None


def _session_kind(session_id: str, platform: str) -> str:
    if session_id in _subagent_sessions:
        return "subagent"
    p = (platform or "").lower()
    if p in {"cron", "kanban", "batch", "webhook"}:
        return p
    return "interactive"


# ----------------------------------------------------------------------------- plan usage

def _dt_epoch(value: Any) -> Optional[float]:
    if isinstance(value, datetime):
        try:
            return value.timestamp()
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _usage_payload(profile: str, provider: str, snapshot: Any, supported: bool) -> dict:
    data: dict[str, Any] = {
        "v": SCHEMA, "profile": profile, "provider": provider, "supported": supported,
        "written_at": time.time(), "available": False, "windows": [], "details": [],
    }
    if snapshot is None:
        return data
    windows = []
    for w in getattr(snapshot, "windows", ()) or ():
        windows.append({
            "label": getattr(w, "label", "") or "",
            "used_percent": getattr(w, "used_percent", None),
            "reset_at": _dt_epoch(getattr(w, "reset_at", None)),
            "scope": getattr(w, "scope", "account") or "account",
            "detail": getattr(w, "detail", None),
        })
    data.update(
        available=bool(getattr(snapshot, "available", False)),
        title=getattr(snapshot, "title", None),
        plan=getattr(snapshot, "plan", None),
        source=getattr(snapshot, "source", None),
        fetched_at=_dt_epoch(getattr(snapshot, "fetched_at", None)),
        unavailable_reason=getattr(snapshot, "unavailable_reason", None),
        windows=windows,
        details=list(getattr(snapshot, "details", ()) or ()),
    )
    return data


def _refresh_usage(profile: str, provider: str) -> None:
    """Ask Hermes's account-usage cache for a (throttled) refresh, then publish the snapshot."""
    key = f"{profile}__{provider}"
    now = time.time()
    with _lock:
        if key in _usage_inflight or now - _usage_last_write.get(key, 0.0) < 15.0:
            return
        _usage_inflight.add(key)

    def run() -> None:
        try:
            from agent.account_usage_cache import (
                cached_account_usage,
                has_account_usage,
                refresh_account_usage_async,
            )

            supported = bool(provider) and has_account_usage(provider)
            snapshot = None
            if supported:
                for thread in refresh_account_usage_async([provider]):
                    thread.join(timeout=30)
                snapshot = cached_account_usage(provider)
            path = USAGE_DIR / f"{_safe(profile)}__{_safe(provider)}.json"
            previous = _read_json(path) or {}
            payload = _usage_payload(profile, provider, snapshot, supported)
            # Keep the last good windows if this pass produced nothing new (e.g. throttled + cold cache).
            if supported and not payload["windows"] and previous.get("windows"):
                previous["written_at"] = payload["written_at"]
                payload = previous
            _write_json(path, payload)
        except Exception:
            logger.debug("context-hud: usage refresh failed", exc_info=True)
        finally:
            with _lock:
                _usage_inflight.discard(key)
                _usage_last_write[key] = time.time()

    threading.Thread(target=copy_context().run, args=(run,), name="context-hud-usage", daemon=True).start()


# ----------------------------------------------------------------------------- hooks

def _on_post_api_request(**kw: Any) -> None:
    try:
        session_id = str(kw.get("session_id") or "")
        if not session_id:
            return
        platform = str(kw.get("platform") or "")
        kind = _session_kind(session_id, platform)
        if kind == "subagent":
            return  # delegate_task children would make the HUD flicker between sessions
        profile = _profile()
        model = str(kw.get("model") or kw.get("response_model") or "")
        provider = str(kw.get("provider") or "")
        base_url = str(kw.get("base_url") or "")
        usage = kw.get("usage") or {}

        used = _int(usage.get("prompt_tokens"))
        if used is None:
            used = sum(_int(usage.get(k)) or 0 for k in ("input_tokens", "cache_read_tokens", "cache_write_tokens"))

        agent = _find_live_agent(session_id)
        compressor = getattr(agent, "context_compressor", None) if agent is not None else None

        context_max = _int(kw.get("context_length")) or _int(getattr(compressor, "context_length", None))
        context_source = "hermes"
        if not context_max:
            context_max = _fallback_context_length(model, base_url, provider)
            context_source = "resolver"

        compact_at, compact_estimated = None, True
        if compressor is not None:
            compact_at = _int(getattr(compressor, "threshold_tokens", None))
            compact_estimated = compact_at is None
        if compact_at is None and context_max:
            compact_at = _estimate_compact_at(context_max, model, provider)

        data = {
            "v": SCHEMA,
            "session_id": session_id,
            "profile": profile,
            "platform": platform,
            "kind": kind,
            "model": model,
            "provider": provider,
            "base_url": base_url,
            "context_used": used or 0,
            "context_max": context_max or 0,
            "context_source": context_source,
            "compact_at": compact_at,
            "compact_at_estimated": compact_estimated,
            "output_tokens": _int(usage.get("output_tokens")) or 0,
            "cache_read_tokens": _int(usage.get("cache_read_tokens")) or 0,
            "compressions": _int(getattr(compressor, "compression_count", None)) if compressor else None,
            "api_call_count": _int(kw.get("api_call_count")),
            "title": None,
            "hermes_home": str(_home()),
            "updated_at": time.time(),
            "pid": os.getpid(),
        }
        _write_json(_session_path(profile, session_id), data)
        _refresh_usage(profile, provider)
    except Exception:
        logger.debug("context-hud: post_api_request failed", exc_info=True)


def _on_post_compaction(**kw: Any) -> None:
    """Reflect a compaction immediately instead of waiting for the next reply."""
    try:
        session_id = str(kw.get("session_id") or "")
        old_id = str(kw.get("old_session_id") or "") or session_id
        profile = _profile()
        old_path = _session_path(profile, old_id)
        data = _read_json(old_path)
        if not data:
            return
        after = _int(kw.get("after_tokens"))
        if after is not None:
            data["context_used"] = after
        data["compressions"] = (_int(data.get("compressions")) or 0) + 1
        data["last_compaction_at"] = time.time()
        data["updated_at"] = time.time()
        data["session_id"] = session_id or old_id
        _write_json(_session_path(profile, data["session_id"]), data)
        if session_id and old_id != session_id:
            try:
                old_path.unlink()
            except OSError:
                pass
    except Exception:
        logger.debug("context-hud: post_compaction failed", exc_info=True)


def _on_subagent_start(**kw: Any) -> None:
    child = str(kw.get("child_session_id") or "")
    if child:
        with _lock:
            _subagent_sessions.add(child)
            if len(_subagent_sessions) > 2000:
                _subagent_sessions.clear()
                _subagent_sessions.add(child)


def _prune_old_files() -> None:
    cutoff = time.time() - STALE_SESSION_FILE_S
    try:
        for path in SESS_DIR.glob("*.json"):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
            except OSError:
                pass
    except Exception:
        pass


def register(ctx) -> None:
    SESS_DIR.mkdir(parents=True, exist_ok=True)
    USAGE_DIR.mkdir(parents=True, exist_ok=True)
    _prune_old_files()
    ctx.register_hook("post_api_request", _on_post_api_request)
    ctx.register_hook("post_compaction", _on_post_compaction)
    ctx.register_hook("subagent_start", _on_subagent_start)
