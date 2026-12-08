"""Explicit local operator command for initializing and displaying the service credential.

Run from the orchestrator directory: python3 auth_cli.py show-token
The bearer token is never emitted by application startup or to non-interactive output.
"""
import argparse
import os
import sys
from pathlib import Path

from auth_core import format_bearer_token, load_or_create_secret


def credential_path():
    configured = os.environ.get("GOOBER_AUTH_FILE", "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".config" / "goober" / "auth.json"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Manage the local Goober Swarm service credential.")
    parser.add_argument("command", choices=("show-token",))
    args = parser.parse_args(argv)
    if args.command == "show-token":
        if not sys.stdout.isatty():
            parser.error("show-token requires an interactive terminal; refusing to print a credential to a pipe or log")
        secret = load_or_create_secret(credential_path())
        print("Goober Swarm bearer token (store securely; shown only on this explicit command):")
        print(format_bearer_token(secret))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
