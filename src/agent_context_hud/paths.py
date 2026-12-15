"""Where everything lives. One data folder on every OS: ~/.agent-context-hud (override with
AGENT_CONTEXT_HUD_HOME). Feeds written by hooks/plugins go under feeds/<tool>/."""

from __future__ import annotations

import json
import os
import re
import sys
import threading
from pathlib import Path
from typing import Any, Optional

IS_WINDOWS = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")


def home() -> Path:
    env = os.environ.get("AGENT_CONTEXT_HUD_HOME")
    return Path(env).expanduser() if env else Path.home() / ".agent-context-hud"


def feeds(tool: str) -> Path:
    return home() / "feeds" / tool


def config_path() -> Path:
    return home() / "config.json"


def state_dir() -> Path:
    return home() / "state"


def backups_dir() -> Path:
    return home() / "backups"


def log_path() -> Path:
    return home() / "hud.log"


def claude_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or (Path.home() / ".claude")).expanduser()


def codex_dir() -> Path:
    return Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")).expanduser()


def agy_cli_dir() -> Path:
    return Path.home() / ".gemini" / "antigravity-cli"


def hermes_root() -> Path:
    """The default Hermes home (profiles live under <root>/profiles/<name>)."""
    return Path.home() / ".hermes"


def safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(name or ""))[:160] or "unknown"


def read_json(path: Path) -> Optional[Any]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def write_json_atomic(path: Path, data: Any, indent: Optional[int] = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=indent, separators=None if indent else (",", ":"), default=str)
        if indent:
            fh.write("\n")
    os.replace(tmp, path)
