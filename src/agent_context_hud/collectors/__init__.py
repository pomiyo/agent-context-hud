"""Collectors turn each tool's local data into Snapshots. All read-only, all fail-open."""

from __future__ import annotations

import logging
import time
from typing import Dict, List

from agent_context_hud.config import Config
from agent_context_hud.model import Snapshot

from . import antigravity, claude_code, codex, hermes

log = logging.getLogger(__name__)

COLLECTORS = {
    "hermes": hermes.collect,
    "claude-code": claude_code.collect,
    "codex": codex.collect,
    "antigravity": antigravity.collect,
}


def collect_all(cfg: Config, errors: Dict[str, str] | None = None, refresh: bool = False) -> List[Snapshot]:
    """`refresh=True` (the running HUD only) lets collectors start occasional background refreshes,
    e.g. `agy usage` for the Antigravity quota."""
    cutoff = time.time() - float(cfg.get("max_age_hours") or 72) * 3600
    antigravity.QUOTA_REFRESH = bool(refresh and cfg.get("antigravity_quota_refresh", True))
    ignore = [s for s in (cfg.get("ignore_cwd_contains") or []) if isinstance(s, str) and s]
    out: List[Snapshot] = []
    for name, fn in COLLECTORS.items():
        if not cfg.source_enabled(name):
            continue
        try:
            snaps = fn(cutoff)
        except Exception as exc:  # one broken source must never blank the HUD
            log.debug("collector %s failed", name, exc_info=True)
            if errors is not None:
                errors[name] = f"{type(exc).__name__}: {exc}"
            continue
        for s in snaps:
            if s.updated_at < cutoff:
                continue
            if ignore and s.cwd and any(p in s.cwd.replace("\\", "/") for p in ignore):
                continue
            out.append(s)
    # Most recently *used* first: the session you last sent a message in, not the one whose agent
    # happened to take the latest step (a busy agent would otherwise hold the HUD forever).
    out.sort(key=lambda s: (s.last_used, s.updated_at), reverse=True)
    return out
