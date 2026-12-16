# Agent Context HUD

A small floating window that stays on top of everything and shows, for the AI coding agent you're
using right now:

- **how full the context window is**, and where the agent will **auto-compact**
- **your plan limits** (5-hour, weekly …) and **when they reset**

It works with **Claude Code, Codex, Google Antigravity and Hermes Agent**, on **macOS, Windows and
Linux**.

<p align="center">
  <img src="docs/card.png" width="346" alt="The HUD showing a Claude Code session: 38% of a 1M context, auto-compacts at 800K, Session 32% and Week 12% limits with reset times">
  &nbsp;
  <img src="docs/all-tools.png" width="346" alt="Show-every-tool view: Claude Code, Antigravity, Codex and Hermes, each with context bar and limits">
</p>
<p align="center">
  <img src="docs/compact.png" width="398" alt="Compact one-line view with a mini hero">
</p>

It follows whichever tool you used last, meaning the session where you last sent a message, so an
agent that keeps working on its own doesn't steal the view from the app you just switched to. It
can also show every tool at once (above, right). Double-click it for the one-line view.

The **Overclock Crew**, four original pixel-art heroes, lives under the numbers and reacts to them:

| Hero | Look | Power |
|---|---|---|
| **Bossing** | the boss (that's you): slick black quiff, gold-rimmed shades, navy suit, emerald tie, gold watch | level-up arrows; stays cool when everyone else panics |
| **Liam** | Japanese lightning rider: black spiky hair with pink-dyed tips, goggles, yellow bolt hoodie, glowing hoverboard | lightning sparks |
| **Pete** | rainbow hair under a beanie, shades, ice-blue puffer, orange scarf | snowflakes |
| **Diane** | long lilac hair with a gold star clip, magenta bomber, gold gauntlets | firework bursts |

| The crew… | when |
|---|---|
| takes turns on stage, cheering you on in their own voice | everything's fine |
| sends Pete to keep it chill (sweat drop, amber bubble) | the context is 70% of the way to auto-compact, or a plan limit passes 80% |
| assembles in a panic ("!", red bubble), except Bossing, who just folds his arms and adjusts his shades | auto-compact is imminent (90%+) or a limit is about to run out |
| celebrates together with lightning, snow, fireworks and confetti | a plan limit resets or the conversation was just compacted |
| falls asleep side by side (Zzz) | you've been idle for 10 minutes |

In the one-line view the current hero appears as a mini sprite at the left end. Turn the crew off
with right-click → *Hero crew*, or `context-hud config squad false`.

**Rename them** to anything you like (up to 14 characters): right-click → *Rename heroes*, or
from the terminal:

```sh
context-hud rename bossing Sam       # the boss is you, so give him your name
context-hud rename liam Kenji
context-hud rename crew Team Sam     # what the bubble says when they all come out
context-hud rename                   # list the current names
context-hud rename liam --reset      # back to the default (--reset alone resets everyone)
```

The other heroes cheer the boss by whatever name you give him ("Relax, Sam. We got this.").

---

## Install

**macOS / Linux**

```sh
curl -fsSL https://raw.githubusercontent.com/pomiyo/agent-context-hud/main/install.sh | sh
```

**Windows** (PowerShell)

```powershell
irm https://raw.githubusercontent.com/pomiyo/agent-context-hud/main/install.ps1 | iex
```

The installer:

1. installs [uv](https://docs.astral.sh/uv/) if you don't have it. uv brings its own Python with
   Tk, so you don't need to install Python yourself.
2. installs the `context-hud` command.
3. finds the agents you have and **asks before connecting each one**. Every settings file it changes
   is backed up first to `~/.agent-context-hud/backups/`.
4. starts the HUD in the top-right corner of your screen.

<details>
<summary>Other ways to install</summary>

From a copy of this repo (e.g. a USB stick or `git clone`):

```sh
sh install.sh                                         # macOS / Linux
powershell -ExecutionPolicy Bypass -File install.ps1  # Windows
```

By hand with uv:

```sh
uv tool install --python 3.12 "agent-context-hud @ https://github.com/pomiyo/agent-context-hud/archive/refs/heads/main.tar.gz"
context-hud setup     # connect your agents (asks first)
context-hud start
```

Answer yes to every question (for scripts): set `AGENT_CONTEXT_HUD_YES=1` before running the
installer.
</details>

**Requirements:** macOS, Windows, or Linux with an X11 or XWayland desktop. On minimal
Linux systems you may need the X libraries:
`sudo apt install libx11-6 libxext6 libxrender1 libxft2 libxss1`.

**Update:** run the same install line again.

---

## Supported tools

| Tool | Context | Plan limits | Setup |
|---|---|---|---|
| **Claude Code** in a terminal | exact, plus the auto-compact point | 5-hour and weekly, with resets¹ | `context-hud setup claude-code` |
| **Claude Code** in the desktop app (Code tab) or the VS Code extension | used: exact · window: ≈ estimate² | borrowed from the terminal or Hermes³ | none |
| **Codex**: CLI, IDE extension and Codex desktop app | exact | 5-hour, weekly, monthly, with resets¹ | none |
| **Antigravity CLI** (`agy`) | exact | 5-hour and weekly quota, with resets | `context-hud setup antigravity` |
| **Antigravity app and IDE** | used: exact · window: ≈ estimate² | via `agy usage`⁴ | none |
| **Hermes Agent**: CLI and desktop app, any provider | exact, plus the auto-compact point | when the provider reports them⁵ | `context-hud setup hermes` |

1. Limits appear when you're signed in with a subscription (Claude Pro/Max/Team, ChatGPT). With an
   API key there are no plan windows to show.
2. These apps record how many tokens a conversation uses but not the model's maximum, so the HUD
   estimates it (shown with **≈**). It learns the exact size as soon as you use the same model in
   that tool's terminal version.
3. Limits are per account, so a reading from the Claude Code terminal, or from Hermes when it uses
   Claude Code's login, covers desktop sessions too. Otherwise it falls back to the desktop app's own
   usage history, which has percentages but no reset times.
4. The running HUD occasionally runs `agy usage` (the official CLI, using its own sign-in) to get
   your quota. Turn this off with `context-hud config antigravity_quota_refresh false`.
5. Claude subscription, ChatGPT/Codex sign-in, OpenRouter credits and OpenCode Zen. Local and
   API-key providers show context only.

Plain chats in the Claude or ChatGPT apps, or on their websites, aren't shown: they don't write
anything to your computer that the HUD could read.

---

## Use

### Reading it

| | |
|---|---|
| **38%** | how full the context window is. Calm blue is fine; it turns **amber** at 70% and **red** at 90% of the auto-compact point. |
| **384K / 1M** | tokens in use / the model's context window. **≈** means estimated. |
| **white notch** on the bar | where the agent will auto-compact (summarize and shrink the conversation) |
| **Session / 5h, Week** | your plan limits, and **↻** when each resets |
| **Limits as of 20m ago** | limits only refresh when the tool makes a request, so this tells you how fresh they are |
| **dot by the tool name** | in color while the tool is active, grey once it's been idle for 3 minutes |

### Mouse

- **Drag** to move it (it remembers where you put it)
- **Double-click** to switch between the card and the one-line view
- **Right-click** (Mac: Control-click or two-finger click) for the menu:
  - Show the latest active session / Show every tool
  - Follow tool: stick to one tool
  - Pin a session: stick to one conversation
  - Compact, Hero crew, Rename heroes, Opacity, Move to top-right corner
  - Open data folder, Quit

### Commands

| Command | What it does |
|---|---|
| `context-hud` or `context-hud start` | open the HUD |
| `context-hud stop` | close it |
| `context-hud status` | print the same information in the terminal (`--all` for every session, `--json` for scripts) |
| `context-hud doctor` | check which tools are connected and when each last reported |
| `context-hud setup [tool]` | connect a tool: `claude-code`, `antigravity`, `hermes`, `autostart`, or nothing for all |
| `context-hud setup autostart` | open the HUD automatically when you log in |
| `context-hud setup hermes --profile NAME` | connect a specific Hermes profile (`--all-profiles` for every one) |
| `context-hud uninstall [tool]` | undo setup and put your original settings back |
| `context-hud config` | show all settings; `context-hud config KEY VALUE` changes one |
| `context-hud rename [HERO NAME]` | list or rename the heroes (`bossing`, `liam`, `pete`, `diane`, `crew`); `--reset` restores defaults |

### Settings

Change these with `context-hud config KEY VALUE`. The open HUD picks up the change within a second.

| Key | Default | |
|---|---|---|
| `mode` | `latest` | `latest` = one card for the session you used last · `all` = one row per tool |
| `compact` | `false` | the one-line view |
| `squad` | `true` | the pixel-art hero crew (Bossing, Liam, Pete & Diane) under the numbers |
| `hero_names` | `{}` | the heroes' names, e.g. `'{"bossing": "Sam"}'` (easier: `context-hud rename`) |
| `follow_source` | `any` | `claude-code`, `codex`, `antigravity` or `hermes` to stick to one tool |
| `opacity` | `1.0` | how see-through the window is, e.g. `0.85` |
| `max_age_hours` | `72` | sessions idle longer than this are hidden |
| `ignore_cwd_contains` | `[]` | hide sessions whose folder contains a text, e.g. `'["/bots/"]'` for automated agents |
| `antigravity_quota_refresh` | `true` | run `agy usage` now and then so Antigravity app sessions show quota |

---

## Uninstall

```sh
context-hud stop
context-hud uninstall            # restores your Claude Code / agy status lines, removes the Hermes plugin and autostart
uv tool uninstall agent-context-hud
```

Then delete `~/.agent-context-hud` if you also want to remove its data and backups.

---

## Privacy

- **Reads your own files only.** Everything comes from files the agents already write on your
  computer: status-line output, session logs, transcripts. The HUD keeps its copies in
  `~/.agent-context-hud/`, or wherever `$AGENT_CONTEXT_HUD_HOME` points.
- **Sends nothing.** The HUD makes no network requests and never reads your passwords or API
  tokens. The one exception is optional: it can run `agy usage`, which contacts Google with agy's
  own sign-in to fetch your Antigravity quota (see the settings above).
- **Keeps your status line.** If you already have a Claude Code or agy status line, the HUD wraps
  it rather than replacing it. Your status line keeps showing exactly as before, and
  `context-hud uninstall` restores the original.

---

## Troubleshooting

**A tool doesn't appear.** Run `context-hud doctor`. Most tools appear after their next reply:
- **Claude Code and `agy`:** run `context-hud setup claude-code` / `context-hud setup antigravity`
  once, then send a message.
- **Codex and the Antigravity app:** these appear on their own after their next reply.

**Plan limits are missing.** The tool hasn't reported them yet, or you're using an API key, which
has no plan windows. The card tells you which.

**The window disappeared.** It might be off-screen after a monitor change. Right-click → *Move to
top-right corner*, or run `context-hud stop`, then `context-hud config x null`, then
`context-hud start`.

**Linux:**
- **Always-on-top on Wayland:** this depends on your compositor. It works under XWayland.
- **"Tk could not load":** install the X libraries listed under Requirements.

---

## How it works

| Tool | Where the numbers come from |
|---|---|
| Claude Code | the official [status line](https://code.claude.com/docs/en/statusline) JSON, captured by a small wrapper; transcripts in `~/.claude/projects` for app/IDE sessions |
| Codex | rollout logs in `~/.codex/sessions` (`token_count` events) |
| Antigravity | the `agy` status line JSON; app/IDE transcripts in `~/.gemini/antigravity*/brain`; `agy usage --json` for quota |
| Hermes | a small Hermes plugin that records each request's token count and the compaction point |

It's plain Python with Tkinter, with no other dependencies.

## License

[MIT](LICENSE)
