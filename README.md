<p align="center"><img src="docs/img/goobers.png" alt="the Goobers" width="720"></p>

<h1 align="center">Goober Swarm</h1>

<p align="center"><b>A crew of 20 free AI coding agents that build your stuff together, in parallel, inside a safe little VM.</b><br>
<a href="https://sloev.github.io/goober-swarm/">Website</a> · <a href="https://sloev.github.io/goober-swarm/docs/">Docs</a></p>

---

You describe the work. A lead Goober takes it, hands the independent parts to the teammates best suited for them,
and they all build **at the same time**. You watch it happen in your browser, with each Goober's live terminal one tab
away.

- 🆓 **Free tiers only**: Codex, Antigravity, Copilot, Grok, OpenCode, Mistral Vibe, Kilo, Rovo Dev and more.
- ⚡ **Really parallel**: real work, split only where it makes sense, no busywork.
- 🛡 **Sandboxed**: everything runs in a disposable VM; your machine only sees a web page.
- ⏻ **One big off switch**: plus pause, resume and cancel per task.
- 🔌 **MCP server**: let Claude or any MCP client hand work to the swarm.

<p align="center"><img src="docs/img/aquarium.png" alt="Goober Aquarium, built by the swarm in under 10 minutes" width="720"><br>
<sub>Made by the swarm from one click on “🎨 Demo task”: 3 Goobers coding at once, under 10 minutes.</sub></p>

## Try it

On Ubuntu, Linux Mint or Debian, with virtualization turned on:

```bash
git clone https://github.com/sloev/goober-swarm && cd goober-swarm
./vm.sh deps    # one-time: installs qemu, packer and friends
./vm.sh build   # one-time: builds the VM with every agent inside (grab a coffee ☕)
./vm.sh up      # start it
```

Then open **http://127.0.0.1:5700**:

1. **Terminals** tab → click **Auth** on the Goobers you want and follow along. Device codes get a copy button.
2. Click **Health Check**. Working Goobers turn green.
3. **Tasks** tab → hit **🎨 Demo task** and watch them go. Then give them real work.

`./vm.sh down` stops the VM. Your logins and work are kept for next time.

Stuck? Every **?** in the app opens the matching page in the [docs](https://sloev.github.io/goober-swarm/docs/).

## Good to know

- The app has no password of its own, so it only listens on your own machine (`127.0.0.1`). Keep it that way.
- Your API keys are stored inside the VM, never in this repo.
- Some free models (marked 🔍) log prompts. Don't give those Goobers secrets.

## Hacking on it

The orchestrator is plain Python + one HTML file in `orchestrator/`, live-reloaded inside the VM when you save.
See [Development](https://sloev.github.io/goober-swarm/docs/development.html). After changing the code, run
`python3 scripts/gen_docs.py` to regenerate the docs.
