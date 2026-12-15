"""The floating window. Tkinter only, so one code path covers Windows, macOS and Linux (X11/XWayland).

Drag to move · double-click for compact mode · right-click for the menu.
"""

from __future__ import annotations

import logging
import socket
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from typing import Dict, List, Optional

from agent_context_hud import paths
from agent_context_hud.collectors import collect_all
from agent_context_hud.config import SOURCES, Config
from agent_context_hud.model import (
    SOURCE_LABELS, Snapshot, fmt_age, fmt_pct, fmt_tokens, reset_text,
)

log = logging.getLogger(__name__)

BG = "#1b1c21"
BORDER = "#3a3c46"
FG = "#f2f3f5"
DIM = "#a6a9b4"
FAINT = "#6e717c"
TRACK = "#363842"
MARK = "#e9e9ee"
GREEN, YELLOW, ORANGE, RED = "#34c759", "#ffd60a", "#ff9f0a", "#ff453a"
SOURCE_COLORS = {"hermes": "#b48cff", "claude-code": "#e08a63", "codex": "#69b7ff", "antigravity": "#3ddc97"}

WIDTH = 330
PAD = 12
COLLECT_EVERY_S = 2.0
RESET_GLYPH = "»" if paths.IS_WINDOWS else "↻"


def level_color(f: float) -> str:
    if f >= 0.9:
        return RED
    if f >= 0.7:
        return ORANGE
    if f >= 0.5:
        return YELLOW
    return GREEN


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
        self.root.configure(bg=BG)
        try:
            self.root.attributes("-topmost", True)
            self.root.attributes("-alpha", float(cfg.get("opacity") or 0.97))
        except tk.TclError:
            pass
        self.scale = max(1.0, float(self.root.winfo_fpixels("1i")) / 96.0) if not paths.IS_MAC else 1.0
        self.width = int(WIDTH * self.scale)
        self.pad = int(PAD * self.scale)

        family = tkfont.nametofont("TkDefaultFont").actual("family")
        def mk(size: int, weight: str = "normal") -> tkfont.Font:
            return tkfont.Font(root=self.root, family=family, size=size if paths.IS_MAC else size - 2, weight=weight)
        self.f_head = mk(13, "bold")
        self.f_big = mk(14, "bold")
        self.f_body = mk(12)
        self.f_bodyb = mk(12, "bold")
        self.f_small = mk(11)
        self.f_tiny = mk(10)

        self.canvas = tk.Canvas(self.root, bg=BG, bd=0, highlightthickness=1,
                                highlightbackground=BORDER, highlightcolor=BORDER)
        self.canvas.pack(fill="both", expand=True)
        for widget in (self.canvas,):
            widget.bind("<ButtonPress-1>", self._press)
            widget.bind("<B1-Motion>", self._drag)
            widget.bind("<ButtonRelease-1>", self._release)
            widget.bind("<Double-Button-1>", lambda e: self.toggle_compact())
            widget.bind("<Button-3>", self._menu)
            if paths.IS_MAC:
                widget.bind("<Button-2>", self._menu)
                widget.bind("<Control-Button-1>", self._menu)
        self._drag_off = (0, 0)
        self._placed = False
        self._last_topmost = 0.0

        self.v_mode = tk.StringVar(self.root, cfg.get("mode") or "latest")
        self.v_follow = tk.StringVar(self.root, cfg.get("follow_source") or "any")
        self.v_compact = tk.BooleanVar(self.root, bool(cfg.get("compact")))
        self.v_opacity = tk.DoubleVar(self.root, float(cfg.get("opacity") or 0.97))
        self._cfg_mtime = self._config_mtime()

        threading.Thread(target=self._collect_loop, name="collect", daemon=True).start()
        threading.Thread(target=self._control_loop, name="control", daemon=True).start()

    # ------------------------------------------------------------------ threads

    def _collect_loop(self) -> None:
        while not self._stop.is_set():
            errors: Dict[str, str] = {}
            try:
                self.snaps = collect_all(self.cfg, errors)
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
                        self.root.after(0, self.quit)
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
        margin = int(14 * self.scale)
        return max(left, right - w - margin), top + margin

    def place(self, w: int, h: int) -> None:
        x, y = self.cfg.get("x"), self.cfg.get("y")
        if not isinstance(x, int) or not isinstance(y, int) or not self._on_screen(x, y, w):
            x, y = self._default_xy(w)
        if not self._placed:
            self.root.geometry(f"{w}x{h}+{x}+{y}")
            self.root.deiconify()
            self.root.lift()
            self._placed = True
            if paths.IS_MAC:
                self.root.after(200, self._mac_float)
        else:
            self.root.geometry(f"{w}x{h}")

    def _on_screen(self, x: int, y: int, w: int) -> bool:
        vw, vh = self.root.winfo_vrootwidth(), self.root.winfo_vrootheight()
        sw, sh = max(vw, self.root.winfo_screenwidth()), max(vh, self.root.winfo_screenheight())
        return -w + 40 < x < sw - 40 and -10 < y < sh - 30 if sw > 0 else True

    def _mac_float(self) -> None:
        from agent_context_hud import macos

        macos.make_floating()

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
        op = tk.Menu(m, tearoff=0)
        for v in (1.0, 0.95, 0.85, 0.75, 0.6):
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

    def _opacity(self, v: float) -> None:
        try:
            self.root.attributes("-alpha", v)
        except tk.TclError:
            pass
        self._set("opacity", v)

    def _open_data(self) -> None:
        import subprocess
        import os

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

    # ------------------------------------------------------------------ drawing

    def tick(self) -> None:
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
        op = float(self.cfg.get("opacity") or 0.97)
        self.v_opacity.set(op)
        try:
            self.root.attributes("-alpha", op)
        except tk.TclError:
            pass

    def fit(self, text: str, font: tkfont.Font, width: int) -> str:
        if font.measure(text) <= width:
            return text
        while text and font.measure(text + "…") > width:
            text = text[:-1]
        return text + "…"

    def text(self, x: int, y: int, s: str, font: tkfont.Font, fill: str = FG, anchor: str = "nw") -> None:
        self.canvas.create_text(x, y, text=s, font=font, fill=fill, anchor=anchor)

    def bar(self, x: int, y: int, w: int, h: int, frac: float, color: str, marker: Optional[float] = None) -> None:
        c = self.canvas
        c.create_rectangle(x, y, x + w, y + h, fill=TRACK, outline="")
        fw = max(2, int(w * min(1.0, max(0.0, frac))))
        c.create_rectangle(x, y, x + fw, y + h, fill=color, outline="")
        if marker is not None and 0 < marker < 1:
            mx = x + int(w * marker)
            c.create_rectangle(mx - 1, y - 3, mx + 1, y + h + 3, fill=MARK, outline="")

    def lh(self, font: tkfont.Font) -> int:
        return font.metrics("linespace")

    def render(self) -> None:
        self.canvas.delete("all")
        mode = self.cfg.get("mode") or "latest"
        if mode == "all":
            rows = self.per_tool()
            if rows:
                w, h = self.draw_all(rows)
            else:
                w, h = self.draw_empty()
        else:
            s = self.chosen()
            if s is None:
                w, h = self.draw_empty()
            elif self.cfg.get("compact"):
                w, h = self.draw_compact(s)
            else:
                w, h = self.draw_full(s)
        self.place(w, h)

    def draw_empty(self) -> tuple:
        p, y = self.pad, self.pad
        self.text(p, y, "Agent Context HUD", self.f_head)
        y += self.lh(self.f_head) + 4
        self.text(p, y, "Waiting for activity from Claude Code, Codex,", self.f_small, DIM)
        y += self.lh(self.f_small)
        self.text(p, y, "Antigravity or Hermes…", self.f_small, DIM)
        y += self.lh(self.f_small) + 2
        self.text(p, y, "Run `context-hud doctor` to check the feeds", self.f_tiny, FAINT)
        y += self.lh(self.f_tiny)
        return self.width, y + self.pad

    def _limits_rows(self, s: Snapshot, y: int, now: float) -> int:
        p, inner = self.pad, self.width - 2 * self.pad
        if s.limits:
            for lim in s.limits[:4]:
                frac = (lim.used_percent or 0) / 100
                self.text(p, y, self.fit(lim.label, self.f_body, int(62 * self.scale)), self.f_body, DIM)
                bx = p + int(66 * self.scale)
                bh = max(4, int(5 * self.scale))
                self.bar(bx, y + self.lh(self.f_body) // 2 - bh // 2, int(54 * self.scale), bh, frac, level_color(frac))
                pct = "?" if lim.used_percent is None else f"{lim.used_percent:.0f}%"
                self.text(bx + int(96 * self.scale), y, pct, self.f_bodyb, FG, anchor="ne")
                rt = reset_text(lim.resets_at, now)
                self.text(p + inner, y, self.fit(rt, self.f_small, int(150 * self.scale)), self.f_small, DIM, anchor="ne")
                y += self.lh(self.f_body) + 3
            if s.limits_as_of and now - s.limits_as_of > 15 * 60:
                self.text(p, y, f"limits as of {fmt_age(now - s.limits_as_of)}", self.f_tiny, FAINT)
                y += self.lh(self.f_tiny)
        else:
            note = s.limits_note or "No plan limits reported"
            self.text(p, y, self.fit(note, self.f_small, inner), self.f_small, FAINT)
            y += self.lh(self.f_small)
        return y

    def draw_full(self, s: Snapshot) -> tuple:
        now = time.time()
        p, inner = self.pad, self.width - 2 * self.pad
        y = p
        age = now - s.updated_at
        live = age < 180
        dot = level_color(s.pressure) if live else FAINT
        r = max(3, int(4 * self.scale))
        cy = y + self.lh(self.f_head) // 2
        self.canvas.create_oval(p, cy - r, p + 2 * r, cy + r, fill=dot, outline="")
        src = f"{s.source_label}" + (f" · {s.provider}" if s.provider and s.source == "hermes" else "")
        src_w = self.f_small.measure(src)
        self.text(p + inner, y + 2, src, self.f_small, SOURCE_COLORS.get(s.source, DIM), anchor="ne")
        self.text(p + 2 * r + 6, y, self.fit(s.model, self.f_head, inner - src_w - 2 * r - 16), self.f_head)
        y += self.lh(self.f_head) + 1
        meta = " · ".join(x for x in (s.title, s.surface, fmt_age(age)) if x)
        self.text(p, y, self.fit(meta, self.f_tiny, inner), self.f_tiny, FAINT)
        y += self.lh(self.f_tiny) + 6

        self.text(p, y + 2, "Context", self.f_body, DIM)
        pct_s = fmt_pct(s.fraction)
        self.text(p + inner, y + 2, pct_s, self.f_small, DIM, anchor="ne")
        approx = "≈" if s.context_estimated else ""
        amount = f"{fmt_tokens(s.context_used)} / {approx}{fmt_tokens(s.context_max)}"
        self.text(p + inner - self.f_small.measure(pct_s) - 8, y, amount, self.f_big, FG, anchor="ne")
        y += self.lh(self.f_big) + 4
        marker = (s.compact_at / s.context_max) if (s.compact_at and s.context_max) else None
        self.bar(p, y + 3, inner, max(5, int(6 * self.scale)), s.fraction, level_color(s.pressure), marker)
        y += max(5, int(6 * self.scale)) + 10
        if s.compact_at:
            left = max(0, s.compact_at - s.context_used)
            tilde = "≈" if s.compact_estimated else ""
            line = f"auto-compacts at {tilde}{fmt_tokens(s.compact_at)} · {fmt_tokens(left)} to go"
        else:
            line = f"{fmt_tokens(max(0, s.context_max - s.context_used))} left in the window"
        self.text(p, y, line, self.f_tiny, FAINT)
        y += self.lh(self.f_tiny) + 6
        self.canvas.create_line(p, y, p + inner, y, fill=BORDER)
        y += 7
        y = self._limits_rows(s, y, now)
        return self.width, y + p - 2

    def _compact_line(self, s: Snapshot, now: float) -> str:
        parts = [f"{fmt_tokens(s.context_used)}/{fmt_tokens(s.context_max)}", fmt_pct(s.fraction)]
        lim = next((l for l in s.limits if l.used_percent is not None), None)
        if lim:
            rt = reset_text(lim.resets_at, now, short=True)
            parts.append(f"{lim.label} {lim.used_percent:.0f}%" + (f" {RESET_GLYPH} {rt}" if rt else ""))
        return "  ·  ".join(parts)

    def draw_compact(self, s: Snapshot) -> tuple:
        now = time.time()
        p = self.pad
        y = max(6, int(7 * self.scale))
        r = max(3, int(4 * self.scale))
        cy = y + self.lh(self.f_bodyb) // 2
        self.canvas.create_oval(p, cy - r, p + 2 * r, cy + r, fill=level_color(s.pressure), outline="")
        x = p + 2 * r + 7
        tag = s.source_label
        self.text(x, y, tag, self.f_small, SOURCE_COLORS.get(s.source, DIM))
        x += self.f_small.measure(tag) + 8
        line = self._compact_line(s, now)
        self.text(x, y, line, self.f_bodyb)
        x += self.f_bodyb.measure(line)
        return x + p, y + self.lh(self.f_bodyb) + max(6, int(7 * self.scale))

    def draw_all(self, rows: List[Snapshot]) -> tuple:
        now = time.time()
        p, inner = self.pad, self.width - 2 * self.pad
        y = p - 2
        for i, s in enumerate(rows):
            if i:
                y += 4
                self.canvas.create_line(p, y, p + inner, y, fill=BORDER)
                y += 6
            age = now - s.updated_at
            head = s.source_label
            self.text(p, y, head, self.f_bodyb, SOURCE_COLORS.get(s.source, FG))
            hx = p + self.f_bodyb.measure(head) + 8
            agetxt = fmt_age(age)
            self.text(p + inner, y + 1, agetxt, self.f_tiny, FAINT, anchor="ne")
            room = inner - (hx - p) - self.f_tiny.measure(agetxt) - 10
            self.text(hx, y + 1, self.fit(f"{s.model} · {s.title or s.surface}", self.f_small, room), self.f_small, DIM)
            y += self.lh(self.f_bodyb) + 3
            bw = int(90 * self.scale)
            bh = max(4, int(5 * self.scale))
            marker = (s.compact_at / s.context_max) if (s.compact_at and s.context_max) else None
            self.bar(p, y + self.lh(self.f_small) // 2 - bh // 2, bw, bh, s.fraction, level_color(s.pressure), marker)
            approx = "≈" if s.context_estimated else ""
            ctx_txt = f"{fmt_tokens(s.context_used)}/{approx}{fmt_tokens(s.context_max)} {fmt_pct(s.fraction)}"
            ctx_x = p + bw + 8
            self.text(ctx_x, y, ctx_txt, self.f_small, FG)
            lim = next((l for l in s.limits if l.used_percent is not None), None)
            if lim:
                rt = reset_text(lim.resets_at, now, short=True)
                txt = f"{lim.label} {lim.used_percent:.0f}%" + (f" {RESET_GLYPH} {rt}" if rt else "")
                free = (p + inner) - (ctx_x + self.f_small.measure(ctx_txt)) - 12
                if self.f_small.measure(txt) > free:  # not enough room: give the limit its own line
                    y += self.lh(self.f_small) + 1
                self.text(p + inner, y, txt, self.f_small, DIM, anchor="ne")
            y += self.lh(self.f_small) + 2
        return self.width, y + p - 2

    # ------------------------------------------------------------------ main loop

    def run(self) -> None:
        self.snaps = collect_all(self.cfg, self.errors)
        self.root.after(0, self.tick)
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
