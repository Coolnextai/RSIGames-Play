"""Exclusive advisory file locks that work on POSIX and Windows."""
from contextlib import contextmanager
import os
import time

if os.name == "nt":
    import msvcrt

    def _try_lock(file):
        # msvcrt locks a byte range from the current position; byte 0 may lie beyond the end of an empty file.
        file.seek(0)
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def _unlock(file):
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)

    def _lock(file, blocking):
        while not _try_lock(file):
            if not blocking:
                raise BlockingIOError(f"{file.name} is locked by another process")
            time.sleep(.01)
else:
    import fcntl

    def _lock(file, blocking):
        fcntl.flock(file, fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(file):
        fcntl.flock(file, fcntl.LOCK_UN)


@contextmanager
def exclusive_lock(path, blocking=True):
    """Hold an exclusive lock on path for the block.

    With blocking=False, raise BlockingIOError at once if another process holds the lock.
    """
    with open(path, "a+b") as file:
        _lock(file, blocking)
        try:
            yield file
        finally:
            _unlock(file)
