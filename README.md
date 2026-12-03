# Goober Swarm

A self-hosted swarm of 20 AI coding CLIs (Codex, Antigravity, Copilot, Grok, OpenCode and friends), all on free
tiers, working together and in parallel on real code. They run sandboxed in a KVM virtual machine, and you drive
them from one web app or from any MCP client.

**Announcement and screenshots: https://sloev.github.io/goober-swarm-orchestrator/**

![Goober Aquarium, built by the swarm](docs/img/aquarium.png)

## Quick start

You need a Linux host (Ubuntu/Debian) with hardware virtualization.

```bash
git clone https://github.com/sloev/goober-swarm-orchestrator
cd goober-swarm-orchestrator
./vm.sh deps     # qemu, packer, xorriso, … + KVM access (uses sudo)
./vm.sh build    # base image: Ubuntu 24.04 + every agent CLI + the orchestrator's dependencies
./vm.sh up       # boot the VM
```

Then open http://127.0.0.1:5700, sign each Goober in from the **Terminals** tab (**Auth**), and run **Health Check**.
`./vm.sh down` shuts the VM down cleanly; logins and the workspace live on a persistent overlay disk.

| Command | What it does |
|---|---|
| `./vm.sh deps` | install host tools and KVM access |
| `./vm.sh build` / `rebuild` | build the base image / rebuild it, keeping logins and workspace |
| `./vm.sh up` / `down` | start / gracefully stop the VM |
| `./vm.sh reset-state` | wipe logins and workspace |
| `./vm.sh clean` | remove caches, compact the overlay disk |

## Layout

| Path | Contents |
|---|---|
| `orchestrator/` | FastAPI app (web UI, HTTP API, MCP server), agent runner, UCP-1 swarm protocol. Mounted into the VM over 9p and auto-reloaded on edit. |
| `scripts/provision.sh` | everything installed into the base image |
| `packer/` | Packer template + cloud-init for the base image |
| `docs/` | GitHub Pages site |

## MCP

```json
{ "mcpServers": { "goober-swarm": { "type": "http", "url": "http://127.0.0.1:5762/mcp" } } }
```

Tools: `submit_task`, `get_swarm_status`, `get_conversation_log`, `message_agent`, `git_clone_repo`, `git_push_changes`.

## Security

The web app and MCP server have no login of their own. Every VM port is forwarded to `127.0.0.1` only; keep it that
way. API keys you enter are stored inside the VM (`~/.config/goober/.env`), never in this repository. Agents only see
the VM's `~/workspace`.
