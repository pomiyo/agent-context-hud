# Agent Context HUD

A small always-on-top window that shows, for the AI coding agent you are using right now:

- **Context used**, compared with the model's **context window**, and where the agent will **auto-compact**
- **Plan limits and when they reset**, e.g. Claude's 5-hour and weekly windows, Codex's
  5h/weekly/monthly windows, and Antigravity's 5h/weekly quota

```
● claude-opus-5-5                         Claude Code
refactor auth · cli · just now
Context                               84K / 1M   8.4%
[███░░░░░░░░░░░░░░░░░░░░░░░░░░|░░░░░░░]
auto-compacts at ≈800K · 716K to go
────────────────────────────────────────────────
5h      ▓▓░░░  32%           resets 2h 2m · 19:50
Week    ▓░░░░  12%                resets Sun 08:53
```

It follows whichever tool you used last, or it can show every tool at once. It runs on
**Windows, macOS and Linux** and only uses Python and Tk, with no other dependencies.

## Supported tools

| Tool | How it's read | What you get |
|---|---|---|
| **Claude Code** (CLI, IDE) | its official `statusLine` JSON, through a wrapper that keeps your existing status line | exact context window, auto-compact point, 5h / 7-day limits and resets |
| **Claude desktop app** (Code tab) | session transcripts in `~/.claude/projects` | context used; window learned from your CLI sessions (≈ when guessed); account limits from the latest CLI reading |
| **Codex** (CLI, IDE, Codex desktop) | rollout logs in `~/.codex/sessions` (nothing to install) | context used vs. effective window, rate-limit windows and resets |
| **Antigravity CLI** (`agy`) | its `statusLine` JSON | context window, Gemini / 3rd-party 5h and weekly quota with resets |
| **Hermes Agent** | a Hermes plugin (`context-hud`) | the live window Hermes enforces, the auto-compaction point, provider plan windows where Hermes can read them (Claude subscription, ChatGPT/Codex login, OpenRouter credits, OpenCode Zen) |

The Antigravity *IDE* doesn't expose a status feed. Its quota is account-wide, though, so the
`agy` reading covers it too.

## Install

One line (installs [uv](https://docs.astral.sh/uv/) if it's missing; uv's Pythons include Tk):

```sh
# macOS / Linux
curl -fsSL https://raw.githubusercontent.com/pomiyo/agent-context-hud/main/install.sh | sh
```

```powershell
# Windows (PowerShell)
irm https://raw.githubusercontent.com/pomiyo/agent-context-hud/main/install.ps1 | iex
```

Or from a checkout: `sh install.sh` / `powershell -ExecutionPolicy Bypass -File install.ps1`.
Or by hand: `uv tool install --python 3.12 git+https://github.com/pomiyo/agent-context-hud`,
then `context-hud setup` and `context-hud start`.

The installer asks before it changes each tool. It backs up every settings file it edits to
`~/.agent-context-hud/backups/`.

## Use

- **Drag** to move it · **double-click** to switch to the one-line view · **right-click** for the menu
  (show every tool, follow one tool, pin a session, opacity, quit)
- `context-hud start | stop | status | doctor`
- `context-hud setup [claude-code|antigravity|hermes|autostart]` and `context-hud uninstall …`,
  which puts your original status lines back
- `context-hud config <key> <json>`, e.g. `context-hud config mode all`,
  `context-hud config ignore_cwd_contains '["/bots/"]'` to hide automated sessions

All data stays local in `~/.agent-context-hud/` (or `$AGENT_CONTEXT_HUD_HOME`). Nothing is sent
anywhere.

## Notes

- Linux: the window uses X11 (XWayland works). On some Wayland compositors, keeping it always on top
  depends on the compositor.
- Context "used" is what the last request sent to the model, which is the same number each tool
  shows itself. Codex counts its last request's total tokens, as its own UI does.
- Plan limits only refresh when a tool makes a request. If you've been idle, it shows
  "limits as of …".
