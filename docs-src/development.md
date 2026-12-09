## Repository layout {#layout}

| Path | Contents |
|---|---|
| `orchestrator/main.py` | FastAPI app: web UI, HTTP API, MCP server, terminal websocket |
| `orchestrator/agents.py` | the Goober roster and how each CLI is run (terminals, sessions, auth, health) |
| `orchestrator/protocol.py` | the swarm: queues, leads, subtasks, UCP-1, on/off, demos, conversations |
| `orchestrator/db.py` | SQLite persistence |
| `orchestrator/git_fs.py` | sandboxed workspace file access and git |
| `orchestrator/browser.py`, `shot.js` | `@SHOT` / `@FETCH`: the VM's headless Chrome via puppeteer-core |
| `orchestrator/static/index.html` | the web app (single file, no build step) |
| `scripts/provision.sh` | everything installed into the base image |
| `packer/` | Packer template and cloud-init |
| `scripts/appimage/`, `scripts/build_appimage.sh` | the AppImage launcher and its build |
| `.github/workflows/appimage.yml` | builds the AppImage and publishes it as the only release |
| `docs-src/` | prose for these docs (hand-written; the reference parts are read from the code) |

## Hot reload {#hot-reload}

The host's `orchestrator/` folder is mounted into the VM; the service runs uvicorn with `--reload` (polling, because
9p mounts don't deliver file events). Save a file on the host and the orchestrator restarts within a few seconds.
Running tasks [carry on by themselves](concepts.html#restarts), but the turn that was running is redone, so
save in batches while the swarm is busy.

Logs: `ssh -p 2222 aiuser@127.0.0.1 journalctl -u ai-orchestrator -f`

## Adding a Goober {#add-goober}

1. Install its CLI in `scripts/provision.sh` (and in the running VM).
2. Add an `AgentConfig` to `ROSTER` in `orchestrator/agents.py`. `{prompt}` and `{model}` in commands are substituted.
3. Optionally add it to `LEAD_ORDER` in `orchestrator/protocol.py`.
4. Regenerate the docs.

`AgentConfig` fields:

{{agent_fields}}

## The AppImage {#appimage}

`scripts/build_appimage.sh` packs the git-tracked scripts (no VM images) with a launcher (`scripts/appimage/AppRun`)
into `dist/GooberSwarm-x86_64.AppImage`. It downloads `appimagetool` into `.tools/` the first time. The launcher
copies the scripts to `~/.local/share/goober-swarm`, runs `./vm.sh deps` and `./vm.sh build` in a terminal window
when needed, starts the VM with `GOOBER_HEADLESS=1 ./vm.sh up`, opens the app in Chrome/Chromium `--app` mode with its
own profile (falling back to the default browser), and stops the VM when that window closes. `--down` stops the VM,
`--dir` prints the data folder.

Releasing: push a tag (`git tag v2.1.0 && git push origin v2.1.0`) or run the *AppImage release* workflow by hand. It
builds the AppImage, publishes it, and **deletes every older release**, so
`releases/latest/download/GooberSwarm-x86_64.AppImage` always points at the newest one.

## Regenerating these docs {#docs}

The website lives in its own repo,
[goober-swarm.github.io](https://github.com/goober-swarm/goober-swarm.github.io), served from its `docs/` folder: the
landing page (`docs/index.html`) is written by hand there; these docs (`docs/docs/`) and the landing page's Goober
gallery are generated from this repo's code and `docs-src/`. The site repo regenerates them by itself every 30
minutes and on demand (its `.github/workflows/docs.yml`: Actions → docs → Run workflow). To do it by hand:

```bash
git clone https://github.com/goober-swarm/goober-swarm.github.io ../goober-swarm.github.io
python3 scripts/gen_docs.py          # write the site's docs/docs/ and gallery
python3 scripts/gen_docs.py --check  # fail if they're out of date
```

`GOOBER_SITE=/path/to/site/docs` points it elsewhere. The generator uses only the Python standard library. Reference sections (roster, API, MCP tools, tags, limits,
commands, ports, keys) are read from the code; prose comes from `docs-src/*.md`.

## Self-development & handover {#selfdev}

The swarm can already work on repositories, including this one: `git_clone_repo` / `git_push_changes` over MCP,
`gh auth login` in any idle terminal, hot reload carrying host edits into the running VM, and a test suite that
runs in under a second without services or keys. Goober Scout closes the loop on the roster side: the swarm can
discover free models and propose candidate Goobers, and a human approves them. That is most of what "the swarm
maintaining itself" needs. What remains is policy and plumbing; the table below is the gap analysis behind the
current roadmap, in priority order.

### The gaps, prioritized {#selfdev-gaps}

| # | Gap | Why it matters | The fix, concretely |
|---|---|---|---|
| 1 | No branch protection or PR gate | A Goober with `gh` auth can push `main` directly, and `tests.yml` runs after the push: a broken push lands before anyone looks at it | Protect `main` (require the `tests` check), and make the swarm's push helper open a PR and merge only when CI is green |
| 2 | No issue → task bridge | Work enters only when a human types it into the app or MCP; the swarm cannot pick up its own backlog | A small watcher: issues labelled `goober:build` become `submit_task` calls with the issue body as the goal, and the result is commented back on the issue |
| 3 | Self-edit policy is implicit | `@RUN` gating exists, but nothing stops a Goober editing `orchestrator/` while hot reload makes the change live mid-task | A `selfdev` setting: edits to `orchestrator/` land on a branch only, and the orchestrator restarts on them only after a green test run |
| 4 | Scout HTTP endpoints lack integration tests | The Scout pipeline has 29 unit checks, but the six `/api/discovery/scout` endpoints are untested: an auth or CSRF regression there would be silent | `TestClient` coverage for the six endpoints (authentication required, 422 on bad config, the approve/reject flows) |
| 5 | Updates are manual | The release is rolling, but an installed swarm never learns that a new version exists | In-app "check for update" plus an `--update` flag in the AppImage launcher |
| 6 | One platform | The AppImage is Linux-only; Windows and macOS users have no path, mostly because the VM rides on QEMU | A packaging study per OS: WSL2 on Windows, QEMU/HVF on macOS, or a remote-VM mode that needs no local hypervisor — the study is written: `docs-src/packaging.md` |
| 7 | Non-coding use cases lack tools | The roster and the tags (`@READ`, `@WRITE`, `@RUN`, `@SHOT`) are coding-shaped; marketing, social, blog, email/calendar or personal-assistant work needs broader browser automation, OAuth surfaces and scheduling | A per-use-case tool audit before promising anything |

### Handover checklist {#selfdev-handover}

For the next maintainer or automation session, the state after issue #7's final milestone (2026-12-08):

- **Code**: the registry/Scout milestone is on `main` (head `31bae65`); 179/179 checks are green locally and in CI,
  and every file the milestone touched is byte-identical to the locally tested tree (verified by git blob SHAs).
- **Tests**: `python3 -m unittest discover -s orchestrator/tests` needs no services, no API keys and no VM.
- **Branches**: eight stale branches (`swarm-v2`, the five old `issue-7` branches, `zz-write-probe-delete-me`, and
  the merged feature branch) hold **no unique work** — verified line-by-line against `main` — and can be deleted
  with `git push origin --delete <branch>`; the full command list is in the issue #7 wrap-up comment.
- **Docs**: the site regenerates itself from `main` every 30 minutes, so a `docs-src/` change needs no manual sync.
- **Roadmap**: next in order — packaging beyond Linux, in-app updates, and the per-use-case feasibility review for
  non-coding workloads.
