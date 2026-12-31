"""Offline checks with fake credentials and mocked transports. FFmpeg runs locally."""

import io
import json
import wave
from collections import deque
from pathlib import Path

import httpx
import pytest
import gradio_client
from ctrltea import engines, audio, remote, sources, gemini
from ctrltea.runtime import tool_environment


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for name in ("GEMINI_API_KEY", "COHERE_API_KEY", "HF_TOKEN"):
        monkeypatch.setenv(name, "test-credential")
    monkeypatch.setattr(engines, "_connections", {})
    monkeypatch.setattr(engines, "_inference", {})
    monkeypatch.setattr(remote, "_calls", deque())

    def blocked(*a, **kw):
        pytest.fail("Unexpected network request")

    monkeypatch.setattr(remote.httpx, "request", blocked)
    monkeypatch.setattr(remote.httpx, "post", blocked)
    monkeypatch.setattr(gemini.transport, "open", blocked)


def test_connection_only(client, monkeypatch):
    def request(method, url, **kw):
        assert method == "POST" and url == "https://api.cohere.com/v1/check-api-key"
        return httpx.Response(200, json={"valid": True})

    monkeypatch.setattr(remote.httpx, "request", request)
    result = client.post("/api/studio/providers/asr/test").json()
    assert "قبلت" in result["connection"] and "لم يُختبر" in result["inference"]
    assert "test-credential" not in client.get("/api/studio/providers").text
    assert not set(tool_environment()).intersection(
        {"COHERE_API_KEY", "GEMINI_API_KEY", "HF_TOKEN"}
    )
    monkeypatch.setenv("CTRLTEA_ASR_MAX_BYTES", "99000000")
    monkeypatch.setenv("CTRLTEA_ASR_CHUNK_SECONDS", "3600")
    assert audio.chunk_seconds("Cohere") * 32000 + 44 <= remote.MAX_WAV < 25_000_000


def test_audio_assembly_retry_and_no_silent_fallback(client, lecture, monkeypatch):
    monkeypatch.setenv("CTRLTEA_ASR_CHUNK_SECONDS", "1")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setparams((2, 2, 8000, 0, "NONE", ""))
        w.writeframes(b"\x01\x00" * 24000)
    sid = sources.register(lecture[1]["id"], "voice.wav", buf.getvalue())["id"]
    requests = []

    def post(url, **kw):
        assert (
            url == remote.COHERE_URL
            and kw["headers"]["Authorization"] == "Bearer test-credential"
        )
        assert kw["data"] == dict(
            model="cohere-transcribe-2.0",
            language="ar",
            response_format="verbose_json",
            **{"timestamp_granularities[]": "word"},
        )
        wav = kw["files"]["file"][1]
        with wave.open(io.BytesIO(wav)) as w:
            assert w.getnchannels() == 1 and w.getframerate() == 16000
        assert audio.progress(sid)["total"] == 2
        requests.append(wav)
        if len(requests) == 1:
            return httpx.Response(429, headers={"Retry-After": "1"})
        if len(requests) > 3:
            return httpx.Response(401, text="test-credential")
        text = "الأول" if len(requests) == 2 else "الثاني"
        return httpx.Response(
            200,
            json={"text": text, "words": [{"start": 0.1, "end": 0.3, "word": text}]},
        )

    monkeypatch.setattr(remote.httpx, "post", post)
    url = f"/api/studio/pages/{sid}/1"
    send = lambda **kw: client.post(url, json={"task": "asr", **kw})
    assert send().status_code == 422 and not requests
    res = send(consent=True)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["text"] == "[0s] الأول\n[1s] الثاني" and requests[0] == requests[1]
    assert data["chunks"][1]["segments"][0]["start"] == 1.1 and not audio.progress(sid)
    err = send(consent=True)
    assert (
        err.status_code == 422
        and "401" in err.text
        and "test-credential" not in err.text
    )
    assert len(requests) == 4


def test_space_guard_and_result_selection(monkeypatch):
    assert not engines.status("handwritten")["ready"]
    cfg = engines.status("printed")
    host = "https://example.hf.space"
    info = dict(
        id=cfg["space"],
        host=host,
        sdk="gradio",
        models=["other"],
        runtime={"stage": "RUNNING"},
    )
    schema = {
        "named_endpoints": {
            "/parse_document": {
                "parameters": [{"component": "Image"}, {"component": "Slider"}],
                "returns": [{"component": "Markdown"}, {"component": "Code"}],
            }
        }
    }
    monkeypatch.setattr(
        remote, "metadata", lambda url, *a: schema if url.startswith(host) else info
    )
    with pytest.raises(ValueError, match="النموذج"):
        remote.vision(cfg, b"mock")
    info["models"] = [cfg["model"]]

    class Client:
        def __init__(self, url, **kw):
            assert url == host and kw["download_files"] is False

        def submit(self, file, tokens, api_name):
            assert (
                api_name == "/parse_document"
                and tokens == 2048
                and Path(file["path"]).read_bytes() == b"mock"
            )
            return self

        def result(self, timeout):
            return ("formatted", "raw")

        def close(self):
            pass

    monkeypatch.setattr(gradio_client, "Client", Client)
    assert remote.vision(cfg, b"mock") == {"text": "raw"}


@pytest.mark.parametrize(
    "task,mime", [("gemini_ocr", "image/png"), ("gemini_audio", "audio/wav")]
)
def test_explicit_multimodal(task, mime, monkeypatch):
    def send(req, name, usage):
        assert req.context["_images"][0]["mime"] == mime and name == task
        return json.dumps({"text": "اختبار"})

    monkeypatch.setattr(gemini, "generate", send)
    log = dict(config=engines.status(task), usage={})
    assert engines.media(task, b"mock", mime, log) == {"text": "اختبار"}
