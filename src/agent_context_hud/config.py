"""User preferences, stored in ~/.agent-context-hud/config.json."""

from __future__ import annotations

from typing import Any, Dict

from agent_context_hud import paths

SOURCES = ("hermes", "claude-code", "codex", "antigravity")

DEFAULTS: Dict[str, Any] = {
    "mode": "latest",            # "latest" = one card for the most recently active session, "all" = one row per tool
    "follow_source": "any",      # "any" or one of SOURCES
    "pinned": None,              # "<source>:<session_id>" or None
    "compact": False,
    "opacity": 1.0,
    "x": None,                   # window top-left, None = top-right corner
    "y": None,
    "max_age_hours": 72,         # sessions idle longer than this are not shown
    "ignore_cwd_contains": [],   # e.g. ["/.orca/bots/"] to hide automated sessions
    "antigravity_quota_refresh": True,  # run `agy usage` now and then so app/IDE sessions show quota
    "squad": True,               # the pixel-art hero crew (Bossing, Liam, Pete & Diane) under the numbers
    "hero_names": {},            # renames, e.g. {"bossing": "Sam", "crew": "Team Sam"}; see `context-hud rename`
    "sources": {name: True for name in SOURCES},
    "port": 47213,               # localhost port used as the single-instance lock / stop channel
}


class Config(dict):
    def __init__(self) -> None:
        super().__init__(DEFAULTS)
        stored = paths.read_json(paths.config_path())
        if isinstance(stored, dict):
            for key, value in stored.items():
                if key == "sources" and isinstance(value, dict):
                    merged = dict(DEFAULTS["sources"])
                    merged.update({k: bool(v) for k, v in value.items()})
                    self["sources"] = merged
                else:
                    self[key] = value

    def source_enabled(self, name: str) -> bool:
        return bool((self.get("sources") or {}).get(name, True))

    def save(self) -> None:
        paths.write_json_atomic(paths.config_path(), dict(self), indent=2)
