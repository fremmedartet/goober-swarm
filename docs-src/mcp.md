The swarm is also an MCP server, so an AI client (Claude, Cursor, …) can hand work to it.

## Connect {#connect}

```json
{
  "mcpServers": {
    "goober-swarm": { "type": "http", "url": "http://127.0.0.1:5762/mcp" }
  }
}
```

Streamable HTTP is at `/mcp`; legacy SSE clients use `http://127.0.0.1:5762/sse`. Only `127.0.0.1` / `localhost`
host headers are accepted (DNS-rebinding protection). The **Copy MCP JSON** button in the web app copies the snippet.

## Tools {#tools}

Generated from the `@mcp.tool` functions in `orchestrator/main.py`.

{{mcp_tools}}

## Typical flow {#flow}

1. `submit_task(goal)` returns a task id.
2. Poll `get_swarm_status()` until the task is `DONE`; read `get_conversation_log()` for what happened.
3. Optionally `git_push_changes(message)`.
