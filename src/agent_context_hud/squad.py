"""The Overclock Crew: four original pixel-art heroes (Bossing, Liam, Pete and Diane) who live on a
small stage under the HUD and react to your numbers.

  Bossing  the boss (that's the user): slick quiff, gold-rimmed shades, navy suit, emerald tie,
           gold watch; level-up arrows; stays cool when everyone else panics
  Liam     Japanese lightning rider: black spiky hair with pink-dyed tips, goggles, yellow bolt
           hoodie, glowing hoverboard; sparks
  Pete     frost: rainbow hair under a beanie, shades, ice-blue puffer, orange scarf; snowflakes
  Diane    fireworks: long lilac hair with a gold star clip, magenta bomber, gold gauntlets; bursts

Moods: cheer (one hero at a time, taking turns), nervous (Pete keeps it chill), panic (the whole
crew), celebrate (whole crew, fireworks + snow + lightning), nap (all asleep).

Sprites are drawn in code (no image files): each pose is composed from parts on a small pixel
grid, given an automatic 1px outline, turned into a Tk PhotoImage and scaled by an integer factor
so they stay crisp on every OS.
"""

from __future__ import annotations

import math
import random
import tkinter as tk
from typing import Dict, List, Optional, Tuple

from agent_context_hud.model import Snapshot, fmt_age, fmt_tokens

GW, GH = 28, 30
OUTLINE = "#15111c"
WHITE = "#f7f7fa"
MOUTH, TONGUE, BLUSH = "#7a1f33", "#ff7d8f", "#ff9db0"
SWEAT = "#7cc8ff"

HEROES: Dict[str, dict] = {
    "liam": {
        "name": "Liam", "accent": "#ffd23f", "skin": "#f6d5b5", "skin_sh": "#dfb18e",
        "hair": "#1c1b26", "hair_hi": "#3d3a52", "hair_tip": "#ff6fb8", "band": "#2a2f45", "lens": "#ffd23f",
        "top": "#ffd23f", "top_sh": "#d99f12", "mark": "#2a2f45", "pants": "#2f3a66", "shoe": WHITE,
        "hand": "#f6d5b5", "board": "#3b4263", "glow": ("#4df3ff", "#1aa9c4"), "wide": False,
    },
    "pete": {
        "name": "Pete", "accent": "#8fd3ff", "skin": "#b9774d", "skin_sh": "#98603c",
        "beanie": "#2d3f86", "beanie_hi": "#4d68c9", "shades": "#14161f", "glint": "#8fd3ff",
        "rainbow": ("#ff5a5f", "#ff9f1c", "#ffe14d", "#4fd67a", "#4da6ff", "#9b6bff"),
        "top": "#8fd3ff", "top_sh": "#58a6df", "quilt": "#dff3ff", "scarf": "#ff8a3d", "scarf_sh": "#d6672a",
        "pants": "#33415e", "shoe": "#5b6478", "hand": "#b9774d", "wide": True,
    },
    "diane": {
        "name": "Diane", "accent": "#ff5fae", "skin": "#f0c39a", "skin_sh": "#d9a079",
        "hair": "#bfa2ff", "hair_hi": "#ece4ff", "hair_sh": "#8c6ce0", "iris": "#7a4ee6", "lips": "#ff4f8b",
        "top": "#ff4fa3", "top_sh": "#cc2f7f", "gold": "#ffc23d",
        "pants": "#24202e", "stripe": "#ff4fa3", "shoe": WHITE, "hand": "#ffb224", "hand_hi": "#ffe08a",
        "wide": False,
    },
    "bossing": {  # the boss (the user): slick quiff, gold-rimmed shades, navy suit, emerald tie
        "name": "Bossing", "accent": "#4fe0a8", "skin": "#e9b38c", "skin_sh": "#c98f68",
        "hair": "#191b22", "hair_hi": "#525a73", "shades": "#0d0f14", "glint": "#ffffff", "rim": "#ffc23d",
        "top": "#2b3550", "top_sh": "#1c2338", "lapel": "#3b4769", "tie": "#2fcf8f", "tie_dk": "#1b9a68",
        "pants": "#2b3550", "shoe": "#3a2418", "hand": "#e9b38c", "gold": "#ffc23d", "wide": False,
    },
}
ROTATION = ("bossing", "liam", "diane", "pete")
HERO_KEYS = ("bossing", "liam", "pete", "diane")
DEFAULT_NAMES = {**{k: HEROES[k]["name"] for k in HERO_KEYS}, "crew": "The crew"}
MAX_NAME = 14  # keeps the speech bubble's name line on one line


def clean_name(value: object) -> str:
    """A display name: printable, single-line, trimmed, at most MAX_NAME characters ('' = default).
    Over-long names are cut at a word break when there is one ('Kenji the Great…' → 'Kenji the')."""
    text = " ".join(str(value or "").split())
    text = "".join(ch for ch in text if ch.isprintable())
    if len(text) > MAX_NAME:
        cut = text[:MAX_NAME + 1]
        space = cut.rfind(" ")
        text = cut[:space] if space >= MAX_NAME // 2 else text[:MAX_NAME]
    return text.strip()


def hero_names(custom: object = None) -> Dict[str, str]:
    """Default names with the user's renames (config 'hero_names') laid over them."""
    names = dict(DEFAULT_NAMES)
    if isinstance(custom, dict):
        for key, value in custom.items():
            key = str(key).lower()
            if key in names and clean_name(value):
                names[key] = clean_name(value)
    return names


def find_hero(token: str, custom: object = None) -> Optional[str]:
    """Match a hero by key ('liam'), default name or current name, case-insensitively."""
    t = clean_name(token).lower()
    names = hero_names(custom)
    for key in DEFAULT_NAMES:
        if t in (key, DEFAULT_NAMES[key].lower(), names[key].lower()):
            return key
    return None

# frame = (arms, legs, face, swing, dy, fx)
CHEER = {
    "liam": [("down", "stand", "happy", 0, 0, None), ("point", "wide", "excited", 1, 0, "zap"),
             ("fist", "stand", "happy", 0, 0, "zap"), ("up", "tuck", "excited", 1, -3, None),
             ("v", "stand", "excited", 0, 0, "zap"), ("down", "stand", "happy", 1, 0, None)],
    "pete": [("down", "stand", "happy", 0, 0, None), ("point", "wide", "happy", 1, 0, "flake"),
             ("v", "stand", "excited", 0, 0, "flake"), ("fist", "stand", "happy", 1, 0, None),
             ("down", "stand", "happy", 0, 0, "flake")],
    "diane": [("down", "stand", "happy", 0, 0, None), ("up", "stand", "excited", 1, 0, "burst"),
              ("v", "tuck", "excited", 0, -3, None), ("fist", "wide", "happy", 1, 0, "burst"),
              ("point", "stand", "excited", 0, 0, "ember")],
    "bossing": [("cross", "stand", "happy", 0, 0, None), ("cross", "stand", "happy", 1, 0, None),
                ("shades", "stand", "happy", 0, 0, "glint"), ("thumb", "stand", "excited", 1, 0, "chev"),
                ("point", "wide", "happy", 0, 0, "chev"), ("cross", "stand", "happy", 1, 0, "glint")],
}
BOSS_COOL = [("cross", "stand", "happy", 0, 0, None), ("shades", "stand", "happy", 1, 0, "glint")]  # never panics
NERVOUS = [("droop", "stand", "worried", 0, 0, "sweat"), ("droop", "stand", "worried", 1, 1, None)]
PANIC = [("cheeks", "stand", "panic", 0, 0, "bang"), ("v", "stand", "panic", 1, -1, "power"),
         ("up", "tuck", "panic", 0, -2, None), ("cheeks", "stand", "panic", 1, 0, "bang")]
CELEBRATE = [("v", "tuck", "excited", 0, -4, "party"), ("up", "stand", "excited", 1, 0, None),
             ("v", "tuck", "excited", 1, -4, "party"), ("fist", "wide", "excited", 0, 0, "power")]
NAP = [("lap", "sit", "sleep", 0, 0, "z"), ("lap", "sit", "sleep2", 0, 0, None)]
TICK_MS = {"cheer": 240, "nervous": 420, "panic": 120, "celebrate": 170, "nap": 1000}

ARMS = {  # hand points (left, right) for standard shoulders at (10,16)/(16,16)
    "down": ((9, 20), (17, 20)),
    "fist": ((9, 20), (18, 8)),
    "up": ((8, 8), (18, 8)),
    "v": ((5, 10), (21, 10)),
    "point": ((9, 20), (23, 15)),
    "cheeks": ((9, 12), (17, 12)),
    "droop": ((10, 21), (16, 21)),
    "cross": ((15, 18), (11, 17)),   # folded arms (drawn specially; these are just effect anchors)
    "shades": ((9, 20), (17, 11)),   # right hand up at the shades
    "thumb": ((9, 20), (20, 14)),    # thumbs up
}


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
        for y in range(min(y1, y2), max(y1, y2) + 1):
            for x in range(min(x1, x2), max(x1, x2) + 1):
                self.put(x, y, c)

    def line(self, x0: int, y0: int, x1: int, y1: int, c: str, thick: int = 1) -> None:
        dx, dy = abs(x1 - x0), -abs(y1 - y0)
        sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
        err = dx + dy
        while True:
            self.put(x0, y0, c)
            if thick > 1:
                self.put(x0 + (1 if dx < -dy else 0), y0 + (0 if dx < -dy else 1), c)
            if x0 == x1 and y0 == y1:
                return
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def outline(self) -> None:
        filled = set(self.px)
        for (x, y) in list(filled):
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if (nx, ny) not in filled:
                    self.put(nx, ny, OUTLINE)


# ----------------------------------------------------------------------------- drawing a hero


def _head(g: _Grid, hk: str, h: dict, face: str, oy: int) -> None:
    skin = h["skin"]
    if hk == "diane":  # long hair flowing down behind her shoulders
        hair, sh = h["hair"], h["hair_sh"]
        g.rect(9, 7 + oy, 9, 19 + oy, hair)
        g.rect(17, 7 + oy, 17, 19 + oy, hair)
        g.rect(8, 9 + oy, 8, 18 + oy, sh)
        g.rect(18, 9 + oy, 18, 18 + oy, sh)
        g.rect(10, 13 + oy, 10, 17 + oy, hair)  # a few strands over the shoulders
        g.rect(16, 13 + oy, 16, 17 + oy, hair)
        g.put(8, 19 + oy, hair)  # curled tips
        g.put(18, 19 + oy, hair)
        g.put(10, 18 + oy, sh)
        g.put(16, 18 + oy, sh)
        for y in range(8, 13):  # shine
            g.put(9, y + oy, h["hair_hi"])
        g.rect(17, 9 + oy, 17, 10 + oy, h["hair_hi"])
    g.rect(10, 7 + oy, 16, 12 + oy, skin)
    g.rect(11, 13 + oy, 15, 13 + oy, skin)
    if hk == "liam":
        hair = h["hair"]
        g.rect(10, 5 + oy, 16, 6 + oy, hair)
        g.rect(9, 6 + oy, 9, 9 + oy, hair)
        g.rect(17, 6 + oy, 17, 9 + oy, hair)
        for x, y in ((9, 4), (10, 3), (11, 4), (12, 2), (12, 3), (12, 4), (13, 3), (13, 4), (14, 1),
                     (14, 2), (14, 3), (14, 4), (15, 4), (16, 2), (16, 3), (16, 4), (17, 4), (17, 5), (18, 3)):
            g.put(x, y + oy, hair)
        for x, y in ((11, 5), (13, 4), (15, 3)):  # gloss
            g.put(x, y + oy, h["hair_hi"])
        for x, y in ((10, 3), (12, 2), (14, 1), (14, 2), (16, 2), (18, 3)):  # pink-dyed tips
            g.put(x, y + oy, h["hair_tip"])
        g.rect(9, 7 + oy, 17, 7 + oy, h["band"])  # goggles pushed up on the forehead
        g.rect(10, 7 + oy, 11, 7 + oy, h["lens"])
        g.rect(15, 7 + oy, 16, 7 + oy, h["lens"])
    elif hk == "pete":
        g.rect(12, 0 + oy, 14, 1 + oy, WHITE)  # pom
        g.rect(10, 2 + oy, 16, 5 + oy, h["beanie"])
        g.rect(9, 4 + oy, 17, 6 + oy, h["beanie"])
        for x in range(10, 17, 2):
            g.put(x, 3 + oy, h["beanie_hi"])
        g.rect(9, 7 + oy, 17, 7 + oy, h["beanie_hi"])  # folded brim
        rainbow = h["rainbow"]
        for x in range(10, 17):  # rainbow bangs under the brim
            g.put(x, 8 + oy, rainbow[(x - 10) % len(rainbow)])
        for i, col in enumerate(rainbow[:5]):  # side locks flaring out, striped top to bottom
            for x in ((9, 17) if i < 1 else (8, 9, 17, 18)):
                g.put(x, 8 + i + oy, col)
    elif hk == "diane":
        hair = h["hair"]
        g.rect(11, 3 + oy, 15, 3 + oy, hair)  # soft volume on top
        g.rect(10, 4 + oy, 16, 6 + oy, hair)
        g.rect(9, 5 + oy, 17, 6 + oy, hair)
        for x, y in ((10, 7), (11, 7), (12, 7), (13, 7), (10, 8), (16, 7)):  # side-swept bangs
            g.put(x, y + oy, hair)
        for x, y in ((11, 4), (12, 4), (11, 5), (13, 5)):  # shine
            g.put(x, y + oy, h["hair_hi"])
        for x, y in ((16, 3), (15, 4), (16, 4), (17, 4), (16, 5)):  # gold star hair clip
            g.put(x, y + oy, h["gold"])
        g.put(16, 4 + oy, h["hand_hi"])
    elif hk == "bossing":  # slick quiff swept up and to the side, short faded sides
        hair, hi = h["hair"], h["hair_hi"]
        g.rect(10, 4 + oy, 16, 6 + oy, hair)
        g.rect(11, 3 + oy, 17, 3 + oy, hair)
        g.rect(13, 2 + oy, 17, 2 + oy, hair)
        g.put(18, 3 + oy, hair)
        g.rect(9, 5 + oy, 9, 8 + oy, hair)
        g.rect(17, 5 + oy, 17, 8 + oy, hair)
        g.put(10, 7 + oy, hair)
        g.put(16, 7 + oy, hair)
        for x, y in ((12, 3), (13, 3), (14, 2), (15, 2), (11, 4), (16, 3)):  # gloss
            g.put(x, y + oy, hi)

    # face
    y = oy
    shades = hk in ("pete", "bossing")
    if face in ("sleep", "sleep2"):
        if shades:
            g.rect(10, 9 + y, 16, 9 + y, h["shades"])
        else:
            for x in (10, 11, 15, 16):
                g.put(x, 10 + y, OUTLINE)
        g.put(13, 12 + y, MOUTH if face == "sleep" else h["skin_sh"])
        return
    if shades:
        g.rect(10, 9 + y, 12, 10 + y, h["shades"])
        g.rect(14, 9 + y, 16, 10 + y, h["shades"])
        g.put(13, 9 + y, h["shades"])
        g.put(10, 9 + y, h["glint"])
        g.put(14, 9 + y, h["glint"])
        if hk == "bossing":  # gold bridge and temple arms, a single sharp glint
            g.put(13, 9 + y, h["rim"])
            g.put(9, 9 + y, h["rim"])
            g.put(17, 9 + y, h["rim"])
            g.put(10, 9 + y, h["shades"])
            g.put(14, 9 + y, h["shades"])
            g.put(15, 9 + y, h["glint"])
    else:
        if hk == "diane":  # bigger eyes: lash line on top, violet iris with a sparkle
            for ex in (11, 14):
                g.put(ex, 9 + y, OUTLINE)
                g.put(ex + 1, 9 + y, OUTLINE)
                iris = WHITE if face == "panic" else h["iris"]
                g.put(ex, 10 + y, iris)
                g.put(ex + 1, 10 + y, iris)
            g.put(12, 10 + y, WHITE)
            g.put(15, 10 + y, WHITE)
        else:
            for x in (11, 15):
                g.put(x, 9 + y, OUTLINE)
                g.put(x, 10 + y, OUTLINE)
            if face == "panic":
                g.put(11, 9 + y, WHITE)
                g.put(15, 9 + y, WHITE)
        g.put(10, 11 + y, BLUSH)
        g.put(16, 11 + y, BLUSH)
    if face == "worried":
        brows = (11, 15) if hk == "diane" else (10, 16)
        g.put(brows[0], 8 + y, OUTLINE)
        g.put(brows[1], 8 + y, OUTLINE)
    lips = h.get("lips", MOUTH)
    if hk == "diane":
        y += 1  # her mouth sits a row lower, under the bigger eyes
    if face == "happy" and hk == "bossing":  # confident little smirk
        g.rect(13, 12 + y, 14, 12 + y, "#8a4a38")
        g.put(15, 11 + y, "#8a4a38")
    elif face == "happy":
        g.put(12, 11 + y, lips)
        g.put(13, 12 + y, lips)
        g.put(14, 11 + y, lips)
    elif face == "excited":
        g.rect(12, 11 + y, 14, 11 + y, MOUTH)
        g.put(13, 12 + y, TONGUE)
    elif face == "worried":
        g.put(12, 12 + y, lips)
        g.put(13, 11 + y, lips)
        g.put(14, 12 + y, lips)
    elif face == "panic":
        g.rect(12, 11 + y, 14, 12 + y, MOUTH)
        g.put(13, 12 + y, TONGUE)


def _torso(g: _Grid, hk: str, h: dict, oy: int) -> None:
    x1, x2 = (10, 16) if h["wide"] else (11, 15)
    g.rect(12, 14 + oy, 14, 14 + oy, h["skin_sh"])
    g.rect(x1, 15 + oy, x2, 18 + oy, h["top"])
    g.rect(x2, 15 + oy, x2, 18 + oy, h["top_sh"])
    if hk == "liam":
        for x in (10, 11, 15, 16):  # hood
            g.put(x, 14 + oy, h["top_sh"])
        for x, y in ((14, 15), (13, 16), (14, 16), (12, 17), (13, 17)):  # bolt
            g.put(x, y + oy, h["mark"])
        g.put(12, 18 + oy, h["top_sh"])
        g.put(14, 18 + oy, h["top_sh"])
    elif hk == "pete":
        g.rect(x1, 16 + oy, x2, 16 + oy, h["quilt"])
        g.rect(x1, 18 + oy, x2, 18 + oy, h["quilt"])
        g.rect(11, 14 + oy, 15, 14 + oy, h["scarf"])  # scarf + its tail
        g.rect(15, 15 + oy, 15, 17 + oy, h["scarf"])
        g.put(16, 17 + oy, h["scarf_sh"])
    elif hk == "diane":
        g.rect(13, 15 + oy, 13, 18 + oy, h["gold"])  # zip
        g.put(11, 15 + oy, h["gold"])
        g.put(15, 15 + oy, h["gold"])
        g.rect(11, 18 + oy, 15, 18 + oy, h["top_sh"])
    elif hk == "bossing":  # suit: white collar, lapels, emerald tie, pocket square
        for x in (12, 14):
            g.put(x, 14 + oy, WHITE)
            g.put(x, 15 + oy, WHITE)
            g.put(x, 16 + oy, h["lapel"])
        g.rect(13, 15 + oy, 13, 18 + oy, h["tie"])
        g.put(13, 15 + oy, h["tie_dk"])
        g.put(15, 16 + oy, WHITE)


def _legs(g: _Grid, hk: str, h: dict, legs: str, swing: int) -> None:
    pants, shoe = h["pants"], h["shoe"]
    if legs == "sit":
        g.rect(10, 23, 16, 24, pants)
        g.rect(16, 25, 21, 26, pants)
        g.rect(16, 27, 20, 27, pants)
        g.rect(22, 24, 23, 27, shoe)
        if hk == "liam":  # hoverboard parked beside him
            g.rect(2, 27, 8, 27, h["board"])
            g.put(3, 28, h["glow"][1])
            g.put(7, 28, h["glow"][1])
        return
    g.rect(11, 19, 15, 20, pants)
    if legs == "stand":
        g.rect(11, 21, 12, 24, pants)
        g.rect(14, 21, 15, 24, pants)
        g.rect(10, 25, 12, 25, shoe)
        g.rect(14, 25, 16, 25, shoe)
        feet = (10, 16, 25)
    elif legs == "wide":
        g.line(12, 21, 10, 24, pants, thick=2)
        g.line(14, 21, 16, 24, pants, thick=2)
        g.rect(8, 25, 10, 25, shoe)
        g.rect(16, 25, 18, 25, shoe)
        feet = (8, 18, 25)
    else:  # tuck (jumping)
        g.rect(11, 21, 12, 22, pants)
        g.rect(14, 21, 15, 22, pants)
        g.rect(10, 23, 11, 23, pants)
        g.rect(15, 23, 16, 23, pants)
        g.rect(9, 24, 11, 24, shoe)
        g.rect(15, 24, 17, 24, shoe)
        feet = (9, 17, 24)
    if hk == "diane":
        g.put(11, 21, h["stripe"])
        g.put(15, 21, h["stripe"])
    if hk == "liam":  # hoverboard under his feet
        fx1, fx2, fy = feet
        g.rect(fx1 - 2, fy + 1, fx2 + 2, fy + 1, h["board"])
        g.put(fx1 - 3, fy, h["board"])
        g.put(fx2 + 3, fy, h["board"])
        bright, dim = h["glow"]
        for x in range(fx1 - 1, fx2 + 2):
            g.put(x, fy + 2, bright if (x + swing) % 2 else dim)


def _arms(g: _Grid, hk: str, h: dict, arms: str, oy: int) -> None:
    sl, sr = ((9, 16), (17, 16)) if h["wide"] else ((10, 16), (16, 16))
    if arms == "lap":
        g.line(sl[0], sl[1] + oy, 11, 19 + oy, h["top"])
        g.line(sr[0], sr[1] + oy, 15, 19 + oy, h["top"])
        g.rect(12, 19 + oy, 14, 19 + oy, h["hand"])
        return
    if arms == "cross":  # arms folded across the chest
        top, sh = h["top"], h["top_sh"]
        g.rect(10, 15, 10, 18, top)
        g.rect(16, 15, 16, 18, top)
        g.rect(11, 17, 16, 17, top)
        g.rect(10, 18, 15, 18, sh)
        g.put(17, 17, h["hand"])
        g.put(9, 18, h["hand"])
        return
    (lx, ly), (rx, ry) = ARMS[arms]
    if h["wide"]:
        lx, rx = lx - 1, rx + 1
    g.line(sl[0], sl[1], lx, ly, h["top"], thick=2)
    g.line(sr[0], sr[1], rx, ry, h["top"], thick=2)
    for hx, hy, side in ((lx, ly, -1), (rx, ry, 1)):
        g.rect(hx, hy, hx + side, hy + 1, h["hand"])
        if hk == "diane":  # glowing gauntlets
            g.put(hx, hy, h["hand_hi"])
    if arms == "thumb":
        g.rect(rx, ry - 2, rx, ry - 1, h["hand"])
    if hk == "bossing":  # gold watch
        g.put(lx, ly - 1, h["gold"])


def draw_pose(hk: str, arms: str, legs: str, face: str, swing: int) -> _Grid:
    h = HEROES[hk]
    g = _Grid()
    oy = 4 if legs == "sit" else 0
    _legs(g, hk, h, legs, swing)
    _torso(g, hk, h, oy)
    _head(g, hk, h, face, oy)
    _arms(g, hk, h, arms, oy)
    g.outline()
    return g


def hand_point(hk: str, arms: str) -> Tuple[int, int]:
    """Right hand (art pixels) for effects."""
    if arms == "lap":
        return 14, 23
    rx, ry = ARMS[arms][1]
    return (rx + 1 if HEROES[hk]["wide"] else rx), ry


# ----------------------------------------------------------------------------- the stage


class Squad:
    def __init__(self, root: tk.Misc, pixel: int, mini: bool = False) -> None:
        self.root = root
        self.ps = max(1, int(pixel))
        self.mini = mini  # the one-line view: the lead hero only, no shadow or effects
        self.images: Dict[tuple, tk.PhotoImage] = {}
        self.mood = "cheer"
        self.lead = ROTATION[0]
        self.message = ""
        self.name = ""
        self.names = hero_names()
        self.accent = HEROES[self.lead]["accent"]
        self.frame = 0
        self.celebrate_until = 0.0
        self.celebrate_reason = ""
        self._seen_used: Dict[str, int] = {}
        self._seen_limits: Dict[Tuple[str, str], float] = {}
        self.box: Optional[Tuple[float, float, float, float]] = None
        self.particles: List[list] = []

    # --------------------------------------------------------------- who's on stage

    @property
    def actors(self) -> List[str]:
        if self.mini or self.mood in ("cheer", "nervous"):
            return [self.lead]
        return ["liam", "diane", "bossing", "pete"]

    def frames(self, hk: str) -> list:
        if self.mood == "panic" and hk == "bossing":
            return BOSS_COOL
        return {"cheer": CHEER[hk], "nervous": NERVOUS, "panic": PANIC, "celebrate": CELEBRATE,
                "nap": NAP}[self.mood]

    @property
    def spacing(self) -> int:
        return (15 if len(self.actors) <= 3 else 13) * self.ps

    @property
    def size(self) -> Tuple[int, int]:
        n = len(self.actors)
        return GW * self.ps + (n - 1) * self.spacing, GH * self.ps

    def image(self, hk: str, f: tuple) -> tk.PhotoImage:
        key = (hk,) + tuple(f[:4])
        img = self.images.get(key)
        if img is None:
            g = draw_pose(hk, *f[:4])
            raw = tk.PhotoImage(master=self.root, width=GW, height=GH)
            for (x, y), c in g.px.items():
                raw.put(c, to=(x, y, x + 1, y + 1))
            img = raw.zoom(self.ps, self.ps) if self.ps > 1 else raw
            self.images[key] = img
        return img

    # --------------------------------------------------------------- reacting to the numbers

    def observe(self, snaps: List[Snapshot], now: float) -> None:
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

    def update(self, s: Optional[Snapshot], now: float, _brand: str = "", names: object = None) -> None:
        self.names = hero_names(names)
        mood, msg = self._mood(s, now)
        lead = "pete" if mood == "nervous" else ROTATION[int(now / 20) % len(ROTATION)]
        if mood != self.mood or lead != self.lead:
            self.frame = 0
            self.particles = []
        self.mood, self.lead, self.message = mood, lead, msg
        crew = mood in ("panic", "celebrate", "nap") and not self.mini
        self.name = self.names["crew"] if crew else self.names[lead]
        self.accent = "#e9e9ee" if crew else HEROES[lead]["accent"]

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
        left = fmt_tokens(max(0, ceiling - s.context_used)) if ceiling else "?"
        pct = round(s.fraction * 100)
        worst = max((lim for lim in s.limits if lim.used_percent is not None),
                    key=lambda lim: lim.used_percent or 0, default=None)
        lim_frac = (worst.used_percent or 0) / 100 if worst else 0.0
        where = "auto-compact" if s.compact_at else "the limit"
        if s.pressure >= 0.9:
            return "panic", ["AUTO-COMPACT INCOMING!", f"Only {left} to {where}! Save your work!"][tick % 2]
        if lim_frac >= 0.95 and worst:
            return "panic", f"{worst.label} limit at {worst.used_percent:.0f}%! Pace yourself!"
        if s.pressure >= 0.7:
            return "nervous", [f"Stay chill… {left} to {where}.", "Maybe wrap up this task soon?"][tick % 2]
        if lim_frac >= 0.8 and worst:
            return "nervous", f"{worst.label} limit at {worst.used_percent:.0f}%. Easy does it."
        lead = ROTATION[int(now / 20) % len(ROTATION)]
        early = s.fraction < 0.5
        boss = self.names["bossing"]
        lines = {
            "liam": [f"Charged up! Only {pct}% used." if early else f"{pct}% used. Still full speed!",
                     f"Zap! {left} to spare.", f"Ikuzo! Full speed ahead, {boss}!"],
            "pete": [f"Smooth. {pct}% used." if early else f"Past halfway, {pct}%. Keep it cool.",
                     f"Ice cold. {left} left.", f"Relax, {boss}. We got this."],
            "diane": [f"Let's light it up! {pct}% used." if early else f"{pct}% used. Still on fire!",
                      f"{left} to spare. Boom!", f"Lighting it up for you, {boss}!"],
            "bossing": [f"Under control. Only {pct}% used." if early else f"{pct}% used. I call the shots.",
                        f"Smart move: {left} to spare.", "Boss mode: ON."],
        }[lead]
        return "cheer", lines[tick % len(lines)]

    # --------------------------------------------------------------- animation

    def step(self) -> int:
        self.frame += 1
        self._spawn()
        self._move()
        return TICK_MS[self.mood]

    def _actor_frame(self, i: int, hk: str) -> tuple:
        fr = self.frames(hk)
        return fr[(self.frame + i) % len(fr)]

    def _actor_origin(self, i: int) -> Tuple[float, float]:
        x1, _y1, _x2, y2 = self.box  # type: ignore[misc]
        return x1 + i * self.spacing, y2 - GH * self.ps

    def _spawn(self) -> None:
        if not self.box or self.mini:
            return
        r = random.random
        ps = self.ps
        for i, hk in enumerate(self.actors):
            f = self._actor_frame(i, hk)
            fx = f[5]
            if not fx:
                continue
            ox, oy = self._actor_origin(i)
            oy += f[4] * ps
            hx, hy = hand_point(hk, f[0])
            hx, hy = ox + (hx + 0.5) * ps, oy + (hy + 0.5) * ps
            head = (ox + 13.5 * ps, oy + 8 * ps)
            if fx in ("power", "party"):
                fx = {"liam": "zap", "pete": "flake", "diane": "burst", "bossing": "chev"}[hk]
                if self.mood == "celebrate":
                    for _ in range(2):
                        x1, y1, x2, _y2 = self.box
                        self.particles.append(["confetti", x1 + r() * (x2 - x1), y1, (r() - 0.5) * 2, 1.5 + r() * 2,
                                               random.choice(("#ff4fa3", "#ffc23d", "#4df3ff", "#5edb9c", "#ffffff")), 0])
            if fx == "zap":
                self.particles.append(["zap", hx, hy, (r() - 0.5) * 6, -4 - r() * 4, "#ffe36e", 0])
            elif fx == "flake":
                for _ in range(2):
                    self.particles.append(["flake", hx + (r() - 0.5) * 8 * ps, hy - r() * 6 * ps, (r() - 0.5) * 0.8,
                                           0.7 + r() * 0.5, "#e6f7ff", 0])
            elif fx == "burst":
                self.particles.append(["burst", hx + (r() - 0.5) * 6 * ps, hy - (4 + r() * 4) * ps, 0, 0,
                                       random.choice(("#ff4fa3", "#ffc23d", "#4df3ff", "#ffffff")), 0])
            elif fx == "ember":
                for _ in range(2):
                    self.particles.append(["ember", hx, hy, (r() - 0.5) * 1.5, -1 - r(), "#ff9a3d", 0])
            elif fx == "chev":  # level-up arrows
                self.particles.append(["chev", hx + (r() - 0.5) * 4 * ps, hy - 2 * ps, 0, -1.8,
                                       HEROES["bossing"]["accent"], 0])
            elif fx == "glint":  # a flash off the shades
                self.particles.append(["glint", ox + 15.5 * ps, oy + 9 * ps, 0, 0, "#ffffff", 0])
            elif fx == "sweat" and not any(p[0] == "sweat" for p in self.particles):
                self.particles.append(["sweat", head[0] + 4 * ps, head[1] - 1 * ps, 0, 0.8, SWEAT, 0])
            elif fx == "bang":
                self.particles.append(["bang", head[0] + (r() - 0.5) * 10 * ps, head[1] - 7 * ps, 0, -1.2, "#ff5d5d", 0])
            elif fx == "z" and i == len(self.actors) - 1:
                self.particles.append(["z", head[0] + 5 * ps, head[1] + 2 * ps, 1.2, -3.0, "#8d93a3", 0])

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
            elif kind == "flake":
                p[1] += math.sin(p[6] * 0.9) * 0.6
            life = {"confetti": 40, "z": 5, "sweat": 6, "bang": 4, "zap": 2, "flake": 14, "burst": 5,
                    "ember": 6, "chev": 6, "glint": 3}[kind]
            if p[6] <= life and y1 - 8 <= p[2] <= y2 + 2:
                keep.append(p)
        self.particles = keep[-80:]

    def draw(self, c: tk.Canvas, scale: float, font) -> None:
        c.delete("cheer")
        if not self.box:
            return
        _x1, _y1, _x2, y2 = self.box
        ps = self.ps
        for i, hk in enumerate(self.actors):
            f = self._actor_frame(i, hk)
            ox, oy = self._actor_origin(i)
            if not self.mini:
                lift = max(0, -f[4])
                cx = ox + 13.5 * ps
                w = 13 * ps * (1 - 0.08 * lift)
                c.create_oval(cx - w / 2, y2 - 3 * scale, cx + w / 2, y2 + 1.5 * scale,
                              fill="#0e0f13", outline="", tags="cheer")
            c.create_image(ox, oy + f[4] * ps, image=self.image(hk, f), anchor="nw", tags="cheer")
        if self.mini:
            return
        for kind, px, py, vx, vy, col, age in self.particles:
            if kind == "confetti":
                s = 2 * scale
                c.create_rectangle(px, py, px + s, py + s * (1 + age % 2), fill=col, outline="", tags="cheer")
            elif kind == "z":
                c.create_text(px, py, text="z" if age < 3 else "Z", fill=col, font=font, tags="cheer")
            elif kind == "sweat":
                s = 2.5 * scale
                c.create_oval(px - s, py - s, px + s, py + s * 1.6, fill=col, outline="", tags="cheer")
            elif kind == "bang":
                c.create_text(px, py, text="!", fill=col, font=font, tags="cheer")
            elif kind == "zap":  # a little lightning bolt from the hand
                pts, x, y = [px, py], px, py
                for k in range(3):
                    x += vx * 0.6 + (3 if k % 2 else -3) * scale
                    y += vy * 0.9
                    pts += [x, y]
                c.create_line(*pts, fill="#fff6c2", width=3 * scale, tags="cheer")
                c.create_line(*pts, fill=col, width=1.5 * scale, tags="cheer")
            elif kind == "flake":
                s = 2.6 * scale
                for a in (0, 60, 120):
                    dx, dy = math.cos(math.radians(a)) * s, math.sin(math.radians(a)) * s
                    c.create_line(px - dx, py - dy, px + dx, py + dy, fill=col, width=max(1, scale), tags="cheer")
            elif kind == "burst":  # firework: rays growing outwards
                r1, r2 = age * 2.2 * scale, age * 2.2 * scale + 3.5 * scale
                for a in range(0, 360, 45):
                    ca, sa = math.cos(math.radians(a)), math.sin(math.radians(a))
                    c.create_line(px + ca * r1, py + sa * r1, px + ca * r2, py + sa * r2, fill=col,
                                  width=max(1, 1.5 * scale), tags="cheer")
            elif kind == "ember":
                s = 1.6 * scale
                c.create_oval(px - s, py - s, px + s, py + s, fill=col, outline="", tags="cheer")
            elif kind == "chev":
                s = 3 * scale
                c.create_line(px - s, py + s * 0.8, px, py, px + s, py + s * 0.8, fill=col,
                              width=max(1, 1.8 * scale), tags="cheer")
            elif kind == "glint":
                s = (4 - age) * 1.4 * scale
                c.create_line(px - s, py, px + s, py, fill=col, width=max(1, scale), tags="cheer")
                c.create_line(px, py - s, px, py + s, fill=col, width=max(1, scale), tags="cheer")


def preview_sheet(path: str, pixel: int = 5) -> None:
    """Every hero in their main poses, one row each (for checking the art)."""
    root = tk.Tk()
    root.withdraw()
    rows = [(hk, CHEER[hk] + [NERVOUS[0], PANIC[0], CELEBRATE[0], NAP[0]]) for hk in ("bossing", "liam", "pete", "diane")]
    cols = max(len(fr) for _, fr in rows)
    sheet = tk.PhotoImage(master=root, width=cols * (GW + 2) * pixel, height=len(rows) * (GH + 2) * pixel)
    sheet.put("#16171c", to=(0, 0, cols * (GW + 2) * pixel, len(rows) * (GH + 2) * pixel))
    for r_i, (hk, frames) in enumerate(rows):
        for c_i, f in enumerate(frames):
            g = draw_pose(hk, *f[:4])
            ox, oy = c_i * (GW + 2) * pixel + pixel, r_i * (GH + 2) * pixel + pixel
            for (x, y), col in g.px.items():
                sheet.put(col, to=(ox + x * pixel, oy + y * pixel, ox + (x + 1) * pixel, oy + (y + 1) * pixel))
    sheet.write(path, format="png")
    root.destroy()
