import asyncio, re, time
from collections import deque
from dataclasses import dataclass
from typing import Deque, Dict, List, Optional
from agents import AgentManager
from db import SwarmDB
from git_fs import WorkspaceManager

BT3 = chr(96) * 3
WRITE_RE = re.compile(r"@WRITE:([^\n]+)\n" + BT3 + r"[a-zA-Z0-9_-]*\n([\s\S]*?)\n" + BT3)
CMD_RE = re.compile(r"^@(TO|READ|GIT|DONE|BLOCKED):(.*)$", re.MULTILINE)

@dataclass
class SwarmMessage:
    ts: float
    sender: str
    target: str
    kind: str
    body: str
    def to_dict(self) -> dict:
        return {"ts": self.ts, "sender": self.sender, "target": self.target, "kind": self.kind, "body": self.body}

class SwarmOrchestrator:
    def __init__(self, agents: AgentManager, ws: WorkspaceManager, db: SwarmDB):
        self.agents, self.ws, self.db = agents, ws, db
        self.feed: Deque[SwarmMessage] = deque([SwarmMessage(**m) for m in db.load_messages(200)], maxlen=300)
        self.tasks: Dict[str, dict] = db.load_tasks()
        self.running = False
        self.inbox: asyncio.Queue = asyncio.Queue()

    def log_msg(self, sender: str, target: str, kind: str, body: str):
        ts = time.time()
        self.feed.append(SwarmMessage(ts, sender, target, kind, body))
        self.db.append_message(ts, sender, target, kind, body)

    def roster_summary(self) -> str:
        return "\n".join(f"- {a.config.name} [{a.status}/{a.auth_status}]: {a.talents}" for a in self.agents.agents.values())

    def build_prompt(self, name: str, sender: str, goal: str, msg: str) -> str:
        a = self.agents.get(name)
        s = f"Prior summary: {a.session_summary}\n" if a and a.session_summary else ""
        return (
            f"PROTOCOL UCP-1: You are {name}.\nTeammates:\n{self.roster_summary()}\n"
            f"Repo tree:\n{self.ws.list_tree()}\n{s}"
            f"Reply ONLY using tags: @TO:NAME|msg, @READ:path, @WRITE:path\\n{BT3}\\ncode\\n{BT3}, "
            f"@GIT:STATUS|COMMIT:msg|PUSH, @DONE:summary, @BLOCKED:reason\n"
            f"GOAL: {goal}\nFROM {sender}: {msg}"
        )

    async def probe_talents(self):
        self.log_msg("ORCHESTRATOR", "ALL", "SYSTEM", "Probing Goober squad talents...")
        for name, a in self.agents.agents.items():
            if not a.is_available(): continue
            rep = await self.agents.run_prompt(name, f"You are {name}. State your top 3 coding/research strengths in 20 words.", timeout=45)
            if not rep.startswith("@BLOCKED"):
                a.talents = rep.splitlines()[0][:180]
                self.agents.persist(a)
                self.log_msg(name, "ORCHESTRATOR", "TALENT", a.talents)

    def pick_lead(self) -> str:
        for n in ["DERP", "BLEP", "SPLAT", "BONK", "CHONK", "GOOBER", "DOOFUS", "WOBBLE", "SNORT"]:
            a = self.agents.get(n)
            if a and a.is_available() and a.auth_status != "NEEDS_AUTH": return n
        return "DERP"

    async def submit_task(self, goal: str, lead: Optional[str] = None) -> str:
        tid = f"task-{int(time.time())}"
        ld = (lead or self.pick_lead()).upper()
        t = {"id": tid, "goal": goal, "lead": ld, "status": "RUNNING", "steps": 0, "result": "", "created_at": time.time()}
        self.tasks[tid] = t
        self.db.save_task(t)
        self.log_msg("USER", "ORCHESTRATOR", "TASK", f"[{tid}] {goal} (Lead: {ld})")
        await self.inbox.put((tid, "ORCHESTRATOR", ld, goal, goal))
        if not self.running:
            self.running = True
            asyncio.create_task(self._worker())
        return tid

    async def send_direct(self, target: str, msg: str, sender: str = "USER"):
        target = target.upper()
        self.log_msg(sender, target, "DIRECT", msg)
        await self.inbox.put(("direct", sender, target, "Direct instruction", msg))
        if not self.running:
            self.running = True
            asyncio.create_task(self._worker())

    async def _worker(self):
        while True:
            tid, sender, target, goal, body = await self.inbox.get()
            a = self.agents.get(target)
            if not a: continue
            if not a.is_available(): target = self.pick_lead()
            reply = await self.agents.run_prompt(target, self.build_prompt(target, sender, goal, body))
            if tid in self.tasks:
                self.tasks[tid]["steps"] += 1
                self.db.save_task(self.tasks[tid])
            fb: List[str] = []
            for m in WRITE_RE.finditer(reply):
                try: res = self.ws.write_file(m.group(1).strip(), m.group(2))
                except Exception as e: res = f"[FS ERR] {e}"
                self.log_msg(target, "ORCHESTRATOR", "WRITE", f"{m.group(1).strip()} -> {res}")
                fb.append(res)
            routed = False
            for m in CMD_RE.finditer(reply):
                cmd, arg = m.group(1), m.group(2).strip()
                if cmd == "READ":
                    fb.append(f"FILE {arg}:\n{BT3}\n{self.ws.read_file(arg)}\n{BT3}")
                    self.log_msg(target, "ORCHESTRATOR", "READ", arg)
                elif cmd == "GIT":
                    res = self.ws.git_status() if arg.upper() == "STATUS" else self.ws.git_commit_and_push(arg.split(":",1)[-1] or "Swarm update")
                    self.log_msg(target, "ORCHESTRATOR", "GIT", f"{arg} -> {res}")
                    fb.append(res)
                elif cmd == "TO" and "|" in arg:
                    peer, pmsg = [x.strip() for x in arg.split("|", 1)]
                    peer = peer.upper()
                    if self.agents.get(peer):
                        self.log_msg(target, peer, "DELEGATE", pmsg)
                        await self.inbox.put((tid, target, peer, goal, pmsg))
                        routed = True
                elif cmd == "DONE":
                    self.log_msg(target, "ORCHESTRATOR", "DONE", arg)
                    if tid in self.tasks:
                        self.tasks[tid]["status"], self.tasks[tid]["result"] = "DONE", arg
                        self.db.save_task(self.tasks[tid])
                elif cmd == "BLOCKED":
                    self.log_msg(target, "ORCHESTRATOR", "BLOCKED", arg)
            if fb and not routed and (tid not in self.tasks or self.tasks[tid]["status"] == "RUNNING"):
                await self.inbox.put((tid, "ORCHESTRATOR", target, goal, "\n\n".join(fb)))
