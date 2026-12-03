import psycopg
import pytest

from options_model.store import RetryingStore


class FakeConn:
    def close(self):
        pass


class FakeStore:
    made = 0

    def __init__(self):
        FakeStore.made += 1
        self.conn = FakeConn()
        self.n = FakeStore.made

    def closes_upto(self, ticker, day):
        if self.n == 1:
            raise psycopg.OperationalError("server closed the connection unexpectedly")
        return [(day, 1.0)]

    def save_backtest(self, *a):
        raise psycopg.OperationalError("dropped")


def test_reads_reconnect_and_retry():
    FakeStore.made = 0
    s = RetryingStore(FakeStore, retries=3, wait_s=0)
    assert s.closes_upto("SPY", "d") == [("d", 1.0)]
    assert FakeStore.made == 2


def test_writes_are_not_retried():
    FakeStore.made = 0
    s = RetryingStore(FakeStore, retries=3, wait_s=0)
    with pytest.raises(psycopg.OperationalError):
        s.save_backtest()
    assert FakeStore.made == 1
