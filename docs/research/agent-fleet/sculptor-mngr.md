# Imbue Sculptor and mngr

| | |
|---|---|
| URLs | https://github.com/imbue-ai/sculptor , https://github.com/imbue-ai/mngr , https://imbue.com/sculptor/ , https://docs.imbue.com |
| Licence | Sculptor: MIT (`LICENSE.md` on main). mngr: MIT (`LICENSE`; subfolders with their own LICENSE take precedence). |
| Version / date | Sculptor: "experimental research preview", actively developed (README, read 2026-11-30); first launched Sept/Oct 2025 (Show HN). mngr: PyPI `imbue-mngr`, public mirror of Imbue's dev repo. Exact versions not read. |
| Accessed | 2026-11-30 |
| Verbatim copies | none (READMEs were read via the web; not cloned) |

## What it is

**Sculptor** — desktop app (Mac Apple Silicon, Linux x86/ARM64) for running several coding agents in parallel, each in
an isolated copy of the repo (worktrees; a Docker / remote-machine "container backend" is marked experimental). Integrated
support for Claude Code and Imbue's Pi harness; any terminal agent via a generic interface; Codex added Dec 2025 per a
third-party review (UNVERIFIED). Human-in-the-loop UI: you start each agent; no task-board dispatcher.

**mngr** — "a Unix-style tool for managing coding agents… scale from a single local Claude to 100s of agents across
remote hosts, containers, and sandboxes". "git for agents": `create` / `destroy` / `list` / `clone` / `message` agents;
built on SSH, git and tmux; plugins; runs locally, in Docker, on Modal. Works with Claude Code, Codex and others.

## Agents and models

They drive agent CLIs, so the model is whatever the CLI uses: Claude Code → `ANTHROPIC_BASE_URL` → mux works.

## Fit for mux

Sculptor is a per-agent UI, not a self-driving fleet. **mngr** is the interesting piece: a scriptable fleet
*substrate* (spawn/list/message N agents in tmux/containers on the Mac) that a ticket dispatcher could drive. Not
evaluated hands-on.

## Sources

- https://raw.githubusercontent.com/imbue-ai/sculptor/main/README.md ; https://raw.githubusercontent.com/imbue-ai/sculptor/main/LICENSE.md
- https://raw.githubusercontent.com/imbue-ai/mngr/main/README.md ; .../LICENSE
- https://docs.imbue.com/features/containers ; Show HN https://hn.svelte.dev/item/45427697
- Codex support date (UNVERIFIED): https://rywalker.com/research/sculptor
