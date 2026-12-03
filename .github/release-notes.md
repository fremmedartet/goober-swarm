**Download `GooberSwarm-x86_64.AppImage`**, make it executable and run it:

```bash
chmod +x GooberSwarm-x86_64.AppImage
./GooberSwarm-x86_64.AppImage
```

The AppImage is a small launcher (Ubuntu, Linux Mint and other Debian-based distros with KVM). On first run it:

1. installs the host tools it needs (QEMU, Packer, xorriso; asks for your password in a terminal),
2. builds the Goober Swarm VM on your machine (20-60 min, about 25 GB of disk; no VM images are downloaded from here),
3. starts the VM and opens the web app in its own window. Closing the window shuts the VM down.

After that it starts in under a minute. Your logins and workspace are kept in `~/.local/share/goober-swarm`.

Prefer the terminal? `git clone https://github.com/goober-swarm/goober-swarm && cd goober-swarm && ./vm.sh deps && ./vm.sh build && ./vm.sh up`.

Docs: https://goober-swarm.github.io/docs/ · Like it? ☕ https://buymeacoffee.com/sloev
