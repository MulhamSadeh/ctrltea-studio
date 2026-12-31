"""Offline usage accounting and T10. No real credentials or provider requests."""
import io
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from email.utils import formatdate
from urllib.error import HTTPError, URLError

import httpx
import pytest

from ctrltea import availability, engines, gemini, persistence, accounts, remote, store, usage
from ctrltea.providers import Request

PATH = "/api/studio/usage"
REQ = Request("private instructions", {"content": "private source"}, {})
TOKENS = dict(promptTokenCount=7, candidatesTokenCount=2, totalTokenCount=11)


def response(text="{}", finish="STOP", metadata=TOKENS):
    data = {"usageMetadata": metadata,
            "candidates": [{"finishReason": finish, "content": {"parts": [{"text": text}]}}]}
    result = io.BytesIO(json.dumps(data).encode())
    result.status = 200
    result.headers = {"X-RateLimit-Remaining-Requests": "7", "Authorization": "private key"}
    return result


@pytest.fixture
def sent(monkeypatch):
    calls = []
    monkeypatch.setenv("GEMINI_API_KEY", "private key")
    monkeypatch.setattr(availability, "checks", {})

    def send(req, timeout):
        calls.append(req.full_url)
        return response()

    monkeypatch.setattr(gemini.transport, "open", send)
    return calls


def configure(client, **caps):
    data = dict(provider="Gemini", model=gemini.model("author"), **caps)
    return client.put(PATH + "/limits", json=data)


def summary(client):
    return next(row for row in client.get(PATH).json()["models"]
                if row["model"] == gemini.model("author"))


def test_upgrade_calls_and_redaction(client, sent):
    with store.transaction() as db:
        db.execute("DROP TABLE api_calls")
        db.execute("DROP TABLE api_limits")
    store.init()
    store.init()
    counts = {}
    for _ in range(2):
        gemini.generate(REQ, "author", counts)
    rows = store.all_rows("SELECT * FROM api_calls")
    assert len(rows) == len(sent) == 2
    assert counts["totalTokenCount"] == 22
    assert summary(client)["minute_tokens"] == 22
    assert "private" not in json.dumps(rows)
    for row in rows:
        assert row["started_at"] <= row["finished_at"]
        assert row["task"] == "author" and row["http_status"] == 200
        assert [row[k+"_tokens"] for k in ("input", "output", "total")] == [7, 2, 11]
        assert json.loads(row["limit_headers_json"]) == {"x-ratelimit-remaining-requests": "7"}


@pytest.mark.parametrize("cap", ["rpm", "daily_tokens", "daily_requests"])
def test_probes_never_consume_caps_even_with_usage_metadata(client, sent, monkeypatch, cap):
    model = gemini.model("author")
    assert configure(client, **{cap: 1}).is_success
    checks = []

    def probe(*args, **kwargs):
        checks.append(1)
        return httpx.Response(200, json={"name":"models/"+model,
            "supportedGenerationMethods":["generateContent"], "usageMetadata":TOKENS})

    monkeypatch.setattr(httpx, "get", probe)
    engines.check("author")
    assert store.one("SELECT total_tokens FROM api_calls WHERE kind='probe'")["total_tokens"] == 11
    assert summary(client)["today"] == 0
    gemini.generate(REQ, "author")
    engines.check("author")
    row = summary(client)
    assert row["minute"] == row["today"] == 1 and row["probes"] == 2
    assert row["tokens"] == row["minute_tokens"] == 11
    with pytest.raises(availability.ServiceError) as err:
        gemini.generate(REQ, "author")
    assert err.value.code == "local_cap" and len(sent) == 1 and len(checks) == 2


def test_reservations_atomic_and_expiry(client, sent):
    assert configure(client, rpm=0).status_code == 422
    assert configure(client, rpm=1).is_success
    barrier = threading.Barrier(2)

    def send(_):
        barrier.wait()
        try:
            return gemini.generate(REQ, "author")
        except availability.ServiceError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(send, [0,1])) == ["local_cap", "{}"]
    assert len(sent) == 1
    with store.transaction() as db:
        db.execute("UPDATE api_calls SET started_at=started_at-61")
    gemini.generate(REQ, "author")
    assert summary(client)["minute"] == 1 and len(sent) == 2
    configure(client)
    gemini.generate(REQ, "author")
    assert len(sent) == 3


@pytest.mark.parametrize("status,body,code", [
    (400, b"API_KEY_INVALID", "authentication"), (429,b"perDay", "quota"),
    (403,b"billing", "billing"), (404,b"", "not_listed"),
    (503,b"", "temporary"), (429,b"", "rate_limit")])
def test_t10_http_categories_and_cooldown(client, sent, monkeypatch, status, body, code):
    def send(*args, **kwargs):
        sent.append(1)
        raise HTTPError("https://example.invalid", status, "", {"Retry-After":"120",
            "X-RateLimit-Limit":"3", "Cookie":"private"}, io.BytesIO(body))

    monkeypatch.setattr(gemini.transport, "open", send)
    with pytest.raises(availability.ServiceError) as err:
        gemini.generate(REQ, "author")
    assert err.value.code == code and any("ء" <= c <= "ي" for c in str(err.value))
    row = store.one("SELECT * FROM api_calls")
    assert row["http_status"] == status and row["error_code"] == code
    assert row["total_tokens"] is None and summary(client)["unknown"] == 1
    assert "private" not in row["limit_headers_json"]
    assert engines.status("author")["fallback"]
    if code == "rate_limit":
        assert summary(client)["cooldown"] == row["finished_at"] + 120
        with pytest.raises(availability.ServiceError):
            gemini.generate(REQ, "author")
    assert len(sent) == 1


@pytest.mark.parametrize("failure,code", [
    (URLError(TimeoutError()), "timeout"), (URLError("test"), "network"),
    (b"{", "malformed"), (b"", "empty"), (b"{}", "empty"),
    (response(" ", "STOP"), "empty"), (response("{}", "SAFETY"), "blocked"),
    (response("{}", "MAX_TOKENS"), "truncated")])
def test_t10_bad_responses(client, sent, monkeypatch, failure, code):
    def send(*args, **kw):
        sent.append(1)
        if isinstance(failure, Exception):
            raise failure
        return io.BytesIO(failure) if isinstance(failure, bytes) else failure

    monkeypatch.setattr(gemini.transport, "open", send)
    with pytest.raises(availability.ServiceError) as err:
        gemini.generate(REQ, "author")
    assert err.value.code == code and len(sent) == 1
    assert store.one("SELECT * FROM api_calls")["error_code"] == code
    assert any("ء" <= c <= "ي" for c in str(err.value))


def test_t10_missing_tools_and_manual_path(client, monkeypatch):
    monkeypatch.setenv("COHERE_API_KEY", "test")
    monkeypatch.setattr(engines, "ffmpeg", lambda: None)
    cfg = engines.status("asr")
    assert not cfg["ready"] and "FFmpeg" in cfg["reason"] and "يدوياً" in cfg["fallback"]
    assert not store.all_rows("SELECT * FROM api_calls")


def test_cohere_each_attempt_independent(client, monkeypatch):
    responses = iter([httpx.Response(503), httpx.Response(200,json={
        "text":"نص", "usage":{"input_tokens":3, "output_tokens":1, "total_tokens":4}})])
    monkeypatch.setattr(httpx, "post", lambda *a, **k: next(responses))
    monkeypatch.setattr(remote, "throttle", lambda report: None)
    monkeypatch.setattr(remote, "time", type("FakeTime", (), {"sleep": lambda s: None}))
    assert remote.transcribe_chunk(b"test", lambda label:None)["text"] == "نص"
    a, b = store.all_rows("SELECT * FROM api_calls ORDER BY id")
    assert a["error_code"] == "temporary" and a["http_status"] == 503
    assert b["total_tokens"] == 4 and b["http_status"] == 200


def test_no_fabricated_reset():
    assert usage.retry_at({"retry-after":formatdate(1700000100, usegmt=True)}, 1700000000) == 1700000100
    assert usage.retry_at({"retry-after":"unknown"}, 1700000000) is None


@pytest.mark.parametrize("pg", [True,False])
def test_non_personal_guard(monkeypatch, pg):
    monkeypatch.setattr(persistence, "backend", lambda:"postgres" if pg else "sqlite")
    monkeypatch.setattr(accounts, "enabled", lambda:not pg)
    monkeypatch.setattr(store, "transaction", lambda:pytest.fail("SQLite ledger access"))
    with usage.call("Gemini","m","author"):
        assert not usage.enabled()


def test_multipart_cap_preserves_prefix_and_resume_counts_only_missing(client, sent, monkeypatch):
    from test_author_checkpoints import setup, start, wait, resume

    original = engines.agent
    state = setup(client, monkeypatch)
    monkeypatch.setattr(engines, "agent", original)

    def send(request, timeout):
        data = json.loads(request.data)
        context = json.loads(data["contents"][0]["parts"][0]["text"])
        manifest = context["manifest"]
        page = manifest["sources"][0]["pages"][0]["page"]
        sent.append(page)
        block = dict(id="b", kind="note", text="النص",
                     refs=[dict(source_id=state.sid, page=page, quote=f"شاهد {page}")])
        return response(json.dumps(dict(run_id=manifest["run_id"], sections=[
            dict(id="s", title=str(page), blocks=[block])])))

    before = store.lecture(state.lid)
    monkeypatch.setattr(gemini.transport, "open", send)
    assert configure(client, daily_requests=1).is_success
    job = start(client, state)
    failed = wait(client, job)
    assert failed["error_code"] == "local_cap" and failed["plan"]["saved"] == 1
    assert sent == [1] and summary(client)["today"] == 1
    assert configure(client, daily_requests=3).is_success
    assert sent == [1]
    assert resume(client, job, failed["plan"]).is_success
    assert wait(client, job)["status"] == "done"
    assert sent == [1, 2, 3] and summary(client)["tokens"] == 33
    assert store.lecture(state.lid) == before
