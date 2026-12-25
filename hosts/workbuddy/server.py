#!/usr/bin/env python3
"""Compatibility entry for existing WorkBuddy Agent Msg Delivery installations."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pull_mcp.server import main  # noqa: E402


if __name__ == '__main__':
    raise SystemExit(main(default_host='workbuddy'))
