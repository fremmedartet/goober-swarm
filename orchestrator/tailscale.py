"""Tailscale: put the VM on your own tailnet, to open the swarm from your phone or laptop anywhere.

The VM image installs tailscaled and makes the VM's user its operator, so no sudo is needed here. `up` starts a login
in the background; tailscaled finishes it once the user signs in at the URL it shows. The VM's own DNS is left alone
(--accept-dns=false). The web UI listens on every interface (port 5700), so the swarm is then at
http://<this machine's tailnet name>:5700 for every device on the tailnet and nobody else.
"""
import asyncio, json, shutil, subprocess
from typing import Optional

HOSTNAME = "goober-swarm"
PORT = 5700
_up: Optional[asyncio.subprocess.Process] = None


def _run(*args: str, timeout: int = 15) -> subprocess.CompletedProcess:
    return subprocess.run(["tailscale", *args], capture_output=True, text=True, timeout=timeout)


def status() -> dict:
    if not shutil.which("tailscale"):
        return {"installed": False, "state": "NotInstalled",
                "error": "Tailscale isn't installed in this VM (VMs from v2.6.0 have it). Rebuild the VM, or install it "
                         "by hand: see the docs (Open it from anywhere)."}
    try: p = _run("status", "--json")
    except (OSError, subprocess.TimeoutExpired) as e: return {"installed": True, "state": "Error", "error": str(e)}
    try: d = json.loads(p.stdout)
    except ValueError:
        return {"installed": True, "state": "Stopped" if "stopped" in p.stderr.lower() else "Error",
                "error": (p.stderr or p.stdout).strip()[:300]}
    me = d.get("Self") or {}
    ips = me.get("TailscaleIPs") or []
    v4 = next((ip for ip in ips if "." in ip), ips[0] if ips else "")
    dns = (me.get("DNSName") or "").rstrip(".")
    state = d.get("BackendState", "")
    return {"installed": True, "state": state, "auth_url": d.get("AuthURL") or "", "ip": v4, "dns": dns,
            "tailnet": (d.get("CurrentTailnet") or {}).get("Name", ""), "online": bool(me.get("Online")),
            "url": f"http://{dns or v4}:{PORT}" if state == "Running" and (dns or v4) else "",
            "ip_url": f"http://{v4}:{PORT}" if state == "Running" and v4 else "",
            "login_running": bool(_up and _up.returncode is None)}


async def up() -> dict:
    """Connect: start (or resume) the login. Returns once there's a sign-in URL or the VM is connected."""
    global _up
    st = status()
    if not st["installed"]: raise RuntimeError(st["error"])
    if st["state"] == "Running": return st
    if not (_up and _up.returncode is None):
        _up = await asyncio.create_subprocess_exec(
            "tailscale", "up", f"--hostname={HOSTNAME}", "--accept-dns=false",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, start_new_session=True)
    for _ in range(30):
        await asyncio.sleep(0.5)
        st = status()
        if st["state"] == "Running" or st.get("auth_url"): return st
        if _up.returncode not in (None, 0):
            out = (await _up.stdout.read()).decode(errors="replace").strip()
            if "access denied" in out.lower() or "operator" in out.lower():
                out += ("\nThe VM's user isn't allowed to control Tailscale yet. In the VM's terminal run: "
                        "sudo tailscale set --operator=$USER")
            raise RuntimeError(out[:600] or "tailscale up failed")
    return st


def down() -> dict:
    """Disconnect from the tailnet (stays signed in: Connect again needs no login)."""
    p = _run("down")
    if p.returncode: raise RuntimeError((p.stderr or p.stdout).strip()[:300])
    return status()


def logout() -> dict:
    """Sign out: the VM leaves the tailnet (remove it in the Tailscale admin console too, if you like)."""
    global _up
    if _up and _up.returncode is None: _up.terminate()
    p = _run("logout", timeout=30)
    if p.returncode: raise RuntimeError((p.stderr or p.stdout).strip()[:300])
    return status()
