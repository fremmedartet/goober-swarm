#!/usr/bin/env python3
import stat
from pathlib import Path

BASE_DIR = Path("/home/nihil/dev/ai")

BUILD_PROGRESS_PY = '''#!/usr/bin/env python3
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

LOG_FILE = Path("/home/nihil/dev/ai/images/build.log")

STAGES = [
    (5, "Booting QEMU & waiting for GRUB"),
    (12, "Typing autoinstall boot command"),
    (20, "Subiquity installer initializing"),
    (30, "Partitioning virtual disk (curtin block-meta)"),
    (45, "Extracting Ubuntu Server rootfs (curtin extract)"),
    (60, "Configuring system & installing kernel"),
    (70, "Rebooting VM & waiting for SSH"),
    (75, "SSH connected — starting provision.sh"),
    (82, "Installing XFCE desktop & GitHub CLI"),
    (88, "Installing Node.js 22 & Python MCP/FastAPI"),
    (95, "Installing free AI CLIs (gemini, qwen, kimi, codex, opencode)"),
    (99, "Enabling systemd service & compacting image"),
    (100, "Build complete!"),
]


class BuildTracker:
    def __init__(self):
        self.pct = 2
        self.label = "Initializing Packer & verifying ISO..."
        self.vnc_port = None
        self.stop_event = threading.Event()
        self.lock = threading.Lock()

    def advance(self, new_pct: int, new_label: str):
        with self.lock:
            if new_pct > self.pct:
                self.pct = new_pct
                self.label = new_label

    def render(self):
        with self.lock:
            pct = self.pct
            label = self.label
        width = 32
        filled = int(width * pct / 100)
        bar = "█" * filled + "░" * (width - filled)
        sys.stdout.write(f"\\r\\033[K[{bar}] {pct:3d}% | {label}")
        sys.stdout.flush()


def vnc_ocr_worker(tracker: BuildTracker):
    has_tools = shutil.which("vncsnapshot") and shutil.which("tesseract")
    if not has_tools:
        return

    with tempfile.TemporaryDirectory() as tmpdir:
        snap_path = os.path.join(tmpdir, "screen.jpg")
        while not tracker.stop_event.is_set():
            port = tracker.vnc_port
            if port and tracker.pct < 72:
                try:
                    subprocess.run(
                        ["vncsnapshot", "-quiet", f"127.0.0.1:{port - 5900}", snap_path],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=4,
                    )
                    if os.path.exists(snap_path):
                        res = subprocess.run(
                            ["tesseract", snap_path, "stdout", "--psm", "6"],
                            capture_output=True,
                            text=True,
                            timeout=5,
                        )
                        txt = res.stdout.lower()
                        if "installing-kernel" in txt or "installing kernel" in txt:
                            tracker.advance(62, "Installing Linux kernel inside VM")
                        elif "curtin-hooks" in txt or "configuring installed" in txt:
                            tracker.advance(55, "Running post-install curtin hooks")
                        elif "curtin extract" in txt or "acquiring and extracting" in txt:
                            tracker.advance(45, "Extracting Ubuntu Server image (curtin extract)")
                        elif "block-meta" in txt or "configuring disk" in txt:
                            tracker.advance(30, "Partitioning & formatting disk (block-meta)")
                        elif "subiquity" in txt:
                            tracker.advance(20, "Subiquity automated installer running")
                except Exception:
                    pass
            time.sleep(2.5)


def main():
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    tracker = BuildTracker()

    ocr_thread = threading.Thread(target=vnc_ocr_worker, args=(tracker,), daemon=True)
    ocr_thread.start()

    def ticker():
        while not tracker.stop_event.is_set():
            tracker.render()
            time.sleep(0.5)

    ui_thread = threading.Thread(target=ticker, daemon=True)
    ui_thread.start()

    with LOG_FILE.open("w", encoding="utf-8") as log_fp:
        proc = subprocess.Popen(
            ["packer", "build", "-force", "ai-vm.pkr.hcl"],
            cwd="/home/nihil/dev/ai/packer",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )

        for line in proc.stdout:
            log_fp.write(line)
            log_fp.flush()
            low = line.lower()

            m = re.search(r"vnc://127\\.0\\.0\\.1:(\\d+)", line)
            if m:
                tracker.vnc_port = int(m.group(1))
                tracker.advance(8, f"VM booted (VNC :{tracker.vnc_port})")

            if "typing the boot commands" in low:
                tracker.advance(12, "Sending autoinstall kernel command")
            elif "waiting for ssh" in low:
                tracker.advance(18, "OS installing (monitoring VNC framebuffer...)")
            elif "connected to ssh" in low:
                tracker.advance(75, "SSH connected — running provision.sh")
            elif "githubcli-archive-keyring" in low or "install -y gh" in low:
                tracker.advance(82, "Installing XFCE desktop & GitHub CLI")
            elif "nodesource" in low or "install -y nodejs" in low:
                tracker.advance(88, "Installing Node.js 22 & Python FastAPI/MCP")
            elif "@google/gemini-cli" in low or "opencode-ai" in low or "kimi-cli" in low:
                tracker.advance(95, "Installing free AI CLIs (gemini, qwen, kimi, codex, opencode)")
            elif "enable ai-orchestrator.service" in low:
                tracker.advance(99, "Enabling systemd orchestrator & cleaning up")
            elif "builds finished" in low:
                tracker.advance(100, "Build complete! Image saved to images/base/base-ai.qcow2")

        code = proc.wait()

    tracker.stop_event.set()
    tracker.render()
    print()
    if code != 0:
        print(f"[!] Packer build failed (exit {code}). Check {LOG_FILE} for details.")
        sys.exit(code)


if __name__ == "__main__":
    main()
'''


def main():
    prog_path = BASE_DIR / "scripts/build_progress.py"
    prog_path.write_text(BUILD_PROGRESS_PY, encoding="utf-8")
    prog_path.chmod(prog_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    vm_sh = BASE_DIR / "vm.sh"
    txt = vm_sh.read_text(encoding="utf-8")
    old_block = """cmd_build() {
  echo "[*] Initializing and building base image with Packer..."
  cd "$ROOT_DIR/packer"
  packer init ai-vm.pkr.hcl
  packer build -force ai-vm.pkr.hcl
  echo "[+] Base image ready at $BASE_IMG"
}"""
    new_block = """cmd_build() {
  echo "[*] Initializing and building base image with live VNC/OCR progress..."
  cd "$ROOT_DIR/packer"
  packer init ai-vm.pkr.hcl
  python3 "$ROOT_DIR/scripts/build_progress.py"
  echo "[+] Base image ready at $BASE_IMG"
}"""
    if old_block in txt:
        vm_sh.write_text(txt.replace(old_block, new_block), encoding="utf-8")
        print("[+] Updated vm.sh and created scripts/build_progress.py!")
    else:
        print("[+] Created scripts/build_progress.py (check vm.sh manually if customized).")


if __name__ == "__main__":
    main()
