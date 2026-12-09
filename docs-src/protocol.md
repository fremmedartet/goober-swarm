Goobers never touch files or git themselves: they answer in **UCP-1**, a tiny tag protocol, and the orchestrator
carries it out. Tags must start a line; everything else in a reply is ignored.

## Tags {#tags}

{{tags}}

`@SHOT` example: the page at phone size, then click a button and record its animation:

```text
@SHOT:demos/pricing/index.html mobile | click #billing-switch; record 6 250
```

`@WRITE` is followed by a fenced code block containing the **full** file:

```text
@WRITE:src/hello.py
‍```python
def hello(name):
    return f"Hello, {name}!"
‍```
@DONE:Added hello()
```

`@EDIT` changes part of an existing file. Each hunk's SEARCH text must match exactly once; if any hunk doesn't, nothing
is changed and the Goober is told why:

```text
@EDIT:src/hello.py
‍```
<<<<<<< SEARCH
    return f"Hello, {name}!"
=======
    return f"Hello, {name}! 👋"
>>>>>>> REPLACE
‍```
```

`@RUN` takes more than one line as a heredoc (`@RUN:python3 - <<'PY'`, the script, then `PY`) or as `@RUN:` followed
by a fenced block.

`@READ:path` returns small files whole. A big file comes back as its first lines, numbered, with the line range to ask
for next; `@READ:path:200-400` returns just those lines.

## What the orchestrator does {#execution}

- `@READ`, `@SEARCH`, `@DIFF`, `@FETCH`, `@RUN`, `@SHOT` and `@GIT` results, and any write errors, come back to the
  same Goober on its next turn. One turn's results are capped at 60,000 characters. A helper's `@DONE` sent in the
  same turn as its reads is held until it has seen their results.
- Tool-call markup that some models leak after a tag (`</tool_call:…>` and the like) is removed before anything runs.
- `@SPLIT` creates a [subtask](concepts.html#subtasks) and the orchestrator [chooses](concepts.html#choosing) who does
  it; `@TO` gives it to one named teammate. Helpers can't use either. A lead that splits again while parts are
  running is told which are still open; `@CANCEL:s4,s5` stops the ones it no longer needs (their late reports are
  ignored). Messages meant for the lead follow it when the lead changes.
- Changing how a Goober's CLI is run? `@RUN` the exact command with a trivial prompt before proposing it: a flag
  that appears in `--help` can still reject the value you give it.
- `@RUN` and `@SERVE` follow your [run permissions](concepts.html#running), but these permissions are authorization prompts, not a sandbox. Both currently launch shell commands directly as `aiuser` in the VM; the general command path is not connected to `RestrictedExecutor`/Bubblewrap. Environment-variable filtering does not stop a command from reading files that `aiuser` can access, including credential stores, CLI login state, browser data, and the mounted orchestrator source. Treat commands and repository scripts as fully trusted code; do not run untrusted repositories or commands here. `@SERVE` processes are stopped when the task ends, but that lifecycle does not provide filesystem or privilege isolation.
- `@SHOT` screenshots a repo file or `http://localhost:PORT` ([seeing the work](concepts.html#seeing)); `@FETCH`
  renders a web page in the same browser and returns it as markdown, marked as untrusted data. The initial URL is
  checked, but redirects and subresource requests are not independently checked, and DNS may change before Chrome
  connects. This is not a complete SSRF boundary; do not use either command with untrusted destinations.
- `@ASK` puts a question to you and waits; your answer goes to the asker.
- A helper's `@DONE` / `@BLOCKED` goes back to the lead with a list of parts still running.
- The lead's `@DONE` finishes the task once all delegated parts have reported.
- Paths are relative to the active repo; nothing outside the workspace (or secret files) can be read or written.

## Prompts {#prompts}

The lead is told its teammates' talents, the repo tree, the goal, the subtasks so far and the latest message, and to
delegate only sizeable independent parts. A helper sees the overall goal as context, its own brief, and the rule to do
only that part. See `build_prompt` in `orchestrator/protocol.py`.

## Limits {#limits}

{{limits}}
