"""Which session the HUD shows: the one you last *used* (sent a message in), not the one whose agent
happened to take the latest step. Run with:  python -m unittest discover -s tests
"""

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def jl(rows) -> str:
    return "\n".join(json.dumps(r, separators=(",", ":")) for r in rows) + "\n"


class SwitchingTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="hud-switch-"))
        self.env = {k: os.environ.get(k) for k in ("HOME", "AGENT_CONTEXT_HUD_HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME")}
        os.environ["HOME"] = str(self.tmp)
        for k in ("AGENT_CONTEXT_HUD_HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME"):
            os.environ.pop(k, None)
        for mod in [m for m in sys.modules if m.startswith("agent_context_hud")]:
            del sys.modules[mod]  # fresh caches per test
        self.now = time.time()

    def tearDown(self) -> None:
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------------------------------------------------------------- fixtures

    def claude_busy(self, prompt_ago: float, active_ago: float) -> None:
        """A Claude Code session you prompted `prompt_ago` s ago whose agent is still working."""
        d = self.tmp / ".claude" / "projects" / "-tmp-proj"
        d.mkdir(parents=True)
        t0 = self.now - prompt_ago
        rows = [{"type": "user", "timestamp": iso(t0), "sessionId": "c1", "cwd": "/tmp/proj", "entrypoint": "cli",
                 "message": {"role": "user", "content": "refactor the parser"}}]
        t = t0 + 5
        while t < self.now - active_ago:
            rows.append({"type": "assistant", "timestamp": iso(t), "sessionId": "c1",
                         "message": {"model": "claude-opus-5-5", "role": "assistant",
                                     "usage": {"input_tokens": 50_000, "cache_read_input_tokens": 0}}})
            rows.append({"type": "user", "timestamp": iso(t + 1), "sessionId": "c1",
                         "message": {"role": "user", "content": [{"type": "tool_result", "content": "ok"}]}})
            t += 20
        f = d / "c1.jsonl"
        f.write_text(jl(rows))
        os.utime(f, (self.now - active_ago, self.now - active_ago))

    def codex_prompted(self, prompt_ago: float, trigger: str = "composer") -> None:
        """A Codex Desktop session where you sent a message `prompt_ago` s ago, answered at once."""
        d = self.tmp / ".codex" / "sessions" / "2026" / "12" / "16"
        d.mkdir(parents=True)
        t0 = self.now - prompt_ago
        rows = [
            {"timestamp": iso(t0 - 1), "type": "session_meta",
             "payload": {"id": "x1", "cwd": "/tmp/app", "originator": "Codex Desktop", "model_provider": "openai"}},
            {"timestamp": iso(t0), "type": "event_msg",
             "payload": {"type": "task_started", "turn_attribution": {"turn_trigger": trigger}}},
            {"timestamp": iso(t0 + 1), "type": "turn_context", "payload": {"model": "gpt-6-luna"}},
            {"timestamp": iso(t0 + 3), "type": "event_msg",
             "payload": {"type": "token_count", "info": {"last_token_usage": {"total_tokens": 20_000},
                                                         "model_context_window": 258_400}}},
        ]
        f = d / "rollout-2026-12-16T10-00-00-x1.jsonl"
        f.write_text(jl(rows))
        os.utime(f, (t0 + 3, t0 + 3))

    def hermes(self, prompt_ago: float, active_ago: float, notice_ago: float = 0) -> None:
        """A Hermes chat: your last message `prompt_ago` s ago, the agent's last step `active_ago` s ago,
        and optionally a Hermes-added 'process complete' notice (stored with role=user)."""
        hh = self.tmp / ".hermes" / "profiles" / "claude"
        hh.mkdir(parents=True)
        con = sqlite3.connect(hh / "state.db")
        con.execute("create table sessions (id text, title text, source text)")
        con.execute("create table messages (session_id text, role text, timestamp real, display_kind text)")
        con.execute("insert into sessions values ('h1', 'chat with Nova', 'local')")
        con.execute("insert into messages values ('h1', 'user', ?, null)", (self.now - prompt_ago,))
        con.execute("insert into messages values ('h1', 'assistant', ?, null)", (self.now - active_ago,))
        if notice_ago:
            con.execute("insert into messages values ('h1', 'user', ?, 'process_complete')", (self.now - notice_ago,))
        con.commit()
        con.close()
        feed = self.tmp / ".agent-context-hud" / "feeds" / "hermes" / "sessions"
        feed.mkdir(parents=True)
        (feed / "h1.json").write_text(json.dumps({
            "session_id": "h1", "kind": "interactive", "profile": "claude", "provider": "anthropic",
            "model": "claude-opus-5-5", "context_used": 100_000, "context_max": 1_000_000,
            "updated_at": self.now - active_ago, "hermes_home": str(hh)}))

    def collect(self):
        from agent_context_hud.collectors import collect_all
        from agent_context_hud.config import Config

        cfg = Config()
        cfg["antigravity_quota_refresh"] = False
        return collect_all(cfg)

    # ---------------------------------------------------------------- tests

    def test_busy_agent_does_not_hold_the_hud(self) -> None:
        self.claude_busy(prompt_ago=600, active_ago=2)  # prompted 10 min ago, still working
        self.codex_prompted(prompt_ago=60)               # you just used Codex
        snaps = self.collect()
        self.assertEqual(["codex", "claude-code"], [s.source for s in snaps])
        newest_activity = max(snaps, key=lambda s: s.updated_at)
        self.assertEqual("claude-code", newest_activity.source, "fixture must reproduce the old behaviour")

    def test_hermes_working_on_its_own_loses_to_the_app_you_used(self) -> None:
        self.hermes(prompt_ago=900, active_ago=1, notice_ago=20)  # the notice is not you typing
        self.codex_prompted(prompt_ago=60)
        self.assertEqual("codex", self.collect()[0].source)

    def test_switches_back_when_you_message_hermes(self) -> None:
        self.hermes(prompt_ago=30, active_ago=1)
        self.codex_prompted(prompt_ago=60)
        self.assertEqual("hermes", self.collect()[0].source)

    def test_claude_prompt_time_ignores_tool_results(self) -> None:
        self.claude_busy(prompt_ago=600, active_ago=2)
        s = self.collect()[0]
        self.assertAlmostEqual(self.now - 600, s.prompt_at, delta=1.0)

    def test_codex_automation_turns_are_not_you(self) -> None:
        self.codex_prompted(prompt_ago=60, trigger="automation")
        s = self.collect()[0]
        self.assertLess(s.prompt_at, self.now - 60)  # falls back to the session start, not the automated turn


if __name__ == "__main__":
    unittest.main()
