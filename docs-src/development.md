## Repository layout {#layout}

| Path | Contents |
|---|---|
| `orchestrator/main.py` | FastAPI app: web UI, HTTP API, MCP server, terminal websocket |
| `orchestrator/agents.py` | the Goober roster and how each CLI is run (terminals, sessions, auth, health) |
| `orchestrator/protocol.py` | the swarm: queues, leads, subtasks, UCP-1, on/off, demos, conversations |
| `orchestrator/db.py` | SQLite persistence |
| `orchestrator/git_fs.py` | sandboxed workspace file access and git |
| `orchestrator/static/index.html` | the web app (single file, no build step) |
| `scripts/provision.sh` | everything installed into the base image |
| `packer/` | Packer template and cloud-init |
| `docs/` | GitHub Pages: project page + these docs (generated into `docs/docs/`) |
| `docs-src/` | the hand-written parts of these docs |

## Hot reload {#hot-reload}

The host's `orchestrator/` folder is mounted into the VM; the service runs uvicorn with `--reload` (polling, because
9p mounts don't deliver file events). Save a file on the host and the orchestrator restarts within a few seconds.
Running tasks are [paused, not lost](concepts.html#restarts).

Logs: `ssh -p 2222 aiuser@127.0.0.1 journalctl -u ai-orchestrator -f`

## Adding a Goober {#add-goober}

1. Install its CLI in `scripts/provision.sh` (and in the running VM).
2. Add an `AgentConfig` to `ROSTER` in `orchestrator/agents.py`. `{prompt}` and `{model}` in commands are substituted.
3. Optionally add it to `LEAD_ORDER` in `orchestrator/protocol.py`.
4. Regenerate the docs.

`AgentConfig` fields:

{{agent_fields}}

## Regenerating these docs {#docs}

```bash
python3 scripts/gen_docs.py          # write docs/docs/
python3 scripts/gen_docs.py --check  # fail if they're out of date
```

The generator uses only the Python standard library. Reference sections (roster, API, MCP tools, tags, limits,
commands, ports, keys) are read from the code; prose comes from `docs-src/*.md`.
