Goobers never touch files or git themselves: they answer in **UCP-1**, a tiny tag protocol, and the orchestrator
carries it out. Tags must start a line; everything else in a reply is ignored.

## Tags {#tags}

{{tags}}

`@WRITE` is followed by a fenced code block containing the **full** file:

```text
@WRITE:src/hello.py
‍```python
def hello(name):
    return f"Hello, {name}!"
‍```
@DONE:Added hello()
```

## What the orchestrator does {#execution}

- `@READ` and `@GIT` results, and any write errors, come back to the same Goober on its next turn.
- `@TO` creates a [subtask](concepts.html#subtasks) and queues the brief for that teammate; helpers can't use it.
- A helper's `@DONE` / `@BLOCKED` goes back to the lead with a list of parts still running.
- The lead's `@DONE` finishes the task once all delegated parts have reported.
- Paths are relative to the active repo; nothing outside the workspace (or secret files) can be read or written.

## Prompts {#prompts}

The lead is told its teammates' talents, the repo tree, the goal, the subtasks so far and the latest message, and to
delegate only sizeable independent parts. A helper sees the overall goal as context, its own brief, and the rule to do
only that part. See `build_prompt` in `orchestrator/protocol.py`.

## Limits {#limits}

{{limits}}
