# Claude Squad

| | |
|---|---|
| Product | Claude Squad (`cs`) — terminal UI managing several agents in tmux + git worktrees |
| URL | https://github.com/smtg-ai/claude-squad · https://smtg-ai.github.io/claude-squad/ |
| Licence | **AGPL-3.0** (`LICENSE.md`); contributions under a CLA (`CLA.md`). |
| Version / date | 1.0.20 (`main.go`), last commit 2026-11-13 (`070eb93`). Release date: UNVERIFIED. |
| Platforms | macOS, Linux (Go binary; `daemon_windows.go` exists, Windows support UNVERIFIED). |
| Price | Free |
| Maturity | 8.9k stars, 640 forks, 223 commits, 12 open issues (2026-11-30). Small, slow-moving. |
| Accessed | 2026-11-17 |

## What it is / architecture

Go TUI. Each session = one **tmux** session running the agent + one **git worktree** on its own branch. Keys: `n` new,
`N` new with prompt, `↵` attach, `ctrl-q` detach, `s` commit+push, `c` checkout (commit and pause), `r` resume, `D` kill.
Config `~/.claude-squad/config.json` (`cs debug` prints the path). Needs `tmux` and `gh`. A `daemon/` package backs
`--autoyes` background running.

## Agents and models

Any command: `-p/--program` or `profiles`:

```json
{ "default_program": "claude",
  "profiles": [ {"name":"claude","program":"claude"},
                {"name":"aider-mux","program":"aider --openai-api-base http://127.0.0.1:7070/v1 --model openai/code"} ] }
```

No provider settings of its own; base URLs come from the agent's own flags/env (tmux inherits the environment of the
server that started it, so export `ANTHROPIC_BASE_URL` before the first `cs`).

## Headless / remote / API

None beyond the TUI: no API, no web UI, no mobile. Remote = SSH into the Mac and run `cs` (tmux sessions survive
disconnects). `-y/--autoyes` (experimental) auto-accepts prompts for Claude Code and Aider.

## Install on macOS

```bash
brew install claude-squad && ln -s "$(brew --prefix)/bin/claude-squad" "$(brew --prefix)/bin/cs"
brew install tmux gh
```

## Strengths / weaknesses

Tiny, transparent, works over plain SSH, any agent. But no programmatic surface for mux to drive, no orchestration,
AGPL-3.0 (copyleft — fine for mux's non-commercial research use; a modified network-served version must publish source).

## Fit for mux

A fallback for the owner working over SSH. Not a fleet runtime mux can drive; mux would do better driving agents
directly (tmux + `git worktree` + `claude -p`) than wrapping this TUI.

## Sources

- https://github.com/smtg-ai/claude-squad (README.md, LICENSE.md, main.go, daemon/), commit `070eb9387cda2be2e64aa1a32ee81be160c457a1`
- Verbatim copies: `sources/claude-squad/`
