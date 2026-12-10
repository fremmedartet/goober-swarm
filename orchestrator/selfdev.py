"""Self-development: the swarm working on its own repository, main-only (issue #14, H1/H4).

The project works directly on `main` (no branches, no pull requests), so nothing reviews a commit before it lands.
The gate therefore runs BEFORE the push: the exact commit is checked out in a fresh clone and must pass
`compileall` and the full unit suite there. Only then is it pushed to `main`, never with force. Every gated push
is recorded in a small ledger so the issue bridge can watch its CI run afterwards (H6).

The self repo is identified by its GitHub slug (GOOBER_SELF_REPO, default goober-swarm/goober-swarm). Work on it
happens in the swarm's workspace clone, never in the hot-reloaded orchestrator mount (H4). That clone carries a
`pre-push` hook that refuses every push except the gated one (#38, N3): a speed bump against `@RUN git push`, not a
wall (`--no-verify` gets past it); the bridge's watch of every commit on main is the backstop.
"""
import json, os, re, shutil, subprocess, sys, tempfile, time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple

SELF_REPO = os.environ.get("GOOBER_SELF_REPO", "goober-swarm/goober-swarm").strip().lower()
STATE_DIR = Path(os.environ.get("GOOBER_SELFDEV_DIR", str(Path.home() / ".config" / "goober" / "selfdev")))
LEDGER = "pushes.jsonl"
GATE_TIMEOUT = 900          # seconds for the whole gate (clone + compile + tests)
TAIL = 1500                 # characters of failing output handed back to the Goober
GUARD_MARK = "goober-swarm-guard"
GUARD = ("#!/bin/sh\n# " + GUARD_MARK + " (issue #38): this clone is main-only and every push must pass the gate.\n"
         "echo 'Goober Swarm: plain git push is refused here. Use @GIT:COMMIT:message: it tests the exact commit in a "
         "fresh clone and pushes it to main only if it passes (AGENTS.md).' >&2\nexit 1\n")
NO_HOOKS = ["-c", "core.hooksPath=/dev/null"]      # the gated push itself skips the guard
_SLUG = re.compile(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$")


def slug_of(origin_url: str) -> str:
    m = _SLUG.search((origin_url or "").strip())
    return m.group(1).lower() if m else ""


def is_self_repo(origin_url: str) -> bool:
    return bool(SELF_REPO) and slug_of(origin_url) == SELF_REPO


@dataclass
class GateResult:
    ok: bool
    step: str               # clone | compile | tests | passed
    detail: str = ""
    seconds: float = 0.0


def _gate_env(home: str) -> dict:
    """A small, credential-free environment: the suite needs no keys, services or network."""
    return {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": home, "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1", "GIT_TERMINAL_PROMPT": "0"}


def run_gate(repo: Path, sha: str, timeout: int = GATE_TIMEOUT, run: Callable = subprocess.run,
             python: str = sys.executable) -> GateResult:
    """Check out `sha` of `repo` in a fresh temporary clone and run compileall + the full unit suite there.
    Fails closed: any error, timeout or non-zero exit is a failed gate."""
    t0 = time.time()
    tmp = Path(tempfile.mkdtemp(prefix="goober-gate-"))
    src, home = tmp / "src", tmp / "home"
    home.mkdir()
    env = _gate_env(str(home))

    def step(name: str, cmd: List[str], cwd: Path) -> Optional[GateResult]:
        left = timeout - (time.time() - t0)
        if left <= 0: return GateResult(False, name, f"gate timed out after {timeout}s", time.time() - t0)
        try:
            p = run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=left)
        except subprocess.TimeoutExpired:
            return GateResult(False, name, f"gate timed out after {timeout}s", time.time() - t0)
        except OSError as e:
            return GateResult(False, name, f"could not run {cmd[0]}: {e}", time.time() - t0)
        if p.returncode != 0:
            return GateResult(False, name, ((p.stdout or "") + "\n" + (p.stderr or "")).strip()[-TAIL:], time.time() - t0)
        return None

    try:
        for name, cmd, cwd in (
                ("clone", ["git", "clone", "--quiet", "--no-local", "--no-checkout", str(Path(repo).resolve()), str(src)], tmp),
                ("clone", ["git", "-c", "advice.detachedHead=false", "checkout", "--quiet", "--detach", sha], src),
                ("compile", [python, "-m", "compileall", "-q", "orchestrator"], src),
                ("tests", [python, "-m", "unittest", "discover", "-s", "orchestrator/tests"], src)):
            if cwd == src and not src.is_dir():
                return GateResult(False, "clone", "clone produced no checkout", time.time() - t0)
            if failed := step(name, cmd, cwd): return failed
        return GateResult(True, "passed", "", time.time() - t0)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def install_guard(repo: Path) -> bool:
    """Put the refusing pre-push hook into `repo` (idempotent). False if it could not be written."""
    hook = Path(repo) / ".git" / "hooks" / "pre-push"
    try:
        if not hook.is_file() or hook.read_text(encoding="utf-8") != GUARD:
            hook.parent.mkdir(parents=True, exist_ok=True)
            hook.write_text(GUARD, encoding="utf-8")
        hook.chmod(0o755)
        return True
    except OSError:
        return False


def guard_installed(repo: Path) -> bool:
    hook = Path(repo) / ".git" / "hooks" / "pre-push"
    try: return GUARD_MARK in hook.read_text(encoding="utf-8") and os.access(hook, os.X_OK)
    except OSError: return False


def clone_checks(workspace: Path, run: Callable = subprocess.run) -> List[dict]:
    """Preflight for the bridge (#38, N4): the workspace clone of this repo, if there is one, is the right repo, on
    main, clean and guarded. No clone yet is fine: the first task clones it (and installs the guard)."""
    d = Path(workspace) / SELF_REPO.split("/")[-1]
    if not (d / ".git").is_dir():
        return [{"name": "workspace clone", "ok": True, "detail": f"not cloned yet: the first task clones {SELF_REPO}"}]

    def git(*args) -> str:
        try: p = run(["git", *args], cwd=str(d), capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired): return "\0"
        return p.stdout.strip() if p.returncode == 0 else "\0"

    origin, branch, dirty = git("remote", "get-url", "origin"), git("branch", "--show-current"), git("status", "--porcelain")
    return [
        {"name": "workspace clone", "ok": is_self_repo(origin), "detail": f"{d.name}: origin is {slug_of(origin) or 'unknown'}"},
        {"name": "on main", "ok": branch == "main", "detail": f"branch: {branch if branch != chr(0) else 'unknown'}"},
        {"name": "clean", "ok": dirty == "", "detail": "no uncommitted changes" if dirty == "" else
         "uncommitted changes (or git failed): a person should look before the swarm works there"},
        {"name": "push guard", "ok": guard_installed(d), "detail": "pre-push hook refuses ungated pushes" if
         guard_installed(d) else "missing: run @GIT:CLONE on it again, or switch on once more after a gated push"},
    ]


def git_push_checks(run: Callable = subprocess.run) -> List[dict]:
    """Preflight: the gated push and the auto-revert use plain `git push` over https to github.com, which works only
    if git has a credential helper for it (normally the signed-in GitHub CLI, via `gh auth setup-git`)."""
    try:
        p = run(["git", "config", "--get-urlmatch", "credential.helper", "https://github.com"],
                capture_output=True, text=True, timeout=10)
        helper = p.stdout.strip() if p.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        helper = ""
    return [{"name": "git can push", "ok": bool(helper),
             "detail": f"credential helper for github.com: {helper.split()[0] if helper else ''}" if helper else
             "git has no credential helper for github.com, so pushes would fail: run `gh auth setup-git` in the VM"}]


# ---------------------------------------------------------------- ledger of gated pushes (read by the bridge, H6)
def record_push(entry: dict, state_dir: Path = None) -> None:
    d = Path(state_dir or STATE_DIR)
    d.mkdir(parents=True, exist_ok=True)
    with open(d / LEDGER, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")


def read_pushes(state_dir: Path = None, since: float = 0.0) -> List[dict]:
    p = Path(state_dir or STATE_DIR) / LEDGER
    out = []
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            try: e = json.loads(line)
            except ValueError: continue
            if isinstance(e, dict) and e.get("time", 0) >= since: out.append(e)
    except OSError:
        pass
    return out


# ---------------------------------------------------------------- the gated main-only push (H1)
def gated_push(git: Callable[[list], Tuple[int, str]], repo: Path, msg: str, task_id: str = "",
               gate: Callable = run_gate, state_dir: Path = None) -> str:
    """Commit everything, rebase onto origin/main, gate the exact commit, push it to main. `git(args)` runs git in
    `repo` and returns (rc, output). Returns a [GIT OK]/[GIT ERROR] report for the Goober."""
    rc, branch = git(["branch", "--show-current"])
    if rc != 0 or branch.strip() != "main":
        return ("[GIT ERROR] This repository is main-only (CONTRIBUTING.md): work on `main`, not "
                f"{branch.strip() or 'a detached HEAD'!r}. `git checkout main` (bring your commits along with "
                "`git cherry-pick`), then @GIT:COMMIT again.")
    install_guard(repo)
    git(["add", "-A"])
    rc, out = git(["commit", "-m", msg])
    if rc != 0 and "nothing to commit" not in out and "nothing added" not in out:
        return f"[GIT ERROR] commit failed: {out[-400:]}"
    rc, out = git(["fetch", "origin", "main"])
    if rc != 0: return f"[GIT ERROR] fetch origin main: {out[-400:]}"
    _, behind = git(["rev-list", "--count", "HEAD..origin/main"])
    if behind.strip() not in ("", "0"):
        rc, out = git(["rebase", "origin/main"])
        if rc != 0:
            git(["rebase", "--abort"])
            return ("[GIT ERROR] Your commits conflict with newer commits on origin/main; nothing was pushed. "
                    "@GIT:SYNC to rebase and resolve the conflicts, then @GIT:COMMIT again.\n" + out[-400:])
    _, ahead = git(["rev-list", "--count", "origin/main..HEAD"])
    if ahead.strip() in ("", "0"): return "[GIT OK] Nothing to push: main already has everything."
    _, sha = git(["rev-parse", "HEAD"])
    sha = sha.strip()
    _, subjects = git(["log", "--format=%H %s", "origin/main..HEAD"])
    g = gate(repo, sha)
    if not g.ok:
        return (f"[GIT ERROR] Pre-push gate failed at '{g.step}' for {sha[:10]} (fresh clone: compileall + the full "
                f"unit suite). NOTHING was pushed; your commit(s) are still local. Fix it and @GIT:COMMIT again.\n"
                f"{g.detail}")
    rc, out = git(NO_HOOKS + ["push", "origin", "HEAD:refs/heads/main"])
    if rc != 0:
        return (f"[GIT ERROR] The gate passed but the push was rejected (someone pushed first?). Nothing was "
                f"force-pushed. @GIT:COMMIT again to rebase, re-test and retry.\n{out[-400:]}")
    commits = [ln.split(" ", 1)[0] for ln in subjects.splitlines() if ln.strip()]
    record_push({"time": time.time(), "head": sha, "commits": commits, "task": task_id, "subject": msg[:200]},
                state_dir)
    return (f"[GIT OK] Gate passed in {g.seconds:.0f}s (fresh clone: compileall + full unit suite) and pushed "
            f"{len(commits)} commit(s) to main, head {sha[:10]}. CI has not run yet: don't report it as green until "
            "the `tests` run for this commit has completed successfully.")


# ---------------------------------------------------------------- revert a red push (H6), in a fresh clone
def revert_on_main(commits: List[str], reason: str, remote: str = "", gate: Callable = run_gate,
                   run: Callable = subprocess.run) -> str:
    """Revert `commits` (newest first, as the ledger lists them) on origin/main with new commits: never a
    force-push, never in the shared workspace clone a Goober may be using. The revert is gated like any push."""
    remote = remote or f"https://github.com/{SELF_REPO}.git"
    if not commits or not all(re.fullmatch(r"[0-9a-f]{7,40}", c or "") for c in commits):
        return "[REVERT ERROR] no valid commits given"
    tmp = Path(tempfile.mkdtemp(prefix="goober-revert-"))
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")

    def git(*args, cwd=tmp / "main") -> Tuple[int, str]:
        try:
            p = run(["git", "-c", "user.name=Goober Swarm", "-c", "user.email=goober-swarm@users.noreply.github.com",
                     *args], cwd=str(cwd), env=env, capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.TimeoutExpired) as e:
            return 1, str(e)
        return p.returncode, ((p.stdout or "") + "\n" + (p.stderr or "")).strip()

    try:
        rc, out = git("clone", "--quiet", "--branch", "main", remote, str(tmp / "main"), cwd=tmp)
        if rc != 0: return f"[REVERT ERROR] clone failed: {out[-300:]}"
        for attempt in range(2):
            rc, out = git("revert", "--no-edit", *commits)
            if rc != 0:
                git("revert", "--abort")
                return f"[REVERT ERROR] git revert did not apply cleanly (later commits depend on it?): {out[-300:]}"
            _, sha = git("rev-parse", "HEAD")
            g = gate(tmp / "main", sha.strip())
            if not g.ok: return f"[REVERT ERROR] the revert itself failed the gate at '{g.step}'; not pushed."
            rc, out = git("push", "origin", "HEAD:refs/heads/main")
            if rc == 0: return f"[REVERT OK] reverted {len(commits)} commit(s) on main as {sha.strip()[:10]}: {reason}"
            git("fetch", "origin", "main"); git("reset", "--hard", "origin/main")   # someone pushed first: redo once
        return f"[REVERT ERROR] push rejected twice: {out[-300:]}"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
