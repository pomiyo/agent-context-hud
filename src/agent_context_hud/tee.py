"""statusLine wrapper for Claude Code and the Antigravity CLI.

    python -m agent_context_hud.tee <claude-code|antigravity> [--then <base64 command>]

Reads the status-line JSON from stdin, saves it to feeds/<tool>/<session>.json for the HUD, then
either runs the user's previous status-line command with the same input (so their status line
looks exactly as before) or prints a compact line of its own. Kept import-light because the host
runs it after every reply. Any failure still produces output and exit code 0.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import threading
import time

READ_TIMEOUT_S = 1.0     # agy may keep stdin open: stop at the first complete JSON object
CHAIN_TIMEOUT_S = 5.0


def _read_payload() -> tuple:
    """(raw bytes, parsed dict or None). Works whether or not the host closes stdin."""
    buf = bytearray()
    done = threading.Event()
    stdin = sys.stdin.buffer

    def pump() -> None:
        try:
            while True:
                chunk = stdin.read1(65536) if hasattr(stdin, "read1") else stdin.read(65536)
                if not chunk:
                    break
                buf.extend(chunk)
                text = bytes(buf).lstrip()
                if text.startswith(b"{"):
                    try:
                        json.JSONDecoder().raw_decode(text.decode("utf-8", "replace"))
                        break
                    except ValueError:
                        continue
        finally:
            done.set()

    threading.Thread(target=pump, daemon=True).start()
    done.wait(READ_TIMEOUT_S)
    raw = bytes(buf)
    try:
        obj, _ = json.JSONDecoder().raw_decode(raw.decode("utf-8", "replace").lstrip())
        return raw, obj if isinstance(obj, dict) else None
    except ValueError:
        return raw, None


def _save(tool: str, payload: dict) -> None:
    from agent_context_hud import paths

    sid = payload.get("session_id") if tool == "claude-code" else (payload.get("conversation_id") or payload.get("session_id"))
    if not sid:
        return
    feed = paths.feeds(tool)
    paths.write_json_atomic(feed / f"{paths.safe_name(str(sid))}.json",
                            {"v": 1, "tool": tool, "received_at": time.time(), "payload": payload})
    if tool == "claude-code":  # remember each model's window for transcript-only sessions
        model = (payload.get("model") or {}).get("id")
        size = (payload.get("context_window") or {}).get("context_window_size")
        if model and isinstance(size, (int, float)) and size > 0:
            learned = paths.read_json(feed / "_models.json") or {}
            if learned.get(model) != int(size):
                learned[model] = int(size)
                paths.write_json_atomic(feed / "_models.json", learned)


def _own_line(tool: str, payload: dict) -> str:
    from agent_context_hud.model import fmt_tokens, reset_text

    cw = payload.get("context_window") or {}
    used, size = cw.get("total_input_tokens"), cw.get("context_window_size")
    parts = []
    model = payload.get("model") or {}
    if model.get("display_name") or model.get("id"):
        parts.append(str(model.get("display_name") or model.get("id")))
    if isinstance(used, (int, float)) and isinstance(size, (int, float)) and size:
        parts.append(f"ctx {fmt_tokens(used)}/{fmt_tokens(size)} ({used / size * 100:.0f}%)")
    now = time.time()
    if tool == "claude-code":
        for key, label in (("five_hour", "5h"), ("seven_day", "wk")):
            w = (payload.get("rate_limits") or {}).get(key) or {}
            if isinstance(w.get("used_percentage"), (int, float)):
                parts.append(f"{label} {w['used_percentage']:.0f}% ↻{reset_text(w.get('resets_at'), now, short=True)}")
    else:
        from agent_context_hud.collectors.antigravity import _limits

        for lim in _limits(payload.get("quota") or {}, str(model.get("display_name") or ""), now):
            if lim.used_percent is not None:
                parts.append(f"{lim.label} {lim.used_percent:.0f}% ↻{reset_text(lim.resets_at, now, short=True)}")
    return " · ".join(parts)


def main(argv: list) -> int:
    tool = argv[0] if argv else "claude-code"
    then = None
    if "--then" in argv:
        i = argv.index("--then")
        if i + 1 < len(argv):
            try:
                then = base64.b64decode(argv[i + 1]).decode("utf-8")
            except Exception:
                then = None
    raw, payload = _read_payload()
    if payload is not None:
        try:
            _save(tool, payload)
        except Exception:
            pass
    out = b""
    if then:
        try:
            proc = subprocess.run(then, shell=True, input=raw, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, timeout=CHAIN_TIMEOUT_S)
            out = proc.stdout
        except Exception:
            out = b""
    elif payload is not None:
        try:
            out = _own_line(tool, payload).encode("utf-8")
        except Exception:
            out = b""
    try:
        sys.stdout.buffer.write(out)
        sys.stdout.flush()
    except Exception:
        pass
    os._exit(0)  # never wait on a stdin the host keeps open


if __name__ == "__main__":
    main(sys.argv[1:])
