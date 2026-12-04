"""The Gooberverse: this swarm's identity, invites and friends; the goober-link daemon carries the messages.

The daemon (link/ in the repo, a systemd user service in the VM) holds the iroh endpoint and connects to
/ws/link. Everything it hands us is untrusted: it's from another swarm. This module decides:
  - invites: a random secret, valid for 7 days, single use; the link carries our ticket + the secret;
  - a "knock" with a valid secret becomes a friend request the user accepts or declines;
  - friends: their ID, name and colour; online state and path come from the daemon's presence pings.
State lives in ~/.config/goober/verse.json (in the VM).
"""
import asyncio, json, re, secrets, time
from pathlib import Path
from typing import Dict, Optional

from fastapi import WebSocket

STATE = Path.home() / ".config" / "goober" / "verse.json"
INVITE_DAYS = 7
SITE = "https://goober-swarm.github.io/join.html"
NAME_RE = re.compile(r"[^\w '’.!-]")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def clean_name(s: str) -> str:
    return NAME_RE.sub("", str(s or ""))[:40].strip() or "a goober swarm"


def clean_color(s: str) -> str:
    return s if isinstance(s, str) and COLOR_RE.match(s) else "#58a6ff"


class Verse:
    def __init__(self, log=None):
        self.ws: Optional[WebSocket] = None
        self.me = {"id": "", "ticket": ""}
        self.peers: Dict[str, dict] = {}          # id -> {"online", "path", "rtt_ms", "seen"}
        self._refs: Dict[str, asyncio.Future] = {}
        self.log = log or (lambda *a: None)
        try: self.s = json.loads(STATE.read_text())
        except (OSError, ValueError): self.s = {}
        self.s.setdefault("name", "my goober swarm")
        self.s.setdefault("color", "#bc8cff")
        for k in ("friends", "invites", "requests"): self.s.setdefault(k, {})

    def _save(self):
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(self.s, indent=1))
        STATE.chmod(0o600)

    # ---------- talking to the daemon ----------
    async def _send_daemon(self, msg: dict):
        if self.ws: await self.ws.send_text(json.dumps(msg))

    async def send(self, to: str, body: dict, timeout: float = 30) -> dict:
        """Send a message to a swarm (friend ID, or a ticket when joining); returns its reply."""
        return (await self.send_full(to, body, timeout)).get("reply") or {}

    async def send_full(self, to: str, body: dict, timeout: float = 30) -> dict:
        if not self.ws: raise RuntimeError("The Gooberverse link isn't running (goober-link service in the VM).")
        ref = secrets.token_hex(6)
        fut = asyncio.get_running_loop().create_future()
        self._refs[ref] = fut
        await self._send_daemon({"t": "send", "ref": ref, "to": to, "body": body})
        try: res = await asyncio.wait_for(fut, timeout)
        finally: self._refs.pop(ref, None)
        if not res.get("ok"): raise RuntimeError(res.get("error") or "not delivered")
        return res

    async def _sync_friends(self):
        await self._send_daemon({"t": "friends", "ids": list(self.s["friends"]) + list(self.s.get("joining", {}))})

    async def serve(self, ws: WebSocket):
        """The daemon's connection. One at a time; a new one replaces the old."""
        await ws.accept()
        self.ws = ws
        try:
            while True:
                try: m = json.loads(await ws.receive_text())
                except ValueError: continue
                t = m.get("t")
                if t == "hello":
                    self.me = {"id": str(m.get("id", "")), "ticket": str(m.get("ticket", ""))}
                    await self._sync_friends()
                elif t == "sent":
                    f = self._refs.get(str(m.get("ref")))
                    if f and not f.done(): f.set_result(m)
                elif t == "peer":
                    pid = str(m.get("id"))
                    if pid in self.s["friends"]:
                        self.peers[pid] = {"online": bool(m.get("online")), "path": str(m.get("path", ""))[:40],
                                           "rtt_ms": int(m.get("rtt_ms") or 0), "seen": time.time() if m.get("online") else
                                           self.peers.get(pid, {}).get("seen", 0)}
                elif t == "msg":
                    reply = await self._on_msg(str(m.get("from", "")), m.get("body") or {})
                    if m.get("ref") is not None:
                        await self._send_daemon({"t": "verdict", "ref": m["ref"], "reply": reply or {"t": "ok"}})
        except Exception:
            pass
        finally:
            if self.ws is ws: self.ws = None

    # ---------- messages from other swarms (untrusted) ----------
    async def _on_msg(self, frm: str, body: dict) -> Optional[dict]:
        if not isinstance(body, dict) or not re.fullmatch(r"[0-9a-f]{64}", frm):
            return {"t": "refused", "why": "bad message"}
        t = body.get("t")
        if t == "knock":            # someone used one of our invite links: the answer goes back to them
            inv = self.s["invites"].get(str(body.get("secret", "")))
            if frm in self.s["friends"]: return {"t": "refused", "why": "You're already connected."}
            if not inv: return {"t": "refused", "why": "That invite isn't valid (anymore). Ask for a new one."}
            if inv.get("used"): return {"t": "refused", "why": "That invite was already used. Ask for a new one."}
            if inv["expires"] < time.time(): return {"t": "refused", "why": "That invite expired. Ask for a new one."}
            if frm in self.s["requests"]: return {"t": "ok", "note": "already asked"}
            self.s["requests"][frm] = {"name": clean_name(body.get("name")), "color": clean_color(body.get("color")),
                                       "secret": body["secret"], "at": time.time()}
            self._save()
            self.log(f"🌌 {clean_name(body.get('name'))} wants to join your Gooberverse (they used one of your invites).")
            return {"t": "ok"}
        elif t == "accepted":       # they accepted our knock
            pend = self.s.get("joining", {}).pop(frm, None)
            if pend is None: return
            self.s["friends"][frm] = {"name": clean_name(body.get("name")), "color": clean_color(body.get("color")),
                                      "since": time.time()}
            self._save(); await self._sync_friends()
            self.log(f"🌌 {clean_name(body.get('name'))} accepted: you're connected.")
        elif t == "bye" and frm in self.s["friends"]:
            name = self.s["friends"].pop(frm)["name"]
            self.peers.pop(frm, None); self._save(); await self._sync_friends()
            self.log(f"🌌 {name} removed you from their Gooberverse.")
        elif t == "hi" and frm in self.s["friends"]:   # name/colour changes
            f = self.s["friends"][frm]
            f["name"], f["color"] = clean_name(body.get("name")), clean_color(body.get("color"))
            self._save()

    # ---------- what the user does ----------
    def state(self) -> dict:
        now = time.time()
        for k, inv in list(self.s["invites"].items()):
            if inv["expires"] < now: self.s["invites"].pop(k)
        return {"running": self.ws is not None, "id": self.me["id"], "name": self.s["name"], "color": self.s["color"],
                "friends": [{"id": k, **v, **self.peers.get(k, {"online": False, "path": "", "rtt_ms": 0, "seen": 0})}
                            for k, v in self.s["friends"].items()],
                "requests": [{"id": k, "name": v["name"], "color": v["color"], "at": v["at"]}
                             for k, v in self.s["requests"].items()],
                "joining": [{"id": k, **v} for k, v in self.s.get("joining", {}).items()],
                "invites": len([1 for v in self.s["invites"].values() if not v.get("used")])}

    def set_me(self, name: str, color: str):
        self.s["name"], self.s["color"] = clean_name(name), clean_color(color)
        self._save()
        for fid in self.s["friends"]:
            asyncio.create_task(self._quiet_send(fid, {"t": "hi", "name": self.s["name"], "color": self.s["color"]}))

    async def _quiet_send(self, to: str, body: dict):
        try: await self.send(to, body)
        except Exception: pass

    def invite(self) -> str:
        if not self.me["ticket"]: raise RuntimeError("The Gooberverse link isn't running yet.")
        secret = secrets.token_urlsafe(12)
        self.s["invites"][secret] = {"created": time.time(), "expires": time.time() + INVITE_DAYS * 86400}
        self._save()
        return f"{SITE}#{self.me['ticket']}.{secret}"

    async def join(self, link: str) -> str:
        m = re.search(r"(endpoint[a-z2-7]+)\.([\w-]{8,40})\s*$", link.strip())
        if not m: raise ValueError("That isn't a Gooberverse invite link.")
        ticket, secret = m.groups()
        if self.me["ticket"] and ticket == self.me["ticket"]: raise ValueError("That's your own invite link.")
        res = await self.send_full(ticket, {"t": "knock", "secret": secret, "name": self.s["name"], "color": self.s["color"]})
        reply, peer = res.get("reply") or {}, str(res.get("peer", ""))
        if reply.get("t") != "ok": raise RuntimeError(reply.get("why") or "They didn't take the request.")
        if peer in self.s["friends"]: return "You're already connected."
        # Remember who we knocked on, so only their "accepted" is believed (and the daemon lets it through).
        self.s.setdefault("joining", {})[peer] = {"at": time.time()}
        self._save(); await self._sync_friends()
        return "Request sent. You're connected as soon as they accept."

    async def decide(self, rid: str, accept: bool) -> str:
        req = self.s["requests"].pop(rid, None)
        if not req: raise ValueError("No such request.")
        if accept:
            inv = self.s["invites"].get(req["secret"])
            if inv: inv["used"] = True
            self.s["friends"][rid] = {"name": req["name"], "color": req["color"], "since": time.time()}
            self._save(); await self._sync_friends()
            await self._quiet_send(rid, {"t": "accepted", "name": self.s["name"], "color": self.s["color"]})
            return f"{req['name']} is now in your Gooberverse."
        self._save()
        return "Declined."

    async def remove(self, fid: str) -> str:
        f = self.s["friends"].pop(fid, None)
        if not f: raise ValueError("No such friend.")
        self.peers.pop(fid, None); self._save()
        await self._quiet_send(fid, {"t": "bye"})
        await self._sync_friends()
        return f"Removed {f['name']}."
