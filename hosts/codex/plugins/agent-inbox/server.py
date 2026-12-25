#!/usr/bin/env python3
"""Agent Msg Inbox MCP server (stdio) for Codex Desktop.

Thin shim: owns stdin/stdout and per-process context, and hot-reloads inbox_impl / inbox_store when their
files change, so behaviour can be updated without restarting Codex. One process runs per Codex thread.
"""
import importlib
import json
import os
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import inbox_impl  # noqa: E402
import inbox_store  # noqa: E402
import relay_client  # noqa: E402

OUT_LOCK = threading.Lock()
IMPL_LOCK = threading.Lock()
CTX_LOCK = threading.RLock()
CTX = {'threadId': None, 'surface': None, 'elicitations': {}, 'next': 0}
_mtimes = {}


def emit(obj):
    with OUT_LOCK:
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + '\n')
        sys.stdout.flush()


def impl():
    global inbox_impl
    with IMPL_LOCK:
        changed = False
        for mod in (inbox_store, relay_client, inbox_impl):
            path = Path(mod.__file__)
            mtime = path.stat().st_mtime
            if _mtimes.get(path) not in (None, mtime):
                changed = True
            _mtimes[path] = mtime
        if changed:
            importlib.reload(inbox_store)
            importlib.reload(relay_client)
            inbox_impl = importlib.reload(inbox_impl)
            inbox_impl.record('reloaded')
        return inbox_impl


def ticker():
    while True:
        try:
            with CTX_LOCK:
                impl().tick(CTX, emit)
        except Exception:
            try:
                impl().record('tick_error')
            except Exception:
                pass
        time.sleep(2)


if __name__ == '__main__':
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8', errors='backslashreplace')
    impl().record('mcp_process_started')
    threading.Thread(target=ticker, daemon=True).start()
    for raw in sys.stdin:
        try:
            request = json.loads(raw)
        except Exception:
            continue
        try:
            with CTX_LOCK:
                response = impl().handle(request, CTX, emit)
        except Exception as error:
            response = {'jsonrpc': '2.0', 'id': request.get('id'), 'error': {'code': -32603, 'message': str(error)}} if 'method' in request and 'id' in request else None
        if response is not None:
            emit(response)
    impl().record('mcp_process_ended')
