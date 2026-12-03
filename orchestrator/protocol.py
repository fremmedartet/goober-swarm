"""UCP-1: ultra-compact peer-to-peer protocol between Goobers, routed by the orchestrator.

Work model
- Every Goober has its own queue + worker, so different Goobers work IN PARALLEL; one Goober handles one turn at a time.
- The task's LEAD does the work itself by default and delegates (@TO) only sizeable, independent parts to the teammate
  whose talents fit. All @TO lines of one reply run in parallel. Helpers do exactly their part and report @DONE back
  to the lead; they cannot re-delegate (that caused endless ping-pong).
- Reports that pile up for a busy lead are merged into one turn.
- Swarm on/off (global) and pause/resume (per task) stop in-flight turns; their messages are re-queued or parked.
"""
import asyncio, json, random, re, time, traceback
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Deque, Dict, List, Optional, Set
from agents import AgentManager
from db import SwarmDB
from git_fs import WorkspaceManager

BT3 = chr(96) * 3
WRITE_RE = re.compile(r"^@WRITE:[ \t]*([^\n]+?)[ \t]*\n" + BT3 + r"[^\n]*\n([\s\S]*?)\n?" + BT3 + r"[ \t]*$", re.MULTILINE)
CMD_RE = re.compile(r"^@(TO|READ|GIT|DONE|BLOCKED):[ \t]*(.*)$", re.MULTILINE)
MAX_STEPS = 60      # agent turns per work task before we stop it
MAX_NUDGES = 2      # "please answer in UCP-1" retries per task
FEED_SIZE = 500
STATE_FILE = Path.home() / ".config" / "goober" / "swarm.json"
OPEN = ("queued", "running")

LEAD_ORDER = ["DERP", "CHONK", "HONK", "GRONK", "SPLAT", "ZONK", "BLORP", "KLONK", "SNOOT",
              "GLORP", "GOOBER", "DOOFUS", "WOBBLE", "SNORT", "WIBBLE", "PLONK", "PICKLE", "SQUONK", "BLOOP", "FIZZ"]  # agents not listed are tried last

TAGS_HELP = (
    "Reply ONLY with tags, each at the START of a line:\n"
    "  @READ:path            (file or directory; contents come back next turn)\n"
    "  @WRITE:path           followed by a fenced code block with the FULL file content\n"
    "{to_line}"
    "  @GIT:STATUS  or  @GIT:COMMIT:message  (commit + push)\n"
    "  @DONE:summary         when your work is complete\n"
    "  @BLOCKED:reason\n")

DEMO_GOAL = """Build a fun, good-looking animated web page in {d}/ that runs by opening {d}/index.html
(plain HTML/CSS/JS, no libraries, no network, no build step). Theme: {theme}.
Shared contract so parts can be built in parallel:
- {d}/index.html: full-window <canvas id="c">, a title overlay, loads scene.js, creatures.js, interact.js (in that order),
  defines window.Demo = {{canvas, ctx, w, h, t, mouse:{{x,y,down}}, food:[], onFrame:[]}} BEFORE the scripts, keeps w/h
  in sync on resize, and runs requestAnimationFrame calling every fn in Demo.onFrame with (ctx, dt) in order.
- {d}/scene.js: pushes the animated background (gradient, light rays, drifting particles, parallax).
- {d}/creatures.js: pushes a group of cute characters with personality (flocking/wandering, blinking eyes, squash and
  stretch) that chase items in Demo.food.
- {d}/interact.js: click/tap drops food into Demo.food (with a splash effect), hover shows a creature's name, a small
  stats/FPS overlay.
These parts are independent: the lead should write index.html itself and delegate the three scripts in parallel,
then @READ them all, fix any contract mismatches and @DONE."""

CHAT_TOPICS = [
    "If programming languages were animals, which would win in a fight and why",
    "The best way to design a city for robots and humans to share",
    "Tabs vs spaces, settled once and for all, with evidence",
    "What a perfect pizza looks like, engineered from first principles",
    "Pitch the most useless startup idea and then improve each other's pitches",
    "How you would explain the internet to a medieval knight",
    "Plan a heist movie where the vault is protected by a very polite AI",
    "Which fictional spaceship is the best place to work, and what is the on-call rotation like",
]


@dataclass
class SwarmMessage:
    ts: float
    sender: str
    target: str
    kind: str
    body: str
    task_id: str = ""

    def to_dict(self) -> dict:
        return {"ts": self.ts, "sender": self.sender, "target": self.target, "kind": self.kind, "body": self.body,
                "task_id": self.task_id}


@dataclass
class Msg:
    """One queued turn: `target` handles `body` from `sender`. `sub` = subtask id this turn works on."""
    tid: str
    sender: str
    target: str
    goal: str
    body: str
    sub: str = ""
    attempts: int = 0


class SwarmOrchestrator:
    def __init__(self, agents: AgentManager, ws: WorkspaceManager, db: SwarmDB):
        self.agents, self.ws, self.db = agents, ws, db
        self.feed: Deque[SwarmMessage] = deque([SwarmMessage(**m) for m in db.load_messages(FEED_SIZE)], maxlen=FEED_SIZE)
        self.tasks: Dict[str, dict] = db.load_tasks()
        for t in self.tasks.values():  # mid-flight when the server restarted: pause, so the user can resume it
            if t["status"] == "RUNNING":
                t["status"], t["active"] = "PAUSED", []
                for s in t["subtasks"]:
                    if s["status"] in OPEN: s["status"], s["result"] = "cancelled", "interrupted by restart"
                self.db.save_task(t)
        self.queues: Dict[str, asyncio.Queue] = {}
        self.workers: Dict[str, asyncio.Task] = {}
        self.inflight: Dict[str, Set[str]] = {}     # agent -> task ids it is handling right now
        self.stopped: Set[str] = set()               # agents whose current turn we killed on purpose
        self.parked: Dict[str, List[Msg]] = {}       # task id -> messages held while the task is paused
        self.chat_loops: Dict[str, asyncio.Task] = {}
        self._nudges: Dict[str, int] = {}
        self.on = asyncio.Event()
        if self._load_enabled(): self.on.set()

    # ---------- global on/off ----------
    @staticmethod
    def _load_enabled() -> bool:
        try: return bool(json.loads(STATE_FILE.read_text()).get("enabled", True))
        except (OSError, ValueError): return True

    @property
    def enabled(self) -> bool: return self.on.is_set()

    def set_enabled(self, on: bool):
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps({"enabled": on}))
        if on:
            self.on.set()
            self.log_msg("ORCHESTRATOR", "ALL", "SYSTEM", "Swarm switched ON: work resumes.")
        else:
            self.on.clear()
            for name, tids in list(self.inflight.items()):
                if tids: self._stop_agent(name)
            self.log_msg("ORCHESTRATOR", "ALL", "SYSTEM", "Swarm switched OFF: running turns stopped, queued work held.")

    def _stop_agent(self, name: str):
        """Kill the turn an agent is running; its handler re-queues/parks the message instead of failing."""
        if self.agents.kill(name): self.stopped.add(name)

    # ---------- feed ----------
    def log_msg(self, sender: str, target: str, kind: str, body: str, tid: str = ""):
        ts = time.time()
        tid = tid if tid in self.tasks else ""
        self.feed.append(SwarmMessage(ts, sender, target, kind, body, tid))
        self.db.append_message(ts, sender, target, kind, body, tid)

    def _usable(self, a) -> bool:
        """Can take a turn (possibly after waiting for its current one)?"""
        return bool(a) and self.agents.routable(a) and not a.interactive and a.auth_status != "NEEDS_AUTH" \
            and (a.is_available() or a.status == "RUNNING")

    def roster_summary(self, exclude: str = "") -> str:
        out = []
        for a in self.agents.agents.values():
            if a.config.name == exclude or not self._usable(a): continue
            busy = " (busy)" if self.inflight.get(a.config.name) else ""
            out.append(f"- {a.config.name}{busy}: {a.talents}")
        return "\n".join(out) or "(no teammates available)"

    def _open_subs(self, t: Optional[dict]) -> List[dict]:
        return [s for s in t["subtasks"] if s["status"] in OPEN] if t else []

    def _subs_summary(self, t: dict) -> str:
        if not t["subtasks"]: return "none"
        return "; ".join(f"{s['id']} {s['to']}: {s['status']}" for s in t["subtasks"][-12:])

    def build_prompt(self, m: Msg, task: Optional[dict]) -> str:
        name = m.target
        a = self.agents.get(name)
        summ = f"Prior summary: {a.session_summary}\n" if a and a.session_summary else ""
        base = (f"PROTOCOL UCP-1. You are {name}, in a swarm of coding agents doing real work on a real codebase. "
                f"The orchestrator executes your tags; do NOT use your own file/shell tools.\n"
                f"Repo tree:\n{self.ws.list_tree()}\n{summ}")
        # Example tags are indented on purpose so an echoed prompt can never be parsed as commands.
        if not task:
            return (base + f"Teammates:\n{self.roster_summary(name)}\n"
                    + TAGS_HELP.format(to_line="  @TO:NAME|message      ask a teammate (their reply comes back to you)\n")
                    + f"FROM {m.sender}:\n{m.body}")
        if name == task["lead"]:
            return (base + f"You are the LEAD for this goal.\nTeammates and their talents:\n{self.roster_summary(name)}\n"
                    "How to work:\n"
                    "- Do the work yourself by default (@READ, @WRITE). Efficiency matters: no busywork, no ceremony.\n"
                    "- Delegate with @TO only when the goal has sizeable parts that are genuinely independent (separate\n"
                    "  files/modules) and can be built AT THE SAME TIME. Give each to the teammate whose talents fit,\n"
                    "  with exact files it owns and a complete, self-contained brief. All @TO lines in one reply run in\n"
                    "  parallel. Never delegate trivial work and never split work just to involve more agents.\n"
                    "- Teammates' results come back to you. Review them (@READ), integrate and fix.\n"
                    "- @DONE only when the goal is complete and every delegated part has reported back.\n"
                    + TAGS_HELP.format(to_line="  @TO:NAME|brief        delegate one independent part (runs in parallel)\n")
                    + f"GOAL: {m.goal}\nSubtasks so far: {self._subs_summary(task)}\nFROM {m.sender}:\n{m.body}")
        sub = self._sub(task, m.sub)
        brief = sub["msg"] if sub else m.body
        latest = "" if sub and m.body == sub["msg"] else f"\nLATEST MESSAGE FROM {m.sender}:\n{m.body}"
        return (base + f"Lead {task['lead']} assigned you ONE part of a larger goal; other agents are doing the other\n"
                "parts in parallel. Do your part yourself with @READ/@WRITE, touch only the files your brief names,\n"
                "do NOT delegate, and do NOT do other parts. Finish with @DONE:what you did (files), or @BLOCKED:reason.\n"
                + TAGS_HELP.format(to_line="")
                + f"OVERALL GOAL (context only): {m.goal}\nYOUR PART (from {sub['from'] if sub else m.sender}):\n{brief}{latest}")

    # ---------- talents ----------
    async def probe_talents(self):
        self.log_msg("ORCHESTRATOR", "ALL", "SYSTEM", "Probing Goober squad talents...")
        sem = asyncio.Semaphore(3)

        async def _probe(name, a):
            async with sem:
                if not a.is_available() or a.interactive or a.auth_status == "NEEDS_AUTH" or not self.agents.routable(a): return
                verdict, rep = await self.agents.run_raw(
                    name, f"You are {name}. In ONE line of at most 20 words, state your top 3 coding/research strengths.", timeout=90, oneshot=True)
                lines = [ln.strip() for ln in rep.splitlines() if ln.strip() and not ln.strip().startswith(">")]
                if verdict == "OK" and lines:
                    a.talents = lines[-1][:180]
                    self.agents.persist(a)
                    self.log_msg(name, "ORCHESTRATOR", "TALENT", a.talents)
                else:
                    self.log_msg(name, "ORCHESTRATOR", "BLOCKED", f"Talent probe: {verdict}")
        await asyncio.gather(*[_probe(n, a) for n, a in self.agents.agents.items()], return_exceptions=True)
        self.log_msg("ORCHESTRATOR", "ALL", "SYSTEM", "Talent probe finished.")

    # ---------- tasks & subtasks ----------
    def pick_lead(self, exclude: tuple = ()) -> Optional[str]:
        for prefer_ready in (True, False):
            for n in LEAD_ORDER + [x for x in self.agents.agents if x not in LEAD_ORDER]:
                a = self.agents.get(n)
                if n in exclude or not self._usable(a): continue
                if prefer_ready and (a.auth_status != "READY" or not a.is_available()): continue
                return n
        return None

    def _save(self, t: Optional[dict]):
        if t: self.db.save_task(t)

    def _sub(self, t: Optional[dict], sid: str) -> Optional[dict]:
        return next((s for s in t["subtasks"] if s["id"] == sid), None) if t and sid else None

    def _set_sub(self, t: Optional[dict], sid: str, status: str, result: str = "", to: str = ""):
        if s := self._sub(t, sid):
            if s["status"] not in OPEN: return
            s["status"] = status
            if result: s["result"] = result[:500]
            if to: s["to"] = to
            if status not in OPEN: s["finished_at"] = time.time()
            self._save(t)

    def _new_task(self, goal: str, lead: str, kind: str = "work", **extra) -> dict:
        tid = f"task-{int(time.time() * 1000)}"
        t = {"id": tid, "goal": goal, "lead": lead, "status": "RUNNING", "steps": 0, "result": "", "created_at": time.time(),
             "subtasks": [], "active": [], "finished_at": None, "kind": kind, **extra}
        self.tasks[tid] = t
        self._save(t)
        return t

    async def submit_task(self, goal: str, lead: Optional[str] = None, kind: str = "work", **extra) -> str:
        ld = (lead or self.pick_lead() or "DERP").upper()
        if not self.agents.get(ld): raise ValueError(f"Unknown Goober: {ld}")
        t = self._new_task(goal, ld, kind, **extra)
        self.log_msg("USER", ld, "TASK", goal, t["id"])
        await self._post(Msg(t["id"], "USER", ld, goal, goal))
        return t["id"]

    async def submit_demo(self, theme: str = "") -> str:
        n = 1 + sum(1 for t in self.tasks.values() if t.get("kind") == "demo")
        d = f"demos/demo-{n}"
        theme = theme or "an aquarium of googly-eyed blob creatures called Goobers"
        return await self.submit_task(DEMO_GOAL.format(d=d, theme=theme), kind="demo", view=f"{d}/index.html")

    async def submit_chat(self, topic: str = "", size: int = 4) -> str:
        """An endless group conversation between Goobers from different providers. Runs until paused/cancelled."""
        topic = topic or random.choice(CHAT_TOPICS)
        by_provider: Dict[str, List[str]] = {}
        for a in self.agents.agents.values():
            if self._usable(a) and a.auth_status == "READY":
                by_provider.setdefault(a.config.provider, []).append(a.config.name)
        groups = list(by_provider.values())
        random.shuffle(groups)
        people = [random.choice(g) for g in groups][:size]
        if len(people) < 2: raise ValueError("Need at least 2 READY Goobers for a conversation.")
        t = self._new_task(topic, people[0], "chat", participants=people)
        self.log_msg("USER", "ALL", "TASK", f"Conversation between {', '.join(people)} about: {topic}", t["id"])
        self._start_chat(t["id"])
        return t["id"]

    async def continue_task(self, tid: str, text: str) -> str:
        """User message in a task's thread: goes to the lead (or into the conversation); reopens a finished task."""
        t = self.tasks.get(tid)
        if not t: raise ValueError(f"Unknown task: {tid}")
        if t["status"] != "RUNNING":
            t["status"], t["finished_at"], t["result"] = "RUNNING", None, ""
            self._nudges.pop(tid, None)
        t["steps"] = min(t["steps"], MAX_STEPS - 15)  # give a follow-up room to work
        self._save(t)
        if t.get("kind") == "chat":
            self.log_msg("USER", "ALL", "CHAT", text, tid)
            self._start_chat(tid)
        else:
            self.log_msg("USER", t["lead"], "FOLLOWUP", text, tid)
            await self._post(Msg(tid, "USER", t["lead"], t["goal"], text))
            await self._release(tid)
        return tid

    async def toggle_task(self, tid: str) -> str:
        """Per-task on/off: pause stops its running turns and holds its messages; resume releases them."""
        t = self.tasks.get(tid)
        if not t: raise ValueError(f"Unknown task: {tid}")
        if t["status"] == "RUNNING":
            t["status"] = "PAUSED"
            self._save(t)
            for name, tids in list(self.inflight.items()):
                if tid in tids: self._stop_agent(name)
            self.log_msg("ORCHESTRATOR", "USER", "PAUSED", "Task paused.", tid)
        elif t["status"] == "PAUSED" or t.get("kind") == "chat":
            t["status"], t["finished_at"] = "RUNNING", None
            self._save(t)
            self.log_msg("ORCHESTRATOR", "USER", "RESUMED", "Task resumed.", tid)
            if t.get("kind") == "chat": self._start_chat(tid)
            elif not await self._release(tid):
                await self._post(Msg(tid, "ORCHESTRATOR", t["lead"], t["goal"],
                                     "Resuming after a pause/restart. Check the current state (@READ) and continue the "
                                     f"goal. Subtasks so far: {self._subs_summary(t)} (cancelled ones must be redone)."))
        return t["status"]

    async def _release(self, tid: str) -> bool:
        msgs = self.parked.pop(tid, [])
        for m in msgs: await self._post(m)
        return bool(msgs)

    def cancel_task(self, tid: str) -> bool:
        t = self.tasks.get(tid)
        if not t or t["status"] not in ("RUNNING", "PAUSED"): return False
        self._finish(tid, "CANCELLED", "Cancelled by user.")
        self.parked.pop(tid, None)
        for name, tids in list(self.inflight.items()):
            if tid in tids: self._stop_agent(name)
        return True

    async def send_direct(self, target: str, msg: str, sender: str = "USER"):
        target = target.upper()
        if not self.agents.get(target): raise ValueError(f"Unknown Goober: {target}")
        self.log_msg(sender, target, "DIRECT", msg)
        await self._post(Msg("direct", sender, target, "Direct instruction", msg))

    def _finish(self, tid: str, status: str, result: str):
        if t := self.tasks.get(tid):
            if t["status"] in ("RUNNING", "PAUSED"):
                t["status"], t["result"], t["active"], t["finished_at"] = status, result, [], time.time()
                for s in t["subtasks"]:
                    if s["status"] in OPEN: s["status"], s["finished_at"] = "cancelled", time.time()
                self._save(t)
                if status != "DONE": self.log_msg("ORCHESTRATOR", "USER", status, result, tid)  # DONE: lead already said it

    # ---------- per-agent parallel workers ----------
    async def _post(self, m: Msg):
        t = self.tasks.get(m.tid)
        if t and t["status"] == "PAUSED":
            self.parked.setdefault(m.tid, []).append(m); return
        q = self.queues.setdefault(m.target, asyncio.Queue())
        await q.put(m)
        if m.target not in self.workers or self.workers[m.target].done():
            self.workers[m.target] = asyncio.create_task(self._agent_worker(m.target))

    def _coalesce(self, q: asyncio.Queue, m: Msg) -> Msg:
        """Merge other queued reports for the same task into this turn (a busy lead gets one turn, not five)."""
        if m.sub: return m
        rest, merged = [], [m]
        while not q.empty():
            x = q.get_nowait()
            (merged if x.tid == m.tid and not x.sub and x.tid != "direct" else rest).append(x)
        for x in rest: q.put_nowait(x)
        if len(merged) == 1: return m
        senders = {x.sender for x in merged}
        return Msg(m.tid, senders.pop() if len(senders) == 1 else "TEAM", m.target, m.goal,
                   "\n\n---\n\n".join(f"[from {x.sender}]\n{x.body}" for x in merged))

    def _mark(self, t: Optional[dict], name: str, on: bool):
        tids = self.inflight.setdefault(name, set())
        if t:
            (tids.add if on else tids.discard)(t["id"])
            act = [x for x in t.get("active", []) if x != name] + ([name] if on else [])
            t["active"] = act
            self._save(t)

    async def _agent_worker(self, name: str):
        q = self.queues[name]
        while True:
            m: Msg = await q.get()
            await self.on.wait()
            m = self._coalesce(q, m)
            t = self.tasks.get(m.tid)
            if t and t["status"] == "PAUSED":
                self.parked.setdefault(m.tid, []).append(m); continue
            try:
                await self._handle(m)
            except Exception as e:
                traceback.print_exc()
                self.log_msg("ORCHESTRATOR", "ALL", "ERROR", f"{type(e).__name__}: {e}", m.tid)
                if m.tid in self.tasks: self._finish(m.tid, "FAILED", f"Orchestrator error: {e}")
            finally:
                self._mark(t, name, False)

    async def _reroute(self, m: Msg, task: Optional[dict], why: str) -> bool:
        alt = self.pick_lead(exclude=(m.target, m.sender))
        if not alt or m.attempts >= 2: return False
        self.log_msg("ORCHESTRATOR", alt, "REROUTE", f"{m.target} {why}; handing to {alt}", m.tid)
        if task and task["lead"] == m.target: task["lead"] = alt
        if s := self._sub(task, m.sub): s["to"] = alt
        self._save(task)
        await self._post(Msg(m.tid, m.sender, alt, m.goal, m.body, m.sub, m.attempts + 1))
        return True

    async def _handle(self, m: Msg):
        tid, sender, target, goal = m.tid, m.sender, m.target, m.goal
        task = self.tasks.get(tid)
        if task and task["status"] != "RUNNING": return  # finished/cancelled while queued
        if task and task["steps"] >= MAX_STEPS:
            return self._finish(tid, "MAX_STEPS", f"Stopped after {MAX_STEPS} agent turns.")

        a = self.agents.get(target)
        if not self._usable(a):
            if await self._reroute(m, task, f"is unavailable ({a.status}/{a.auth_status})"): return
            self._set_sub(task, m.sub, "blocked", f"{target} unavailable")
            return self._finish(tid, "FAILED", f"{target} unavailable and no other Goober is ready.") if task else \
                self.log_msg("ORCHESTRATOR", sender, "BLOCKED", f"{target} unavailable")

        self._mark(task, target, True)
        self._set_sub(task, m.sub, "running", to=target)
        verdict, reply = await self.agents.run_raw(target, self.build_prompt(m, task), cwd=str(self.ws.active_repo))
        self._mark(task, target, False)

        if target in self.stopped:  # we killed this turn (pause / swarm off / cancel): not the agent's fault
            self.stopped.discard(target)
            a.status, a.last_error = "IDLE", ""
            if task and task["status"] == "PAUSED": self.parked.setdefault(tid, []).append(m)
            elif not task or task["status"] == "RUNNING": await self._post(m)  # swarm off, or collateral: redo later
            return
        if task:
            task["steps"] += 1
            self._save(task)
        if task and task["status"] == "CANCELLED": return

        if verdict != "OK":
            self.log_msg(target, "ORCHESTRATOR", "BLOCKED", f"{verdict}: {reply[-200:]}", tid)
            if await self._reroute(m, task, f"returned {verdict}"): return
            self._set_sub(task, m.sub, "blocked", f"{target} returned {verdict}")
            if task and m.sub: return await self._report(task, target, m.sub, "BLOCKED", f"{target} returned {verdict}")
            return self._finish(tid, "FAILED", f"{target} returned {verdict}") if task else None

        is_lead = bool(task) and task["lead"] == target
        is_helper = bool(task) and not is_lead
        fb: List[str] = []
        routed = done = False
        for w in WRITE_RE.finditer(reply):
            path = w.group(1).strip()
            try: res = self.ws.write_file(path, w.group(2) + "\n")
            except Exception as e: res = f"[FS ERROR] {e}"
            self.log_msg(target, "ORCHESTRATOR", "WRITE", res, tid)
            fb.append(res)
        for c in CMD_RE.finditer(reply):
            cmd, arg = c.group(1), c.group(2).strip()
            if cmd == "READ":
                fb.append(f"FILE {arg}:\n{BT3}\n{self.ws.read_file(arg)}\n{BT3}")
                self.log_msg(target, "ORCHESTRATOR", "READ", arg, tid)
            elif cmd == "GIT":
                if arg.upper() == "STATUS":
                    res = self.ws.git_status()
                else:
                    msg = arg.split(":", 1)[1].strip() if ":" in arg else ""
                    res = self.ws.git_commit_and_push(msg or f"Goober Swarm: {goal[:60]}")
                self.log_msg(target, "ORCHESTRATOR", "GIT", f"{arg} -> {res}", tid)
                fb.append(res)
            elif cmd == "TO" and "|" in arg:
                peer, pmsg = [x.strip() for x in arg.split("|", 1)]
                peer = peer.upper().lstrip("@")
                if is_helper:
                    fb.append(f"[ROUTER] Only the lead ({task['lead']}) delegates. Do your part yourself.")
                elif not self.agents.get(peer) or peer == target:
                    fb.append(f"[ROUTER] Unknown teammate '{peer}'.")
                else:
                    sid = ""
                    if task:
                        sid = f"s{len(task['subtasks']) + 1}"
                        task["subtasks"].append({"id": sid, "from": target, "to": peer, "msg": pmsg[:1500],
                                                 "status": "queued", "result": "", "created_at": time.time()})
                        self._save(task)
                    self.log_msg(target, peer, "DELEGATE", pmsg, tid)
                    await self._post(Msg(tid, target, peer, goal, pmsg, sid))
                    routed = True
            elif cmd == "DONE":
                done = True
                if is_helper and m.sub:
                    self.log_msg(target, task["lead"], "DONE", arg, tid)
                    await self._report(task, target, m.sub, "DONE", arg)
                elif is_lead:
                    if (open_ := self._open_subs(task)) and not routed:
                        self.log_msg("ORCHESTRATOR", target, "SYSTEM",
                                     f"{target} said DONE, waiting for {', '.join(s['id'] + ' ' + s['to'] for s in open_)}", tid)
                    elif not routed:
                        self.log_msg(target, "USER", "DONE", arg, tid)
                        self._finish(tid, "DONE", arg)
                else:
                    self.log_msg(target, sender, "DONE", arg, tid)
            elif cmd == "BLOCKED":
                if is_helper and m.sub:
                    self.log_msg(target, task["lead"], "BLOCKED", arg, tid)
                    await self._report(task, target, m.sub, "BLOCKED", arg)
                    done = True
                else:
                    self.log_msg(target, sender, "BLOCKED", arg, tid)
                    if is_lead and not routed: self._finish(tid, "BLOCKED", arg)

        # Feed tool results back to the same agent. Pure write acks after a delegation don't need an extra turn.
        needs_turn = any(not x.startswith("[FS OK]") for x in fb)
        if fb and not done and (needs_turn or not routed):
            await self._post(Msg(tid, "ORCHESTRATOR", target, goal, "\n\n".join(fb), m.sub))
        elif not (fb or routed or done):  # free-form answer with no tags
            if is_helper and m.sub:
                self.log_msg(target, task["lead"], "REPLY", reply[:1500], tid)
                await self._report(task, target, m.sub, "DONE", reply[:3000])
            elif task:
                n = self._nudges[tid] = self._nudges.get(tid, 0) + 1
                self.log_msg(target, "ORCHESTRATOR", "REPLY", reply[:1500], tid)
                if n > MAX_NUDGES:
                    self._finish(tid, "STALLED", f"{target} kept answering without UCP-1 tags. Last reply: {reply[:300]}")
                else:
                    await self._post(Msg(tid, "ORCHESTRATOR", target, goal,
                                         "Your last reply contained no UCP-1 tags. Continue using ONLY tags at the start "
                                         "of lines (@READ/@WRITE/@TO/@GIT/@DONE/@BLOCKED)."))
            else:
                self.log_msg(target, sender, "REPLY", reply[:1500])

    async def _report(self, task: dict, helper: str, sid: str, kind: str, text: str):
        """A helper finished (or gave up on) its part: mark the subtask and tell the lead."""
        self._set_sub(task, sid, "done" if kind == "DONE" else "blocked", text)
        open_ = self._open_subs(task)
        left = f"Still running: {', '.join(s['id'] + ' ' + s['to'] for s in open_)}." if open_ else "All delegated parts have reported back."
        await self._post(Msg(task["id"], helper, task["lead"], task["goal"],
                             f"Subtask {sid} {kind} by {helper}: {text}\n{left}"))

    # ---------- endless conversations ----------
    def _start_chat(self, tid: str):
        if tid not in self.chat_loops or self.chat_loops[tid].done():
            self.chat_loops[tid] = asyncio.create_task(self._chat_loop(tid))

    async def _chat_loop(self, tid: str):
        fails: Dict[str, int] = {}
        i = 0
        while True:
            t = self.tasks.get(tid)
            if not t or t["status"] != "RUNNING": return
            await self.on.wait()
            people = [p for p in t["participants"] if fails.get(p, 0) < 3]
            if len(people) < 2:
                return self._finish(tid, "STALLED", "Not enough Goobers left to keep the conversation going.")
            name = people[i % len(people)]
            i += 1
            a = self.agents.get(name)
            if not self._usable(a):
                fails[name] = fails.get(name, 0) + 1
                await asyncio.sleep(2); continue
            hist = [m for m in self.feed if m.task_id == tid and m.kind == "CHAT"][-14:]
            transcript = "\n".join(f"{m.sender}: {m.body}" for m in hist) or "(nobody has spoken yet: open the conversation)"
            others = ", ".join(p for p in people if p != name)
            prompt = (f"You are {name}, chatting in a lively group conversation with {others} about:\n{t['goal']}\n\n"
                      f"Conversation so far:\n{transcript}\n\n"
                      f"Write {name}'s next message: 1-3 sentences, conversational and witty. React to what was just said "
                      "(agree, disagree, joke, build on it) and add something new. Plain text only: no tags, no markdown, "
                      "no name prefix, do not use any tools.")
            self._mark(t, name, True)
            verdict, reply = await self.agents.run_raw(name, prompt, timeout=120, oneshot=True)
            self._mark(t, name, False)
            if name in self.stopped:
                self.stopped.discard(name)
                a.status, a.last_error = "IDLE", ""
                continue
            if self.tasks[tid]["status"] != "RUNNING": return
            text = "\n".join(ln for ln in reply.splitlines() if not ln.lstrip().startswith(">")).strip()  # CLI banners
            text = re.sub(rf"^\s*\**{name}\**\s*:\s*", "", text).strip()
            if verdict == "OK" and text:
                fails[name] = 0
                t["steps"] += 1
                self._save(t)
                self.log_msg(name, "ALL", "CHAT", text[:1200], tid)
            else:
                fails[name] = fails.get(name, 0) + 1
                self.log_msg(name, "ALL", "BLOCKED", f"{verdict}: {reply[-160:]}", tid)
            await asyncio.sleep(1.5)
