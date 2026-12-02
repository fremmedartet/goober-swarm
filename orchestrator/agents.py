import asyncio, os, pty, re, time
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, List, Optional
from db import SwarmDB

ANSI_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")

@dataclass
class AgentConfig:
    name: str
    provider: str
    cmd: List[str]
    auth_cmd: List[str]
    talents: str
    max_turns: int = 16

ROSTER = [
    AgentConfig("DERP", "Gemini CLI", ["gemini", "-p", "{prompt}"], ["gemini"], "Whole-repo reasoning & architecture"),
    AgentConfig("BLEP", "Qwen Code CLI", ["qwen", "-p", "{prompt}"], ["qwen"], "Fast code synthesis & refactoring"),
    AgentConfig("BONK", "Kimi CLI", ["kimi", "-p", "{prompt}"], ["kimi", "-c", "/login"], "Debugging & test generation"),
    AgentConfig("CHONK", "Codex CLI", ["codex", "exec", "{prompt}"], ["codex", "login"], "Algorithmic design & verification"),
    AgentConfig("SPLAT", "DeepSeek (OR)", ["opencode", "run", "-m", "openrouter/deepseek/deepseek-r1:free", "{prompt}"], ["opencode", "auth", "login"], "Deep reasoning & security audit"),
    AgentConfig("GOOBER", "Z.ai GLM (OR)", ["opencode", "run", "-m", "openrouter/z-ai/glm-4.5-air:free", "{prompt}"], ["opencode", "auth", "login"], "Fast boilerplate & API endpoints"),
    AgentConfig("SNORT", "Venice (OR)", ["opencode", "run", "-m", "openrouter/venice/uncensored:free", "{prompt}"], ["opencode", "auth", "login"], "Adversarial edge-case testing"),
    AgentConfig("DOOFUS", "Devstral (OR)", ["opencode", "run", "-m", "openrouter/mistralai/devstral-small:free", "{prompt}"], ["opencode", "auth", "login"], "Repo exploration & file mapping"),
    AgentConfig("WOBBLE", "Gemma (OR)", ["opencode", "run", "-m", "openrouter/google/gemma-3-27b-it:free", "{prompt}"], ["opencode", "auth", "login"], "Docs & spec validation"),
]

@dataclass
class AgentState:
    config: AgentConfig
    status: str = "IDLE"
    auth_status: str = "UNKNOWN"
    talents: str = ""
    turns_used: int = 0
    cooldown_until: float = 0.0
    session_summary: str = ""
    interactive_auth: bool = False
    master_fd: Optional[int] = None
    buf: Deque[str] = field(default_factory=lambda: deque(maxlen=600))
    subs: List[asyncio.Queue] = field(default_factory=list)
    proc: Optional[asyncio.subprocess.Process] = None

    def push_log(self, chunk: str):
        clean = ANSI_RE.sub("", chunk)
        if not clean: return
        self.buf.append(clean)
        for q in list(self.subs):
            try: q.put_nowait(clean)
            except asyncio.QueueFull: pass

    def is_available(self) -> bool:
        if self.status == "COOLDOWN" and time.time() >= self.cooldown_until:
            self.status = "IDLE"
        return self.status in ("IDLE", "ERROR")

    def to_dict(self) -> dict:
        rem = max(0, int(self.cooldown_until - time.time())) if self.status == "COOLDOWN" else 0
        return {
            "name": self.config.name, "provider": self.config.provider, "status": self.status,
            "auth_status": self.auth_status, "interactive_auth": self.interactive_auth,
            "talents": self.talents or self.config.talents, "turns_used": self.turns_used,
            "max_turns": self.config.max_turns, "cooldown_remaining_sec": rem,
        }

class AgentManager:
    def __init__(self, ws_dir: str, db: SwarmDB):
        self.ws_dir, self.db = ws_dir, db
        saved = db.load_agents()
        self.agents: Dict[str, AgentState] = {}
        for c in ROSTER:
            st = AgentState(config=c, talents=c.talents)
            if c.name in saved:
                r = saved[c.name]
                st.talents, st.turns_used, st.session_summary, st.auth_status = r["talents"] or c.talents, r["turns_used"], r["session_summary"], r["auth_status"]
            self.agents[c.name] = st

    def persist(self, a: AgentState):
        self.db.save_agent(a.config.name, a.talents or a.config.talents, a.turns_used, a.session_summary, a.auth_status)

    def get(self, name: str) -> Optional[AgentState]: return self.agents.get(name.upper())
    def all_states(self) -> List[dict]:
        for a in self.agents.values(): a.is_available()
        return [a.to_dict() for a in self.agents.values()]

    def reset_context(self, name: str, summary: str = ""):
        if a := self.get(name):
            a.turns_used, a.session_summary = 0, summary
            self.persist(a)
            a.push_log(f"\n[WATCHDOG] Context rolled over for {a.config.name}.\n")

    def send_stdin(self, name: str, text: str) -> bool:
        a = self.get(name)
        if not a or a.master_fd is None: return False
        try:
            os.write(a.master_fd, (text + "\r\n").encode())
            a.push_log("\n[STDIN SENT] ********\n")
            return True
        except OSError: return False

    async def start_interactive_auth(self, name: str, custom_cmd: Optional[List[str]] = None):
        a = self.get(name)
        if not a: return
        if a.proc:
            try: a.proc.kill()
            except Exception: pass
        cmd = custom_cmd or a.config.auth_cmd
        a.status, a.interactive_auth = "RUNNING", True
        a.push_log(f"\n=== [AUTH: {' '.join(cmd)}] ===\n")
        mfd, sfd = pty.openpty()
        a.master_fd = mfd
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "TERM": "xterm-256color"}

        async def _run():
            try:
                p = await asyncio.create_subprocess_exec(*cmd, stdin=sfd, stdout=sfd, stderr=sfd, cwd=self.ws_dir, env=env, close_fds=True)
                os.close(sfd)
                a.proc = p
                loop = asyncio.get_running_loop()
                while data := await loop.run_in_executor(None, os.read, mfd, 4096):
                    a.push_log(data.decode("utf-8", errors="replace"))
                code = await p.wait()
                a.auth_status = "READY" if code == 0 else "NEEDS_AUTH"
                a.status = "IDLE"
                self.persist(a)
                a.push_log(f"\n[AUTH EXIT {code} -> {a.auth_status}]\n")
            except Exception as e:
                a.status = "ERROR"
                a.push_log(f"\n[AUTH ERR] {e}\n")
            finally:
                a.interactive_auth, a.proc, a.master_fd = False, None, None
                try: os.close(mfd)
                except OSError: pass
        asyncio.create_task(_run())

    async def health_check_all(self):
        async def _ping(a: AgentState):
            out = await self.run_prompt(a.config.name, "Reply with ONLY: OK", timeout=30)
            a.auth_status = "READY" if ("ok" in out.lower() and not out.startswith("@BLOCKED")) else "NEEDS_AUTH"
            self.persist(a)
        await asyncio.gather(*[_ping(a) for a in self.agents.values()])

    async def run_prompt(self, name: str, prompt: str, timeout: int = 180) -> str:
        a = self.get(name)
        if not a: raise ValueError(f"Unknown Goober: {name}")
        if a.turns_used >= a.config.max_turns: self.reset_context(name, "Max turns reached; continuing.")
        a.status = "RUNNING"
        a.turns_used += 1
        self.persist(a)
        a.push_log(f"\n=== [{a.config.name} TURN {a.turns_used}] ===\n")
        cmd = [p.format(prompt=prompt) for p in a.config.cmd]
        mfd, sfd = pty.openpty()
        a.master_fd = mfd
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "TERM": "xterm-256color"}
        chunks: List[str] = []
        try:
            p = await asyncio.create_subprocess_exec(*cmd, stdin=sfd, stdout=sfd, stderr=sfd, cwd=self.ws_dir, env=env, close_fds=True)
            os.close(sfd)
            a.proc = p
            loop = asyncio.get_running_loop()
            async def _reader():
                while True:
                    try:
                        data = await loop.run_in_executor(None, os.read, mfd, 4096)
                        if not data: break
                        txt = data.decode("utf-8", errors="replace")
                        chunks.append(txt)
                        a.push_log(txt)
                    except OSError: break
            rt = asyncio.create_task(_reader())
            await asyncio.wait_for(p.wait(), timeout=timeout)
            await rt
            out = ANSI_RE.sub("", "".join(chunks)).strip()
            low = out.lower()
            if any(k in low for k in ["login", "authenticate", "api key", "unauthorized", "not logged in"]):
                a.auth_status, a.status = "NEEDS_AUTH", "ERROR"
                self.persist(a)
                return f"@BLOCKED:Auth required on {a.config.name}"
            if any(k in low for k in ["rate limit", "quota exceeded", "429", "too many requests"]):
                a.status, a.cooldown_until = "COOLDOWN", time.time() + 900
                self.persist(a)
                return f"@BLOCKED:Rate limit on {a.config.name}"
            if any(k in low for k in ["context length", "maximum context", "conversation is too long"]):
                self.reset_context(name, "Context exhausted; rolled over.")
                a.status = "IDLE"
                return f"@BLOCKED:Context rolled over on {a.config.name}"
            a.auth_status, a.status = "READY", "IDLE"
            self.persist(a)
            return out
        except Exception as e:
            if a.proc: a.proc.kill()
            a.status = "ERROR"
            self.persist(a)
            return f"@BLOCKED:{e}"
        finally:
            a.proc, a.master_fd = None, None
            try: os.close(mfd)
            except OSError: pass
