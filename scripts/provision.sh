#!/usr/bin/env bash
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
