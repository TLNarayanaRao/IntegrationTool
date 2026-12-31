"""A kept database session is checked within a time limit, whatever the driver offers."""
import threading
import time
import unittest
from unittest.mock import patch

from app import jdbc_pool


class Session:
    """A driver without a socket or a time limit, such as ibm_db."""
    def __init__(self, behaviour): self.behaviour, self.rolled_back = behaviour, False
    def cursor(self): return self
    def execute(self, sql): self.behaviour()
    def fetchall(self): return [(1,)]
    def rollback(self): self.rolled_back = True
    def close(self): pass


class PoolCheckTests(unittest.TestCase):
    def test_a_silent_server_does_not_block_the_next_job(self):
        released = threading.Event()
        self.addCleanup(released.set)
        with patch.object(jdbc_pool, 'PING_SECONDS', 0.2):
            started = time.monotonic()
            self.assertFalse(jdbc_pool._alive(Session(released.wait), 60))
            self.assertLess(time.monotonic() - started, 5)

    def test_a_working_and_a_closed_session(self):
        session = Session(lambda: None)
        self.assertTrue(jdbc_pool._alive(session, 60))
        self.assertTrue(session.rolled_back, 'the check leaves no transaction open')
        def closed(): raise OSError('the server closed the connection')
        self.assertFalse(jdbc_pool._alive(Session(closed), 60))

    def test_the_pool_opens_a_new_session_in_place_of_a_silent_one(self):
        released = threading.Event()
        self.addCleanup(released.set)
        pool, fresh = jdbc_pool.Pool(0, 1), Session(lambda: None)
        old, _ = pool.borrow(lambda: Session(released.wait), 1)
        pool.give_back(old, True)
        pool.idle[0] = (old, time.monotonic() - 60)
        with patch.object(jdbc_pool, 'PING_SECONDS', 0.2):
            session, reused = pool.borrow(lambda: fresh, 5)
        self.assertIs(session, fresh)
        self.assertFalse(reused)


if __name__ == '__main__':
    unittest.main()
