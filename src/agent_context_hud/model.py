"""The one shape every collector produces, plus display formatting shared by the HUD and the CLI."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional

SOURCE_LABELS = {
    "hermes": "Hermes",
    "claude-code": "Claude Code",
    "codex": "Codex",
    "antigravity": "Antigravity",
}


@dataclass
class Limit:
    label: str
    used_percent: Optional[float]
    resets_at: Optional[float] = None   # epoch seconds


@dataclass
class Snapshot:
    source: str                 # hermes | claude-code | codex | antigravity
    session_id: str
    model: str
    context_used: int
    context_max: int
    updated_at: float           # epoch seconds of the last reading
    provider: str = ""
    surface: str = ""           # cli / desktop / vscode / profile name ...
    title: str = ""
    cwd: str = ""
    compact_at: Optional[int] = None
    compact_estimated: bool = False
    context_estimated: bool = False
    limits: List[Limit] = field(default_factory=list)
    limits_note: str = ""
    limits_as_of: Optional[float] = None
    prompt_at: Optional[float] = None  # when the user last sent a message in this session (if known)

    @property
    def last_used(self) -> float:
        """When the user last used this session: their last message, not the agent's last step.
        An agent that keeps working on its own must not steal the HUD from the app you just used."""
        if self.prompt_at:
            return min(self.prompt_at, self.updated_at or self.prompt_at)
        return self.updated_at

    @property
    def key(self) -> str:
        return f"{self.source}:{self.session_id}"

    @property
    def source_label(self) -> str:
        return SOURCE_LABELS.get(self.source, self.source)

    @property
    def fraction(self) -> float:
        return self.context_used / self.context_max if self.context_max else 0.0

    @property
    def pressure(self) -> float:
        """How close to trouble: share of the auto-compaction point, else of the window."""
        ceiling = self.compact_at or self.context_max
        return self.context_used / ceiling if ceiling else 0.0


# ----------------------------------------------------------------------------- formatting

def fmt_tokens(n: Optional[float]) -> str:
    if n is None:
        return "?"
    n = int(n)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}".rstrip("0").rstrip(".") + "M"
    if n >= 100_000:
        return f"{round(n / 1000)}K"
    if n >= 1_000:
        return f"{n / 1000:.1f}".rstrip("0").rstrip(".") + "K"
    return str(n)


def fmt_pct(fraction: float) -> str:
    pct = fraction * 100
    return f"{pct:.1f}%" if 0 < pct < 10 else f"{pct:.0f}%"


def fmt_duration(seconds: float) -> str:
    s = int(round(max(0, seconds) / 60) * 60) if seconds >= 60 else int(max(0, seconds))
    d, h, m = s // 86400, (s % 86400) // 3600, (s % 3600) // 60
    if d:
        return f"{d}d {h}h" if h else f"{d}d"
    if h:
        return f"{h}h {m}m"
    if m:
        return f"{m}m"
    return "<1m"


def fmt_age(seconds: float) -> str:
    s = int(max(0, seconds))
    if s < 5:
        return "just now"
    if s < 60:
        return f"{s}s ago"
    if s < 3600:
        return f"{s // 60}m ago"
    if s < 86400:
        return f"{s // 3600}h ago"
    return f"{s // 86400}d ago"


def fmt_clock(epoch: float, with_day: bool = False) -> str:
    # Providers stamp resets like 12:59:59.6; round so it reads 13:00, as their own UIs do.
    dt = datetime.fromtimestamp(round(epoch / 60) * 60)
    return dt.strftime("%a %H:%M") if with_day else dt.strftime("%H:%M")


def reset_text(resets_at: Optional[float], now: Optional[float] = None, short: bool = False) -> str:
    if not resets_at:
        return "" if short else "no reset time"
    now = time.time() if now is None else now
    left = resets_at - now
    if left <= 0:
        return "reset" if short else f"reset at {fmt_clock(resets_at)}"
    if short:
        return fmt_duration(left)
    if left < 86400:
        return f"resets {fmt_duration(left)} · {fmt_clock(resets_at)}"
    return f"resets {fmt_clock(resets_at, with_day=True)}"


def parse_iso(value: object) -> Optional[float]:
    if not isinstance(value, str) or not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    # Python 3.9's fromisoformat wants exactly 3 or 6 fractional digits.
    if "." in text:
        head, _, rest = text.partition(".")
        digits = "".join(ch for ch in rest if ch.isdigit())
        tz = rest[len(digits):]
        text = f"{head}.{(digits + '000000')[:6]}{tz}"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def num(value: object) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        f = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None
