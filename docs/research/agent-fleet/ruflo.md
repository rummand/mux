# Ruflo (formerly claude-flow)

| | |
|---|---|
| URL | https://github.com/ruvnet/ruflo (claude-flow repo redirects/aliases); npm `ruflo`, `claude-flow` |
| Licence | MIT ("Copyright (c) 2024-2026 ruvnet") |
| Version / date | npm `ruflo@3.80.12`, `claude-flow@3.80.12` (registry, 2026-11-30). First commit 2025-06-02; renamed Ruflo at v3.5.0 (Feb 2026, secondary source). |
| Accessed | 2026-11-30 |
| Verbatim copies | none (README is mostly marketing; see below) |

## What it is

"An agent meta-harness for Claude Code and Codex." `npx ruflo@latest init` adds agents, hooks, memory and an MCP
server to a project; you then ask Claude Code to "use a ruflo swarm …". Swarm coordination, persistent memory,
"cross-machine agent federation", Codex plugin, ChatGPT plugin. It runs *inside* the agent (as MCP tools + hooks + agent
definitions) rather than as an external dispatcher.

## Agents and models

Rides on Claude Code / Codex, so model routing is theirs (Claude Code → `ANTHROPIC_BASE_URL` → mux works).

## Strengths / weaknesses

- + Very popular (tens of thousands of stars per third-party pages, UNVERIFIED), quick to try, MIT.
- − Release velocity is extreme (thousands of npm releases; v3.32 → v3.80 in four months), README is dominated by
  promotion of the author's commercial products (ruPro, ruOS, cognitum.one), claims of capabilities are hard to verify,
  and an MCP server + hooks installed into every project widens the attack surface. Not a ticket-driven daemon.

## Fit for mux

Low. Not the "board → many agents → PRs" shape; adds opaque layers to the worker. Skip unless a specific feature is
needed.

## Sources

- https://raw.githubusercontent.com/ruvnet/ruflo/main/README.md ; .../LICENSE
- https://registry.npmjs.org/ruflo/latest ; https://registry.npmjs.org/claude-flow/latest
- Secondary (UNVERIFIED): https://www.augmentcode.com/learn/ruflo-v3-32-22-meta-harness-claude-code
