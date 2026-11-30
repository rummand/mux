# Sandboxes for a coding-agent fleet on one Mac Studio

Research for running 4–16 AI coding agents in parallel on the owner's Mac Studio (Apple silicon, 128–512 GB), driven
and supervised remotely through mux. Written 2026-11-17 (checked again 2026-11-30). Primary sources are the projects'
own repos and docs, cloned or fetched on those dates. The ones with open licences are copied under `sources/`. Anything
not confirmed from a primary source is marked **UNVERIFIED**.

## The short answer

- **Default layer: OS sandbox around each agent process.** Seatbelt (`sandbox-exec`) driven by Anthropic's
  `sandbox-runtime` (`srt`), or the sandbox built into Claude Code and Codex. It costs nothing to start, uses no extra
  RAM and runs native macOS tools (Xcode, Metal, Homebrew). It controls files and network per process tree, but it
  shares the kernel and the user account, so it is not a VM boundary.
- **Strong layer: one Linux micro-VM per agent with Apple's `container`** (Apache-2.0, 1.7.1, macOS 26). Each
  container is its own lightweight VM with its own kernel, starts in about a second, and has an `--internal`
  (host-only) network. That suits agents that run untrusted repos, issues or web pages, and repos that build on Linux.
  Network egress is then allowed only through a proxy on the host. mux can be that proxy's policy decider.
- **macOS VMs (Tart, Lume) only for macOS-only work.** Apple's licence lets a host run **at most two macOS guests at
  once** (Tart's Orchard docs call it the "Apple EULA limit"). They cannot carry a 16-agent fleet. Keep them for 1–2
  agents that need Xcode in isolation.
- **Docker Sandboxes (`sbx`)** is the turnkey alternative: one microVM per agent, its own Docker daemon, injected
  secrets, network policy. It is proprietary, and the free tier is for individuals. **OrbStack** and **Colima** run
  one shared Linux VM. That is fine for dev containers, but it gives weaker isolation between agents.
- **Cloud sandbox stacks do not run natively on macOS.** E2B and Daytona self-host need Linux with KVM and
  Firecracker. Modal is SaaS only. Use them only if a Linux box joins the fleet.

## Comparison

| Option | Licence | Isolation boundary | Start time | Agent runs… | Egress control | Fit for 4–16 agents on one Mac Studio |
|---|---|---|---|---|---|---|
| Seatbelt via **`srt`** (sandbox-runtime 0.0.83) | Apache-2.0 | Process tree; shared kernel and user | ~instant | natively on macOS, wrapped: `srt -- claude …` | Allow-list by domain through local HTTP + SOCKS proxies. `srt-proxy` takes an external decider | **Excellent.** No RAM overhead. Weaker against kernel or sandbox escapes |
| **Claude Code** built-in sandbox | proprietary CLI; built on srt | Same as srt (Bash and its children only; built-in Read/Edit/WebFetch follow permission rules) | instant | `sandbox.enabled: true` | `sandbox.network.allowedDomains`, `strictAllowlist`, credential masking (`tlsTerminate`) | Excellent for Claude agents |
| **Codex** sandbox (`read-only` / `workspace-write` / `danger-full-access`) | Apache-2.0 | Seatbelt on macOS; bubblewrap and Landlock on Linux; `.git` and `.codex` stay read-only | instant | `codex --sandbox workspace-write` | Off by default in workspace-write. `codex-network-proxy` (HTTP :3128, SOCKS5 :8081) with allow/deny and a "limited" mode | Excellent for Codex agents |
| **Apple `container`** 1.7.1 (Containerization framework) | Apache-2.0 | **One lightweight VM per container** (own kernel) | ~1 s (Apple: "comparable to containers in a shared VM"; exact figure UNVERIFIED) | Linux CLI agent inside an OCI image, workspace bind-mounted (`-v`) | Network isolation per vmnet network. `--internal` = host-only. No per-domain filter built in: put a proxy on the host | **Best strong isolation on the Mac.** Freed guest memory is not returned to macOS (partial ballooning), so recycle containers |
| `container machine` (same tool) | Apache-2.0 | **Weak on purpose**: mounts `$HOME` read-write, forwards `SSH_AUTH_SOCK`, all capabilities, passwordless sudo | ~1 s | Persistent Linux dev box | as above | **Do not use for agents.** Apple's own doc warns against untrusted code |
| **Docker Sandboxes** (`sbx`) | proprietary; free for individuals, team policy is a paid enterprise feature | microVM per agent with its own kernel and Docker daemon (own VMM on Hypervisor.framework) | "seconds" (no number published) | `sbx run claude` (also Codex, Copilot, Gemini CLI, OpenCode, Kiro…) | Endpoints declared before the run, secrets injected from outside the VM | Good turnkey option. Closed, tied to a vendor |
| **OrbStack** | proprietary; free for personal use, $8/user/month commercial | One shared Linux VM (containers share its kernel) | <1 s per container | Docker containers or OrbStack "machines" | Docker networks only | OK for dev containers. Agents share one kernel |
| **Colima** 0.10.3 (+ Docker/nerdctl) | MIT | One shared Lima VM (VZ or QEMU) | container <1 s, VM ~10–30 s (UNVERIFIED) | Docker containers | Docker networks only | Open source. Same shared-kernel caveat |
| **Dev Containers** (`devcontainer.json`) | spec CC-BY-4.0 / CLI MIT (UNVERIFIED) | Whatever runtime sits below it (Docker, OrbStack, Colima) | runtime's | `devcontainer up` + agent inside | runtime's | A format for the agent's toolchain, not a sandbox |
| **Dagger container-use** 0.4.2 | Apache-2.0 | Dagger container (BuildKit) per environment, **each on its own git branch** | seconds | Agent calls the `container-use stdio` MCP server; its tools run inside | container's | Useful idea (branch per container + `cu diff/merge`). Experimental, last commit 2026-08-12 |
| **Tart** 2.42.0 | **FSL-1.1-ALv2** (source-available; becomes Apache-2.0 after 2 years). Copyright now "OpenAI", repo images point to `github.com/openai/tart` | Full macOS or Linux VM (Virtualization.framework) | macOS boot ~20–60 s (UNVERIFIED) | Agent inside a macOS VM over SSH | VM NAT or softnet | **At most 2 macOS VMs at once** (Apple EULA). Linux VMs are not capped |
| **Lume** 0.9.0 (trycua/cua) | MIT | Full macOS or Linux VM (Virtualization.framework) | as Tart | `lume create … --unattended tahoe`, then SSH | VM NAT | Same 2-macOS-VM cap. Telemetry **on by default** (`lume config telemetry disable`) |
| **Lumier** | MIT | macOS VM in Docker | — | — | — | **Deprecated** by Cua. Builds are switched off |
| **Microsoft MXC** (Execution Containers) | open source, Rust (exact licence UNVERIFIED) | On macOS a *process container* built on Seatbelt. MicroVM backend only on Windows and Linux | instant | Used by Copilot, Codex and others. Claude Code support was announced as coming | policy: files, network, UI | Same strength as srt on macOS. Watch it, nothing to gain yet |
| **E2B** self-host (`e2b-dev/infra`) | Apache-2.0 | Firecracker microVM | ~150 ms on Linux | SDK | per-sandbox | **Needs Linux + KVM.** Not on macOS. Nested virtualization in a Linux VM on M3+ is possible in principle (UNVERIFIED) |
| **Daytona** | AGPL-3.0 up to v0.190.0. Development closed in June 2026, per secondary sources (UNVERIFIED) | Docker or microVM | sub-second (vendor claim) | SDK | — | Not native on Mac. Frozen OSS |
| **Modal** | proprietary SaaS | gVisor | — | — | — | Cloud only. No self-host |
| **kubernetes-sigs/agent-sandbox** 1.0.12 | Apache-2.0 | K8s CRD on gVisor or Kata | — | — | NetworkPolicy | Needs a Kubernetes cluster. Not for one Mac |

### Memory arithmetic for 16 agents

A CLI coding agent (Node or Rust process) uses about 0.3–1 GB RSS. A Linux micro-VM per agent with a 4–8 GB cap adds
the guest kernel plus whatever the build uses. Apple notes that memory freed inside the guest is not returned to macOS,
so a long-lived VM stays at its high-water mark. On a 512 GB Mac Studio, 16 × 8 GB = 128 GB fits next to the local
models (Qwen3.6-35B-A3B etc.). On a 128 GB machine that already holds the models, plan 8 agents × 6 GB, or use Seatbelt
sandboxes (no VM overhead) for most of them. mux's memory budget and macOS pressure guard (`runtime/`) should count
agent VMs as well as llama-servers.

## Per option, with commands

### 1. Seatbelt through Anthropic `sandbox-runtime` (`srt`)

Primary: `anthropic-experimental/sandbox-runtime` @ `0bbebed` (2026-11-12), README and `docs/srt-proxy.md` (copied
under `sources/sandbox-runtime/`). It is a "Beta Research Preview".

- On macOS it builds a Seatbelt profile on the fly and runs the command under `sandbox-exec`. On Linux it uses
  bubblewrap with no network namespace. On Windows it uses a dedicated local user plus WFP filters.
- **Files:** reads are allowed by default (deny regions, then re-allow). Writes are denied by default (allow-list).
- **Network:** denied by default. On macOS the profile allows only one localhost port, where srt's HTTP and SOCKS5
  proxies listen and apply `allowedDomains` / `deniedDomains`.
- On macOS, violations can be read live from the system's sandbox log.
- `--control-fd <fd>` replaces the whole config while the command runs. A supervisor (mux) can tighten or loosen one
  agent's policy without restarting it.
- **`srt-proxy`** runs only the proxy, for a workload that lives elsewhere (a VM or container), and asks an external
  **decider** process before forwarding each request. The proxy holds no policy. It can terminate TLS with a CA you
  pass, strip response headers, and set headers on allow (credential injection). This is the piece that lets mux own
  the egress policy for every agent, sandboxed or containerised.

```sh
npm install -g @anthropic-ai/sandbox-runtime
cat > ~/.srt-settings.json <<'EOF'
{ "filesystem": { "denyRead": ["~/.ssh", "~/.aws", "~/.mux"], "allowWrite": ["."] },
  "network": { "allowedDomains": ["github.com", "registry.npmjs.org", "lv426.tail134047.ts.net"] } }
EOF
cd ~/fleet/wt/agent-03 && srt -- claude -p "fix issue 42" --permission-mode acceptEdits
```

### 2. Claude Code's sandbox

Primary: <https://code.claude.com/docs/en/sandboxing> (fetched 2026-11-17). It is built on `sandbox-runtime`. It is
off by default: turn it on with `/sandbox` or `"sandbox": {"enabled": true}`.

- Writes are allowed in the working directory, `$TMPDIR` and `--add-dir`. Even there, writes stay denied for
  `.claude/settings*.json`, `.mcp.json`, `.bashrc`, `.gitconfig` and `.git/hooks`.
- `permissions.blockReadsOutsideWorkingDirectories` stops reads of `$HOME` (otherwise `~/.ssh` is readable!).
- Network keys: `sandbox.network.allowedDomains`, `deniedDomains`, `strictAllowlist`, `allowManagedDomainsOnly`,
  `httpProxyPort` / `socksProxyPort` (to use your own proxy, e.g. one run by mux), and `tlsTerminate`.
- Credentials: `sandbox.credentials.files|envVars` with `mode: "deny"|"mask"`. A masked secret is a placeholder, and
  the proxy puts the real value back only on requests to `injectHosts`.
- Strict mode: `sandbox.allowUnsandboxedCommands: false` + `sandbox.failIfUnavailable: true`. This removes the
  `dangerouslyDisableSandbox` retry, and commands never run unsandboxed.
- **What is outside the sandbox:** built-in Read/Edit/Write/WebFetch/WebSearch (governed by permission rules), hooks,
  local MCP servers, the status line, `apiKeyHelper`, and `excludedCommands`. For a fleet, wrap the whole `claude`
  process in `srt` or a VM if MCP servers must be contained too.

```jsonc
// <worktree>/.claude/settings.local.json (or managed settings for the whole fleet)
{ "sandbox": { "enabled": true, "failIfUnavailable": true, "allowUnsandboxedCommands": false,
    "network": { "allowedDomains": ["github.com", "pypi.org"], "strictAllowlist": true } },
  "permissions": { "blockReadsOutsideWorkingDirectories": true } }
```

### 3. Codex sandbox modes

Primary: `openai/codex` @ `59ac39a` (2026-11-17): `codex-rs/core/README.md`, `codex-rs/sandboxing/src/seatbelt*.sbpl`,
`codex-rs/network-proxy/README.md` and the prompt templates for each mode.

- `sandbox_mode = "read-only" | "workspace-write" | "danger-full-access"`. In workspace-write, writes are allowed in
  `cwd` and `writable_roots`. **`.git` (and the resolved `gitdir:`) and `.codex` stay read-only.** The agent can edit
  but cannot commit unless the host does it (or `.git` is made writable). The host keeps git authority: a good fit
  for a supervisor.
- macOS uses `/usr/bin/sandbox-exec` with Codex's own `.sbpl` profiles. Linux uses bubblewrap, falling back to the
  legacy Landlock path.
- Network in workspace-write is off unless `[sandbox_workspace_write] network_access = true`, or a permissions profile
  turns on `codex-network-proxy` (`[permissions.<name>.network] enabled = true`, `mode = "full"|"limited"`). The
  limited mode is read-only HTTP (GET/HEAD) with automatic HTTPS MITM.
- Managed `requirements.toml` prefix rules with `decision = "prompt-user"` force a fresh human decision for matching
  commands. App-server clients receive them as `item/commandExecution/requestApproval` with `kind: "humanCommand"`.

```sh
codex exec --sandbox workspace-write -c 'sandbox_workspace_write.network_access=false' "implement #42"
```

**mux note:** current Codex refuses `wire_api = "chat"` (`model-provider-info/src/lib.rs`: *"`wire_api = "chat"` is no
longer supported … set `wire_api = "responses"`"*). mux serves `/v1/chat/completions` and `/v1/messages` but **not
`/v1/responses`**. A Codex agent can only use mux's models once mux adds an OpenAI Responses endpoint, or Codex talks
to OpenAI directly.

### 4. Apple `container` (Containerization framework)

Primary: `apple/container` @ `16e8d48` (2026-11-13), tag 1.7.1; docs copied under `sources/apple-container/`. Needs
Apple silicon and macOS 26. macOS 15 works with limits: no `container network`, and no container-to-container traffic.

- **One lightweight VM per container**: "Each container has the isolation properties of a full VM, using a minimal set
  of core utilities". Images are OCI, so any Docker image works.
- `container network create --internal agents` gives a **host-only** network: no route to the internet. Egress then
  goes only through a proxy on the host. That proxy can be `srt-proxy` with mux as decider, or Codex's
  `codex-network-proxy`. Networks are isolated from each other, so one network per agent stops agents reaching each
  other.
- Host services: `sudo container system dns create host.container.internal --localhost 203.0.113.113` lets a
  container reach a host service (e.g. mux on :7070 or the egress proxy) by name.
- Limits: freed guest memory is not returned to the host (recycle long-lived agents). `--read-only` root fs is
  available, as are `--cpus` / `--memory` per container.
- `container machine` is a different thing. It mounts `$HOME` read-write and forwards the SSH agent. **Never for
  agents.**

```sh
container system start
container network create --internal fleet-03
container build -t agent-base:1 -f Containerfile .        # node + git + claude/codex/opencode CLIs
container run -d --name agent-03 --network fleet-03 --cpus 4 --memory 8g \
  -v "$HOME/fleet/wt/agent-03:/work" -w /work \
  -e HTTPS_PROXY=http://host.container.internal:3128 -e ANTHROPIC_BASE_URL=http://host.container.internal:7070 \
  agent-base:1 sleep infinity
container exec -it agent-03 claude -p "…" --permission-mode bypassPermissions   # the VM is the boundary
container stop agent-03 && container rm agent-03
```

Caveat on bind-mounted worktrees: a git worktree's `.git` is a *file* that points to `<main>/.git/worktrees/<name>`.
Inside the VM that path does not exist unless the main `.git` is mounted too. Either mount the main repo's `.git`
read-only at the same path, use a full `git clone --reference` per agent, or let the agent commit only through a
host-side tool (see `fleet-ops.md`).

### 5. Docker Sandboxes (`sbx`)

Primary: Docker blog "Why MicroVMs: the architecture behind Docker Sandboxes" (2026-04-16) and the product page.
`brew install docker/tap/sbx`, then `sbx run claude`. Each sandbox is a microVM with its own kernel and a private Docker
daemon (no host socket). Docker wrote its own VMM on Hypervisor.framework. Credentials are injected from outside the
VM, and the endpoints an agent may reach are declared beforehand. Cloud Sandboxes (2026-09) can `sbx move` a sandbox
to Docker's cloud. The Docker Desktop–integrated `docker sandbox` command is deprecated in favour of `sbx`. Licence:
proprietary. Individuals can use it free; organisation policies are enterprise (prices not published).

### 6. OrbStack and Colima (shared Linux VM)

- OrbStack: proprietary. Free for personal use, $8/user/month for commercial use (docs.orbstack.dev/licensing). It is
  fast and memory-frugal, but all containers share one VM kernel.
- Colima 0.10.3: MIT, Lima-based. `colima start --vm-type vz --cpu 16 --memory 64`, then the Docker CLI.
- Either works for devcontainers and for container-use or Dagger. Isolation between agents is container-level
  (namespaces and cgroups in one VM). That is stronger than Seatbelt against file tampering, but a kernel exploit
  reaches every agent.

### 7. Dagger container-use

Primary: `dagger/container-use` @ `2e43e62` (2026-08-12), tag v0.4.2; docs under `sources/container-use/`. It is an
MCP server (`container-use stdio`) that gives an agent tools to create an **environment**: a container plus a
**dedicated git branch** in a separate repo copy. The human reviews with `container-use list | log <env> | diff <env> |
terminal <env> | checkout <env>`, then `merge` or `apply` (staged), or `delete`. It needs a container runtime (Docker,
OrbStack or Colima; Apple `container` is not listed). The README marks it experimental, and it has had no commits since
August 2026. Borrow the model (branch per environment, command log, diff/merge verbs) rather than depend on the tool.

### 8. macOS VMs: Tart and Lume

- **Tart** 2.42.0: FSL-1.1-ALv2 (source-available, not OSI). The licence notice now says "Copyright 2022-2026 OpenAI"
  and README assets point to `github.com/openai/tart`. Internal use is a Permitted Purpose, so the owner's use is
  fine. Its Orchard docs state the cap: a Mac Studio "will only be able to accommodate one more VM (due to internal
  Apple EULA limit for macOS virtualization)", i.e. **2 macOS VMs per host**. Nothing copied (licence not open).
- **Lume** 0.9.0 (trycua/cua, MIT): `lume create macos-tahoe --ipsw … --unattended tahoe && lume run macos-tahoe`, then
  SSH `lume@…` (default credentials `lume`/`lume`, so change them). Telemetry is on by default. **Lumier** (Lume in
  Docker) is deprecated.
- Use these only for 1–2 agents that must build or test Apple-platform code in isolation. Linux guests in Tart or Lume
  are not capped, but Apple `container` is lighter for Linux.

### 9. Cloud-style self-hosted sandboxes (E2B, Daytona, Modal, agent-sandbox)

All of them assume Linux hosts: E2B (Apache-2.0) on Firecracker needs `/dev/kvm`, and kubernetes-sigs/agent-sandbox
needs Kubernetes. Daytona's open repo is AGPL-3.0, frozen at v0.190.0 after the company went closed in June 2026
(secondary sources, UNVERIFIED). Modal is SaaS. On the Mac Studio, nested virtualization (M3 or later, macOS 15+, per
Apple's `VZGenericPlatformConfiguration.isNestedVirtualizationSupported`; requirement UNVERIFIED) could in principle run
a Linux VM with KVM for Firecracker. That is complex and gains little over Apple `container`.

### 10. Microsoft Execution Containers (MXC), GitHub Copilot sandboxes

Windows Developer blog, 2026-10-07: MXC is "a policy-driven execution layer for untrusted code", open source in Rust
(`github.com/microsoft/mxc`; licence not stated on the page, so UNVERIFIED). On macOS it offers only the *process
container*, which is built on Seatbelt. Session containers and microVMs are Windows/Linux only. The blog lists Copilot,
Codex, OpenClaw, Replit, LM Studio and Unsloth as users, and says Claude Code will add support later. GitHub Copilot's
local sandboxes (public preview, June 2026) are built on MXC. On a Mac it adds nothing over srt or Codex's Seatbelt yet.

## Recommendation for the fleet

1. **Tier A (trusted repo, trusted prompt):** worktree per agent + the agent's own Seatbelt sandbox (Claude
   `sandbox.enabled` strict mode, or Codex `workspace-write`), with network through **one mux-controlled egress proxy**
   (`srt-proxy` + a mux decider) and `HTTPS_PROXY` set for the agent.
2. **Tier B (agent reads issues, web pages or third-party code):** one Apple `container` VM per agent on its own
   `--internal` network, the workspace bind-mounted, egress only via the same proxy, model calls only to mux
   (`ANTHROPIC_BASE_URL` / `OPENAI_BASE_URL` → `host.container.internal:7070`). No secrets inside the VM. The proxy or
   mux injects them (see `fleet-ops.md`).
3. **Tier C (Apple-platform builds):** at most 2 Tart or Lume macOS VMs.
4. Budget agent VMs in mux's memory guard next to the llama-servers. Recycle VMs after each task (no ballooning).

## Sources

- apple/container @ 16e8d48 (README, docs/technical-overview.md, docs/networking.md, docs/host-integration.md,
  docs/container-machine.md, docs/command-reference.md). Tags via `git ls-remote`.
- anthropic-experimental/sandbox-runtime @ 0bbebed (README.md, docs/srt-proxy.md).
- <https://code.claude.com/docs/en/sandboxing> (2026-11-17).
- openai/codex @ 59ac39a (codex-rs/core/README.md, codex-rs/network-proxy/README.md, codex-rs/app-server/README.md,
  codex-rs/model-provider-info/src/lib.rs, codex-rs/prompts/templates/permissions/sandbox_mode/*).
- dagger/container-use @ 2e43e62 (README.md, docs/environment-workflow.mdx).
- cirruslabs/tart @ 6430e84 (LICENSE, README.md, docs/orchard/using-orchard-cli.md).
- trycua/cua @ b3af029 (libs/lume/README.md, libs/lumier/README.md).
- Docker: <https://www.docker.com/blog/why-microvms-the-architecture-behind-docker-sandboxes/> (2026-04-16);
  <https://docs.docker.com/ai/sandboxes/>; <https://www.docker.com/blog/introducing-cloud-sandboxes/>.
- OrbStack licensing: <https://docs.orbstack.dev/licensing>, <https://docs.orbstack.dev/faq>.
- Microsoft MXC: <https://blogs.windows.com/windowsdeveloper/2026/10/07/microsoft-execution-containers-policy-driven-containment-for-ai-agents/>;
  GitHub changelog 2026-06-23 "Cloud and local sandboxes for GitHub Copilot".
- E2B: <https://raw.githubusercontent.com/e2b-dev/infra/main/self-host.md> (Linux + KVM). Licences read from
  raw LICENSE files (e2b-dev/infra, e2b-dev/E2B, abiosoft/colima, kubernetes-sigs/agent-sandbox: Apache-2.0 / MIT).
- Daytona status: secondary (upstash.com/blog/best-daytona-alternatives, nightona README). **UNVERIFIED.**
