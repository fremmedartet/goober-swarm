#!/usr/bin/env python3
import os
import stat
from pathlib import Path

BASE_DIR = Path("/home/nihil/dev/ai")

PROVISION_SH = """#!/usr/bin/env bash
set -euxo pipefail

export DEBIAN_FRONTEND=noninteractive

echo "==> [STEP 1/9] Installing Headless Base Tools & Python"
sudo apt-get update
sudo apt-get install -y --no-install-recommends \
  python3 python3-pip python3-venv git curl wget jq unzip ca-certificates gnupg fonts-liberation socat

echo "==> [STEP 2/9] Installing GitHub CLI (gh)"
sudo mkdir -p -m 755 /etc/apt/keyrings
GH_HOST="cli.github.com"
curl -fsSL "https://${GH_HOST}/packages/githubcli-archive-keyring.gpg" | sudo tee /etc/apt/keyrings/githubcli-archive-keyring.gpg >/dev/null
sudo chmod go+r /etc/apt/keyrings/githubcli-archive-keyring.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://${GH_HOST}/packages stable main" | sudo tee /etc/apt/sources.list.d/github-cli.list >/dev/null
sudo apt-get update && sudo apt-get install -y gh

echo "==> [STEP 3/9] Installing Node.js 22 LTS"
NS_HOST="deb.nodesource.com"
curl -fsSL "https://${NS_HOST}/gpgkey/nodesource-repo.gpg.key" | sudo gpg --dearmor -o /etc/apt/keyrings/nodesource.gpg
echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://${NS_HOST}/node_22.x nodistro main" | sudo tee /etc/apt/sources.list.d/nodesource.list >/dev/null
sudo apt-get update && sudo apt-get install -y nodejs

echo "==> [STEP 4/9] Installing Google Chrome Stable & Shared Puppeteer"
GC_HOST="dl.google.com"
curl -fsSL "https://${GC_HOST}/linux/linux_signing_key.pub" | sudo gpg --dearmor -o /etc/apt/keyrings/google-chrome.gpg
echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/google-chrome.gpg] https://${GC_HOST}/linux/chrome/deb/ stable main" | sudo tee /etc/apt/sources.list.d/google-chrome.list >/dev/null
sudo apt-get update && sudo apt-get install -y google-chrome-stable

cat << 'INNER_EOF' | sudo tee -a /etc/environment >/dev/null
PUPPETEER_SKIP_CHROMIUM_DOWNLOAD=true
PUPPETEER_EXECUTABLE_PATH=/usr/bin/google-chrome-stable
CHROME_DEBUG_URL=http://127.0.0.1:9222
INNER_EOF

sudo npm install -g puppeteer-core chrome-devtools-mcp

cat << 'INNER_EOF' | sudo tee /etc/systemd/system/chrome-headless.service >/dev/null
[Unit]
Description=Shared Headless Chrome Daemon for AI Agents
After=network.target

[Service]
Type=simple
User=aiuser
Environment="HOME=/home/aiuser"
ExecStart=/usr/bin/google-chrome-stable \
  --headless=new \
  --no-sandbox \
  --disable-dev-shm-usage \
  --disable-gpu \
  --remote-debugging-address=127.0.0.1 \
  --remote-debugging-port=9222 \
  --user-data-dir=/home/aiuser/.chrome-shared
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
INNER_EOF

sudo systemctl enable chrome-headless.service

cat << 'INNER_EOF' | sudo tee /etc/systemd/system/chrome-cdp-proxy.service >/dev/null
[Unit]
Description=Expose Shared Chrome CDP (127.0.0.1:9222) to QEMU Host Forward (0.0.0.0:9223)
After=chrome-headless.service
Requires=chrome-headless.service

[Service]
Type=simple
User=aiuser
ExecStart=/usr/bin/socat TCP-LISTEN:9223,bind=0.0.0.0,reuseaddr,fork TCP:127.0.0.1:9222
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
INNER_EOF

sudo systemctl enable chrome-cdp-proxy.service


echo "==> [STEP 5/9] Installing Python uv & Orchestrator Python Dependencies"
UV_HOST="astral.sh"
curl -LsSf "https://${UV_HOST}/uv/install.sh" | sudo env UV_INSTALL_DIR="/usr/local/bin" sh
sudo pip3 install --break-system-packages fastapi "uvicorn[standard]" mcp sse-starlette pydantic python-dotenv

echo "==> [STEP 6/9] Installing Free AI CLIs Globally"
sudo npm install -g @google/gemini-cli @qwen-code/qwen-code @openai/codex opencode-ai || true
sudo uv tool install --python 3.12 kimi-cli || true
sudo ln -sf /root/.local/bin/kimi /usr/local/bin/kimi || true

echo "==> [STEP 7/9] Preparing Workspace & Mounting Host Orchestrator via VirtFS 9p"
mkdir -p /home/aiuser/workspace /home/aiuser/.chrome-shared

cat << 'INNER_EOF' | sudo tee /usr/local/bin/shared-browser >/dev/null
#!/usr/bin/env node
const puppeteer = require('/usr/lib/node_modules/puppeteer-core');

(async () => {
  const [, , mode = 'text', url, arg = ''] = process.argv;
  if (!url) {
    console.error('Usage: shared-browser <text|html|eval> <url> [js_expr]');
    process.exit(1);
  }
  const browser = await puppeteer.connect({
    browserURL: process.env.CHROME_DEBUG_URL || 'http://127.0.0.1:9222',
  });
  const context = await browser.createBrowserContext();
  try {
    const page = await context.newPage();
    await page.setViewport({ width: 1280, height: 800 });
    await page.goto(url, { waitUntil: 'networkidle2', timeout: 30000 });
    if (mode === 'html') {
      console.log(await page.content());
    } else if (mode === 'eval') {
      const res = await page.evaluate((code) => eval(code), arg || 'document.title');
      console.log(typeof res === 'string' ? res : JSON.stringify(res, null, 2));
    } else {
      console.log(await page.evaluate(() => document.body.innerText));
    }
  } finally {
    await context.close();
    await browser.disconnect();
  }
})().catch((err) => {
  console.error(err.message || err);
  process.exit(1);
});
INNER_EOF
sudo chmod +x /usr/local/bin/shared-browser

# Pre-register chrome-devtools-mcp (connected to shared 127.0.0.1:9222 Chrome) for all AI CLIs
mkdir -p /home/aiuser/.gemini /home/aiuser/.qwen /home/aiuser/.codex /home/aiuser/.config/opencode /home/aiuser/.kimi

cat << 'INNER_EOF' > /home/aiuser/.gemini/settings.json
{
  "mcpServers": {
    "chrome": {
      "command": "chrome-devtools-mcp",
      "args": ["--browserUrl", "http://127.0.0.1:9222"]
    }
  }
}
INNER_EOF

cp /home/aiuser/.gemini/settings.json /home/aiuser/.qwen/settings.json
cp /home/aiuser/.gemini/settings.json /home/aiuser/.kimi/mcp.json

cat << 'INNER_EOF' > /home/aiuser/.codex/config.toml
[mcp_servers.chrome]
command = "chrome-devtools-mcp"
args = ["--browserUrl", "http://127.0.0.1:9222"]
INNER_EOF

cat << 'INNER_EOF' > /home/aiuser/.config/opencode/opencode.json
{
  "$schema": "https://opencode.ai",
  "mcp": {
    "chrome": {
      "type": "local",
      "command": ["chrome-devtools-mcp", "--browserUrl", "http://127.0.0.1:9222"],
      "enabled": true
    }
  }
}
INNER_EOF

chown -R aiuser:aiuser /home/aiuser
sudo mkdir -p /mnt/orchestrator
echo "orchestrator /mnt/orchestrator 9p trans=virtio,version=9p2000.L,rw,_netdev 0 0" | sudo tee -a /etc/fstab

echo "==> [STEP 8/9] Creating Systemd Service for In-VM Orchestrator"
cat << 'INNER_EOF' | sudo tee /etc/systemd/system/ai-orchestrator.service >/dev/null
[Unit]
Description=Goober Multi-AI Swarm Orchestrator
After=network-online.target mnt-orchestrator.mount chrome-headless.service
Wants=network-online.target chrome-headless.service

[Service]
Type=simple
User=aiuser
WorkingDirectory=/mnt/orchestrator
Environment="PATH=/usr/local/sbin:/usr/bin:/sbin:/bin:/usr/local/bin:/home/aiuser/.local/bin"
Environment="HOME=/home/aiuser"
Environment="PUPPETEER_SKIP_CHROMIUM_DOWNLOAD=true"
Environment="PUPPETEER_EXECUTABLE_PATH=/usr/bin/google-chrome-stable"
Environment="CHROME_DEBUG_URL=http://127.0.0.1:9222"
ExecStart=/usr/bin/python3 -m uvicorn main:app --host 0.0.0.0 --port 5700 --reload
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
INNER_EOF

sudo systemctl enable ai-orchestrator.service

echo "==> [STEP 9/9] Cleanup"
sudo apt-get autoremove -y
sudo apt-get clean
"""

VM_SH = """#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE_IMG="$ROOT_DIR/images/base/base-ai.qcow2"
STATE_IMG="$ROOT_DIR/images/session-overlay.qcow2"
ORCH_DIR="$ROOT_DIR/orchestrator"
PID_FILE="/tmp/ai-orchestrator-vm.pid"

mkdir -p "$ROOT_DIR/images" "$ORCH_DIR"

cmd_build() {
  echo "[*] Initializing and building base image with Packer..."
  cd "$ROOT_DIR/packer"
  packer init ai-vm.pkr.hcl
  packer build -force ai-vm.pkr.hcl
  echo "[+] Base image ready at $BASE_IMG"
}

cmd_init_state() {
  if [[ ! -f "$BASE_IMG" ]]; then
    echo "[!] Base image missing. Run './vm.sh build' first."
    exit 1
  fi
  if [[ ! -f "$STATE_IMG" ]]; then
    echo "[*] Creating persistent session overlay disk..."
    qemu-img create -f qcow2 -b "$BASE_IMG" -F qcow2 "$STATE_IMG"
  fi
}

cmd_up() {
  if [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
    echo "[!] VM is already running (PID $(cat "$PID_FILE"))."
    exit 0
  fi

  cmd_init_state
  echo "[*] Starting AI Orchestrator VM (Non-Headless GTK)..."
  qemu-system-x86_64 \
    -name "ai-orchestrator" \
    -enable-kvm \
    -cpu host \
    -smp 4 \
    -m 8192 \
    -drive file="$STATE_IMG",format=qcow2,if=virtio \
    -vga virtio \
    -display gtk,gl=on \
    -netdev user,id=net0,hostfwd=tcp:127.0.0.1:2222-:22,hostfwd=tcp:127.0.0.1:5700-:5700,hostfwd=tcp:127.0.0.1:5762-:5762 \
    -device virtio-net-pci,netdev=net0 \
    -virtfs local,path="$ORCH_DIR",mount_tag=orchestrator,security_model=mapped-xattr \
    -daemonize \
    -pidfile "$PID_FILE"

  # Move and maximize VM window on Host Virtual Desktop 2 (index 1)
  if command -v wmctrl >/dev/null 2>&1; then
    for _ in {1..15}; do
      if wmctrl -l | grep -q "ai-orchestrator"; then
        wmctrl -r "ai-orchestrator" -t 1 || true
        wmctrl -r "ai-orchestrator" -b add,maximized_vert,maximized_horz || true
        break
      fi
      sleep 0.5
    done
  else
    echo "[!] Tip: install 'wmctrl' (sudo apt install wmctrl) to auto-place VM on Desktop 2."
  fi

  echo "[+] VM running on Workspace 2!"
  echo "    Web UI / HTTP API : http://127.0.0.1:5700"
  echo "    MCP Server (SSE)  : http://127.0.0.1:5762/sse"
  echo "    SSH into VM       : ssh -p 2222 aiuser@127.0.0.1"
}

cmd_down() {
  if [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
    echo "[*] Shutting down VM gracefully..."
    ssh -p 2222 -o StrictHostKeyChecking=no -o ConnectTimeout=5 aiuser@127.0.0.1 "sudo shutdown -h now" 2>/dev/null || kill "$(cat "$PID_FILE")"
    sleep 3
    rm -f "$PID_FILE"
    echo "[+] VM stopped. All CLI logins & workspace repos saved in $STATE_IMG."
  else
    echo "[*] VM is not running."
    rm -f "$PID_FILE"
  fi
}

cmd_rebuild() {
  echo "[*] Rebuilding base image while preserving session state..."
  cmd_down
  cmd_build
  if [[ -f "$STATE_IMG" ]]; then
    echo "[*] Rebasing persistent session disk onto updated base image..."
    qemu-img rebase -u -b "$BASE_IMG" -F qcow2 "$STATE_IMG"
  fi
  cmd_up
}

cmd_reset_state() {
  echo "[!] Wiping persistent session state..."
  cmd_down
  rm -f "$STATE_IMG"
  cmd_init_state
  echo "[+] Fresh session state initialized."
}

cmd_clean() {
  echo "[*] Cleaning up disused caches, temp files, and compacting overlay..."
  cmd_down
  rm -rf "$ROOT_DIR/packer/packer_cache" /tmp/packer* "$PID_FILE"
  if [[ -f "$STATE_IMG" ]]; then
    qemu-img convert -O qcow2 "$STATE_IMG" "${STATE_IMG}.tmp" && mv "${STATE_IMG}.tmp" "$STATE_IMG"
  fi
  echo "[+] Cleanup complete."
}

case "${1:-}" in
  build)       cmd_build ;;
  up)          cmd_up ;;
  down)        cmd_down ;;
  rebuild)     cmd_rebuild ;;
  reset-state) cmd_reset_state ;;
  clean)       cmd_clean ;;
  *)
    echo "Usage: $0 {build|up|down|rebuild|reset-state|clean}"
    exit 1
    ;;
esac
"""

AGENTS_PY = '''import asyncio
import os
import pty
import re
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, List, Optional

ANSI_ESCAPE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


@dataclass
class AgentConfig:
    name: str
    provider: str
    cmd_template: List[str]
    default_talents: str
    max_turns: int = 16


GOOBER_ROSTER: List[AgentConfig] = [
    AgentConfig(
        name="DERP",
        provider="Gemini CLI",
        cmd_template=["gemini", "-p", "{prompt}"],
        default_talents="Massive context window, whole-repo reasoning, architecture planning",
    ),
    AgentConfig(
        name="BLEP",
        provider="Qwen Code CLI",
        cmd_template=["qwen", "-p", "{prompt}"],
        default_talents="Rapid code synthesis, refactoring, multi-language implementation",
    ),
    AgentConfig(
        name="BONK",
        provider="Kimi CLI",
        cmd_template=["kimi", "-p", "{prompt}"],
        default_talents="Iterative debugging, test generation, stubborn bug smashing",
    ),
    AgentConfig(
        name="CHONK",
        provider="Codex CLI (ChatGPT)",
        cmd_template=["codex", "exec", "{prompt}"],
        default_talents="Deep algorithmic design, complex logic verification",
    ),
    AgentConfig(
        name="SPLAT",
        provider="DeepSeek (OpenCode/OR)",
        cmd_template=["opencode", "run", "-m", "openrouter/deepseek/deepseek-r1:free", "{prompt}"],
        default_talents="Chain-of-thought reasoning, security auditing, edge-case analysis",
    ),
    AgentConfig(
        name="GOOBER",
        provider="Z.ai GLM (OpenCode/OR)",
        cmd_template=["opencode", "run", "-m", "openrouter/z-ai/glm-4.5-air:free", "{prompt}"],
        default_talents="Fast boilerplate, API endpoints, rapid prototyping",
    ),
    AgentConfig(
        name="SNORT",
        provider="Venice Uncensored (OpenCode/OR)",
        cmd_template=["opencode", "run", "-m", "openrouter/venice/uncensored:free", "{prompt}"],
        default_talents="Creative brainstorming, adversarial testing, unconventional solutions",
    ),
    AgentConfig(
        name="DOOFUS",
        provider="Mistral Devstral (OpenCode/OR)",
        cmd_template=["opencode", "run", "-m", "openrouter/mistralai/devstral-small:free", "{prompt}"],
        default_talents="Repository exploration, file structure mapping, dependency checks",
    ),
    AgentConfig(
        name="WOBBLE",
        provider="Gemma/Search (OpenCode/OR)",
        cmd_template=["opencode", "run", "-m", "openrouter/google/gemma-3-27b-it:free", "{prompt}"],
        default_talents="Documentation synthesis, summarization, spec validation",
    ),
]


@dataclass
class AgentState:
    config: AgentConfig
    status: str = "IDLE"  # IDLE, RUNNING, COOLDOWN, ERROR
    talents: str = ""
    turns_used: int = 0
    cooldown_until: float = 0.0
    session_summary: str = ""
    last_error: str = ""
    terminal_buffer: Deque[str] = field(default_factory=lambda: deque(maxlen=600))
    subscribers: List[asyncio.Queue] = field(default_factory=list)
    active_proc: Optional[asyncio.subprocess.Process] = None

    def __post_init__(self):
        if not self.talents:
            self.talents = self.config.default_talents

    def push_log(self, chunk: str):
        clean = ANSI_ESCAPE.sub("", chunk)
        if not clean:
            return
        self.terminal_buffer.append(clean)
        for q in list(self.subscribers):
            try:
                q.put_nowait(clean)
            except asyncio.QueueFull:
                pass

    def is_available(self) -> bool:
        if self.status == "COOLDOWN":
            if time.time() >= self.cooldown_until:
                self.status = "IDLE"
                self.last_error = ""
                self.push_log(f"\n[WATCHDOG] {self.config.name} cooldown expired -> IDLE\n")
                return True
            return False
        return self.status in ("IDLE", "ERROR")

    def to_dict(self) -> dict:
        rem = max(0, int(self.cooldown_until - time.time())) if self.status == "COOLDOWN" else 0
        return {
            "name": self.config.name,
            "provider": self.config.provider,
            "status": self.status,
            "talents": self.talents,
            "turns_used": self.turns_used,
            "max_turns": self.config.max_turns,
            "cooldown_remaining_sec": rem,
            "last_error": self.last_error,
        }


class AgentManager:
    def __init__(self, workspace_dir: str):
        self.workspace_dir = workspace_dir
        self.agents: Dict[str, AgentState] = {
            cfg.name: AgentState(config=cfg) for cfg in GOOBER_ROSTER
        }

    def get(self, name: str) -> Optional[AgentState]:
        return self.agents.get(name.upper())

    def all_states(self) -> List[dict]:
        for a in self.agents.values():
            a.is_available()
        return [a.to_dict() for a in self.agents.values()]

    def reset_context(self, name: str, summary: str = ""):
        agent = self.get(name)
        if not agent:
            return
        agent.turns_used = 0
        agent.session_summary = summary
        agent.push_log(f"\n[WATCHDOG] Context window rolled over for {agent.config.name}. Fresh session started.\n")

    async def run_prompt(self, name: str, prompt: str, timeout: int = 180) -> str:
        agent = self.get(name)
        if not agent:
            raise ValueError(f"Unknown Goober: {name}")

        if agent.turns_used >= agent.config.max_turns:
            self.reset_context(name, summary="Previous session reached max turn limit; continuing task.")

        agent.status = "RUNNING"
        agent.turns_used += 1
        agent.push_log(f"\n==================== [{agent.config.name} TURN {agent.turns_used}] ====================\n")

        cmd = [part.format(prompt=prompt) for part in agent.config.cmd_template]
        master_fd, slave_fd = pty.openpty()

        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["TERM"] = "xterm-256color"

        output_chunks: List[str] = []

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                cwd=self.workspace_dir,
                env=env,
                close_fds=True,
            )
            os.close(slave_fd)
            agent.active_proc = proc

            loop = asyncio.get_running_loop()

            async def _read_pty():
                while True:
                    try:
                        data = await loop.run_in_executor(None, os.read, master_fd, 4096)
                        if not data:
                            break
                        text = data.decode("utf-8", errors="replace")
                        output_chunks.append(text)
                        agent.push_log(text)
                    except OSError:
                        break

            reader_task = asyncio.create_task(_read_pty())
            await asyncio.wait_for(proc.wait(), timeout=timeout)
            await reader_task

            full_output = ANSI_ESCAPE.sub("", "".join(output_chunks)).strip()

            lower = full_output.lower()
            if any(k in lower for k in ["rate limit", "quota exceeded", "429", "too many requests", "try again in"]):
                agent.status = "COOLDOWN"
                agent.cooldown_until = time.time() + 900
                agent.last_error = "Rate limit hit; placed in 15m cooldown"
                agent.push_log(f"\n[WATCHDOG] {agent.config.name} hit rate limit! Cooldown 15m.\n")
                return f"@BLOCKED:Rate limit reached on {agent.config.name}"

            if any(k in lower for k in ["context length", "maximum context", "conversation is too long", "token limit"]):
                self.reset_context(name, summary="Context limit hit; compressed and rolled over.")
                agent.status = "IDLE"
                return f"@BLOCKED:Context window exhausted on {agent.config.name}; rolled over to fresh session."

            agent.status = "IDLE"
            return full_output

        except asyncio.TimeoutError:
            if agent.active_proc:
                agent.active_proc.kill()
            agent.status = "ERROR"
            agent.last_error = f"Timed out after {timeout}s"
            agent.push_log(f"\n[WATCHDOG] {agent.config.name} timed out after {timeout}s.\n")
            return f"@BLOCKED:Timeout after {timeout}s"
        except Exception as exc:
            agent.status = "ERROR"
            agent.last_error = str(exc)
            agent.push_log(f"\n[ERROR] {exc}\n")
            return f"@BLOCKED:{exc}"
        finally:
            agent.active_proc = None
            try:
                os.close(master_fd)
            except OSError:
                pass
'''

GIT_FS_PY = '''import subprocess
from pathlib import Path
from typing import Tuple


class WorkspaceManager:
    def __init__(self, root: str = "/home/aiuser/workspace"):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.active_repo: Path = self.root

    def _safe_path(self, rel_path: str) -> Path:
        clean = rel_path.strip().lstrip("/")
        target = (self.active_repo / clean).resolve()
        if not str(target).startswith(str(self.root)):
            raise PermissionError(f"Path traversal blocked: {rel_path}")
        return target

    def read_file(self, rel_path: str) -> str:
        target = self._safe_path(rel_path)
        if not target.exists():
            return f"[FS ERROR] File not found: {rel_path}"
        if target.is_dir():
            entries = sorted(p.name + ("/" if p.is_dir() else "") for p in target.iterdir())
            return f"[DIR {rel_path}]\n" + "\n".join(entries)
        content = target.read_text(encoding="utf-8", errors="replace")
        if len(content) > 24000:
            content = content[:24000] + "\n...[TRUNCATED]..."
        return content

    def write_file(self, rel_path: str, content: str) -> str:
        target = self._safe_path(rel_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"[FS OK] Wrote {len(content)} bytes to {rel_path}"

    def list_tree(self, max_depth: int = 3) -> str:
        lines = []
        for path in sorted(self.active_repo.rglob("*")):
            if ".git" in path.parts or "node_modules" in path.parts or "__pycache__" in path.parts:
                continue
            rel = path.relative_to(self.active_repo)
            if len(rel.parts) <= max_depth:
                lines.append(str(rel) + ("/" if path.is_dir() else ""))
        return "\n".join(lines[:150]) if lines else "(empty workspace)"

    def _run_git(self, args: list, cwd: Path = None) -> Tuple[int, str]:
        proc = subprocess.run(
            ["git"] + args,
            cwd=str(cwd or self.active_repo),
            capture_output=True,
            text=True,
        )
        out = (proc.stdout + "\n" + proc.stderr).strip()
        return proc.returncode, out

    def clone_repo(self, repo_url: str, branch: str = "") -> str:
        repo_name = repo_url.rstrip("/").split("/")[-1].removesuffix(".git")
        dest = (self.root / repo_name).resolve()
        if dest.exists():
            self.active_repo = dest
            code, out = self._run_git(["pull"], cwd=dest)
            return f"[GIT] Repo already exists; switched to {repo_name} and pulled:\n{out}"
        cmd = ["clone"]
        if branch:
            cmd += ["-b", branch]
        cmd += [repo_url, str(dest)]
        code, out = self._run_git(cmd, cwd=self.root)
        if code == 0:
            self.active_repo = dest
            self._run_git(["checkout", "-B", "ai-goober-swarm"], cwd=dest)
            return f"[GIT OK] Cloned {repo_name} and checked out branch 'ai-goober-swarm'."
        return f"[GIT ERROR] {out}"

    def git_status(self) -> str:
        _, out = self._run_git(["status", "-s"])
        return out or "Clean working tree."

    def git_commit_and_push(self, message: str, branch: str = "ai-goober-swarm") -> str:
        self._run_git(["add", "-A"])
        code_c, out_c = self._run_git(["commit", "-m", message])
        code_p, out_p = self._run_git(["push", "-u", "origin", branch])
        return f"[COMMIT] {out_c}\n[PUSH] {out_p}"
'''

PROTOCOL_PY = '''import asyncio
import re
import time
from collections import deque
from dataclasses import dataclass
from typing import Deque, Dict, List, Optional

from agents import AgentManager
from git_fs import WorkspaceManager

WRITE_BLOCK_RE = re.compile(r"@WRITE:([^\n]+)\n```[a-zA-Z0-9_-]*\n([\s\S]*?)\n```")
LINE_CMD_RE = re.compile(r"^@(TO|READ|GIT|DONE|BLOCKED):(.*)$", re.MULTILINE)


@dataclass
class SwarmMessage:
    ts: float
    sender: str
    target: str
    kind: str
    body: str

    def to_dict(self) -> dict:
        return {
            "ts": self.ts,
            "sender": self.sender,
            "target": self.target,
            "kind": self.kind,
            "body": self.body,
        }


class SwarmOrchestrator:
    def __init__(self, agent_mgr: AgentManager, ws_mgr: WorkspaceManager):
        self.agents = agent_mgr
        self.ws = ws_mgr
        self.feed: Deque[SwarmMessage] = deque(maxlen=300)
        self.tasks: Dict[str, dict] = {}
        self.running = False
        self._loop_task: Optional[asyncio.Task] = None
        self.inbox: asyncio.Queue = asyncio.Queue()

    def log_msg(self, sender: str, target: str, kind: str, body: str):
        self.feed.append(SwarmMessage(ts=time.time(), sender=sender, target=target, kind=kind, body=body))

    def roster_summary(self) -> str:
        lines = []
        for a in self.agents.agents.values():
            a.is_available()
            lines.append(f"- {a.config.name} [{a.status}]: {a.talents}")
        return "\n".join(lines)

    def build_prompt(self, agent_name: str, sender: str, task_context: str, message: str) -> str:
        agent = self.agents.get(agent_name)
        summary_block = f"Prior session summary: {agent.session_summary}\n" if agent and agent.session_summary else ""
        return f"""SYSTEM PROTOCOL UCP-1:
You are {agent_name}. You are part of a collaborative AI engineering swarm.
Teammates & their talents:
{self.roster_summary()}

Active repo directory tree:
{self.ws.list_tree()}

{summary_block}RULES:
1. All disk reads/writes and git commands go through ORCHESTRATOR.
2. You may freely ask questions or delegate subtasks to teammates using @TO:NAME|message.
3. Reply using ONLY one or more of these tags:
@TO:TARGET|message
@READ:relative/path
@WRITE:relative/path
```
file contents
```
@GIT:STATUS
@GIT:COMMIT:your commit message
@GIT:PUSH
@DONE:concise summary of completed work
@BLOCKED:reason

TASK GOAL: {task_context}
MESSAGE FROM {sender}:
{message}
"""

    async def probe_talents(self):
        self.log_msg("ORCHESTRATOR", "ALL", "SYSTEM", "Probing Goober squad for talents & availability...")
        for name, agent in self.agents.agents.items():
            if not agent.is_available():
                continue
            probe = (
                f"You are {name}. In one concise sentence (max 25 words), state your top 3 technical "
                f"strengths for software engineering and research."
            )
            reply = await self.agents.run_prompt(name, probe, timeout=45)
            if not reply.startswith("@BLOCKED"):
                agent.talents = reply.splitlines()[0][:180]
                self.log_msg(name, "ORCHESTRATOR", "TALENT", agent.talents)

    def pick_lead_agent(self) -> str:
        preferred = ["DERP", "BLEP", "SPLAT", "BONK", "CHONK", "GOOBER", "DOOFUS", "WOBBLE", "SNORT"]
        for name in preferred:
            ag = self.agents.get(name)
            if ag and ag.is_available():
                return name
        return "DERP"

    async def submit_task(self, goal: str, lead_agent: Optional[str] = None) -> str:
        task_id = f"task-{int(time.time())}"
        lead = (lead_agent or self.pick_lead_agent()).upper()
        self.tasks[task_id] = {
            "id": task_id,
            "goal": goal,
            "lead": lead,
            "status": "RUNNING",
            "steps": 0,
            "result": "",
        }
        self.log_msg("USER", "ORCHESTRATOR", "TASK", f"[{task_id}] {goal} (Lead: {lead})")
        await self.inbox.put((task_id, "ORCHESTRATOR", lead, goal, goal))
        if not self.running:
            self.running = True
            self._loop_task = asyncio.create_task(self._worker())
        return task_id

    async def send_direct(self, target: str, message: str, sender: str = "USER"):
        target = target.upper()
        self.log_msg(sender, target, "DIRECT", message)
        await self.inbox.put(("direct", sender, target, "Direct operator instruction", message))
        if not self.running:
            self.running = True
            self._loop_task = asyncio.create_task(self._worker())

    async def _worker(self):
        while True:
            task_id, sender, target, task_goal, body = await self.inbox.get()
            agent = self.agents.get(target)
            if not agent:
                self.log_msg("ORCHESTRATOR", sender, "ERROR", f"Unknown target agent '{target}'")
                continue

            if not agent.is_available():
                fallback = self.pick_lead_agent()
                self.log_msg("ORCHESTRATOR", fallback, "REROUTE", f"{target} unavailable; rerouting to {fallback}")
                target = fallback

            full_prompt = self.build_prompt(target, sender, task_goal, body)
            raw_reply = await self.agents.run_prompt(target, full_prompt)

            if task_id in self.tasks:
                self.tasks[task_id]["steps"] += 1

            feedback_lines: List[str] = []
            for match in WRITE_BLOCK_RE.finditer(raw_reply):
                rel_path, code_body = match.group(1).strip(), match.group(2)
                try:
                    res = self.ws.write_file(rel_path, code_body)
                except Exception as e:
                    res = f"[FS ERROR] {e}"
                self.log_msg(target, "ORCHESTRATOR", "WRITE", f"{rel_path} -> {res}")
                feedback_lines.append(res)

            routed_to_peer = False
            for match in LINE_CMD_RE.finditer(raw_reply):
                cmd, arg = match.group(1), match.group(2).strip()

                if cmd == "READ":
                    content = self.ws.read_file(arg)
                    self.log_msg(target, "ORCHESTRATOR", "READ", arg)
                    feedback_lines.append(f"FILE {arg}:\n```\n{content}\n```")

                elif cmd == "GIT":
                    if arg.upper() == "STATUS":
                        res = self.ws.git_status()
                    elif arg.upper().startswith("COMMIT:"):
                        msg = arg.split(":", 1)[1].strip() or "Goober swarm update"
                        res = self.ws.git_commit_and_push(msg)
                    elif arg.upper() == "PUSH":
                        res = self.ws.git_commit_and_push("Goober swarm sync")
                    else:
                        res = f"[GIT] Unknown command: {arg}"
                    self.log_msg(target, "ORCHESTRATOR", "GIT", f"{arg} -> {res}")
                    feedback_lines.append(res)

                elif cmd == "TO":
                    if "|" in arg:
                        peer, peer_msg = arg.split("|", 1)
                        peer = peer.strip().upper()
                        peer_msg = peer_msg.strip()
                        if peer == "ORCHESTRATOR":
                            self.log_msg(target, "ORCHESTRATOR", "REPORT", peer_msg)
                        elif self.agents.get(peer):
                            self.log_msg(target, peer, "DELEGATE", peer_msg)
                            await self.inbox.put((task_id, target, peer, task_goal, peer_msg))
                            routed_to_peer = True

                elif cmd == "DONE":
                    self.log_msg(target, "ORCHESTRATOR", "DONE", arg)
                    if task_id in self.tasks:
                        self.tasks[task_id]["status"] = "DONE"
                        self.tasks[task_id]["result"] = arg

                elif cmd == "BLOCKED":
                    self.log_msg(target, "ORCHESTRATOR", "BLOCKED", arg)
                    if task_id in self.tasks and self.tasks[task_id]["steps"] > 12:
                        self.tasks[task_id]["status"] = "BLOCKED"
                        self.tasks[task_id]["result"] = arg

            if feedback_lines and not routed_to_peer:
                if task_id not in self.tasks or self.tasks[task_id]["status"] == "RUNNING":
                    await self.inbox.put((task_id, "ORCHESTRATOR", target, task_goal, "\n\n".join(feedback_lines)))
'''

MAIN_PY = '''import asyncio
import json
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from agents import AgentManager
from git_fs import WorkspaceManager
from protocol import SwarmOrchestrator

STATIC_DIR = Path(__file__).parent / "static"

ws_mgr = WorkspaceManager("/home/aiuser/workspace")
agent_mgr = AgentManager("/home/aiuser/workspace")
swarm = SwarmOrchestrator(agent_mgr, ws_mgr)

app = FastAPI(title="Goober Swarm Orchestrator")

# --- MCP Server on Port 5762 ---
mcp = FastMCP("GooberSwarm", host="0.0.0.0", port=5762)


@mcp.tool()
async def submit_task(goal: str, lead_agent: str = "") -> str:
    """Submit a coding or research goal to the Goober AI swarm."""
    tid = await swarm.submit_task(goal, lead_agent or None)
    return f"Submitted task {tid} to Goober swarm."


@mcp.tool()
def get_swarm_status() -> str:
    """Return status, talents, and turn usage for all Goober AI agents plus active tasks."""
    return json.dumps(
        {
            "active_repo": str(ws_mgr.active_repo),
            "agents": agent_mgr.all_states(),
            "tasks": swarm.tasks,
        },
        indent=2,
    )


@mcp.tool()
def get_conversation_log(limit: int = 30) -> str:
    """Return recent UCP-1 messages exchanged between the AIs and orchestrator."""
    msgs = [m.to_dict() for m in list(swarm.feed)[-limit:]]
    return json.dumps(msgs, indent=2)


@mcp.tool()
async def message_agent(agent_name: str, message: str) -> str:
    """Send a direct message to a specific Goober AI (DERP, BLEP, BONK, CHONK, SPLAT, GOOBER, SNORT, DOOFUS, WOBBLE)."""
    await swarm.send_direct(agent_name, message, sender="MCP_CLIENT")
    return f"Queued message to {agent_name.upper()}."


@mcp.tool()
def git_clone_repo(repo_url: str, branch: str = "") -> str:
    """Clone a GitHub repository into the VM workspace and switch active context to it."""
    return ws_mgr.clone_repo(repo_url, branch)


@mcp.tool()
def git_push_changes(commit_message: str, branch: str = "ai-goober-swarm") -> str:
    """Stage, commit, and push all workspace changes to GitHub."""
    return ws_mgr.git_commit_and_push(commit_message, branch)


@app.on_event("startup")
async def startup_event():
    asyncio.create_task(mcp.run_sse_async())


# --- HTTP API & HTML Dashboard on Port 5700 ---
class TaskReq(BaseModel):
    goal: str
    lead_agent: Optional[str] = None


class DirectMsgReq(BaseModel):
    agent_name: str
    message: str


class GitCloneReq(BaseModel):
    repo_url: str
    branch: str = ""


class GitPushReq(BaseModel):
    commit_message: str
    branch: str = "ai-goober-swarm"


@app.get("/", response_class=HTMLResponse)
async def index():
    return (STATIC_DIR / "index.html").read_text(encoding="utf-8")


@app.get("/api/status")
async def api_status():
    return {
        "active_repo": str(ws_mgr.active_repo),
        "git_status": ws_mgr.git_status(),
        "agents": agent_mgr.all_states(),
        "tasks": list(swarm.tasks.values()),
        "feed": [m.to_dict() for m in list(swarm.feed)[-100:]],
    }


@app.post("/api/tasks")
async def api_submit_task(req: TaskReq):
    tid = await swarm.submit_task(req.goal, req.lead_agent)
    return {"task_id": tid}


@app.post("/api/message")
async def api_direct_message(req: DirectMsgReq):
    await swarm.send_direct(req.agent_name, req.message)
    return {"ok": True}


@app.post("/api/probe")
async def api_probe_talents():
    asyncio.create_task(swarm.probe_talents())
    return {"ok": True}


@app.post("/api/agents/{name}/reset")
async def api_reset_agent(name: str):
    if not agent_mgr.get(name):
        raise HTTPException(status_code=404, detail="Unknown Goober")
    agent_mgr.reset_context(name, summary="Manual context reset triggered by operator.")
    return {"ok": True}


@app.post("/api/git/clone")
async def api_git_clone(req: GitCloneReq):
    return {"output": ws_mgr.clone_repo(req.repo_url, req.branch)}


@app.post("/api/git/push")
async def api_git_push(req: GitPushReq):
    return {"output": ws_mgr.git_commit_and_push(req.commit_message, req.branch)}


@app.get("/api/logs/{name}/stream")
async def stream_agent_terminal(name: str):
    agent = agent_mgr.get(name)
    if not agent:
        raise HTTPException(status_code=404, detail="Unknown Goober")

    q: asyncio.Queue = asyncio.Queue(maxsize=200)
    agent.subscribers.append(q)

    async def event_gen():
        try:
            initial = "".join(agent.terminal_buffer)
            if initial:
                yield {"data": json.dumps({"chunk": initial})}
            while True:
                chunk = await q.get()
                yield {"data": json.dumps({"chunk": chunk})}
        except asyncio.CancelledError:
            pass
        finally:
            if q in agent.subscribers:
                agent.subscribers.remove(q)

    return EventSourceResponse(event_gen())
'''

INDEX_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Goober Swarm Orchestrator</title>
<style>
  :root {
    --bg: #0d1117; --panel: #161b22; --border: #30363d;
    --text: #e6edf3; --muted: #8b949e; --accent: #58a6ff;
    --green: #3fb950; --yellow: #d29922; --red: #f85149; --purple: #bc8cff;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; background: var(--bg); color: var(--text); }
  header { padding: 12px 20px; background: var(--panel); border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px; }
  header h1 { margin: 0; font-size: 16px; color: var(--accent); }
  .badge { font-size: 11px; padding: 3px 8px; border-radius: 12px; background: #21262d; border: 1px solid var(--border); }
  .controls { display: grid; grid-template-columns: 2fr 1.5fr; gap: 12px; padding: 12px 20px; }
  .box { background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 12px; }
  .box h2 { margin: 0 0 8px 0; font-size: 13px; color: var(--muted); text-transform: uppercase; }
  .row { display: flex; gap: 8px; margin-bottom: 8px; }
  input, select, button { background: #0d1117; color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 7px 10px; font-family: inherit; font-size: 12px; }
  input { flex: 1; }
  button { background: #238636; border-color: #2ea043; cursor: pointer; font-weight: bold; }
  button.secondary { background: #21262d; border-color: var(--border); }
  button:hover { opacity: 0.9; }
  .main-grid { display: grid; grid-template-columns: 2fr 1fr; gap: 12px; padding: 0 20px 20px 20px; }
  .terminals { display: grid; grid-template-columns: repeat(auto-fill, minmax(360px, 1fr)); gap: 12px; }
  .term-card { background: var(--panel); border: 1px solid var(--border); border-radius: 8px; display: flex; flex-direction: column; height: 270px; }
  .term-head { padding: 8px 10px; border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; font-size: 12px; }
  .term-title { font-weight: bold; color: var(--purple); }
  .term-sub { font-size: 10px; color: var(--muted); padding: 4px 10px; border-bottom: 1px solid #21262d; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .term-body {
    flex: 1; margin: 0; padding: 8px 10px; background: #090c10; color: #7ee787;
    font-size: 11px; line-height: 1.35; overflow-y: auto; white-space: pre-wrap; word-break: break-word;
    user-select: text; pointer-events: auto;
  }
  .status-IDLE { color: var(--green); }
  .status-RUNNING { color: var(--yellow); }
  .status-COOLDOWN, .status-ERROR { color: var(--red); }
  .feed-panel { background: var(--panel); border: 1px solid var(--border); border-radius: 8px; padding: 12px; display: flex; flex-direction: column; height: calc(100vh - 220px); min-height: 500px; }
  .feed-list { flex: 1; overflow-y: auto; font-size: 11px; display: flex; flex-direction: column; gap: 6px; }
  .msg { background: #0d1117; border: 1px solid #21262d; border-radius: 6px; padding: 6px 8px; }
  .msg-meta { color: var(--accent); font-weight: bold; margin-bottom: 3px; }
</style>
</head>
<body>
<header>
  <h1>GOOBER SWARM ORCHESTRATOR // UCP-1</h1>
  <div>
    <span class="badge">HTTP/UI: 127.0.0.1:5700</span>
    <span class="badge">MCP SSE: 127.0.0.1:5762/sse</span>
    <span class="badge" id="repo-badge">Repo: /home/aiuser/workspace</span>
  </div>
</header>

<div class="controls">
  <div class="box">
    <h2>Swarm Task & Direct Goober Dispatch</h2>
    <div class="row">
      <input id="goal-input" placeholder="Give the swarm a task (e.g., Audit auth.py, write pytest suite, fix edge cases)..." />
      <select id="lead-select"><option value="">Auto Lead</option></select>
      <button onclick="submitTask()">Launch Task</button>
      <button class="secondary" onclick="probeTalents()">Probe Talents</button>
    </div>
    <div class="row">
      <select id="dm-agent"></select>
      <input id="dm-input" placeholder="Direct message to a specific Goober..." />
      <button class="secondary" onclick="sendDM()">Send DM</button>
    </div>
  </div>

  <div class="box">
    <h2>GitHub Repository & Workspace Control</h2>
    <div class="row">
      <input id="git-url" placeholder="https://github.com/user/repo.git" />
      <button class="secondary" onclick="gitClone()">Clone</button>
    </div>
    <div class="row">
      <input id="git-msg" placeholder="Commit message..." value="Update from Goober Swarm" />
      <button onclick="gitPush()">Commit & Push</button>
    </div>
    <div id="git-out" style="font-size:11px; color:var(--muted); white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">Ready.</div>
  </div>
</div>

<div class="main-grid">
  <div class="terminals" id="terminals-grid"></div>

  <div class="feed-panel">
    <h2 style="margin:0 0 8px 0; font-size:13px; color:var(--muted);">UCP-1 INTER-AI PROTOCOL FEED</h2>
    <div class="feed-list" id="feed-list"></div>
  </div>
</div>

<script>
const connectedStreams = {};

function connectTerminalStream(name) {
  if (connectedStreams[name]) return;
  connectedStreams[name] = true;
  const es = new EventSource(`/api/logs/${name}/stream`);
  es.onmessage = (ev) => {
    const payload = JSON.parse(ev.data);
    const pre = document.getElementById(`term-body-${name}`);
    if (pre && payload.chunk) {
      pre.textContent += payload.chunk;
      if (pre.textContent.length > 25000) {
        pre.textContent = pre.textContent.slice(-20000);
      }
      pre.scrollTop = pre.scrollHeight;
    }
  };
}

async function refreshStatus() {
  try {
    const res = await fetch('/api/status');
    const data = await res.json();
    document.getElementById('repo-badge').textContent = `Repo: ${data.active_repo}`;

    const grid = document.getElementById('terminals-grid');
    const leadSel = document.getElementById('lead-select');
    const dmSel = document.getElementById('dm-agent');

    data.agents.forEach(a => {
      if (!document.getElementById(`card-${a.name}`)) {
        const card = document.createElement('div');
        card.className = 'term-card';
        card.id = `card-${a.name}`;
        card.innerHTML = `
          <div class="term-head">
            <span><span class="term-title">${a.name}</span> <span style="color:var(--muted)">(${a.provider})</span></span>
            <span>
              <span id="status-${a.name}" class="status-${a.status}">${a.status}</span>
              <span style="color:var(--muted)" id="turns-${a.name}">[${a.turns_used}/${a.max_turns}]</span>
              <button class="secondary" style="padding:2px 6px; font-size:10px;" onclick="resetAgent('${a.name}')">Reset</button>
            </span>
          </div>
          <div class="term-sub" id="talent-${a.name}" title="${a.talents}">Talents: ${a.talents}</div>
          <pre class="term-body" id="term-body-${a.name}" aria-readonly="true"></pre>
        `;
        grid.appendChild(card);

        const opt1 = new Option(a.name, a.name);
        const opt2 = new Option(a.name, a.name);
        leadSel.add(opt1);
        dmSel.add(opt2);

        connectTerminalStream(a.name);
      } else {
        const stEl = document.getElementById(`status-${a.name}`);
        stEl.className = `status-${a.status}`;
        stEl.textContent = a.status + (a.cooldown_remaining_sec ? ` (${a.cooldown_remaining_sec}s)` : '');
        document.getElementById(`turns-${a.name}`).textContent = `[${a.turns_used}/${a.max_turns}]`;
        document.getElementById(`talent-${a.name}`).textContent = `Talents: ${a.talents}`;
      }
    });

    const feedEl = document.getElementById('feed-list');
    feedEl.innerHTML = data.feed.slice().reverse().map(m => `
      <div class="msg">
        <div class="msg-meta">${m.sender} &rarr; ${m.target} [${m.kind}]</div>
        <div>${m.body.replace(/</g, '&lt;')}</div>
      </div>
    `).join('');
  } catch (e) {}
}

async function submitTask() {
  const goal = document.getElementById('goal-input').value.trim();
  const lead = document.getElementById('lead-select').value;
  if (!goal) return;
  document.getElementById('goal-input').value = '';
  await fetch('/api/tasks', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({goal, lead_agent: lead || null})
  });
  refreshStatus();
}

async function sendDM() {
  const agent_name = document.getElementById('dm-agent').value;
  const message = document.getElementById('dm-input').value.trim();
  if (!message) return;
  document.getElementById('dm-input').value = '';
  await fetch('/api/message', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({agent_name, message})
  });
  refreshStatus();
}

async function probeTalents() {
  await fetch('/api/probe', {method: 'POST'});
  refreshStatus();
}

async function resetAgent(name) {
  await fetch(`/api/agents/${name}/reset`, {method: 'POST'});
  refreshStatus();
}

async function gitClone() {
  const repo_url = document.getElementById('git-url').value.trim();
  if (!repo_url) return;
  document.getElementById('git-out').textContent = 'Cloning...';
  const res = await fetch('/api/git/clone', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({repo_url})
  });
  const data = await res.json();
  document.getElementById('git-out').textContent = data.output;
  refreshStatus();
}

async function gitPush() {
  const commit_message = document.getElementById('git-msg').value.trim();
  document.getElementById('git-out').textContent = 'Pushing...';
  const res = await fetch('/api/git/push', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({commit_message})
  });
  const data = await res.json();
  document.getElementById('git-out').textContent = data.output;
}

refreshStatus();
setInterval(refreshStatus, 2000);
</script>
</body>
</html>
"""

FILES = {
    "scripts/provision.sh": PROVISION_SH,
    "vm.sh": VM_SH,
    "orchestrator/agents.py": AGENTS_PY,
    "orchestrator/git_fs.py": GIT_FS_PY,
    "orchestrator/protocol.py": PROTOCOL_PY,
    "orchestrator/main.py": MAIN_PY,
    "orchestrator/static/index.html": INDEX_HTML,
}

EXECUTABLES = {"scripts/provision.sh", "vm.sh"}


def main():
    print(f"[*] Deploying Goober Swarm Orchestrator & VM updates into {BASE_DIR}...")
    for rel, content in FILES.items():
        target = BASE_DIR / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        if rel in EXECUTABLES:
            target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            print(f"[+] Wrote (exec): {target}")
        else:
            print(f"[+] Wrote:        {target}")

    print("\n[✓] Done! Next steps:")
    print("    1. Once your current Packer build finishes (or Ctrl+C it if you want to rebuild with the new CLIs right away):")
    print("       ./vm.sh build")
    print("    2. Boot the VM onto Virtual Desktop 2:")
    print("       ./vm.sh up")
    print("    3. Open http://127.0.0.1:5700 on your host!")


if __name__ == "__main__":
    main()
