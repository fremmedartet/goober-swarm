The web app lives at **http://127.0.0.1:5700**. It has three tabs; the **?** next to a control links to its section here.

## Header {#header}

- **N/{{n_goobers}} Goobers ready**: how many passed their last health ping.
- **⚠ N to approve**: commands waiting for your OK; click to jump there ([running commands](concepts.html#running)).
- **with … from supernihil**: who made this.
- **⏻ SWARM ON/OFF** {#swarm-switch-ui}: the global switch, see [Swarm on/off](concepts.html#swarm-switch).
- **Copy MCP JSON / Copy AI Prompt**: config for using the swarm from an AI client, see [MCP](mcp.html).

## Tasks tab {#tasks-tab}

### New task {#new-task}

Describe real work and press **🚀 Start task** (or Ctrl+Enter). With **🗳 Auto** the orchestrator chooses the lead
([how](concepts.html#choosing)); pick a Goober to make it lead instead. You're taken to the task's chat.

### Templates {#templates}

One click for common jobs. The text in the box is added to the template:

| Button | The swarm will |
|---|---|
| 🧪 Fix failing tests | run the tests, fix the code, re-run until green |
| 📚 Write docs for… | write or update README and docstrings for what you typed |
| 🔎 Review the repo | fix clear bugs, list the rest in `REVIEW.md` |
| ✨ Add a feature… | build what you typed, with tests |
| 🎨 Design loop… | build the UI you typed, then screenshot, fix, repeat ([seeing the work](concepts.html#seeing)) |

### Settings {#settings}

**⚙ Orchestration settings** (saved in the VM):

- **Choosing who works**: *Bidding* asks candidates to score themselves; *Quick* uses talents and track record only
  ([details](concepts.html#choosing)).
- **Review before done**: a second Goober reviews changed files before a task finishes ([details](concepts.html#review)).
- **Running commands**: off / ask me / allow everything, plus the **always allowed** list; type a pattern and
  press Add, × removes one ([details](concepts.html#running)).

### Demo task and Conversation {#demo-conversation}

**🎨 Demo task** and **🗣 Conversation** use the text in the box as theme or topic (or pick one if it's empty). See
[Demo tasks](concepts.html#demo) and [Conversations](concepts.html#conversation).

### Task cards {#task-cards}

Each card shows status, goal, lead (or participants), turns, subtasks done, and elapsed time; a progress bar; who is
working right now and for how long; whether a Goober is waiting for your answer or a command for your approval; the
subtasks ([icons](concepts.html#subtasks)); and the result. Filter with **all / active / finished**; **🗑 Clear
finished** deletes every finished task. Click a card to open its chat.

### Task controls {#task-controls}

- **⏸ Off / ▶ On**: pause or resume this task ([details](concepts.html#pause-resume)).
- **Cancel**: stop it for good.
- **↻ Retry** (failed or stopped tasks): hand it to a different lead, continuing from the current state.
- **🗑**: delete the task and its messages (asks first). Files the swarm wrote stay in the workspace.
- **▶ Open**: view what a demo task built (served from the workspace at `/view/...`).
- **↻** on a subtask (open task): redo that part, with someone else.

### Files {#files}

An open task lists the files it changed; click one to open it in a new tab.

## Chat tab {#chat-tab}

The selected task on top (with all its controls and subtasks), then its whole conversation: your messages on the
right, Goobers' on the left with their colour and avatar, and small grey lines for file reads/writes, searches, web
fetches and git. Code is shown as code. The chat stays pinned to the newest message until you scroll up; then a
**↓ new messages** button takes you back. With notifications allowed, the browser tells you when a task finishes or
needs you, and the tab title counts what you missed.

### Screenshots {#screenshots}

📸 messages show what a Goober looked at with `@SHOT`: the page, the size, the steps it took, and the frames. Click an
image to enlarge it; **▶ play** runs a recording. Problems the layout check found are listed underneath
([seeing the work](concepts.html#seeing)).

**Show them yours:** paste an image (Ctrl+V), drop one on the chat, or click **📎**. Text in the box goes with it as a
caption. The lead gets it; Goobers that can see get the image itself.

### Questions and approvals {#run-approvals}

- **❓ asks you**: a Goober needs something only you know. Your next message in the task goes to it.
- **wants to run**: a command waiting for your OK ([running commands](concepts.html#running)). **✓ Allow once**,
  **✓ Always allow…** (edit the pattern, e.g. `npm test` or `pytest*`), or **✗ Deny**. Output shows up as ▶ lines.

### Messaging {#messaging}

- In a task: your message goes to its **lead** as a follow-up (and reopens a finished task), or to the Goober that asked
  you a question.
- `@NAME message` talks to one Goober directly, outside the task {#direct-messages}.
- With no task selected, the chat shows all swarm activity and your message starts a new task.

### Chat commands {#chat-commands}

Type `/` or `+` to see them:

| Command | What it does |
|---|---|
| `+ text` | add a subtask; the orchestrator picks who does it |
| `+ @NAME text` | add a subtask for one Goober |
| `/retry s3` | redo subtask s3 (with someone else) |
| `/retry` | hand the task to a different lead |
| `/pause` · `/resume` | switch the task off / on |
| `/cancel` · `/delete` | cancel / delete the task |
| `/help` | list the commands |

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
a terminal session is open, and `● session` when a persistent conversation is running. The second line shows its
talents, **👁 sees** if it passed the [vision check](concepts.html#talents), and its **track record**: parts done ✓,
blocked or failed ✗, average seconds per turn, and 🪑 *benched* after three failures in a row.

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
- **Probe Talents** {#probe-talents}: ask each ready Goober for its strengths and re-run the vision check now (the
  orchestrator also does this by itself, gently, in the background).

### Git {#git}

**GitHub Login** runs `gh auth login` in DERP's terminal. **Clone** puts a repo in the workspace and makes it the
active repo (the one Goobers work in). **Commit & Push** commits everything and pushes to the `ai-goober-swarm` branch.
