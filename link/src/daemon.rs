//! The Gooberverse daemon: a dumb, careful pipe between this swarm's orchestrator and other swarms.
//!
//! It runs in the VM as a locked-down service and keeps ONE outbound websocket to the orchestrator, which owns all
//! state and decisions (who is a friend, which invites are valid, what is lent). The daemon:
//!   - answers iroh connections on ALPN goober/verse/1, but only forwards messages from friends, plus "knock"
//!     messages (someone using an invite link; the orchestrator checks the invite's secret), rate-limited.
//!     The orchestrator's answer to each forwarded message goes back to the sender as the reply;
//!   - sends messages the orchestrator asks it to send (to a friend's ID, or to an invite ticket when joining);
//!   - pings every friend every 30s and reports online / direct-or-relay / round trip.
//!   - joins the public plaza when the orchestrator says so (plaza.rs: signed messages over iroh-gossip).
//! It never runs anything it receives. Messages are JSON, one per bi-directional QUIC stream, at most 256 KiB.
//!
//! Websocket protocol (JSON text frames):
//!   daemon -> orchestrator: {"t":"hello","id","ticket"} | {"t":"msg","from","body"} | {"t":"peer","id","online","path"}
//!                           | {"t":"sent","ref","ok","reply","peer","error"?}
//!                           | {"t":"plaza_state","on","neighbors"} | {"t":"plaza_msg","from","ts","body"} | {"t":"plaza_sent","ref","ok"}
//!   orchestrator -> daemon: {"t":"friends","ids":[...]} (friends, plus swarms we asked to join)
//!                           | {"t":"verdict","ref","reply"} (answer to a knock; the daemon passes it back) | {"t":"send","ref","to": ID or ticket,"body"}
//!                           | {"t":"plaza","on"} | {"t":"plaza_say","ref","body"}
use std::{
    collections::{HashMap, HashSet},
    str::FromStr,
    sync::Arc,
    time::{Duration, Instant},
};

use anyhow::{anyhow, Result};
use futures_util::{SinkExt, StreamExt};
use iroh::{
    endpoint::{presets, Connection},
    protocol::{AcceptError, ProtocolHandler, Router},
    Endpoint, EndpointAddr, EndpointId, SecretKey,
};
use iroh_tickets::endpoint::EndpointTicket;
use serde_json::{json, Value};
use tokio::sync::{mpsc, oneshot, Mutex};
use tokio_tungstenite::tungstenite::Message as WsMsg;

use crate::{path_of, plaza::Plaza, VERSE_ALPN};

const MAX_MSG: usize = 256 * 1024;
const PING_EVERY: Duration = Duration::from_secs(30);
const KNOCKS_PER_MIN: usize = 10;

struct Shared {
    ep: Endpoint,
    friends: Mutex<HashSet<EndpointId>>,
    conns: Mutex<HashMap<EndpointId, Connection>>,
    to_orch: mpsc::UnboundedSender<String>,
    knocks: Mutex<Vec<Instant>>,
    verdicts: Mutex<HashMap<u64, oneshot::Sender<Value>>>,   // knocks waiting for the orchestrator's answer
    next_ref: std::sync::atomic::AtomicU64,
    plaza: Arc<Plaza>,
}

impl Shared {
    fn tell(&self, v: Value) { let _ = self.to_orch.send(v.to_string()); }

    /// A live connection to `addr`'s endpoint, reusing an open one.
    async fn conn(&self, addr: EndpointAddr) -> Result<Connection> {
        let id = addr.id;
        if let Some(c) = self.conns.lock().await.get(&id) {
            if c.close_reason().is_none() { return Ok(c.clone()); }
        }
        let c = tokio::time::timeout(Duration::from_secs(20), self.ep.connect(addr, VERSE_ALPN)).await
            .map_err(|_| anyhow!("timed out connecting"))?
            .map_err(|e| anyhow!("connect: {e}"))?;
        self.conns.lock().await.insert(id, c.clone());
        Ok(c)
    }

    /// Send one JSON message and wait for the peer's JSON reply.
    async fn request(&self, addr: EndpointAddr, body: &Value) -> Result<Value> {
        let c = self.conn(addr).await?;
        let (mut send, mut recv) = c.open_bi().await?;
        send.write_all(body.to_string().as_bytes()).await?;
        send.finish()?;
        let reply = tokio::time::timeout(Duration::from_secs(20), recv.read_to_end(MAX_MSG)).await
            .map_err(|_| anyhow!("no reply"))??;
        Ok(serde_json::from_slice(&reply).unwrap_or(json!({})))
    }

    /// Hand a message to the orchestrator and wait for its answer (a refusal if it stays silent).
    async fn ask_orch(&self, from: &EndpointId, body: Value) -> Value {
        let r = self.next_ref.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        let (tx, rx) = oneshot::channel();
        self.verdicts.lock().await.insert(r, tx);
        self.tell(json!({"t": "msg", "from": from.to_string(), "body": body, "ref": r}));
        let v = tokio::time::timeout(Duration::from_secs(10), rx).await;
        self.verdicts.lock().await.remove(&r);
        v.ok().and_then(|x| x.ok()).unwrap_or(json!({"t": "refused", "why": "the swarm didn't answer"}))
    }

    async fn knock_allowed(&self) -> bool {
        let mut k = self.knocks.lock().await;
        k.retain(|t| t.elapsed() < Duration::from_secs(60));
        if k.len() >= KNOCKS_PER_MIN { return false; }
        k.push(Instant::now());
        true
    }
}

#[derive(Clone)]
struct Verse(Arc<Shared>);

impl std::fmt::Debug for Verse {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result { f.write_str("Verse") }
}

impl ProtocolHandler for Verse {
    async fn accept(&self, conn: Connection) -> Result<(), AcceptError> {
        let s = &self.0;
        let from = conn.remote_id();
        loop {
            let Ok((mut send, mut recv)) = conn.accept_bi().await else { break };
            let Ok(raw) = recv.read_to_end(MAX_MSG).await else { break };
            let body: Value = serde_json::from_slice(&raw).unwrap_or(json!(null));
            let kind = body.get("t").and_then(|v| v.as_str()).unwrap_or("").to_string();
            let friend = s.friends.lock().await.contains(&from);
            let reply = if kind == "ping" {
                json!({"t": "pong"})                       // presence: answered here, never forwarded
            } else if kind == "knock" && !friend {
                if s.knock_allowed().await { s.ask_orch(&from, body).await }
                else { json!({"t": "refused", "why": "too many requests; try again in a minute"}) }
            } else if friend {
                s.ask_orch(&from, body).await
            } else {
                json!({"t": "refused", "why": "not a friend of this swarm"})
            };
            if send.write_all(reply.to_string().as_bytes()).await.is_err() || send.finish().is_err() { break; }
            if !friend && kind != "knock" && kind != "ping" { break; }
        }
        Ok(())
    }
}

fn parse_target(to: &str) -> Result<EndpointAddr> {
    if let Ok(id) = EndpointId::from_str(to) { return Ok(id.into()); }
    Ok(EndpointTicket::from_str(to).map_err(|e| anyhow!("not an ID or ticket: {e}"))?.into())
}

async fn handle_orch(s: Arc<Shared>, text: String) {
    let Ok(v) = serde_json::from_str::<Value>(&text) else { return };
    match v.get("t").and_then(|t| t.as_str()) {
        Some("friends") => {
            let ids: HashSet<EndpointId> = v.get("ids").and_then(|a| a.as_array()).into_iter().flatten()
                .filter_map(|x| x.as_str().and_then(|x| EndpointId::from_str(x).ok())).collect();
            let mut conns = s.conns.lock().await;
            conns.retain(|id, c| { let keep = ids.contains(id); if !keep { c.close(0u32.into(), b"unfriended"); } keep });
            *s.friends.lock().await = ids;
        }
        Some("verdict") => {
            if let Some(r) = v.get("ref").and_then(|r| r.as_u64()) {
                if let Some(tx) = s.verdicts.lock().await.remove(&r) {
                    let _ = tx.send(v.get("reply").cloned().unwrap_or(json!({"t": "refused"})));
                }
            }
        }
        Some("plaza") => {
            let on = v.get("on").and_then(|x| x.as_bool()).unwrap_or(false);
            let p = s.plaza.clone();
            tokio::spawn(async move { p.set(on).await });
        }
        Some("plaza_say") => {
            let r = v.get("ref").cloned().unwrap_or(json!(null));
            let body = v.get("body").cloned().unwrap_or(json!({}));
            tokio::spawn(async move {
                match s.plaza.say(body).await {
                    Ok(()) => s.tell(json!({"t": "plaza_sent", "ref": r, "ok": true})),
                    Err(e) => s.tell(json!({"t": "plaza_sent", "ref": r, "ok": false, "error": e.to_string()})),
                }
            });
        }
        Some("send") => {
            let r = v.get("ref").cloned().unwrap_or(json!(null));
            let to = v.get("to").and_then(|x| x.as_str()).unwrap_or("").to_string();
            let body = v.get("body").cloned().unwrap_or(json!({}));
            tokio::spawn(async move {
                let addr = parse_target(&to);
                let peer = addr.as_ref().map(|a| a.id.to_string()).unwrap_or_default();
                let res = match addr { Ok(a) => s.request(a, &body).await, Err(e) => Err(e) };
                match res {
                    Ok(reply) => s.tell(json!({"t": "sent", "ref": r, "ok": true, "reply": reply, "peer": peer})),
                    Err(e) => s.tell(json!({"t": "sent", "ref": r, "ok": false, "error": e.to_string()})),
                }
            });
        }
        _ => {}
    }
}

/// Ping every friend; report who is online and how we reach them.
async fn presence(s: Arc<Shared>) {
    loop {
        let ids: Vec<EndpointId> = s.friends.lock().await.iter().cloned().collect();
        for id in ids {
            let s = s.clone();
            tokio::spawn(async move {
                let t = Instant::now();
                let ok = s.request(id.into(), &json!({"t": "ping"})).await.is_ok();
                let path = if ok { s.conns.lock().await.get(&id).map(path_of).unwrap_or_default() } else { String::new() };
                if !ok { s.conns.lock().await.remove(&id); }
                s.tell(json!({"t": "peer", "id": id.to_string(), "online": ok, "path": path,
                              "rtt_ms": if ok { t.elapsed().as_millis() as u64 } else { 0 }}));
            });
        }
        tokio::time::sleep(PING_EVERY).await;
    }
}

pub async fn run(key: SecretKey, url: String) -> Result<()> {
    let ep = Endpoint::builder(presets::N0).secret_key(key.clone())
        .alpns(vec![VERSE_ALPN.to_vec(), iroh_gossip::ALPN.to_vec()]).bind().await
        .map_err(|e| anyhow!("bind: {e}"))?;
    let _ = tokio::time::timeout(Duration::from_secs(15), ep.online()).await;
    let (tx, mut rx) = mpsc::unbounded_channel::<String>();
    let gossip = iroh_gossip::Gossip::builder().spawn(ep.clone());
    let ptx = tx.clone();
    let plaza = Arc::new(Plaza::new(gossip.clone(), key, Arc::new(move |v: Value| { let _ = ptx.send(v.to_string()); })));
    let s = Arc::new(Shared { ep: ep.clone(), friends: Mutex::new(HashSet::new()), conns: Mutex::new(HashMap::new()),
                              to_orch: tx, knocks: Mutex::new(Vec::new()), verdicts: Mutex::new(HashMap::new()),
                              next_ref: std::sync::atomic::AtomicU64::new(1), plaza });
    let _router = Router::builder(ep.clone()).accept(VERSE_ALPN, Verse(s.clone()))
        .accept(iroh_gossip::ALPN, gossip.clone()).spawn();
    tokio::spawn(presence(s.clone()));
    eprintln!("gooberverse: id {}", ep.id());

    // Keep the orchestrator connection up (it restarts on every code change): reconnect every 3s.
    loop {
        match tokio_tungstenite::connect_async(url.as_str()).await {
            Ok((ws, _)) => {
                eprintln!("gooberverse: connected to the orchestrator");
                let (mut wtx, mut wrx) = ws.split();
                let hello = json!({"t": "hello", "id": ep.id().to_string(), "ticket": EndpointTicket::new(ep.addr()).to_string()});
                if wtx.send(WsMsg::text(hello.to_string())).await.is_err() { continue; }
                loop {
                    tokio::select! {
                        out = rx.recv() => match out {
                            Some(t) => if wtx.send(WsMsg::text(t)).await.is_err() { break },
                            None => return Ok(()),
                        },
                        inc = wrx.next() => match inc {
                            Some(Ok(WsMsg::Text(t))) => handle_orch(s.clone(), t.to_string()).await,
                            Some(Ok(WsMsg::Ping(_))) | Some(Ok(WsMsg::Pong(_))) => {}
                            _ => break,
                        },
                    }
                }
                eprintln!("gooberverse: orchestrator connection lost; retrying");
            }
            Err(_) => {}
        }
        tokio::time::sleep(Duration::from_secs(3)).await;
    }
}
