"""Stop custom Python code that runs in a worker thread after nobody waits for it.

Python cannot end a thread from outside. It can raise an exception in it, which
takes effect at the next Python instruction: an endless loop ends at once, a
blocking call (a socket without a timeout, ``time.sleep``) ends when it returns.
Code that catches ``BaseException`` can ignore it.
"""
from __future__ import annotations

import ctypes
import threading


class CodeStopped(BaseException):
    """Raised inside the custom code. Not an ``Exception``, so ``except Exception`` does not catch it."""


def _raise_in(thread_id: int, exception) -> None:
    ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(thread_id),
                                               None if exception is None else ctypes.py_object(exception))


class StoppableCall:
    """``call()`` runs the function; ``stop()`` from another thread ends it if it still runs.

    ``on_start`` is called in the worker thread right before the function."""

    def __init__(self, function, on_start=None):
        self._function = function
        self._on_start = on_start
        self._lock = threading.RLock()  # the exception may arrive inside _leave, which then starts again
        self._thread = None
        self._stopped = False

    def __call__(self):
        # The exception can arrive at any instruction once _thread is set, also before the function
        # starts and on the way into _leave, so everything is inside the outer try.
        try:
            try:
                with self._lock:
                    if self._stopped:
                        return None
                    self._thread = threading.get_ident()
                if self._on_start is not None:
                    self._on_start()
                return self._function()
            finally:
                self._leave()
        except CodeStopped:
            self._leave()
            return None  # nobody waits for the result

    def _leave(self):
        # The worker thread goes on to other work: an exception that was sent but
        # not raised yet must not reach it.
        while True:
            try:
                with self._lock:
                    self._thread = None
                _raise_in(threading.get_ident(), None)
                return
            except CodeStopped:
                continue

    def stop(self):
        with self._lock:
            self._stopped = True
            if self._thread is not None:
                _raise_in(self._thread, CodeStopped)
