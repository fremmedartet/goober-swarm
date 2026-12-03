The web app lives at **http://127.0.0.1:5700**. It has three tabs; the **?** next to a control links to its section here.

## Header {#header}

- **N/{{n_goobers}} Goobers ready**: how many passed their last health ping.
- **⏻ SWARM ON/OFF** {#swarm-switch-ui}: the global switch, see [Swarm on/off](concepts.html#swarm-switch).
- **Copy MCP JSON / Copy AI Prompt**: config for using the swarm from an AI client, see [MCP](mcp.html).

## Tasks tab {#tasks-tab}

### New task {#new-task}

Describe real work and press **🚀 Start task** (or Ctrl+Enter). **Auto lead** picks the lead for you; choose a Goober
to make it lead instead. You're taken to the task's chat.

### Demo task and Conversation {#demo-conversation}

**🎨 Demo task** and **🗣 Conversation** use the text in the box as theme or topic (or pick one if it's empty). See
[Demo tasks](concepts.html#demo) and [Conversations](concepts.html#conversation).

### Task cards {#task-cards}

Each card shows status, goal, lead (or participants), turns, subtasks done, and elapsed time; a progress bar; who is
working right now; the subtasks ([icons](concepts.html#subtasks)); and the result. Filter with **all / active /
finished**. Click a card to open its chat.

### Task controls {#task-controls}

- **⏸ Off / ▶ On**: pause or resume this task ([details](concepts.html#pause-resume)).
- **Cancel**: stop it for good.
- **▶ Open**: view what a demo task built (served from the workspace at `/view/...`).

## Chat tab {#chat-tab}

The selected task on top (with all its controls and subtasks), then its conversation: the user's messages on the
right, Goobers' messages on the left with their colour and avatar, and small grey lines for file reads/writes and git.

### Messaging {#messaging}

- In a task: your message goes to its **lead** as a follow-up (and reopens a finished task).
- `@NAME message` talks to one Goober directly, outside the task {#direct-messages}.
- With no task selected, the chat shows all swarm activity and your message starts a new task.

## Terminals tab {#terminals-tab}

One card per Goober with its **live terminal** (a real Linux terminal, streamed into the page). Greyed-out cards are
CLIs that aren't installed in the VM.

### Card buttons {#terminal-buttons}

| Button | What it does |
|---|---|
| **Auth** | runs the CLI's own login in this terminal ([signing in](#auth)) |
| **TUI** | opens the CLI's interactive UI on the *same* conversation the swarm uses (Antigravity & OpenCode Goobers) |
| **Shell** | a bash shell in the workspace |
| **Ping** | health check this Goober: `[READY]` or `[NEEDS_AUTH]` |
| **Kill** | stop whatever it's running |
| **Reset** | forget its conversation and reset its turn counter |

The status line shows the state (`IDLE`, `RUNNING`, `INTERACTIVE`, `COOLDOWN`, `ERROR`), turns used, `⌨ live` while
a terminal session is open, and `● session` when a persistent conversation is running.

### Signing in {#auth}

Click **Auth** and follow what the CLI prints. The input box under the terminal is smart:

- **Device codes**: a **📋 code** button appears next to the 🔗 link; click to copy, then open the link.
- **API keys** you paste are recognised by prefix and saved as the right key (see [keys](configuration.html#keys)).
- **http://localhost:… callback URLs**: if a browser login ends on a localhost page that won't load, paste that URL;
  it's replayed inside the VM where the CLI is listening.
- Anything else is typed into the terminal followed by Enter.

You can also type straight into the terminal. Copy: select text (it's copied), or Ctrl+C with a selection; Ctrl+C
without one interrupts. Ctrl+Shift+C / Ctrl+Shift+V always copy / paste. Each Goober's sign-in steps are on
[The Goobers](goobers.html).

### Keys & models {#keys}

Save API keys (or `<NAME>_MODEL` overrides) into the VM. Values are masked once saved; an empty value deletes the
key. See [Configuration](configuration.html#keys).

### Swarm buttons {#swarm-buttons}

- **DM**: message one Goober directly.
- **Health Check** {#health-check}: ping every installed Goober and update `[READY]` / `[NEEDS_AUTH]`.
- **Probe Talents** {#probe-talents}: ask each ready Goober for its strengths; leads use these to pick helpers.

### Git {#git}

**GitHub Login** runs `gh auth login` in DERP's terminal. **Clone** puts a repo in the workspace and makes it the
active repo (the one Goobers work in). **Commit & Push** commits everything and pushes to the `ai-goober-swarm` branch.
