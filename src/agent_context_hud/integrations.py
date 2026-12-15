"""Hooking the HUD into each tool, and undoing it. Every change is backed up first."""

from __future__ import annotations

import base64
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional

from agent_context_hud import paths

MARKER = "agent_context_hud.tee"
STATUSLINE_TOOLS = {
    "claude-code": lambda: paths.claude_dir() / "settings.json",
    "antigravity": lambda: paths.agy_cli_dir() / "settings.json",
}
TOOL_NAMES = {"claude-code": "Claude Code", "antigravity": "Antigravity CLI (agy)"}


# ----------------------------------------------------------------------------- helpers

def python_exe(gui: bool = False) -> str:
    exe = sys.executable
    if paths.IS_WINDOWS and gui:
        w = Path(exe).with_name("pythonw.exe")
        if w.exists():
            exe = str(w)
    return exe


def _short_path_windows(path: str) -> str:
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(1024)
        if ctypes.windll.kernel32.GetShortPathNameW(path, buf, 1024):  # type: ignore[attr-defined]
            return buf.value
    except Exception:
        pass
    return path


def shell_exe(path: str) -> str:
    """The interpreter path as a hook command token, portable across sh, bash, cmd and PowerShell."""
    if paths.IS_WINDOWS:
        if " " in path:
            short = _short_path_windows(path)
            return short if " " not in short else f'"{path}"'
        return path.replace("\\", "/")
    return shlex.quote(path)


def tee_command(tool: str, previous: Optional[str]) -> str:
    cmd = f"{shell_exe(python_exe())} -m {MARKER} {tool}"
    if previous:
        cmd += " --then " + base64.b64encode(previous.encode("utf-8")).decode("ascii")
    return cmd


def previous_from(command: str) -> Optional[str]:
    """Decode the wrapped original command out of one of our tee commands."""
    parts = command.split()
    if "--then" in parts:
        i = parts.index("--then")
        if i + 1 < len(parts):
            try:
                return base64.b64decode(parts[i + 1]).decode("utf-8")
            except Exception:
                return None
    return None


def _backup(path: Path, tag: str) -> Optional[Path]:
    if not path.exists():
        return None
    dest = paths.backups_dir() / f"{tag}-{time.strftime('%Y%m%d-%H%M%S')}{path.suffix}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, dest)
    return dest


def _load_settings(path: Path) -> dict:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        return {}
    data = json.loads(text)  # refuse to touch a file we cannot parse
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a JSON object")
    return data


def _write_settings(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".agent-context-hud.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# ----------------------------------------------------------------------------- statusLine tools

def tool_detected(tool: str) -> bool:
    if tool == "claude-code":
        return paths.claude_dir().is_dir() or bool(shutil.which("claude"))
    if tool == "antigravity":
        return paths.agy_cli_dir().is_dir() or bool(shutil.which("agy"))
    return False


def statusline_state(tool: str) -> str:
    try:
        data = _load_settings(STATUSLINE_TOOLS[tool]())
    except Exception as exc:
        return f"settings unreadable ({exc})"
    sl = data.get("statusLine")
    cmd = sl.get("command", "") if isinstance(sl, dict) else ""
    if MARKER in cmd:
        prev = previous_from(cmd)
        return "installed" + (" (wrapping your previous status line)" if prev else "")
    return "not installed" + (" (you have your own status line; it will be kept)" if cmd else "")


def setup_statusline(tool: str) -> str:
    path = STATUSLINE_TOOLS[tool]()
    data = _load_settings(path)
    sl = data.get("statusLine")
    current = sl.get("command") if isinstance(sl, dict) else None
    state_file = paths.state_dir() / f"{tool}-statusline.json"
    if current and MARKER in current:
        previous = previous_from(current)          # refresh the interpreter path, keep the chain
    else:
        previous = current
        paths.write_json_atomic(state_file, {"original": sl, "saved_at": time.time()}, indent=2)
    backup = _backup(path, f"{tool}-settings")
    new_sl = dict(sl) if isinstance(sl, dict) else {}
    new_sl["type"] = "command"
    new_sl["command"] = tee_command(tool, previous)
    data["statusLine"] = new_sl
    _write_settings(path, data)
    msg = f"{TOOL_NAMES[tool]}: status line feed installed in {path}"
    if previous:
        msg += " (your existing status line still runs and shows as before)"
    if backup:
        msg += f"\n  backup: {backup}"
    return msg


def uninstall_statusline(tool: str) -> str:
    path = STATUSLINE_TOOLS[tool]()
    data = _load_settings(path)
    sl = data.get("statusLine")
    current = sl.get("command", "") if isinstance(sl, dict) else ""
    if MARKER not in current:
        return f"{TOOL_NAMES[tool]}: not installed, nothing to do"
    _backup(path, f"{tool}-settings")
    state_file = paths.state_dir() / f"{tool}-statusline.json"
    saved = paths.read_json(state_file)
    if isinstance(saved, dict) and "original" in saved:
        original = saved["original"]
    else:
        prev = previous_from(current)
        original = dict(sl, command=prev) if prev else None
    if original:
        data["statusLine"] = original
    else:
        data.pop("statusLine", None)
    _write_settings(path, data)
    try:
        state_file.unlink()
    except OSError:
        pass
    return f"{TOOL_NAMES[tool]}: status line restored" + (" to your original command" if original else " (removed)")


# ----------------------------------------------------------------------------- Hermes

def hermes_profiles() -> List[str]:
    root = paths.hermes_root()
    names = ["default"] if (root / "config.yaml").exists() or (root / "state.db").exists() else []
    prof = root / "profiles"
    if prof.is_dir():
        names += sorted(p.name for p in prof.iterdir() if p.is_dir() and not p.name.startswith("."))
    return names


def hermes_home_for(profile: str) -> Path:
    root = paths.hermes_root()
    return root if profile == "default" else root / "profiles" / profile


def current_hermes_profile() -> Optional[str]:
    env = os.environ.get("HERMES_HOME")
    if env:
        p = Path(env)
        return p.name if p.parent.name == "profiles" else "default"
    return None


def _hermes(profile: str, *args: str) -> subprocess.CompletedProcess:
    exe = shutil.which("hermes")
    if not exe:
        raise FileNotFoundError("hermes CLI not found on PATH")
    cmd = [exe] + (["-p", profile] if profile != "default" else []) + list(args)
    env = dict(os.environ)
    env.pop("HERMES_HOME", None)  # let -p pick the profile
    return subprocess.run(cmd, capture_output=True, text=True, timeout=120, env=env)


def hermes_plugin_state(profile: str) -> str:
    dest = hermes_home_for(profile) / "plugins" / "context-hud"
    if not (dest / "__init__.py").exists():
        return "not installed"
    text = (dest / "__init__.py").read_text(encoding="utf-8", errors="replace")
    return "installed" if ".agent-context-hud" in text else "installed (old version: run setup hermes again)"


def setup_hermes(profile: str) -> str:
    home = hermes_home_for(profile)
    if not home.is_dir():
        return f"Hermes profile '{profile}': {home} not found, skipped"
    src = Path(__file__).parent / "hermes_plugin"
    dest = home / "plugins" / "context-hud"
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    for name in ("plugin.yaml", "__init__.py"):
        shutil.copy2(src / name, dest / name)
    lines = [f"Hermes profile '{profile}': plugin copied to {dest}"]
    try:
        _hermes(profile, "plugins", "disable", "context-hud")  # reload code in a running gateway
        res = _hermes(profile, "plugins", "enable", "context-hud")
        out = (res.stdout or res.stderr or "").strip().splitlines()
        lines.append("  " + (out[-1] if out else f"hermes exited {res.returncode}"))
    except Exception as exc:
        lines.append(f"  could not run hermes ({exc}); enable it with: hermes plugins enable context-hud")
    return "\n".join(lines)


def uninstall_hermes(profile: str) -> str:
    dest = hermes_home_for(profile) / "plugins" / "context-hud"
    msgs = []
    try:
        _hermes(profile, "plugins", "disable", "context-hud")
    except Exception:
        pass
    if dest.exists():
        shutil.rmtree(dest)
        msgs.append(f"Hermes profile '{profile}': plugin removed")
    else:
        msgs.append(f"Hermes profile '{profile}': not installed")
    return "\n".join(msgs)


# ----------------------------------------------------------------------------- autostart

MAC_PLIST = Path.home() / "Library" / "LaunchAgents" / "io.github.agent-context-hud.plist"
LINUX_DESKTOP = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config")) / "autostart" / "agent-context-hud.desktop"
WIN_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
WIN_RUN_NAME = "AgentContextHUD"


def autostart_state() -> str:
    if paths.IS_MAC:
        return "on" if MAC_PLIST.exists() else "off"
    if paths.IS_LINUX:
        return "on" if LINUX_DESKTOP.exists() else "off"
    if paths.IS_WINDOWS:
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY) as k:
                winreg.QueryValueEx(k, WIN_RUN_NAME)
            return "on"
        except Exception:
            return "off"
    return "unsupported"


def setup_autostart() -> str:
    exe = python_exe(gui=True)
    if paths.IS_MAC:
        log = str(paths.log_path())
        plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>io.github.agent-context-hud</string>
  <key>ProgramArguments</key>
  <array><string>{exe}</string><string>-m</string><string>agent_context_hud</string><string>run</string></array>
  <key>RunAtLoad</key><true/>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>{log}</string>
  <key>StandardErrorPath</key><string>{log}</string>
</dict>
</plist>
"""
        MAC_PLIST.parent.mkdir(parents=True, exist_ok=True)
        MAC_PLIST.write_text(plist, encoding="utf-8")
        return f"autostart: {MAC_PLIST} (starts at login)"
    if paths.IS_LINUX:
        LINUX_DESKTOP.parent.mkdir(parents=True, exist_ok=True)
        LINUX_DESKTOP.write_text(
            "[Desktop Entry]\nType=Application\nName=Agent Context HUD\n"
            f"Exec={shlex.quote(exe)} -m agent_context_hud run\n"
            "X-GNOME-Autostart-enabled=true\nNoDisplay=true\n", encoding="utf-8")
        return f"autostart: {LINUX_DESKTOP} (starts at login)"
    if paths.IS_WINDOWS:
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY) as k:
            winreg.SetValueEx(k, WIN_RUN_NAME, 0, winreg.REG_SZ, f'"{exe}" -m agent_context_hud run')
        return r"autostart: HKCU\...\Run\AgentContextHUD (starts at login)"
    return "autostart: unsupported platform"


def uninstall_autostart() -> str:
    if paths.IS_MAC and MAC_PLIST.exists():
        MAC_PLIST.unlink()
        return "autostart removed"
    if paths.IS_LINUX and LINUX_DESKTOP.exists():
        LINUX_DESKTOP.unlink()
        return "autostart removed"
    if paths.IS_WINDOWS:
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, WIN_RUN_NAME)
            return "autostart removed"
        except Exception:
            pass
    return "autostart: was not on"
