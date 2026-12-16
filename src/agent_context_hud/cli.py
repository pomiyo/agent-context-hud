"""`context-hud` command line."""

from __future__ import annotations

import argparse
import inspect
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional

from agent_context_hud import __version__, integrations, paths
from agent_context_hud.config import SOURCES, Config
from agent_context_hud.model import SOURCE_LABELS, fmt_age, fmt_pct, fmt_tokens, num, reset_text

TARGETS = ("claude-code", "antigravity", "hermes", "autostart")


def _ask(question: str, yes: bool, default: bool = True) -> bool:
    if yes:
        return True
    if not sys.stdin or not sys.stdin.isatty():
        return default
    hint = "[Y/n]" if default else "[y/N]"
    try:
        answer = input(f"{question} {hint} ").strip().lower()
    except EOFError:
        return default
    return default if not answer else answer in ("y", "yes")


# ----------------------------------------------------------------------------- run / start / stop

def cmd_run(_a: argparse.Namespace) -> int:
    try:
        import tkinter  # noqa: F401
    except ImportError:
        print("tkinter is missing from this Python. Reinstall with a Python that has Tk, e.g.\n"
              "  uv tool install --force --python 3.12 agent-context-hud   (uv's Pythons include Tk)\n"
              "or on Debian/Ubuntu: sudo apt install python3-tk", file=sys.stderr)
        return 1
    from agent_context_hud.hud import run_hud

    return run_hud()


def cmd_start(_a: argparse.Namespace) -> int:
    from agent_context_hud.hud import send

    port = int(Config().get("port") or 47213)
    if send(port, b"ping") == b"pong":
        print("Agent Context HUD is already running.")
        return 0
    paths.home().mkdir(parents=True, exist_ok=True)
    exe = integrations.python_exe(gui=True)
    args = [exe, "-m", "agent_context_hud", "run"]
    log = open(paths.log_path(), "ab")
    if paths.IS_WINDOWS:
        flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        subprocess.Popen(args, stdout=log, stderr=log, stdin=subprocess.DEVNULL, creationflags=flags, close_fds=True)
    else:
        subprocess.Popen(args, stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True, close_fds=True)
    for _ in range(40):
        time.sleep(0.25)
        if send(port, b"ping", timeout=0.5) == b"pong":
            print("Agent Context HUD started.")
            return 0
    print(f"Started, but it did not answer yet. Check {paths.log_path()}")
    return 1


def cmd_stop(_a: argparse.Namespace) -> int:
    from agent_context_hud.hud import send

    port = int(Config().get("port") or 47213)
    reply = send(port, b"quit")
    if not reply:
        print("Agent Context HUD was not running.")
        return 0
    for _ in range(50):  # wait until the old window has really gone (it checks once a second)
        time.sleep(0.2)
        if send(port, b"ping", timeout=0.5) != b"pong":
            break
    print("Agent Context HUD stopped.")
    return 0


# ----------------------------------------------------------------------------- status / doctor

def cmd_status(a: argparse.Namespace) -> int:
    from agent_context_hud.collectors import collect_all

    cfg = Config()
    errors: dict = {}
    snaps = collect_all(cfg, errors)
    if a.json:
        print(json.dumps([dict(s.__dict__, limits=[l.__dict__ for l in s.limits]) for s in snaps], indent=2, default=str))
        return 0
    now = time.time()
    if not snaps:
        print("No recent sessions found. Run `context-hud doctor`.")
    shown = snaps if a.all else _latest_per_tool(snaps)
    for s in shown:
        approx = "≈" if s.context_estimated else ""
        print(f"{s.source_label:<12} {s.model}  [{s.surface}{' · ' + s.title if s.title else ''}]  {fmt_age(now - s.updated_at)}")
        line = f"  context {fmt_tokens(s.context_used)} / {approx}{fmt_tokens(s.context_max)} ({fmt_pct(s.fraction)})"
        if s.compact_at:
            line += f" · auto-compacts at {'≈' if s.compact_estimated else ''}{fmt_tokens(s.compact_at)}"
        print(line)
        for lim in s.limits:
            pct = "?" if lim.used_percent is None else f"{lim.used_percent:.0f}%"
            print(f"  {lim.label:<8} {pct:>5}  {reset_text(lim.resets_at, now)}")
        if not s.limits and s.limits_note:
            print(f"  {s.limits_note}")
    for name, err in errors.items():
        print(f"! {SOURCE_LABELS.get(name, name)} collector error: {err}", file=sys.stderr)
    return 0


def _latest_per_tool(snaps: list) -> list:
    seen, out = set(), []
    for s in snaps:
        if s.source not in seen:
            seen.add(s.source)
            out.append(s)
    return out


def cmd_doctor(_a: argparse.Namespace) -> int:
    from agent_context_hud.hud import send

    cfg = Config()
    print(f"agent-context-hud {__version__} · Python {sys.version.split()[0]} · {sys.platform}")
    print(f"interpreter: {sys.executable}")
    try:
        from agent_context_hud.hud import fix_tcl_env

        fix_tcl_env()
        import tkinter

        root = tkinter.Tk()
        root.withdraw()
        print(f"tkinter: Tk {root.eval('info patchlevel')} (window system: {root.tk.call('tk', 'windowingsystem')})")
        root.destroy()
    except Exception as exc:
        print(f"tkinter: CANNOT OPEN A WINDOW ({str(exc).splitlines()[0]})")
    print(f"data folder: {paths.home()}")
    print(f"HUD running: {'yes' if send(int(cfg.get('port') or 47213), b'ping') == b'pong' else 'no'}")
    print(f"autostart: {integrations.autostart_state()}")
    print()
    now = time.time()

    def feed_age(folder) -> str:
        files = [p for p in folder.glob("*.json") if not p.name.startswith("_")] if folder.is_dir() else []
        if not files:
            return "no data yet"
        newest = max(p.stat().st_mtime for p in files)
        return f"{len(files)} session file(s), newest {fmt_age(now - newest)}"

    print("Claude Code:", "found" if integrations.tool_detected("claude-code") else "not found")
    if integrations.tool_detected("claude-code"):
        print("  status line feed:", integrations.statusline_state("claude-code"))
        print("  feed:", feed_age(paths.feeds("claude-code")))
        print(f"  transcripts: {paths.claude_dir() / 'projects'} (read directly, desktop app included)")
    print("Codex:", "found" if paths.codex_dir().is_dir() else "not found")
    if paths.codex_dir().is_dir():
        print(f"  rollouts: {paths.codex_dir() / 'sessions'} (read directly, nothing to install)")
    print("Antigravity CLI:", "found" if integrations.tool_detected("antigravity") else "not found")
    if integrations.tool_detected("antigravity"):
        print("  status line feed:", integrations.statusline_state("antigravity"))
        print("  feed:", feed_age(paths.feeds("antigravity")))
    gemini = Path.home() / ".gemini"
    brains = [gemini / d / "brain" for d in ("antigravity", "antigravity-ide") if (gemini / d / "brain").is_dir()]
    print("Antigravity app/IDE:", "found" if brains else "not found")
    for b in brains:
        print(f"  transcripts: {b} (read directly, nothing to install)")
    if brains:
        usage = paths.read_json(paths.feeds("antigravity") / "_usage.json")
        when = num(usage.get("received_at")) if isinstance(usage, dict) else None
        refresh = "on" if cfg.get("antigravity_quota_refresh", True) else "off (context-hud config antigravity_quota_refresh true)"
        print(f"  quota via `agy usage`: {refresh}; last reading {fmt_age(now - when) if when else 'none yet'}")
    profiles = integrations.hermes_profiles()
    print("Hermes:", f"profiles {', '.join(profiles)}" if profiles else "not found")
    for prof in profiles:
        print(f"  {prof}: plugin {integrations.hermes_plugin_state(prof)}")
    if profiles:
        print("  feed:", feed_age(paths.feeds("hermes") / "sessions"))
    errors: dict = {}
    from agent_context_hud.collectors import collect_all

    snaps = collect_all(cfg, errors)
    print()
    print(f"sessions visible now: {len(snaps)}  (" + ", ".join(
        f"{SOURCE_LABELS[s]}: {sum(1 for x in snaps if x.source == s)}" for s in SOURCES) + ")")
    for name, err in errors.items():
        print(f"! {SOURCE_LABELS.get(name, name)} collector error: {err}")
    return 0


# ----------------------------------------------------------------------------- setup / uninstall

def _expand(targets: List[str]) -> List[str]:
    if not targets or "all" in targets:
        return list(TARGETS)
    bad = [t for t in targets if t not in TARGETS]
    if bad:
        raise SystemExit(f"unknown target(s): {', '.join(bad)} (choose from: all, {', '.join(TARGETS)})")
    return targets


def _hermes_targets(a: argparse.Namespace) -> List[str]:
    found = integrations.hermes_profiles()
    if a.all_profiles:
        return found
    if a.profile:
        return a.profile
    cur = integrations.current_hermes_profile()
    if cur:
        return [cur]
    if len(found) == 1 or a.yes:
        return found[:1] if not a.yes else found
    picked = []
    for name in found:
        if _ask(f"Install the Hermes feed into profile '{name}'?", False):
            picked.append(name)
    return picked


def cmd_setup(a: argparse.Namespace) -> int:
    for t in _expand(a.targets):
        try:
            if t in ("claude-code", "antigravity"):
                if not integrations.tool_detected(t):
                    if a.targets and t in a.targets:
                        print(f"{integrations.TOOL_NAMES[t]}: not found on this machine, skipped")
                    continue
                if _ask(f"Add the HUD feed to {integrations.TOOL_NAMES[t]}'s status line?", a.yes):
                    print(integrations.setup_statusline(t))
            elif t == "hermes":
                if not integrations.hermes_profiles():
                    if a.targets and "hermes" in a.targets:
                        print("Hermes: not found on this machine, skipped")
                    continue
                for prof in _hermes_targets(a):
                    print(integrations.setup_hermes(prof))
            elif t == "autostart":
                if _ask("Start the HUD automatically when you log in?", a.yes):
                    print(integrations.setup_autostart())
        except Exception as exc:
            print(f"{t}: failed - {exc}", file=sys.stderr)
    if paths.codex_dir().is_dir() and (not a.targets or "all" in a.targets):
        print("Codex: nothing to install (its session logs are read directly)")
    return 0


def cmd_uninstall(a: argparse.Namespace) -> int:
    for t in _expand(a.targets):
        try:
            if t in ("claude-code", "antigravity"):
                if integrations.STATUSLINE_TOOLS[t]().exists():
                    print(integrations.uninstall_statusline(t))
            elif t == "hermes":
                profs = a.profile or [p for p in integrations.hermes_profiles()
                                      if integrations.hermes_plugin_state(p) != "not installed"]
                for prof in profs:
                    print(integrations.uninstall_hermes(prof))
            elif t == "autostart":
                print(integrations.uninstall_autostart())
        except Exception as exc:
            print(f"{t}: failed - {exc}", file=sys.stderr)
    return 0


def cmd_config(a: argparse.Namespace) -> int:
    cfg = Config()
    if a.key is None:
        print(json.dumps(dict(cfg), indent=2))
        return 0
    if a.value is None:
        print(json.dumps(cfg.get(a.key)))
        return 0
    try:
        value = json.loads(a.value)
    except ValueError:
        value = a.value
    cfg[a.key] = value
    cfg.save()
    print(f"{a.key} = {json.dumps(value)}")
    return 0


def cmd_rename(a: argparse.Namespace) -> int:
    """context-hud rename                    list the heroes and their names
    context-hud rename liam Kenji         rename (by key, default name or current name)
    context-hud rename liam --reset       back to the default name
    context-hud rename --reset            every name back to default"""
    from agent_context_hud.squad import DEFAULT_NAMES, MAX_NAME, clean_name, find_hero, hero_names

    cfg = Config()
    custom = {k: v for k, v in dict(cfg.get("hero_names") or {}).items() if k in DEFAULT_NAMES}
    if a.hero is None:
        if a.reset:
            cfg["hero_names"] = {}
            cfg.save()
            print("All hero names reset.")
            return 0
        names = hero_names(custom)
        for key, default in DEFAULT_NAMES.items():
            extra = "" if names[key] == default else f"   (was {default})"
            print(f"  {key:<8} {names[key]}{extra}")
        print("\nRename with: context-hud rename <hero> <new name>")
        return 0
    key = find_hero(a.hero, custom)
    if key is None:
        print(f"No hero called {a.hero!r}. Pick one of: {', '.join(DEFAULT_NAMES)}", file=sys.stderr)
        return 1
    new = clean_name(" ".join(a.name))
    if a.reset or not a.name:
        if not a.reset:
            print(f"{key} is called {hero_names(custom)[key]!r}. Give a new name, or --reset.")
            return 0
        custom.pop(key, None)
        new = DEFAULT_NAMES[key]
    elif not new:
        print("That name is empty after removing unprintable characters.", file=sys.stderr)
        return 1
    elif new == DEFAULT_NAMES[key]:
        custom.pop(key, None)
    else:
        custom[key] = new
    if len(" ".join(a.name).strip()) > MAX_NAME:
        print(f"(Names are capped at {MAX_NAME} characters.)")
    cfg["hero_names"] = custom
    cfg.save()
    print(f"{DEFAULT_NAMES[key]} is now {new!r}.")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "tee":  # hot path for status lines: skip argparse
        from agent_context_hud.tee import main as tee_main

        tee_main(argv[1:])
        return 0

    ap = argparse.ArgumentParser(prog="context-hud", description="Floating context/limits HUD for AI coding agents.")
    ap.add_argument("--version", action="version", version=f"agent-context-hud {__version__}")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("run", help="run the HUD in the foreground").set_defaults(fn=cmd_run)
    sub.add_parser("start", help="start the HUD in the background (default)").set_defaults(fn=cmd_start)
    sub.add_parser("stop", help="close the running HUD").set_defaults(fn=cmd_stop)
    st = sub.add_parser("status", help="print what the HUD would show")
    st.add_argument("--all", action="store_true", help="every recent session, not just the latest per tool")
    st.add_argument("--json", action="store_true")
    st.set_defaults(fn=cmd_status)
    sub.add_parser("doctor", help="check which tools and feeds are working").set_defaults(fn=cmd_doctor)
    for name, fn, helptext in (("setup", cmd_setup, "connect tools to the HUD"),
                               ("uninstall", cmd_uninstall, "undo setup (restores your status lines)")):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("targets", nargs="*", help="all (default), claude-code, antigravity, hermes, autostart")
        p.add_argument("--yes", "-y", action="store_true", help="don't ask")
        p.add_argument("--profile", action="append", help="Hermes profile (repeatable)")
        p.add_argument("--all-profiles", action="store_true", help="every Hermes profile")
        p.set_defaults(fn=fn)
    c = sub.add_parser("config", help="show or change a setting, e.g. config mode all")
    c.add_argument("key", nargs="?")
    c.add_argument("value", nargs="?")
    c.set_defaults(fn=cmd_config)
    r = sub.add_parser("rename", help="rename the heroes, e.g. rename liam Kenji",
                       description=inspect.cleandoc(cmd_rename.__doc__ or ""),
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    r.add_argument("hero", nargs="?", help="bossing, liam, pete, diane or crew (or a current name)")
    r.add_argument("name", nargs="*", help="the new name (spaces allowed)")
    r.add_argument("--reset", action="store_true", help="back to the default name")
    r.set_defaults(fn=cmd_rename)

    a = ap.parse_args(argv)
    if not getattr(a, "fn", None):
        return cmd_start(a)
    return int(a.fn(a) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
