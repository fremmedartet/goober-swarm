#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASE_IMG="$ROOT_DIR/images/base/base-ai.qcow2"
STATE_IMG="$ROOT_DIR/images/session-overlay.qcow2"
ORCH_DIR="$ROOT_DIR/orchestrator"
PID_FILE="/tmp/ai-orchestrator-vm.pid"
QMP_SOCK="/tmp/ai-orchestrator-qmp.sock"

mkdir -p "$ROOT_DIR/images" "$ORCH_DIR"

cmd_build() {
  echo "[*] Initializing and building base image with live VNC/OCR progress..."
  cd "$ROOT_DIR/packer"
  packer init ai-vm.pkr.hcl
  python3 "$ROOT_DIR/scripts/build_progress.py"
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
  qemu-system-x86_64     -name "ai-orchestrator"     -enable-kvm     -cpu host     -smp 4     -m 8192     -drive file="$STATE_IMG",format=qcow2,if=virtio     -vga virtio     -display gtk,gl=on     -netdev user,id=net0,hostfwd=tcp:127.0.0.1:2222-:22,hostfwd=tcp:127.0.0.1:5700-:5700,hostfwd=tcp:127.0.0.1:5762-:5762,hostfwd=tcp:127.0.0.1:9222-:9223     -device virtio-net-pci,netdev=net0     -virtfs local,path="$ORCH_DIR",mount_tag=orchestrator,security_model=mapped-xattr     -daemonize     -qmp unix:"$QMP_SOCK",server=on,wait=off     -pidfile "$PID_FILE"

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

# Send a QMP command over the monitor socket (no SSH / password needed).
qmp() {
  python3 - "$QMP_SOCK" "$1" <<'PY'
import json, socket, sys
s = socket.socket(socket.AF_UNIX); s.settimeout(5); s.connect(sys.argv[1])
f = s.makefile("rw")
f.readline()  # greeting
for cmd in ("qmp_capabilities", sys.argv[2]):
    f.write(json.dumps({"execute": cmd}) + "\n"); f.flush(); f.readline()
PY
}

cmd_down() {
  if [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
    local pid; pid="$(cat "$PID_FILE")"
    echo "[*] Shutting down VM gracefully (ACPI power button)..."
    if [[ -S "$QMP_SOCK" ]] && qmp system_powerdown 2>/dev/null; then :; else
      echo "[!] No QMP socket (VM started by an older vm.sh); sending SIGTERM."
      kill "$pid" 2>/dev/null || true
    fi
    for _ in {1..60}; do kill -0 "$pid" 2>/dev/null || break; sleep 1; done
    if kill -0 "$pid" 2>/dev/null; then
      echo "[!] Guest did not power off in 60s; terminating QEMU."
      kill "$pid" 2>/dev/null || true; sleep 3; kill -9 "$pid" 2>/dev/null || true
    fi
    rm -f "$PID_FILE" "$QMP_SOCK"
    echo "[+] VM stopped. All CLI logins & workspace repos saved in $STATE_IMG."
  else
    echo "[*] VM is not running."
    rm -f "$PID_FILE" "$QMP_SOCK"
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

cmd_vnc() {
  ADDR=$(grep -o "127\.0\.0\.1:[0-9]*" "$ROOT_DIR/images/build.log" 2>/dev/null | tail -n 1 || true)
  if [[ -z "$ADDR" ]]; then echo "[!] No active Packer VNC session found in images/build.log"; exit 1; fi
  echo "[*] Connecting to $ADDR..."
  vncviewer "$ADDR" >/dev/null 2>&1 &
}

case "${1:-}" in
  vnc)         cmd_vnc ;;
  build)       cmd_build ;;
  up)          cmd_up ;;
  down)        cmd_down ;;
  rebuild)     cmd_rebuild ;;
  reset-state) cmd_reset_state ;;
  clean)       cmd_clean ;;
  *)
    echo "Usage: $0 {build|up|down|rebuild|reset-state|clean|vnc}"
    exit 1
    ;;
esac
