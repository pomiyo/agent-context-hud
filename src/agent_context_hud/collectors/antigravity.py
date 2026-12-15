"""Google Antigravity CLI (`agy`): reads the statusLine JSON captured by our statusLine wrapper
(`context-hud setup antigravity`) in feeds/antigravity/<conversation>.json.

The payload carries `context_window` (used tokens + window size) and `quota` buckets such as
`gemini-5h`, `gemini-weekly`, `3p-5h`, `3p-weekly` with `remaining_fraction` and `reset_time`.
Quota is per Google account, so it also reflects usage from the Antigravity IDE."""

from __future__ import annotations

import os
import time
from typing import List

from agent_context_hud import paths
from agent_context_hud.model import Limit, Snapshot, num, parse_iso

_BUCKET_LABELS = {
    "gemini-5h": "5h", "gemini-weekly": "Week", "3p-5h": "5h", "3p-weekly": "Week",
}


def _bucket_keys(model_name: str, quota: dict) -> List[str]:
    m = model_name.lower()
    if any(x in m for x in ("claude", "gpt", "oss")):
        keys = ["3p-5h", "3p-weekly"]
    else:
        keys = ["gemini-5h", "gemini-weekly"]
    keys = [k for k in keys if k in quota]
    return keys or list(quota.keys())[:3]


def _limits(quota: dict, model_name: str, received: float) -> List[Limit]:
    out: List[Limit] = []
    for key in _bucket_keys(model_name, quota):
        b = quota.get(key)
        if not isinstance(b, dict) or b.get("disabled"):
            continue
        frac = num(b.get("remaining_fraction"))
        used = (1 - frac) * 100 if frac is not None else None
        resets = parse_iso(b.get("reset_time"))
        if not resets:
            rel = num(b.get("reset_in_seconds"))
            resets = received + rel if rel is not None else None
        label = _BUCKET_LABELS.get(key) or key.replace("-", " ")
        out.append(Limit(label, used, resets))
    return out


def collect(cutoff: float) -> List[Snapshot]:
    out: List[Snapshot] = []
    for p in paths.feeds("antigravity").glob("*.json"):
        d = paths.read_json(p)
        if not isinstance(d, dict):
            continue
        received = num(d.get("received_at")) or 0.0
        if received < cutoff:
            continue
        pl = d.get("payload") or {}
        cw = pl.get("context_window") or {}
        model = pl.get("model") or {}
        name = str(model.get("display_name") or model.get("id") or "?")
        effort = model.get("effort")
        ws = pl.get("workspace") or {}
        cwd = str(ws.get("current_dir") or pl.get("cwd") or "")
        used = int(num(cw.get("total_input_tokens")) or 0)
        size = int(num(cw.get("context_window_size")) or 0)
        if not used and size and num(cw.get("used_percentage")) is not None:
            used = int(size * (num(cw.get("used_percentage")) or 0) / 100)
        s = Snapshot(
            source="antigravity",
            session_id=str(pl.get("conversation_id") or pl.get("session_id") or p.stem),
            model=f"{name} ({effort})" if effort and str(effort).lower() not in name.lower() else name,
            context_used=used,
            context_max=size,
            updated_at=received,
            provider="google",
            surface="cli" + (f" · {pl['plan_tier']}" if pl.get("plan_tier") else ""),
            title=str(pl.get("conversation_title") or (os.path.basename(cwd.rstrip("/\\")) if cwd else "")),
            cwd=cwd,
        )
        quota = pl.get("quota")
        if isinstance(quota, dict) and quota:
            s.limits = _limits(quota, name, received)
            s.limits_as_of = received
        if not s.limits:
            s.limits_note = "No quota data in the last Antigravity status update"
        out.append(s)
    return out
