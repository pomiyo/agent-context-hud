"""Google Antigravity: the `agy` CLI, the Antigravity app (2.0) and the Antigravity IDE.

Two inputs:
  1. feeds/antigravity/<conversation>.json - the `agy` statusLine JSON captured by our wrapper
     (`context-hud setup antigravity`): context used + window size, and `quota` buckets
     (`gemini-5h`, `gemini-weekly`, `3p-5h`, `3p-weekly`) with `remaining_fraction` and `reset_time`.
  2. ~/.gemini/<antigravity|antigravity-ide|antigravity-cli>/brain/<conversation>/.system_generated/
     logs/transcript_full.jsonl - written by the app for every conversation (read-only, no setup).
     Each model step (`type: PLANNER_RESPONSE`) carries `model`, `input_tokens` and
     `cache_read_tokens`; their sum is what the conversation occupies in the window.

The transcripts carry no window size or quota. Window sizes are learned from agy readings of the
same model (else estimated, marked ≈). Quota is per Google account, so the newest agy reading
applies to app/IDE conversations too.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from agent_context_hud import paths
from agent_context_hud.model import Limit, Snapshot, num, parse_iso

_BUCKET_LABELS = {"gemini-5h": "5h", "gemini-weekly": "Week", "3p-5h": "5h", "3p-weekly": "Week"}
_SURFACES = {"antigravity": "app", "antigravity-ide": "ide", "antigravity-cli": "cli"}
_EFFORT = re.compile(r"[-_ ]*\(?(minimal|low|medium|high|xhigh|max)\)?$")
_cache: Dict[str, Tuple[float, int, Optional[dict]]] = {}


def _norm_model(name: str) -> str:
    """'Gemini 4 Neon (High)' and 'gemini-4-neon-high' both become 'gemini-4-neon'."""
    m = str(name or "").strip().lower()
    m = _EFFORT.sub("", m)
    return re.sub(r"[\s_]+", "-", m).strip("-")


def _pretty_model(model_id: str) -> str:
    """'gemini-4-neon-high' -> 'Gemini 4 Neon (High)', 'claude-opus-5-5' -> 'Claude Opus 5.5'."""
    if not model_id or model_id == "?":
        return "Antigravity agent"
    base = _norm_model(model_id)
    eff = _EFFORT.search(str(model_id).lower())
    words: List[str] = []
    for w in base.split("-"):
        if w[:1].isdigit() and words and words[-1][:1].isdigit():
            words[-1] += "." + w  # version parts: 5-5 -> 5.5
        else:
            words.append(w if w[:1].isdigit() else w.capitalize())
    text = " ".join(words)
    return f"{text} ({eff.group(1).capitalize()})" if eff else text


def _bucket_keys(model_name: str, quota: dict) -> List[str]:
    m = model_name.lower()
    keys = ["3p-5h", "3p-weekly"] if any(x in m for x in ("claude", "gpt", "oss")) else ["gemini-5h", "gemini-weekly"]
    keys = [k for k in keys if k in quota]
    return keys or list(quota.keys())[:3]


def _limits(quota: dict, model_name: str, received: float, now: float) -> List[Limit]:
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
        if resets and resets <= now:
            continue  # that window has reset since the reading
        if used == 0:
            resets = None  # an unused window reports a rolling "now + 5h" reset: meaningless
        out.append(Limit(_BUCKET_LABELS.get(key) or key.replace("-", " "), used, resets))
    return out


# ----------------------------------------------------------------------------- app/IDE transcripts

def _transcript_files(cutoff: float) -> List[Tuple[Path, str, os.stat_result]]:
    out = []
    gemini = Path(os.environ.get("GEMINI_HOME") or (Path.home() / ".gemini"))
    for product, surface in _SURFACES.items():
        brain = gemini / product / "brain"
        if not brain.is_dir():
            continue
        for conv in brain.iterdir():
            logs = conv / ".system_generated" / "logs"
            for name in ("transcript_full.jsonl", "transcript.jsonl"):
                f = logs / name
                try:
                    st = f.stat()
                except OSError:
                    continue
                if st.st_mtime >= cutoff:
                    out.append((f, surface, st))
                break
    return out


def _title_from(head: bytes) -> str:
    for raw in head.split(b"\n"):
        if b'"USER_INPUT"' not in raw:
            continue
        try:
            content = str(json.loads(raw).get("content") or "")
        except ValueError:
            continue
        m = re.search(r"<USER_REQUEST>\s*(.*?)\s*(</USER_REQUEST>|$)", content, re.S)
        text = (m.group(1) if m else content).strip()
        first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
        return first[:60]
    return ""


def _parse(path: Path, size: int) -> Optional[dict]:
    chunk = min(size, 1024 * 1024)
    with open(path, "rb") as fh:
        head = fh.read(min(size, 64 * 1024))
        fh.seek(size - chunk)
        data = fh.read(chunk)
    lines = data.split(b"\n")
    if chunk < size:
        lines = lines[1:]
    result: Optional[dict] = None
    peak = 0
    prompt_ts: Optional[float] = None
    for raw in reversed(lines):
        if prompt_ts is None and b'"USER_INPUT"' in raw:
            try:
                prompt_ts = parse_iso(json.loads(raw).get("created_at"))
            except ValueError:
                pass
            continue
        if b'"input_tokens"' not in raw:
            continue
        try:
            o = json.loads(raw)
        except ValueError:
            continue
        used = int(num(o.get("input_tokens")) or 0) + int(num(o.get("cache_read_tokens")) or 0)
        if not used:
            continue
        peak = max(peak, used)
        if result is None:
            result = {"model": str(o.get("model") or "?"), "used": used, "ts": parse_iso(o.get("created_at"))}
    if result is not None:
        result["peak"] = peak
        result["title"] = _title_from(head)
        if prompt_ts is None:  # your last message is older than the tail we read: use its start as a bound
            for raw in lines[:50]:
                try:
                    prompt_ts = parse_iso(json.loads(raw).get("created_at"))
                except (ValueError, AttributeError):
                    continue
                if prompt_ts:
                    break
        result["prompt_ts"] = prompt_ts
    return result


# ----------------------------------------------------------------------------- quota via `agy usage`

QUOTA_REFRESH = False  # set by collect_all(refresh=True) in the running HUD (never by one-off commands)
_refresh = {"running": False, "last_try": 0.0}


def _agy_binary() -> Optional[str]:
    import shutil

    found = shutil.which("agy")
    if found:
        return found
    for cand in (Path.home() / ".local" / "bin" / "agy", Path.home() / ".local" / "bin" / "agy.exe"):
        if cand.exists():
            return str(cand)
    return None


def _run_agy_usage(feed: Path) -> None:
    """Ask the official CLI for the account quota (`agy usage --json`) and keep it as a reading.
    The CLI does its own sign-in/refresh; we never touch the user's Google credentials."""
    import subprocess

    try:
        agy = _agy_binary()
        if not agy:
            return
        kw = {"creationflags": 0x08000000} if os.name == "nt" else {}  # CREATE_NO_WINDOW
        r = subprocess.run([agy, "usage", "--json"], capture_output=True, timeout=25,
                           stdin=subprocess.DEVNULL, **kw)
        data = json.loads(r.stdout.decode("utf-8", "replace") or "{}")
        groups = (((data.get("command") or {}).get("data") or {}).get("groups")) or []
        quota = {}
        for g in groups:
            for b in g.get("buckets") or []:
                if isinstance(b, dict) and b.get("id"):
                    quota[str(b["id"])] = {k: b.get(k) for k in ("remaining_fraction", "reset_time", "disabled") if k in b}
        if quota and data.get("status") in (None, "SUCCESS"):
            paths.write_json_atomic(feed / "_usage.json", {"received_at": time.time(), "source": "agy usage", "quota": quota})
    except Exception:
        pass
    finally:
        _refresh["running"] = False


def _maybe_refresh_quota(feed: Path, quota_time: float, last_activity: float, now: float) -> None:
    if not QUOTA_REFRESH or _refresh["running"]:
        return
    interval = 300 if now - last_activity < 1800 else 1800  # 5 min while in use, else 30 min
    if now - quota_time < interval or now - _refresh["last_try"] < interval:
        return
    import threading

    _refresh.update(running=True, last_try=now)
    threading.Thread(target=_run_agy_usage, args=(feed,), name="agy-usage", daemon=True).start()


# ----------------------------------------------------------------------------- collect

def collect(cutoff: float) -> List[Snapshot]:
    now = time.time()
    feed = paths.feeds("antigravity")
    snaps: Dict[str, Snapshot] = {}
    learned_raw = paths.read_json(feed / "_models.json")
    windows: Dict[str, int] = ({k: int(v) for k, v in learned_raw.items() if num(v)}
                               if isinstance(learned_raw, dict) else {})
    learned_before = dict(windows)
    newest_quota: Tuple[float, Optional[dict]] = (0.0, None)

    # 1. agy statusLine readings
    for p in feed.glob("*.json"):
        if p.name.startswith("_"):
            continue
        d = paths.read_json(p)
        if not isinstance(d, dict):
            continue
        received = num(d.get("received_at")) or 0.0
        pl = d.get("payload") or {}
        cw = pl.get("context_window") or {}
        model = pl.get("model") or {}
        name = str(model.get("display_name") or model.get("id") or "?")
        size = int(num(cw.get("context_window_size")) or 0)
        if size:
            for key in {_norm_model(name), _norm_model(str(model.get("id") or ""))} - {""}:
                windows[key] = size
        quota = pl.get("quota")
        if isinstance(quota, dict) and quota and received > newest_quota[0]:
            newest_quota = (received, quota)
        if received < cutoff:
            continue
        effort = model.get("effort")
        ws = pl.get("workspace") or {}
        cwd = str(ws.get("current_dir") or pl.get("cwd") or "")
        used = int(num(cw.get("total_input_tokens")) or 0)
        if not used and size and num(cw.get("used_percentage")) is not None:
            used = int(size * (num(cw.get("used_percentage")) or 0) / 100)
        sid = str(pl.get("conversation_id") or pl.get("session_id") or p.stem)
        snaps[sid] = Snapshot(
            source="antigravity",
            session_id=sid,
            model=f"{name} ({effort})" if effort and str(effort).lower() not in name.lower() else name,
            context_used=used,
            context_max=size,
            updated_at=received,
            provider="google",
            surface="cli" + (f" · {pl['plan_tier']}" if pl.get("plan_tier") else ""),
            title=str(pl.get("conversation_title") or (os.path.basename(cwd.rstrip("/\\")) if cwd else "")),
            cwd=cwd,
        )
    if windows != learned_before:
        try:
            paths.write_json_atomic(feed / "_models.json", windows)
        except OSError:
            pass

    # 2. app / IDE transcripts
    for path, surface, st in _transcript_files(cutoff):
        sid = path.parent.parent.parent.name
        have = snaps.get(sid)
        key = str(path)
        cached = _cache.get(key)
        if cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
            t = cached[2]
        else:
            try:
                t = _parse(path, st.st_size)
            except OSError:
                t = None
            _cache[key] = (st.st_mtime, st.st_size, t)
        if have and t:
            have.prompt_at = t.get("prompt_ts")  # the status line doesn't say when you last typed
        if have and have.updated_at >= st.st_mtime - 10:
            continue  # the agy status line already has this reply
        if not t:
            continue
        if have:  # newer transcript than status line: keep its window, refresh the count
            have.context_used = int(t["used"])
            have.updated_at = st.st_mtime
            continue
        model_id = str(t["model"])
        base = _norm_model(model_id)
        learned = windows.get(base)
        size = learned
        if not size:
            if "claude" in base or "gpt" in base:
                size = 1_000_000 if int(t["peak"]) > 200_000 else 200_000
            else:
                size = 1_000_000  # Gemini models run with a 1M-token window
        snaps[sid] = Snapshot(
            source="antigravity",
            session_id=sid,
            model=_pretty_model(model_id),
            context_used=int(t["used"]),
            context_max=size,
            context_estimated=not learned,
            updated_at=st.st_mtime,
            provider="google",
            surface=surface,
            title=str(t.get("title") or ""),
            prompt_at=t.get("prompt_ts"),
        )

    # Quota is per account: the newest reading (agy status line or `agy usage`) applies to every
    # conversation.
    usage = paths.read_json(feed / "_usage.json")
    if isinstance(usage, dict) and isinstance(usage.get("quota"), dict):
        u_time = num(usage.get("received_at")) or 0.0
        if u_time > newest_quota[0]:
            newest_quota = (u_time, usage["quota"])
    q_time, quota = newest_quota
    if snaps:
        _maybe_refresh_quota(feed, q_time, max(s.updated_at for s in snaps.values()), now)
    for s in snaps.values():
        if quota:
            s.limits = _limits(quota, s.model, q_time, now)
            s.limits_as_of = q_time
        if not s.limits:
            s.limits_note = ("Quota appears shortly (fetching with agy usage)" if not quota and QUOTA_REFRESH and _agy_binary()
                             else "Quota shows after an agy CLI reply" if not quota
                             else "No current quota in the last agy reading")
    return list(snaps.values())
