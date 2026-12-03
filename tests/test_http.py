import urllib.error
import urllib.request

from options_model import http


def test_network_error_retries_then_returns_status_0(monkeypatch):
    calls = []

    def boom(req, timeout):
        calls.append(1)
        raise urllib.error.URLError(TimeoutError("timed out"))

    monkeypatch.setattr(urllib.request, "urlopen", boom)
    monkeypatch.setattr(http.time, "sleep", lambda s: None)
    raw = http.get_json("thetadata", "http://127.0.0.1:1", "/x", {"a": 1}, {})
    assert len(calls) == 3
    assert raw.http_status == 0
    assert "network" in raw.body["error"]


def test_timeout_error_retried(monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda req, timeout: (_ for _ in ()).throw(TimeoutError("read timed out")))
    monkeypatch.setattr(http.time, "sleep", lambda s: None)
    assert http.get_json("s", "http://x", "/p", {}, {}).http_status == 0
