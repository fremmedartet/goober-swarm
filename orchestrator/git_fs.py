import subprocess
from pathlib import Path
from typing import Tuple

class WorkspaceManager:
    def __init__(self, root: str = "/home/aiuser/workspace"):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.active_repo: Path = self.root

    HIDDEN = (".goober_swarm.db", ".env", ".goober")  # .goober: swarm scratch (screenshots, server logs)

    def _safe_path(self, rel_path: str) -> Path:
        target = (self.active_repo / rel_path.strip().strip("`'\"").lstrip("/")).resolve()
        if not target.is_relative_to(self.root):
            raise PermissionError(f"Blocked path: {rel_path}")
        if any(part.startswith(self.HIDDEN) for part in target.relative_to(self.root).parts):
            raise PermissionError(f"Blocked path: {rel_path}")
        return target

    def read_file(self, rel_path: str) -> str:
        try: t = self._safe_path(rel_path)
        except PermissionError as e: return f"[FS ERROR] {e}"
        if not t.exists(): return f"[FS ERROR] Not found: {rel_path}"
        if t.is_dir(): return "\n".join(sorted(p.name + ("/" if p.is_dir() else "") for p in t.iterdir()))
        txt = t.read_text(encoding="utf-8", errors="replace")
        return txt[:24000] + ("\n...[TRUNCATED]..." if len(txt) > 24000 else "")

    def write_file(self, rel_path: str, content: str) -> str:
        t = self._safe_path(rel_path)
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_text(content, encoding="utf-8")
        return f"[FS OK] Wrote {len(content)} bytes to {rel_path}"

    def list_tree(self, max_depth: int = 3) -> str:
        lines = []
        for p in sorted(self.active_repo.rglob("*")):
            if any(x in p.parts for x in [".git", "node_modules", "__pycache__", ".venv"]) or p.name.startswith(self.HIDDEN): continue
            rel = p.relative_to(self.active_repo)
            if len(rel.parts) <= max_depth: lines.append(str(rel) + ("/" if p.is_dir() else ""))
        return "\n".join(lines[:150]) or "(empty workspace)"

    def _git(self, args: list, cwd: Path = None) -> Tuple[int, str]:
        p = subprocess.run(["git"] + args, cwd=str(cwd or self.active_repo), capture_output=True, text=True)
        return p.returncode, (p.stdout + "\n" + p.stderr).strip()

    def clone_repo(self, url: str, branch: str = "") -> str:
        name = url.rstrip("/").split("/")[-1].removesuffix(".git")
        dest = (self.root / name).resolve()
        if dest.exists():
            self.active_repo = dest
            _, out = self._git(["pull"], cwd=dest)
            return f"[GIT] Switched to {name} & pulled:\n{out}"
        cmd = ["clone"] + (["-b", branch] if branch else []) + [url, str(dest)]
        code, out = self._git(cmd, cwd=self.root)
        if code == 0:
            self.active_repo = dest
            self._git(["checkout", "-B", "ai-goober-swarm"], cwd=dest)
            return f"[GIT OK] Cloned {name} on branch 'ai-goober-swarm'."
        return f"[GIT ERROR] {out}"

    def git_status(self) -> str:
        _, out = self._git(["status", "-s"])
        return out or "Clean working tree."

    def git_commit_and_push(self, msg: str, branch: str = "ai-goober-swarm") -> str:
        self._git(["add", "-A"])
        _, oc = self._git(["commit", "-m", msg])
        _, op = self._git(["push", "-u", "origin", branch])
        return f"[COMMIT] {oc}\n[PUSH] {op}"
