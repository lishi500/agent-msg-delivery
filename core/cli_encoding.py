"""Explicit UTF-8 at CLI and stdio boundaries; importing a library changes nothing."""
import sys


def utf8_stdio(*, stdin=False):
    """Keep pipes and redirected terminal output independent of system code pages."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='backslashreplace')
        except (AttributeError, ValueError, OSError):
            pass  # e.g. an embedding application replaced this stream
    if stdin:
        try:
            sys.stdin.reconfigure(encoding='utf-8', errors='strict')
        except (AttributeError, ValueError, OSError):
            pass
