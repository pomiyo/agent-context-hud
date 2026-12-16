"""A pixel-art cheerleader that lives on a small stage under the HUD and reacts to your numbers.

Moods: cheer (normal), nervous (context or a limit getting full), panic (about to auto-compact or
hit a limit), celebrate (a limit reset or the context was compacted), nap (no activity for a while).

The sprite is drawn in code (no image files): each pose is composed from parts on a small pixel
grid, given an automatic 1px outline, turned into a Tk PhotoImage and scaled up by an integer
factor, so it stays crisp on every OS. Pom-poms and uniform use the active tool's colour.
"""

from __future__ import annotations

import math
import random
import time
import tkinter as tk
from typing import Dict, List, Optional, Tuple

from agent_context_hud.model import Snapshot, fmt_age, fmt_tokens

GW, GH = 28, 29  # sprite grid in art pixels

SKIN, SKIN_SH = "#ffd2ad", "#eba57f"
HAIR, HAIR_HI = "#8b4a2b", "#bd7042"
WHITE, WHITE_SH = "#f7f7fa", "#d3d6df"
OUTLINE = "#1b1220"
MOUTH, TONGUE, BLUSH = "#7a1f33", "#ff7d8f", "#ff9db0"
SWEAT = "#7cc8ff"


def _mix(c: str, other: str, t: float) -> str:
    a = [int(c[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(other[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))


class _Grid:
    def __init__(self) -> None:
        self.px: Dict[Tuple[int, int], str] = {}

    def put(self, x: int, y: int, c: str) -> None:
        if 0 <= x < GW and 0 <= y < GH:
            self.px[(x, y)] = c

    def rect(self, x1: int, y1: int, x2: int, y2: int, c: str) -> None:
        for y in range(y1, y2 + 1):
            for x in range(x1, x2 + 1):
                self.put(x, y, c)

    def line(self, x0: int, y0: int, x1: int, y1: int, c: str) -> None:
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
        err = dx + dy
        while True:
            self.put(x0, y0, c)
            if x0 == x1 and y0 == y1:
                return
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def pom(self, cx: int, cy: int, base: str, light: str, dark: str) -> None:
        """A round 5x5 pom-pom, two-tone (colour + white strands) so it never melts into the skirt."""
        for dy, (a, b) in zip(range(-2, 3), ((-1, 1), (-2, 2), (-2, 2), (-2, 2), (-1, 1))):
            for dx in range(a, b + 1):
                self.put(cx + dx, cy + dy, light if (dx + dy) % 2 else WHITE)
        for x, y in ((0, 0), (-1, 1), (1, -1), (2, 1), (-2, -1)):
            self.put(cx + x, cy + y, base)
        for x, y in ((0, -3), (-3, 0), (3, 0), (0, 3)):  # fluffy tips
            self.put(cx + x, cy + y, light)

    def outline(self) -> None:
        filled = set(self.px)
        for (x, y) in list(filled):
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if (nx, ny) not in filled:
                    self.put(nx, ny, OUTLINE)


# ----------------------------------------------------------------------------- poses

POSES = {
    #            arms      legs     face       swing
    "c_down":   ("down",  "stand", "happy",   0),
    "c_v":      ("v",     "stand", "excited", 1),
    "c_jump":   ("up",    "tuck",  "excited", 1),
    "c_kick":   ("diag",  "kick",  "excited", 0),
    "c_t":      ("t",     "stand", "happy",   1),
    "n_chest":  ("clutch", "stand", "worried", 0),
    "n_chest2": ("clutch", "stand", "worried", 1),
    "p_v":      ("v",      "stand", "panic",   1),
    "p_t":      ("cheeks", "stand", "panic",   0),
    "p_up":     ("up",     "tuck",  "panic",   1),
    "z_1":      ("lap",   "sit",   "sleep",   0),
    "z_2":      ("lap",   "sit",   "sleep2",  0),
}

# mood -> frames of (pose, dx, dy, ms); dx/dy in art pixels
MOODS = {
    "cheer": [("c_down", 0, 0, 280), ("c_v", 0, 0, 220), ("c_jump", 0, -3, 200), ("c_v", 0, 0, 220),
              ("c_kick", 0, 0, 260), ("c_t", 0, 0, 220), ("c_down", 0, 0, 320)],
    "nervous": [("n_chest", 0, 0, 420), ("n_chest2", 0, 1, 420)],
    "panic": [("p_v", -1, 0, 110), ("p_t", 1, 0, 110), ("p_up", -1, -1, 110), ("p_t", 1, 0, 110)],
    "celebrate": [("c_jump", 0, -4, 170), ("c_v", 0, 0, 150), ("c_jump", 0, -4, 170), ("c_kick", 0, 0, 170)],
    "nap": [("z_1", 0, 0, 1000), ("z_2", 0, 0, 1000)],
}

ARMS = {  # hand point, pom centre (left, right); shoulders at (10,16) and (16,16)
    "down": (((9, 20), (8, 21)), ((17, 20), (18, 21))),
    "up": (((8, 9), (7, 6)), ((18, 9), (19, 6))),
    "v": (((6, 11), (5, 9)), ((20, 11), (21, 9))),
    "t": (((5, 16), (4, 16)), ((21, 16), (22, 16))),
    "diag": (((6, 11), (5, 9)), ((19, 20), (20, 21))),
    "clutch": (((8, 22), (7, 24)), ((18, 22), (19, 24))),  # poms drooping by her knees
    "cheeks": (((9, 12), (7, 11)), ((17, 12), (19, 11))),   # hands on cheeks, Home Alone style
}


def _draw_pose(pose: str, brand: str) -> _Grid:
    arms, legs, face, swing = POSES[pose]
    base, dark, light = brand, _mix(brand, "#000000", 0.28), _mix(brand, "#ffffff", 0.45)
    g = _Grid()
    sit = legs == "sit"
    oy = 4 if sit else 0  # sitting lowers the upper body

    # ponytail (behind the head), two pixels thick
    tail = [(17, 5), (18, 5), (18, 6), (19, 6), (18, 7), (19, 7), (19, 8), (20, 8), (19, 9), (20, 9), (20, 10)] \
        if swing == 0 else \
        [(17, 5), (18, 5), (18, 6), (19, 6), (19, 7), (20, 6), (20, 7), (21, 7), (21, 8), (22, 8), (22, 9)]
    for x, y in tail:
        g.put(x, y + oy, HAIR)
    for x, y in tail[2:4]:
        g.put(x, y + oy, HAIR_HI)

    # head
    g.rect(10, 7 + oy, 16, 12 + oy, SKIN)
    g.rect(11, 13 + oy, 15, 13 + oy, SKIN)
    g.rect(11, 4 + oy, 15, 4 + oy, HAIR)
    g.rect(10, 5 + oy, 16, 7 + oy, HAIR)
    g.rect(9, 6 + oy, 9, 10 + oy, HAIR)
    g.rect(17, 6 + oy, 17, 9 + oy, HAIR)
    for x, y in ((12, 5), (13, 5), (11, 6)):
        g.put(x, y + oy, HAIR_HI)
    for x in (12, 15):  # bangs
        g.put(x, 8 + oy, HAIR)
    for x, y in ((15, 3), (16, 3), (17, 3), (16, 4)):  # bow
        g.put(x, y + oy, base)
    g.put(16, 3 + oy, light)

    # face
    y = oy
    if face in ("sleep", "sleep2"):
        for x in (10, 11, 15, 16):
            g.put(x, 10 + y, OUTLINE)
        g.put(13, 12 + y, MOUTH if face == "sleep" else SKIN_SH)
    else:
        for x in (11, 15):
            g.put(x, 9 + y, OUTLINE)
            g.put(x, 10 + y, OUTLINE)
        if face == "worried":
            g.put(10, 8 + y, OUTLINE)
            g.put(16, 8 + y, OUTLINE)
        g.put(10, 11 + y, BLUSH)
        g.put(16, 11 + y, BLUSH)
        if face == "happy":
            g.put(12, 11 + y, MOUTH)
            g.put(13, 12 + y, MOUTH)
            g.put(14, 11 + y, MOUTH)
        elif face == "excited":
            g.rect(12, 11 + y, 14, 11 + y, MOUTH)
            g.put(13, 12 + y, TONGUE)
        elif face == "worried":
            g.put(12, 12 + y, MOUTH)
            g.put(13, 11 + y, MOUTH)
            g.put(14, 12 + y, MOUTH)
        elif face == "panic":
            g.put(11, 9 + y, SKIN)  # tiny shocked pupils
            g.put(15, 9 + y, SKIN)
            g.rect(12, 11 + y, 14, 12 + y, MOUTH)
            g.put(13, 12 + y, TONGUE)

    # body: team-colour top with white V trim, white waistband, pleated skirt with a white hem
    g.put(13, 14 + oy, SKIN_SH)
    g.rect(11, 15 + oy, 15, 17 + oy, base)
    g.rect(15, 15 + oy, 15, 17 + oy, dark)
    for x, y in ((12, 15), (14, 15), (13, 16)):
        g.put(x, y + oy, WHITE)
    g.rect(11, 18 + oy, 15, 18 + oy, WHITE)
    if sit:  # skirt spread on the floor, legs forward
        g.rect(9, 23, 17, 23, base)
        g.rect(8, 24, 18, 24, base)
        for x in range(8, 19):
            g.put(x, 25, WHITE if x % 2 else dark)
        g.rect(17, 26, 21, 26, SKIN)
        g.rect(17, 27, 20, 27, SKIN)
        g.rect(22, 25, 23, 27, WHITE)
        g.pom(3, 25, base, light, dark)
    else:
        g.rect(10, 19, 16, 19, base)
        for x in range(9, 18):
            g.put(x, 20, base if x % 2 else dark)
        g.rect(9, 21, 17, 21, WHITE)
        if legs == "stand":
            for x in (12, 14):
                g.rect(x, 22, x, 24, SKIN)
                g.put(x, 25, WHITE)
            g.rect(11, 26, 12, 26, WHITE)
            g.rect(14, 26, 15, 26, WHITE)
        elif legs == "tuck":
            for x, y in ((12, 22), (11, 23), (11, 24), (14, 22), (15, 23), (15, 24)):
                g.put(x, y, SKIN)
            g.rect(10, 25, 11, 25, WHITE)
            g.rect(15, 25, 16, 25, WHITE)
        elif legs == "kick":
            g.rect(12, 22, 12, 24, SKIN)
            g.put(12, 25, WHITE)
            g.rect(11, 26, 12, 26, WHITE)
            g.line(14, 22, 18, 19, SKIN)
            g.rect(19, 18, 20, 19, WHITE)

    # arms + pom-poms (in front)
    if arms == "lap":
        g.line(10, 16 + oy, 11, 19 + oy, SKIN)
        g.line(16, 16 + oy, 15, 19 + oy, SKIN)
    else:
        (lh, lp), (rh, rp) = ARMS[arms]
        g.line(10, 16, lh[0], lh[1], SKIN)
        g.line(16, 16, rh[0], rh[1], SKIN)
        g.pom(lp[0], lp[1], base, light, dark)
        g.pom(rp[0], rp[1], base, light, dark)
    g.outline()
    return g


# ----------------------------------------------------------------------------- the stage


class Cheerleader:
    def __init__(self, root: tk.Misc, pixel: int, mini: bool = False) -> None:
        self.root = root
        self.ps = max(1, int(pixel))
        self.mini = mini  # the one-line view: sprite only, no shadow or effects
        self.images: Dict[Tuple[str, str], tk.PhotoImage] = {}
        self.mood = "cheer"
        self.message = ""
        self.brand = "#7aa7ff"
        self.frame = 0
        self.celebrate_until = 0.0
        self.celebrate_reason = ""
        self._seen_used: Dict[str, int] = {}
        self._seen_limits: Dict[Tuple[str, str], float] = {}
        self.box: Optional[Tuple[float, float, float, float]] = None  # stage x1, y1, x2, y2 on the canvas
        self.particles: List[list] = []
        self._next_ms = 200

    @property
    def size(self) -> Tuple[int, int]:
        return GW * self.ps, GH * self.ps

    def image(self, pose: str) -> tk.PhotoImage:
        key = (pose, self.brand)
        img = self.images.get(key)
        if img is None:
            g = _draw_pose(pose, self.brand)
            raw = tk.PhotoImage(master=self.root, width=GW, height=GH)
            for (x, y), c in g.px.items():
                raw.put(c, to=(x, y, x + 1, y + 1))
            img = raw.zoom(self.ps, self.ps) if self.ps > 1 else raw
            self.images[key] = img
        return img

    # --------------------------------------------------------------- reacting to the numbers

    def observe(self, snaps: List[Snapshot], now: float) -> None:
        """Spot good news between readings: a limit that reset, a context that got compacted."""
        for s in snaps:
            prev = self._seen_used.get(s.key)
            if prev and s.context_max and prev > 0.25 * s.context_max and s.context_used < prev * 0.6:
                self._celebrate("Compacted! Room to breathe!", now)
            self._seen_used[s.key] = s.context_used
            for lim in s.limits:
                if lim.used_percent is None:
                    continue
                k = (s.source, lim.label)
                before = self._seen_limits.get(k)
                if before is not None and before - lim.used_percent >= 10:
                    self._celebrate(f"{lim.label} limit reset! Fresh start!", now)
                self._seen_limits[k] = lim.used_percent

    def _celebrate(self, reason: str, now: float) -> None:
        self.celebrate_until = now + 8
        self.celebrate_reason = reason

    def update(self, s: Optional[Snapshot], now: float, brand: str) -> None:
        if brand != self.brand:
            self.brand = brand
        mood, msg = self._mood(s, now)
        if mood != self.mood:
            self.mood, self.frame = mood, 0
            self.particles = []
        self.message = msg

    def _mood(self, s: Optional[Snapshot], now: float) -> Tuple[str, str]:
        if s is None:
            return "nap", "Zzz… waiting for an agent"
        if now < self.celebrate_until:
            return "celebrate", self.celebrate_reason
        idle = now - s.updated_at
        if idle > 600:
            return "nap", f"Zzz… idle for {fmt_age(idle).replace(' ago', '')}"
        tick = int(now / 8)
        ceiling = s.compact_at or s.context_max
        left = max(0, ceiling - s.context_used) if ceiling else 0
        pct = round(s.fraction * 100)
        worst = max((lim for lim in s.limits if lim.used_percent is not None),
                    key=lambda lim: lim.used_percent or 0, default=None)
        lim_frac = (worst.used_percent or 0) / 100 if worst else 0.0
        where = "auto-compact" if s.compact_at else "the limit"
        if s.pressure >= 0.9:
            return "panic", ["Auto-compact any moment!", f"Only {fmt_tokens(left)} to {where}!"][tick % 2]
        if lim_frac >= 0.95 and worst:
            return "panic", f"{worst.label} limit at {worst.used_percent:.0f}%! Pace yourself!"
        if s.pressure >= 0.7:
            return "nervous", [f"Getting full… {fmt_tokens(left)} to {where}",
                               "Maybe wrap up this task soon?"][tick % 2]
        if lim_frac >= 0.8 and worst:
            return "nervous", f"{worst.label} limit at {worst.used_percent:.0f}%. Easy does it!"
        if s.fraction < 0.25:
            lines = [f"Only {pct}% used. Tons of room!", "Go, team! Let's build!", "You've got this!"]
        elif s.fraction < 0.5:
            lines = [f"{pct}% used. Keep it going!", f"Go, team! {fmt_tokens(left)} to spare", "Looking great!"]
        else:
            lines = [f"Past halfway: {pct}%. Still cruising!", f"{fmt_tokens(left)} left. Stay focused!",
                     "Ship it! Ship it!"]
        return "cheer", lines[tick % len(lines)]

    # --------------------------------------------------------------- animation

    def step(self) -> int:
        """Advance one frame; returns the delay in ms until the next one."""
        frames = MOODS[self.mood]
        self.frame = (self.frame + 1) % len(frames)
        self._spawn()
        self._move()
        return frames[self.frame][3]

    def _spawn(self) -> None:
        if not self.box or self.mini:
            return
        x1, y1, x2, y2 = self.box
        sw, sh = self.size
        hx, hy = x1 + sw * 0.5, y2 - sh * 0.62  # around her head
        r = random.random
        if self.mood == "celebrate":
            for _ in range(4):
                self.particles.append(["confetti", x1 + r() * (x2 - x1), y1 - 2, (r() - 0.5) * 2, 1.5 + r() * 2,
                                       random.choice(("#ff5d8f", "#ffd23f", "#7aa7ff", "#5edb9c", "#b794f6")), 0])
        elif self.mood == "nap" and self.frame == 0:
            self.particles.append(["z", hx + sw * 0.22, hy, 1.2, -3.0, OUTLINE, 0])
        elif self.mood == "nervous" and self.frame == 0 and not any(p[0] == "sweat" for p in self.particles):
            self.particles.append(["sweat", hx + sw * 0.18, hy - sh * 0.1, 0, 0.8, SWEAT, 0])
        elif self.mood == "panic" and self.frame % 2 == 0:
            self.particles.append(["bang", hx + (r() - 0.5) * sw, hy - sh * 0.3, 0, -1.5, "#ff5d5d", 0])
        elif self.mood == "cheer" and self.frame in (1, 2, 5) and r() < 0.6:
            self.particles.append(["spark", x1 + r() * sw * 1.1, y1 + r() * sh * 0.5, 0, -0.3,
                                   _mix(self.brand, "#ffffff", 0.5), 0])

    def _move(self) -> None:
        if not self.box:
            return
        _x1, y1, _x2, y2 = self.box
        keep = []
        for p in self.particles:
            kind = p[0]
            p[6] += 1
            p[1] += p[3]
            p[2] += p[4]
            if kind == "confetti":
                p[4] += 0.25
            life = {"confetti": 40, "z": 5, "sweat": 6, "bang": 4, "spark": 3}[kind]
            if p[6] <= life and y1 - 6 <= p[2] <= y2 + 2:
                keep.append(p)
        self.particles = keep[-60:]

    def draw(self, c: tk.Canvas, scale: float, font) -> None:
        """(Re)draw the animated parts: shadow, sprite and particles."""
        c.delete("cheer")
        if not self.box:
            return
        x1, y1, x2, y2 = self.box
        frames = MOODS[self.mood]
        pose, dx, dy, _ms = frames[self.frame % len(frames)]
        sw, sh = self.size
        sx = x1 + dx * self.ps
        sy = y2 - sh + dy * self.ps
        if self.mini:
            c.create_image(sx, sy, image=self.image(pose), anchor="nw", tags="cheer")
            return
        lift = max(0, -dy)
        shadow_w = sw * (0.5 - 0.05 * lift)
        cx = x1 + sw / 2
        c.create_oval(cx - shadow_w / 2, y2 - 3 * scale, cx + shadow_w / 2, y2 + 1.5 * scale,
                      fill="#0e0f13", outline="", tags="cheer")
        c.create_image(sx, sy, image=self.image(pose), anchor="nw", tags="cheer")
        for kind, px, py, _vx, _vy, col, age in self.particles:
            if kind == "confetti":
                s = 2 * scale
                c.create_rectangle(px, py, px + s, py + s * (1 + age % 2), fill=col, outline="", tags="cheer")
            elif kind == "z":
                c.create_text(px, py, text="z" if age < 3 else "Z", fill="#8d93a3", font=font, tags="cheer")
            elif kind == "sweat":
                s = 2.5 * scale
                c.create_oval(px - s, py - s, px + s, py + s * 1.6, fill=col, outline="", tags="cheer")
            elif kind == "bang":
                c.create_text(px, py, text="!", fill=col, font=font, tags="cheer")
            elif kind == "spark":
                s = (3 - age) * scale * 1.3
                c.create_line(px - s, py, px + s, py, fill=col, width=max(1, scale), tags="cheer")
                c.create_line(px, py - s, px, py + s, fill=col, width=max(1, scale), tags="cheer")


def preview_sheet(path: str, brand: str = "#e8916b", pixel: int = 4) -> None:
    """Write every pose side by side to a PNG (for checking the art)."""
    root = tk.Tk()
    root.withdraw()
    poses = list(POSES)
    sheet = tk.PhotoImage(master=root, width=len(poses) * (GW + 2) * pixel, height=(GH + 2) * pixel)
    sheet.put("#16171c", to=(0, 0, len(poses) * (GW + 2) * pixel, (GH + 2) * pixel))
    for i, pose in enumerate(poses):
        g = _draw_pose(pose, brand)
        ox = i * (GW + 2) * pixel + pixel
        for (x, y), col in g.px.items():
            sheet.put(col, to=(ox + x * pixel, pixel + y * pixel, ox + (x + 1) * pixel, pixel + (y + 1) * pixel))
    sheet.write(path, format="png")
    root.destroy()
