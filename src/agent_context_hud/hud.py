"""The floating window. Tkinter only, so one code path covers Windows, macOS and Linux (X11/XWayland).

Drag to move · double-click for compact mode · right-click for the menu.

Look: a dark rounded panel (macOS: real transparency + system shadow; Windows 11: DWM rounded
corners; Linux: square with a hairline edge), one hero number (context %), pill-shaped bars, a calm
accent that only turns amber/red near a limit, and every row aligned on a shared text baseline.
"""

from __future__ import annotations

import logging
import math
import socket
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from typing import Dict, List, Optional, Tuple

from agent_context_hud import paths
from agent_context_hud.squad import DEFAULT_NAMES, MAX_NAME, Squad, clean_name, hero_names
from agent_context_hud.collectors import collect_all
from agent_context_hud.config import SOURCES, Config
from agent_context_hud.model import (
    SOURCE_LABELS, Limit, Snapshot, fmt_age, fmt_duration, fmt_clock, fmt_tokens,
)

log = logging.getLogger(__name__)

# ----------------------------------------------------------------------------- theme

PANEL = "#16171c"
EDGE = "#2c2e36"
TEXT = "#f3f4f6"
TEXT2 = "#a3a7b2"
TEXT3 = "#6c707b"
TRACK = "#292b33"
DIVIDER = "#23252c"
ACCENT = "#7aa7ff"
AMBER = "#ffb224"
RED = "#ff5d5d"
SOURCE_COLORS = {"hermes": "#b794f6", "claude-code": "#e8916b", "codex": "#5cc8e8", "antigravity": "#5edb9c"}

WIDTH = 300
PAD = 16
RADIUS = 14
COLLECT_EVERY_S = 2.0
RESET_WORD = "resets" if paths.IS_WINDOWS else "↻"
FONT_PREFS = ("Inter", "SF Pro Text", "Segoe UI Variable Text", "Segoe UI", "Cantarell", "Ubuntu", "Noto Sans")


def level_color(f: float) -> str:
    """Accent while comfortable; amber from 70%, red from 90% (of the limit / compaction point)."""
    if f >= 0.9:
        return RED
    if f >= 0.7:
        return AMBER
    return ACCENT


def hero_color(f: float) -> str:
    return RED if f >= 0.9 else AMBER if f >= 0.7 else TEXT


def pct_text(fraction: float) -> str:
    p = fraction * 100
    return f"{p:.1f}" if 0 < p < 10 else f"{p:.0f}"


def reset_phrase(resets_at: Optional[float], now: float, short: bool = False) -> str:
    if not resets_at:
        return ""
    left = resets_at - now
    if left <= 0:
        return "reset" if short else f"reset at {fmt_clock(resets_at)}"
    if short:
        return f"{RESET_WORD} {fmt_duration(left)}"
    if left < 86400:
        return f"{RESET_WORD} {fmt_duration(left)} · {fmt_clock(resets_at)}"
    return f"{RESET_WORD} {fmt_clock(resets_at, with_day=True)}"


def fix_tcl_env() -> None:
    """Standalone Pythons (uv, python-build-standalone) run from a venv can't locate init.tcl on
    their own: point Tcl/Tk at the base interpreter's library folders (macOS, Linux and Windows layouts)."""
    import os
    import sys
    from pathlib import Path

    if os.environ.get("TCL_LIBRARY") and os.environ.get("TK_LIBRARY"):
        return
    bases = []
    for b in (sys.base_prefix, sys.prefix, str(Path(os.path.realpath(sys.executable)).parent.parent)):
        if b and b not in bases:
            bases.append(b)
    for base in bases:
        for libdir in (Path(base) / "lib", Path(base) / "tcl", Path(base) / "Lib" / "tcl"):
            if not libdir.is_dir():
                continue
            tcl = sorted(p for p in libdir.glob("tcl[89]*") if (p / "init.tcl").exists())
            tk_ = sorted(p for p in libdir.glob("tk[89]*") if (p / "tk.tcl").exists())
            if tcl:
                os.environ.setdefault("TCL_LIBRARY", str(tcl[-1]))
                if tk_:
                    os.environ.setdefault("TK_LIBRARY", str(tk_[-1]))
                return


class HUD:
    def __init__(self, cfg: Config, lock: socket.socket) -> None:
        self.cfg = cfg
        self.lock = lock
        self.snaps: List[Snapshot] = []
        self.errors: Dict[str, str] = {}
        self._stop = threading.Event()
        self._quit_requested = False

        if paths.IS_WINDOWS:
            try:
                import ctypes

                ctypes.windll.shcore.SetProcessDpiAwareness(1)  # type: ignore[attr-defined]
            except Exception:
                pass

        fix_tcl_env()
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("Agent Context HUD")
        self.root.overrideredirect(True)
        try:
            self.root.attributes("-topmost", True)
            self.root.attributes("-alpha", float(cfg.get("opacity") or 0.97))
        except tk.TclError:
            pass

        # Rounded panel: macOS rounds the window's own layer (see macos.shape_window); Windows 11 asks
        # DWM for rounded corners; elsewhere the panel is square with a hairline edge.
        self.shaped = paths.IS_MAC
        self._radius = -1.0
        self.root.configure(bg=PANEL)
        canvas_bg = PANEL

        self.scale = max(1.0, float(self.root.winfo_fpixels("1i")) / 96.0) if not paths.IS_MAC else 1.0
        self.W = round(WIDTH * self.scale)
        self.P = round(PAD * self.scale)
        self._fonts()

        edge = 0 if (self.shaped or paths.IS_WINDOWS) else 1
        self.canvas = tk.Canvas(self.root, bg=canvas_bg, bd=0, highlightthickness=edge,
                                highlightbackground=EDGE, highlightcolor=EDGE)
        self.canvas.pack(fill="both", expand=True)
        c = self.canvas
        c.bind("<ButtonPress-1>", self._press)
        c.bind("<B1-Motion>", self._drag)
        c.bind("<ButtonRelease-1>", self._release)
        c.bind("<Double-Button-1>", lambda e: self.toggle_compact())
        c.bind("<Button-3>", self._menu)
        if paths.IS_MAC:
            c.bind("<Button-2>", self._menu)
            c.bind("<Control-Button-1>", self._menu)
        self._drag_off = (0, 0)
        self._placed = False
        self._placed_polished = False
        self._size: Tuple[int, int] = (0, 0)
        self._last_topmost = 0.0

        self.v_mode = tk.StringVar(self.root, cfg.get("mode") or "latest")
        self.v_follow = tk.StringVar(self.root, cfg.get("follow_source") or "any")
        self.v_compact = tk.BooleanVar(self.root, bool(cfg.get("compact")))
        self.v_opacity = tk.DoubleVar(self.root, float(cfg.get("opacity") or 0.97))
        self.v_cheer = tk.BooleanVar(self.root, bool(cfg.get("squad", True)))
        self.cheer = Squad(self.root, pixel=max(2, round(2 * self.scale)))
        self.cheer_mini = Squad(self.root, pixel=max(1, round(self.scale)), mini=True)
        self._cheer_active: Optional[Squad] = None
        self._cfg_mtime = self._config_mtime()

        threading.Thread(target=self._collect_loop, name="collect", daemon=True).start()
        threading.Thread(target=self._control_loop, name="control", daemon=True).start()

    def _fonts(self) -> None:
        families = set(tkfont.families(self.root))
        family = tkfont.nametofont("TkDefaultFont").actual("family")
        if not paths.IS_MAC:  # macOS's default is already the system font (SF)
            family = next((f for f in FONT_PREFS if f in families), family)

        def mk(px: float, bold: bool = False) -> tkfont.Font:
            return tkfont.Font(root=self.root, family=family, size=-round(px * self.scale),
                               weight="bold" if bold else "normal")

        self.f_src = mk(11, True)
        self.f_age = mk(10.5)
        self.f_model = mk(14.5, True)
        self.f_meta = mk(11)
        self.f_hero = mk(34, True)
        self.f_hero_pct = mk(17, True)
        self.f_amount = mk(13, True)
        self.f_amount_dim = mk(13)
        self.f_note = mk(10.5)
        self.f_label = mk(11.5)
        self.f_value = mk(11.5, True)
        self.f_row_pct = mk(17, True)
        self.f_row_pct_sm = mk(10.5, True)
        self.f_pill_pct = mk(14, True)
        self.f_pill_pct_sm = mk(10, True)
        self.f_fx = mk(12, True)  # crew effects (z, !)

    # ------------------------------------------------------------------ threads

    def _collect_loop(self) -> None:
        while not self._stop.is_set():
            errors: Dict[str, str] = {}
            try:
                self.snaps = collect_all(self.cfg, errors, refresh=True)
                self.errors = errors
            except Exception:
                log.exception("collect failed")
            self._stop.wait(COLLECT_EVERY_S)

    def _control_loop(self) -> None:
        self.lock.settimeout(1.0)
        while not self._stop.is_set():
            try:
                conn, _ = self.lock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with conn:
                try:
                    cmd = conn.recv(64).strip()
                    if cmd == b"ping":
                        conn.sendall(b"pong")
                    elif cmd == b"quit":
                        conn.sendall(b"bye")
                        self._quit_requested = True  # Tk is not thread-safe: the main tick acts on it
                except OSError:
                    pass

    # ------------------------------------------------------------------ window behaviour

    def _press(self, e: tk.Event) -> None:
        self._drag_off = (e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y())

    def _drag(self, e: tk.Event) -> None:
        x, y = e.x_root - self._drag_off[0], e.y_root - self._drag_off[1]
        self.root.geometry(f"+{x}+{y}")

    def _release(self, _e: tk.Event) -> None:
        self.cfg["x"], self.cfg["y"] = self.root.winfo_x(), self.root.winfo_y()
        self.cfg.save()
        self._cfg_mtime = self._config_mtime()

    def _work_area(self) -> tuple:
        """(left, top, right, bottom) of the usable screen area: excludes the Dock/menu bar on
        macOS and the taskbar on Windows."""
        if paths.IS_MAC:
            from agent_context_hud import macos

            vf = macos.visible_frame()
            if vf:
                return tuple(int(v) for v in vf)
        if paths.IS_WINDOWS:
            try:
                import ctypes
                from ctypes import wintypes

                rect = wintypes.RECT()
                if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):  # type: ignore[attr-defined]
                    return (rect.left, rect.top, rect.right, rect.bottom)
            except Exception:
                pass
        return (0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())

    def _default_xy(self, w: int) -> tuple:
        left, top, right, _bottom = self._work_area()
        margin = round(14 * self.scale)
        return max(left, right - w - margin), top + margin

    def place(self, w: int, h: int) -> None:
        if not self._placed:
            x, y = self.cfg.get("x"), self.cfg.get("y")
            if not isinstance(x, int) or not isinstance(y, int) or not self._on_screen(x, y, w):
                x, y = self._default_xy(w)
            left, _top, right, _bottom = self._work_area()
            x = max(left, min(x, right - w))
            self.root.geometry(f"{w}x{h}+{x}+{y}")
            self.root.deiconify()
            self.root.lift()
            self._placed = True
            self._size = (w, h)
            self.root.after(150, self._platform_polish)
        elif (w, h) != self._size:
            ow, _oh = self._size
            x, y = self.root.winfo_x(), self.root.winfo_y()
            left, _top, right, _bottom = self._work_area()
            if x + ow >= right - self.s(60):  # docked on the right: keep the right edge where it is
                x = x + ow - w
            x = max(left, min(x, right - w))
            self._size = (w, h)
            self.root.geometry(f"{w}x{h}+{x}+{y}")
            if (self.cfg.get("x"), self.cfg.get("y")) != (x, y):
                self.cfg["x"], self.cfg["y"] = x, y
                self.cfg.save()
                self._cfg_mtime = self._config_mtime()
            if paths.IS_MAC:
                self.root.after(30, self._mac_shadow)

    def _on_screen(self, x: int, y: int, w: int) -> bool:
        vw, vh = self.root.winfo_vrootwidth(), self.root.winfo_vrootheight()
        sw, sh = max(vw, self.root.winfo_screenwidth()), max(vh, self.root.winfo_screenheight())
        return -w + 40 < x < sw - 40 and -10 < y < sh - 30 if sw > 0 else True

    def _platform_polish(self) -> None:
        if paths.IS_MAC:
            from agent_context_hud import macos

            macos.make_floating()
            self._placed_polished = True
            self._radius = -1.0  # next render applies the corner radius for the current view
        elif paths.IS_WINDOWS:
            self._win_round()

    def _mac_shadow(self) -> None:
        from agent_context_hud import macos

        macos.refresh_shadow()

    def _win_round(self) -> None:
        """Windows 11: ask DWM for rounded corners and a hairline border (ignored on Windows 10)."""
        try:
            import ctypes

            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()  # type: ignore[attr-defined]
            dwm = ctypes.windll.dwmapi  # type: ignore[attr-defined]
            pref = ctypes.c_int(2)  # DWMWCP_ROUND
            dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
            r, g, b = int(EDGE[1:3], 16), int(EDGE[3:5], 16), int(EDGE[5:7], 16)
            color = ctypes.c_uint(r | (g << 8) | (b << 16))
            dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(color), ctypes.sizeof(color))
        except Exception:
            pass

    def move_to_corner(self) -> None:
        self.root.update_idletasks()
        x, y = self._default_xy(self.root.winfo_width())
        self.root.geometry(f"+{x}+{y}")
        self.cfg["x"], self.cfg["y"] = x, y
        self.cfg.save()

    def toggle_compact(self) -> None:
        self.v_compact.set(not self.v_compact.get())
        self._set("compact", self.v_compact.get())

    def _set(self, key: str, value: object) -> None:
        self.cfg[key] = value
        self.cfg.save()
        self._cfg_mtime = self._config_mtime()
        self.render()

    def quit(self) -> None:
        self._stop.set()
        try:
            self.lock.close()
        except OSError:
            pass
        self.root.destroy()

    # ------------------------------------------------------------------ menu

    def _menu(self, e: tk.Event) -> None:
        m = tk.Menu(self.root, tearoff=0)
        m.add_radiobutton(label="Show the latest active session", variable=self.v_mode, value="latest",
                          command=lambda: self._set("mode", "latest"))
        m.add_radiobutton(label="Show every tool", variable=self.v_mode, value="all",
                          command=lambda: self._set("mode", "all"))
        m.add_separator()

        follow = tk.Menu(m, tearoff=0)
        follow.add_radiobutton(label="Any tool", variable=self.v_follow, value="any",
                               command=lambda: self._follow("any"))
        for src in SOURCES:
            follow.add_radiobutton(label=SOURCE_LABELS[src], variable=self.v_follow, value=src,
                                   command=lambda s=src: self._follow(s))
        m.add_cascade(label="Follow tool", menu=follow)

        pin = tk.Menu(m, tearoff=0)
        pinned = self.cfg.get("pinned")
        pin.add_command(label=("✓ " if not pinned else "   ") + "Don't pin (follow automatically)",
                        command=lambda: self._set("pinned", None))
        now = time.time()
        for s in self.snaps[:15]:
            label = f"{s.source_label} · {s.model} · {s.title or s.surface} · {fmt_age(now - s.updated_at)}"
            pin.add_command(label=("✓ " if pinned == s.key else "   ") + label[:90],
                            command=lambda k=s.key: self._set("pinned", k))
        m.add_cascade(label="Pin a session", menu=pin)

        m.add_separator()
        m.add_checkbutton(label="Compact (double-click)", variable=self.v_compact,
                          command=lambda: self._set("compact", self.v_compact.get()))
        m.add_checkbutton(label="Hero crew", variable=self.v_cheer,
                          command=lambda: self._set("squad", self.v_cheer.get()))
        names = hero_names(self.cfg.get("hero_names"))
        ren = tk.Menu(m, tearoff=0)
        for key in DEFAULT_NAMES:
            label = names[key] if names[key] == DEFAULT_NAMES[key] else f"{names[key]}  ({DEFAULT_NAMES[key]})"
            ren.add_command(label=label + "…", command=lambda k=key: self._rename_dialog(k))
        ren.add_separator()
        ren.add_command(label="Reset all names", command=lambda: self._set("hero_names", {}),
                        state="normal" if self.cfg.get("hero_names") else "disabled")
        m.add_cascade(label="Rename heroes", menu=ren)
        op = tk.Menu(m, tearoff=0)
        for v in (1.0, 0.97, 0.9, 0.8, 0.7):
            op.add_radiobutton(label=f"{int(v * 100)}%", variable=self.v_opacity, value=v,
                               command=lambda v=v: self._opacity(v))
        m.add_cascade(label="Opacity", menu=op)
        m.add_command(label="Move to top-right corner", command=self.move_to_corner)
        m.add_command(label="Open data folder", command=self._open_data)
        m.add_separator()
        m.add_command(label="Quit Agent Context HUD", command=self.quit)
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    def _follow(self, src: str) -> None:
        self.cfg["pinned"] = None
        self._set("follow_source", src)

    def rename_hero(self, key: str, name: str) -> None:
        """Save a hero's new name; an empty name (or the default) restores the default."""
        names = {k: v for k, v in dict(self.cfg.get("hero_names") or {}).items() if k in DEFAULT_NAMES}
        name = clean_name(name)
        if not name or name == DEFAULT_NAMES[key]:
            names.pop(key, None)
        else:
            names[key] = name
        self._set("hero_names", names)

    def _rename_dialog(self, key: str) -> None:
        """A small dark dialog to type a hero's new name (Enter saves, Esc cancels)."""
        current = hero_names(self.cfg.get("hero_names"))[key]
        what = "the whole crew" if key == "crew" else DEFAULT_NAMES[key]
        d = tk.Toplevel(self.root, bg=PANEL)
        d.title("Rename hero")
        d.resizable(False, False)
        try:
            d.attributes("-topmost", True)
        except tk.TclError:
            pass
        pad = round(self.s(14))
        f_lbl = tkfont.Font(root=self.root, family=self.f_note.actual("family"), size=self.f_note.actual("size"))
        tk.Label(d, text=f"New name for {what}", bg=PANEL, fg=TEXT, font=self.f_src,
                 anchor="w").pack(fill="x", padx=pad, pady=(pad, 2))
        tk.Label(d, text=f"Up to {MAX_NAME} characters. Leave empty for \"{DEFAULT_NAMES[key]}\".",
                 bg=PANEL, fg=TEXT2, font=f_lbl, anchor="w").pack(fill="x", padx=pad)
        v = tk.StringVar(d, current)
        v.trace_add("write", lambda *_: len(v.get()) > MAX_NAME and v.set(v.get()[:MAX_NAME]))
        e = tk.Entry(d, textvariable=v, width=22, font=self.f_src, bg="#24262f", fg=TEXT,
                     insertbackground=TEXT, relief="flat", highlightthickness=1,
                     highlightbackground=EDGE, highlightcolor=ACCENT)
        e.pack(fill="x", padx=pad, pady=(10, 12), ipady=4)
        row = tk.Frame(d, bg=PANEL)
        row.pack(fill="x", padx=pad, pady=(0, pad))

        def save(_e: object = None) -> None:
            self.rename_hero(key, v.get())
            d.destroy()

        tk.Button(row, text="Save", command=save, highlightbackground=PANEL).pack(side="right")
        tk.Button(row, text="Cancel", command=d.destroy, highlightbackground=PANEL).pack(side="right", padx=6)
        d.bind("<Return>", save)
        d.bind("<KP_Enter>", save)
        d.bind("<Escape>", lambda _e: d.destroy())
        d.update_idletasks()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - d.winfo_reqwidth()) // 2
        y = self.root.winfo_rooty() + self.root.winfo_height() + 8
        sw, sh = d.winfo_screenwidth(), d.winfo_screenheight()
        d.geometry(f"+{max(0, min(x, sw - d.winfo_reqwidth()))}+{max(0, min(y, sh - d.winfo_reqheight() - 40))}")
        if paths.IS_MAC:
            from agent_context_hud import macos

            macos.activate_app()  # an accessory (no Dock icon) app must be activated to take typing
        d.lift()
        d.focus_force()
        e.focus_set()
        e.select_range(0, "end")
        e.icursor("end")

    def _opacity(self, v: float) -> None:
        try:
            self.root.attributes("-alpha", v)
        except tk.TclError:
            pass
        self._set("opacity", v)

    def _open_data(self) -> None:
        import os
        import subprocess

        folder = str(paths.home())
        if paths.IS_WINDOWS:
            os.startfile(folder)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["open" if paths.IS_MAC else "xdg-open", folder])

    # ------------------------------------------------------------------ choosing what to show

    def chosen(self) -> Optional[Snapshot]:
        snaps = self.snaps
        pinned = self.cfg.get("pinned")
        if pinned:
            for s in snaps:
                if s.key == pinned:
                    return s
        src = self.cfg.get("follow_source") or "any"
        for s in snaps:
            if src == "any" or s.source == src:
                return s
        return None

    def per_tool(self) -> List[Snapshot]:
        seen, out = set(), []
        for s in self.snaps:
            if s.source not in seen:
                seen.add(s.source)
                out.append(s)
        return out

    # ------------------------------------------------------------------ main tick

    def tick(self) -> None:
        if self._quit_requested:
            self.quit()
            return
        try:
            self._reload_config_if_changed()
            self.render()
            now = time.time()
            if now - self._last_topmost > 30:  # some window managers drop it
                self._last_topmost = now
                self.root.attributes("-topmost", True)
        except tk.TclError:
            return
        except Exception:
            log.exception("render failed")
        self.root.after(1000, self.tick)

    def _config_mtime(self) -> float:
        try:
            return paths.config_path().stat().st_mtime
        except OSError:
            return 0.0

    def _reload_config_if_changed(self) -> None:
        """Pick up `context-hud config ...` changes made while the window is open."""
        m = self._config_mtime()
        if m == self._cfg_mtime:
            return
        self._cfg_mtime = m
        fresh = Config()
        self.cfg.clear()
        self.cfg.update(fresh)
        self.v_mode.set(self.cfg.get("mode") or "latest")
        self.v_follow.set(self.cfg.get("follow_source") or "any")
        self.v_compact.set(bool(self.cfg.get("compact")))
        self.v_cheer.set(bool(self.cfg.get("squad", True)))
        op = float(self.cfg.get("opacity") or 0.97)
        self.v_opacity.set(op)
        try:
            self.root.attributes("-alpha", op)
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ drawing primitives

    def s(self, v: float) -> int:
        return round(v * self.scale)

    def fit(self, text: str, font: tkfont.Font, width: int) -> str:
        if font.measure(text) <= width:
            return text
        while text and font.measure(text + "…") > width:
            text = text[:-1]
        return text.rstrip(" ·") + "…"

    def asc(self, f: tkfont.Font) -> int:
        return f.metrics("ascent")

    def desc(self, f: tkfont.Font) -> int:
        return f.metrics("descent")

    def text(self, x: float, base: float, s: str, font: tkfont.Font, fill: str = TEXT, right: bool = False) -> int:
        """Draw text with its baseline at `base` (left- or right-aligned at x); returns its width."""
        self.canvas.create_text(x, base - self.asc(font), text=s, font=font, fill=fill, anchor="ne" if right else "nw")
        return font.measure(s)

    def round_rect(self, x1: float, y1: float, x2: float, y2: float, r: float, **kw) -> None:
        r = max(0.0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
        pts: List[float] = []
        for cx, cy, a0 in ((x2 - r, y1 + r, -90), (x2 - r, y2 - r, 0), (x1 + r, y2 - r, 90), (x1 + r, y1 + r, 180)):
            for i in range(0, 91, 9):
                a = math.radians(a0 + i)
                pts += [cx + r * math.cos(a), cy + r * math.sin(a)]
        self.canvas.create_polygon(pts, **kw)

    def pill(self, x: float, y: float, w: float, h: float, frac: float, color: str,
             marker: Optional[float] = None) -> None:
        """Rounded progress bar; `marker` (0..1) draws a notch, e.g. the auto-compaction point."""
        c, r = self.canvas, h / 2
        c.create_line(x + r, y + r, x + w - r, y + r, width=h, capstyle="round", fill=TRACK)
        if frac > 0:
            end = x + max(h + 0.5, w * min(1.0, frac))
            c.create_line(x + r, y + r, end - r, y + r, width=h, capstyle="round", fill=color)
        if marker is not None and 0 < marker < 1:
            mx = x + w * marker
            c.create_line(mx, y - self.s(1), mx, y + h + self.s(1), width=self.s(4), fill=PANEL)
            c.create_line(mx, y - self.s(3), mx, y + h + self.s(3), width=max(1.5, self.scale * 1.5),
                          fill=TEXT, capstyle="round")

    def dot(self, cx: float, cy: float, r: float, color: str) -> None:
        self.canvas.create_oval(cx - r, cy - r, cx + r, cy + r, fill=color, outline="")

    def panel(self, w: int, h: int, radius: float) -> None:
        if self.shaped:
            self.round_rect(0.5, 0.5, w - 0.5, h - 0.5, radius, fill=PANEL, outline=EDGE, width=1)

    # ------------------------------------------------------------------ views

    def render(self) -> None:
        self.canvas.delete("all")
        self.cheer.box = None
        self.cheer_mini.box = None
        self._cheer_active: Optional[Squad] = None
        mode = self.cfg.get("mode") or "latest"
        if mode == "all":
            rows = self.per_tool()
            w, h, r = self.view_all(rows) if rows else self.view_empty()
        else:
            s = self.chosen()
            if s is None:
                w, h, r = self.view_empty()
            elif self.cfg.get("compact"):
                w, h, r = self.view_compact(s)
            else:
                w, h, r = self.view_card(s)
        if self._cheer_active and self._cheer_active.box:
            self._cheer_active.draw(self.canvas, self.scale, self.f_fx)
        self.place(w, h)
        if self.shaped and self._placed_polished and abs(r - self._radius) > 0.1:
            from agent_context_hud import macos

            self._radius = r
            macos.shape_window(r)

    def _header(self, s: Snapshot, y: float, now: float) -> float:
        P, W = self.P, self.W
        base = y + self.asc(self.f_src)
        live = now - s.updated_at < 180
        brand = SOURCE_COLORS.get(s.source, TEXT2)
        self.dot(P + self.s(3.5), base - self.asc(self.f_src) * 0.36, self.s(3.5), brand if live else TEXT3)
        self.text(P + self.s(13), base, s.source_label, self.f_src, brand)
        self.text(W - P, base, fmt_age(now - s.updated_at), self.f_age, TEXT3, right=True)
        return base + self.desc(self.f_src)

    def view_card(self, s: Snapshot) -> Tuple[int, int, float]:
        now = time.time()
        P, W = self.P, self.W
        inner = W - 2 * P
        y = self._header(s, P - self.s(1), now) + self.s(5)

        base = y + self.asc(self.f_model)
        self.text(P, base, self.fit(s.model, self.f_model, inner), self.f_model, TEXT)
        y = base + self.desc(self.f_model)
        meta = " · ".join(x for x in (s.title, s.surface) if x)
        if meta:
            base = y + self.s(1) + self.asc(self.f_meta)
            self.text(P, base, self.fit(meta, self.f_meta, inner), self.f_meta, TEXT3)
            y = base + self.desc(self.f_meta)

        # hero: context percentage + amount
        y += self.s(12)
        base = y + self.asc(self.f_hero) - self.s(4)
        hc = hero_color(s.pressure)
        nw = self.text(P, base, pct_text(s.fraction), self.f_hero, hc)
        self.text(P + nw + self.s(1), base, "%", self.f_hero_pct, hc)
        approx = "≈" if s.context_estimated else ""
        dim_w = self.text(W - P, base, f" / {approx}{fmt_tokens(s.context_max)}", self.f_amount_dim, TEXT2, right=True)
        self.text(W - P - dim_w, base, fmt_tokens(s.context_used), self.f_amount, TEXT, right=True)
        self.text(W - P, base - self.asc(self.f_amount) - self.s(5), "context", self.f_note, TEXT3, right=True)
        y = base + self.s(10)

        marker = (s.compact_at / s.context_max) if (s.compact_at and s.context_max) else None
        bh = self.s(8)
        self.pill(P, y, inner, bh, s.fraction, level_color(s.pressure), marker)
        y += bh + self.s(8)

        if s.compact_at:
            left = max(0, s.compact_at - s.context_used)
            tilde = "≈" if s.compact_estimated else ""
            note = f"Auto-compacts at {tilde}{fmt_tokens(s.compact_at)} · {fmt_tokens(left)} to go"
        else:
            note = f"{fmt_tokens(max(0, s.context_max - s.context_used))} left in the window"
        base = y + self.asc(self.f_note)
        self.text(P, base, self.fit(note, self.f_note, inner), self.f_note, TEXT3)
        y = base + self.desc(self.f_note) + self.s(12)

        self.canvas.create_line(P, y, W - P, y, fill=DIVIDER)
        y += self.s(11)
        y = self._limits(s, y, now)
        y = self._stage(s, y, now)
        return W, round(y + P - self.s(4)), RADIUS * self.scale

    def _stage(self, s: Snapshot, y: float, now: float, who: str = "") -> float:
        """The hero crew's strip under the numbers: the heroes on the left, a speech bubble on the
        right (speaker's name in their colour, then the line). Squad.draw animates the heroes."""
        if not self.cfg.get("squad", True):
            return y
        P, W = self.P, self.W
        c = self.cheer
        c.observe(self.snaps, now)
        c.update(s, now, names=self.cfg.get("hero_names"))
        message = f"{who}: {c.message}" if who and c.mood != "celebrate" else c.message
        y += self.s(6)
        self.canvas.create_line(P, y, W - P, y, fill=DIVIDER)
        y += self.s(4)
        sw, sh = c.size
        x1 = P - self.s(3)
        c.box = (x1, y, x1 + sw, y + sh)
        self._cheer_active = c
        # speech bubble
        bx1 = x1 + sw + self.s(6)
        bx2 = W - P
        pad = self.s(7)
        wrap = max(40, bx2 - bx1 - 2 * pad)
        nid = self.canvas.create_text(bx1 + pad, 0, text=c.name, font=self.f_src, fill=c.accent, anchor="nw")
        tid = self.canvas.create_text(bx1 + pad, 0, text=message, font=self.f_note, fill=TEXT,
                                      anchor="nw", width=wrap)
        nb, tb = self.canvas.bbox(nid), self.canvas.bbox(tid)
        gap = self.s(2)
        th = (nb[3] - nb[1]) + gap + (tb[3] - tb[1])
        right = max(nb[2], tb[2]) + pad
        top = y + sh * 0.45 - th / 2 - pad
        self.canvas.move(nid, 0, top + pad)
        self.canvas.move(tid, 0, top + pad + (nb[3] - nb[1]) + gap)
        bubble = {"nervous": "#33301f", "panic": "#3d2024"}.get(c.mood, "#24262f")
        self.round_rect(bx1, top, min(bx2, right), top + th + 2 * pad, self.s(9), fill=bubble, outline="")
        mid = top + (th + 2 * pad) / 2
        self.canvas.create_polygon(bx1 + 1, mid - self.s(4), bx1 - self.s(6), mid + self.s(1), bx1 + 1,
                                   mid + self.s(4), fill=bubble, outline="")
        self.canvas.tag_raise(nid)
        self.canvas.tag_raise(tid)
        return y + sh

    def _limits(self, s: Snapshot, y: float, now: float) -> float:
        P, W = self.P, self.W
        inner = W - 2 * P
        shown = [lim for lim in s.limits if lim.used_percent is not None][:4]
        if not shown:
            note = s.limits_note or "No plan limits reported"
            base = y + self.asc(self.f_note)
            self.text(P, base, self.fit(note, self.f_note, inner), self.f_note, TEXT3)
            return base + self.desc(self.f_note) + self.s(4)
        for i, lim in enumerate(shown):
            frac = (lim.used_percent or 0) / 100
            base = y + self.asc(self.f_label)
            lw = self.text(P, base, lim.label, self.f_label, TEXT2)
            pw = self.text(W - P, base, f"{lim.used_percent:.0f}%", self.f_value, hero_color(frac), right=True)
            rt = reset_phrase(lim.resets_at, now)
            room = inner - lw - pw - self.s(22)
            self.text(W - P - pw - self.s(10), base, self.fit(rt, self.f_note, room), self.f_note, TEXT3, right=True)
            y = base + self.desc(self.f_label) + self.s(5)
            bh = self.s(4)
            self.pill(P, y, inner, bh, frac, level_color(frac))
            y += bh + self.s(11)
        if s.limits_as_of and now - s.limits_as_of > 15 * 60:
            base = y + self.asc(self.f_note) - self.s(3)
            self.text(P, base, f"Limits as of {fmt_age(now - s.limits_as_of)}", self.f_note, TEXT3)
            y = base + self.desc(self.f_note) + self.s(6)
        return y - self.s(7)

    def view_compact(self, s: Snapshot) -> Tuple[int, int, float]:
        now = time.time()
        H = self.s(34)
        base = H / 2 + (self.asc(self.f_pill_pct) - self.desc(self.f_pill_pct)) / 2
        x = self.s(14)
        brand = SOURCE_COLORS.get(s.source, TEXT2)
        if self.cfg.get("squad", True):  # the lead hero, mini, in place of the tool dot
            m = self.cheer_mini
            m.observe(self.snaps, now)
            m.update(s, now, brand, names=self.cfg.get("hero_names"))
            sw, sh = m.size
            top = (H - sh) / 2 + self.s(1)
            m.box = (self.s(9), top, self.s(9) + sw, top + sh)
            self._cheer_active = m
            x = self.s(9) + sw + self.s(4)
        else:
            self.dot(x + self.s(3.5), H / 2, self.s(3.5), brand)
            x += self.s(14)
        hc = hero_color(s.pressure)
        x += self.text(x, base, pct_text(s.fraction), self.f_pill_pct, hc)
        x += self.text(x + self.s(1), base, "%", self.f_pill_pct_sm, hc) + self.s(9)
        bw, bh = self.s(46), self.s(5)
        self.pill(x, H / 2 - bh / 2, bw, bh, s.fraction, level_color(s.pressure),
                  (s.compact_at / s.context_max) if (s.compact_at and s.context_max) else None)
        x += bw + self.s(10)
        x += self.text(x, base, f"{fmt_tokens(s.context_used)} / {fmt_tokens(s.context_max)}", self.f_meta, TEXT2)
        lim = next((l for l in s.limits if l.used_percent is not None), None)
        if lim:
            x += self.s(9)
            self.dot(x + self.s(1.5), H / 2, self.s(1.5), TEXT3)
            x += self.s(12)
            x += self.text(x, base, f"{lim.label} ", self.f_meta, TEXT3)
            x += self.text(x, base, f"{lim.used_percent:.0f}%", self.f_value, hero_color(lim.used_percent / 100))
            rt = reset_phrase(lim.resets_at, now, short=True)
            if rt:
                x += self.text(x, base, f"  {rt}", self.f_meta, TEXT3)
        return round(x + self.s(16)), H, H / 2

    def view_all(self, rows: List[Snapshot]) -> Tuple[int, int, float]:
        now = time.time()
        P, W = self.P, self.W
        inner = W - 2 * P
        y = P - self.s(1)
        amounts = [f"{fmt_tokens(s.context_used)} / {'≈' if s.context_estimated else ''}{fmt_tokens(s.context_max)}"
                   for s in rows]
        amount_col = max(self.f_meta.measure(a) for a in amounts)  # same bar length on every row
        for i, s in enumerate(rows):
            if i:
                y += self.s(11)
                self.canvas.create_line(P, y, W - P, y, fill=DIVIDER)
                y += self.s(11)
            # line 1: tool · model · age
            base = y + self.asc(self.f_src)
            live = now - s.updated_at < 180
            brand = SOURCE_COLORS.get(s.source, TEXT2)
            self.dot(P + self.s(3.5), base - self.asc(self.f_src) * 0.36, self.s(3.5), brand if live else TEXT3)
            sw = self.text(P + self.s(13), base, s.source_label, self.f_src, brand)
            aw = self.text(W - P, base, fmt_age(now - s.updated_at), self.f_age, TEXT3, right=True)
            mx = P + self.s(13) + sw + self.s(8)
            self.text(mx, base, self.fit(s.model, self.f_meta, W - P - aw - self.s(10) - mx), self.f_meta, TEXT2)
            y = base + self.desc(self.f_src) + self.s(6)
            # line 2: % · bar · amount
            base = y + self.asc(self.f_row_pct) - self.s(2)
            hc = hero_color(s.pressure)
            nw = self.text(P, base, pct_text(s.fraction), self.f_row_pct, hc)
            nw += self.text(P + nw + self.s(1), base, "%", self.f_row_pct_sm, hc) + self.s(1)
            amw = self.text(W - P, base, amounts[i], self.f_meta, TEXT2, right=True)
            bx = P + max(nw, self.s(44)) + self.s(8)
            bw = (W - P - max(amw, amount_col) - self.s(10)) - bx
            bh = self.s(6)
            mid = base - self.asc(self.f_meta) * 0.38
            self.pill(bx, mid - bh / 2, bw, bh, s.fraction, level_color(s.pressure),
                      (s.compact_at / s.context_max) if (s.compact_at and s.context_max) else None)
            y = base + self.desc(self.f_row_pct)
            # line 3: plan limits in one line
            parts = []
            for lim in [l for l in s.limits if l.used_percent is not None][:2]:
                rt = reset_phrase(lim.resets_at, now, short=True)
                parts.append(f"{lim.label} {lim.used_percent:.0f}%" + (f" {rt}" if rt else ""))
            line = "   ·   ".join(parts) if parts else (s.limits_note or "")
            if line:
                base = y + self.s(3) + self.asc(self.f_note)
                self.text(P, base, self.fit(line, self.f_note, inner), self.f_note, TEXT3)
                y = base + self.desc(self.f_note)
        # the crew watches whichever active tool is closest to a limit
        active = [r for r in rows if now - r.updated_at < 600] or rows[:1]
        focus = max(active, key=lambda r: max([r.pressure] + [(l.used_percent or 0) / 100 for l in r.limits]))
        y = self._stage(focus, y + self.s(4), now, who=focus.source_label if len(rows) > 1 else "")
        return W, round(y + P), RADIUS * self.scale

    def view_empty(self) -> Tuple[int, int, float]:
        P, W = self.P, self.W
        y = P
        base = y + self.asc(self.f_src)
        self.dot(P + self.s(3.5), base - self.asc(self.f_src) * 0.36, self.s(3.5), TEXT3)
        self.text(P + self.s(13), base, "Agent Context HUD", self.f_src, TEXT2)
        y = base + self.desc(self.f_src) + self.s(8)
        follow = self.cfg.get("follow_source") or "any"
        if follow != "any" and (self.cfg.get("mode") or "latest") != "all":
            lines = (f"No recent {SOURCE_LABELS.get(follow, follow)} activity", "",
                     "Right-click › Follow tool › Any tool")
        else:
            lines = ("Waiting for Claude Code, Codex,", "Antigravity or Hermes…",
                     "Check the feeds with: context-hud doctor")
        for line, font, color in ((lines[0], self.f_meta, TEXT), (lines[1], self.f_meta, TEXT),
                                  (lines[2], self.f_note, TEXT3)):
            if not line:
                continue
            base = y + self.asc(font)
            self.text(P, base, line, font, color)
            y = base + self.desc(font) + self.s(2)
        return W, round(y + P - self.s(2)), RADIUS * self.scale

    # ------------------------------------------------------------------ main loop

    def _animate(self) -> None:
        """Hero-crew frames, independent of the 1-second data refresh."""
        delay = 400
        try:
            c = self._cheer_active
            if c and c.box and self.cfg.get("squad", True) and not self._quit_requested:
                delay = c.step()
                c.draw(self.canvas, self.scale, self.f_fx)
        except tk.TclError:
            return
        except Exception:
            log.exception("animation failed")
        self.root.after(delay, self._animate)

    def run(self) -> None:
        self.snaps = collect_all(self.cfg, self.errors)
        self.root.after(0, self.tick)
        self.root.after(300, self._animate)
        self.root.mainloop()


def acquire_lock(port: int) -> Optional[socket.socket]:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if not paths.IS_WINDOWS:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("127.0.0.1", port))
        s.listen(4)
        return s
    except OSError:
        s.close()
        return None


def send(port: int, cmd: bytes, timeout: float = 1.5) -> Optional[bytes]:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as c:
            c.sendall(cmd)
            return c.recv(64)
    except OSError:
        return None


def run_hud() -> int:
    cfg = Config()
    lock = acquire_lock(int(cfg.get("port") or 47213))
    if lock is None:
        print("Agent Context HUD is already running.")
        return 0
    HUD(cfg, lock).run()
    return 0
