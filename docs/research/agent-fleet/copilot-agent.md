# GitHub Copilot coding agent ("Copilot cloud agent" / "Copilot in the cloud")

| | |
|---|---|
| Name | GitHub Copilot coding agent; current docs call it "Copilot cloud agent" and the newer experience "Copilot in the cloud" |
| URL | https://docs.github.com/en/copilot/concepts/agents/coding-agent/about-coding-agent |
| Licence | Proprietary SaaS. Nothing copied. |
| Version / date | Public preview 2025-05-19; GA later in 2025 (UNVERIFIED date); docs read 2026-11-30 |
| Accessed | 2026-11-30 |

## What it is

A GitHub-hosted agent you hand a task (historically by assigning an issue to `Copilot`, also from github.com/copilot,
the repo Agents tab, the Copilot panel on an issue/PR/file, the dashboard, GitHub Mobile, CLI/API, Slack and Teams).
It works on one branch and opens one PR per task, then iterates on review comments.

## Architecture

Three environments (current docs): a cloud sandbox (honours repo/org firewall allowlists; can span repositories; no
custom compute or self-hosted runners), a **GitHub Actions-based environment** (one repo, 59-minute session limit,
supports **self-hosted runners**, setup steps in `copilot-setup-steps.yml`), and a "remote custom environment".
Branch protection/rulesets can block PR creation. Only GitHub-hosted repos.

## Agents and models

Model picker with premium models depending on plan; GitHub-chosen model list. Agentic Workflows "can use Copilot or
another supported coding agent" (third-party agents such as Claude/Codex appear in GitHub's "Agent HQ" — names not
confirmed on the page read; UNVERIFIED). **No custom base URL** for the cloud agent: mux cannot be the model.
(Self-hosted runners only move the sandbox, not the model.)

## Pricing

Copilot Pro / Pro+ / Business / Enterprise. Historically one premium request per session (July 2025 changelog) from a
dedicated SKU plus GitHub Actions minutes; current page says cloud and Actions compute draw on the monthly account
allowance, separate from AI credits. Check current billing docs.

## Fit for mux

Easy way to get parallel PRs from GitHub Issues with zero infrastructure, using GitHub's models. Does not run on the
Mac (except as a self-hosted Actions runner) and cannot use mux models. Useful as a baseline to compare a mux-run
fleet against, not as the fleet.

## Sources

- https://docs.github.com/en/copilot/concepts/agents/coding-agent/about-coding-agent
- https://github.blog/changelog/2025-05-19-github-copilot-coding-agent-in-public-preview/
- https://github.blog/changelog/2025-07-10-github-copilot-coding-agent-now-uses-one-premium-request-per-session/
- https://docs.github.com/en/billing/concepts/product-billing/github-copilot-premium-requests
