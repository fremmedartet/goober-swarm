import asyncio, json
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, PlainTextResponse
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse
from agents import AgentManager
from db import SwarmDB
from git_fs import WorkspaceManager
from protocol import SwarmOrchestrator

STATIC_DIR = Path(__file__).parent / "static"
db = SwarmDB("/home/aiuser/workspace/.goober_swarm.db")
ws_mgr = WorkspaceManager("/home/aiuser/workspace")
agent_mgr = AgentManager("/home/aiuser/workspace", db)
swarm = SwarmOrchestrator(agent_mgr, ws_mgr, db)

app = FastAPI(title="Goober Swarm Orchestrator")
mcp = FastMCP("GooberSwarm", host="0.0.0.0", port=5762)

@mcp.tool()
async def submit_task(goal: str, lead_agent: str = "") -> str:
    """Submit a coding or research goal to the Goober AI swarm."""
    return f"Submitted task {await swarm.submit_task(goal, lead_agent or None)}"

@mcp.tool()
def get_swarm_status() -> str:
    """Return status, talents, and tasks for all Goober AI agents."""
    return json.dumps({"active_repo": str(ws_mgr.active_repo), "agents": agent_mgr.all_states(), "tasks": swarm.tasks}, indent=2)

@mcp.tool()
def get_conversation_log(limit: int = 30) -> str:
    """Return recent UCP-1 messages between agents."""
    return json.dumps([m.to_dict() for m in list(swarm.feed)[-limit:]], indent=2)

@mcp.tool()
async def message_agent(agent_name: str, message: str) -> str:
    """Send a direct message to a Goober AI."""
    await swarm.send_direct(agent_name, message, sender="MCP_CLIENT")
    return f"Queued message to {agent_name.upper()}"

@mcp.tool()
def git_clone_repo(repo_url: str, branch: str = "") -> str:
    """Clone a GitHub repository into the VM workspace."""
    return ws_mgr.clone_repo(repo_url, branch)

@mcp.tool()
def git_push_changes(commit_message: str, branch: str = "ai-goober-swarm") -> str:
    """Commit and push workspace changes to GitHub."""
    return ws_mgr.git_commit_and_push(commit_message, branch)

@mcp.tool()
async def browse_url(url: str, mode: str = "text") -> str:
    """Render a URL in the VM's shared headless Chrome (isolated context) and return 'text' or 'html'."""
    proc = await asyncio.create_subprocess_exec(
        "/usr/local/bin/shared-browser", mode, url,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    out, err = await asyncio.wait_for(proc.communicate(), timeout=45)
    if proc.returncode != 0:
        return f"Browser error: {err.decode(errors='replace').strip()}"
    return out.decode(errors="replace")[:30000]

@mcp.tool()
async def browser_eval(url: str, js_expr: str) -> str:
    """Open URL in the shared headless Chrome (isolated context), evaluate a JS expression, and return JSON/text."""
    proc = await asyncio.create_subprocess_exec(
        "/usr/local/bin/shared-browser", "eval", url, js_expr,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    out, err = await asyncio.wait_for(proc.communicate(), timeout=45)
    if proc.returncode != 0:
        return f"Browser eval error: {err.decode(errors='replace').strip()}"
    return out.decode(errors="replace")[:30000]


@app.on_event("startup")
async def startup_event():
    asyncio.create_task(mcp.run_sse_async())

class TaskReq(BaseModel): goal: str; lead_agent: Optional[str] = None
class DirectMsgReq(BaseModel): agent_name: str; message: str
class StdinReq(BaseModel): text: str
class GitCloneReq(BaseModel): repo_url: str; branch: str = ""
class GitPushReq(BaseModel): commit_message: str; branch: str = "ai-goober-swarm"

@app.get("/", response_class=HTMLResponse)
async def index(): return (STATIC_DIR / "index.html").read_text(encoding="utf-8")

@app.get("/llms.txt", response_class=PlainTextResponse)
async def llms_txt():
    u = "http" + "://127.0.0.1"
    return f"# Goober Swarm\nMCP SSE: {u}:5762/sse\nHTTP API: {u}:5700\nTools: submit_task, get_swarm_status, get_conversation_log, message_agent, git_clone_repo, git_push_changes\n"

@app.get("/api/status")
async def api_status():
    return {"active_repo": str(ws_mgr.active_repo), "git_status": ws_mgr.git_status(), "agents": agent_mgr.all_states(), "tasks": list(swarm.tasks.values()), "feed": [m.to_dict() for m in list(swarm.feed)[-100:]]}

@app.post("/api/tasks")
async def api_submit_task(req: TaskReq): return {"task_id": await swarm.submit_task(req.goal, req.lead_agent)}

@app.post("/api/message")
async def api_direct_message(req: DirectMsgReq): await swarm.send_direct(req.agent_name, req.message); return {"ok": True}

@app.post("/api/probe")
async def api_probe(): asyncio.create_task(swarm.probe_talents()); return {"ok": True}

@app.post("/api/health-check")
async def api_hc(): asyncio.create_task(agent_mgr.health_check_all()); return {"ok": True}

@app.post("/api/agents/{name}/auth")
async def api_auth(name: str):
    if not agent_mgr.get(name): raise HTTPException(404)
    await agent_mgr.start_interactive_auth(name); return {"ok": True}

@app.post("/api/git/auth")
async def api_git_auth():
    await agent_mgr.start_interactive_auth("DERP", custom_cmd=["gh", "auth", "login", "-p", "https", "-w"]); return {"ok": True}

@app.post("/api/agents/{name}/stdin")
async def api_stdin(name: str, req: StdinReq):
    if not agent_mgr.send_stdin(name, req.text): raise HTTPException(400)
    return {"ok": True}

@app.post("/api/agents/{name}/reset")
async def api_reset(name: str):
    agent_mgr.reset_context(name, "Manual reset."); return {"ok": True}

@app.post("/api/git/clone")
async def api_clone(req: GitCloneReq): return {"output": ws_mgr.clone_repo(req.repo_url, req.branch)}

@app.post("/api/git/push")
async def api_push(req: GitPushReq): return {"output": ws_mgr.git_commit_and_push(req.commit_message, req.branch)}

@app.get("/api/logs/{name}/stream")
async def stream_logs(name: str):
    a = agent_mgr.get(name)
    if not a: raise HTTPException(404)
    q: asyncio.Queue = asyncio.Queue(maxsize=200)
    a.subs.append(q)
    async def gen():
        try:
            if a.buf: yield {"data": json.dumps({"chunk": "".join(a.buf)})}
            while True: yield {"data": json.dumps({"chunk": await q.get()})}
        except asyncio.CancelledError: pass
        finally:
            if q in a.subs: a.subs.remove(q)
    return EventSourceResponse(gen())
