"""Packaged cross-process lock for a host's own state files."""
from contextlib import contextmanager
import errno
import os
import time

if os.name == 'nt':
    import msvcrt
    fcntl = None
else:
    import fcntl
    msvcrt = None


@contextmanager
def exclusive_lock(path, *, blocking=True, timeout=8):
    """Yield whether acquired. Nonblocking contention never waits for the sender."""
    # msvcrt permits byte-range locking beyond EOF; no initialization write is needed.
    with path.open('a+b') as file:
        file.seek(0)
        deadline = time.monotonic() + timeout
        while True:
            try:
                if fcntl is not None:
                    fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                else:
                    msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError as error:
                if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK) and getattr(error, 'winerror', None) != 33:
                    raise
                if not blocking:
                    yield False
                    return
                if time.monotonic() >= deadline:
                    raise TimeoutError('Timed out waiting for the host state lock') from error
                time.sleep(0.025)
        try:
            yield True
        finally:
            if fcntl is not None:
                fcntl.flock(file, fcntl.LOCK_UN)
            else:
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
