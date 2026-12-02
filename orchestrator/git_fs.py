import subprocess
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
            return f"[DIR {rel_path}]
" + "
".join(entries)
        content = target.read_text(encoding="utf-8", errors="replace")
        if len(content) > 24000:
            content = content[:24000] + "
...[TRUNCATED]..."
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
        return "
".join(lines[:150]) if lines else "(empty workspace)"

    def _run_git(self, args: list, cwd: Path = None) -> Tuple[int, str]:
        proc = subprocess.run(
            ["git"] + args,
            cwd=str(cwd or self.active_repo),
            capture_output=True,
            text=True,
        )
        out = (proc.stdout + "
" + proc.stderr).strip()
        return proc.returncode, out

    def clone_repo(self, repo_url: str, branch: str = "") -> str:
        repo_name = repo_url.rstrip("/").split("/")[-1].removesuffix(".git")
        dest = (self.root / repo_name).resolve()
        if dest.exists():
            self.active_repo = dest
            code, out = self._run_git(["pull"], cwd=dest)
            return f"[GIT] Repo already exists; switched to {repo_name} and pulled:
{out}"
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
        return f"[COMMIT] {out_c}
[PUSH] {out_p}"
