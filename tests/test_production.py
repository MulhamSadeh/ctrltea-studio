"""Small integration cases using local files and stubbed provider transports."""

import io, json, time, threading, wave
import fitz
import httpx
import pytest
from ctrltea import engines, production, sources, store, availability, gemini


def wait_job(c, jid):
    for _ in range(120):
        row = next(
            x for x in c.get("/api/production/activity").json() if x["id"] == jid
        )
        if row["status"] not in ("running", "queued"):
            return row
        time.sleep(0.06)
    pytest.fail("worker did not finish")


def batch(c, lid, ids, method, task=None, **extra):
    body = dict(sources=ids, method=method, **extra)
    if task:
        body.update(consent=True, destination=production.route(engines.status(task)))
    r = c.post(f"/api/production/{lid}/batch", json=body)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def pages(c, sid):
    return c.get("/api/sources/" + sid + "/pages").json()


def test_auto_resume_preserve_manual_and_failures(client, lecture, monkeypatch):
    lid = lecture[1]["id"]
    pdf = fitz.open()
    for i in range(4):
        p = pdf.new_page()
        if i == 0:
            p.insert_text(
                (50, 50),
                "Embedded digital lecture material that is longer than thirty letters",
            )
    sid = sources.register(lid, "demo.pdf", pdf.tobytes())["id"]
    sources.update_page(sid, 4, "محمي", False)
    failures = []

    def ocr(*a):
        failures.append(1)
        if len(failures) == 1:
            raise ValueError("تعثرت الصفحة")
        return {"text": "صورة " + str(len(failures))}

    monkeypatch.setattr(engines, "media", ocr)
    assert (
        client.post(
            f"/api/production/{lid}/batch", json=dict(sources=[sid])
        ).status_code
        == 422
    )
    jid = batch(client, lid, [sid], "auto", "printed")
    row = wait_job(client, jid)
    assert (
        row["failed"] == 1 and row["succeeded"] == 2 and "Traceback" not in row["error"]
    )
    a = pages(client, sid)
    assert (
        a[0]["method"] == "pdf_text"
        and a[1]["raw"] == ""
        and a[2]["raw"] == "صورة 2"
        and a[3]["corrected"] == "محمي"
    )
    assert client.post(f"/api/production/job/{jid}/resume", json={}).is_success
    assert wait_job(client, jid)["status"] == "done"
    assert len(failures) == 3 and pages(client, sid)[1]["raw"] == "صورة 3"
    assert pages(client, sid)[2:] == a[2:]


def test_multi_range_clean_approval(client, lecture, monkeypatch):
    lid = lecture[1]["id"]
    ids = [
        sources.register(lid, f"{i}.txt", f"مادة {i}\fشرح\n\nنص\fتتمة".encode())["id"]
        for i in (0, 1)
    ]
    jid = batch(client, lid, ids, "native", pages="1-2")
    assert wait_job(client, jid)["succeeded"] == 4
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    monkeypatch.setattr(
        engines, "agent", lambda *a: lambda req: json.dumps({"text": "تصحيح"})
    )
    jid = batch(client, lid, ids, "clean", "clean", pages="2", paragraphs="٢")
    assert wait_job(client, jid)["proposals"] == 2
    assert pages(client, ids[0])[1]["corrected"] is None
    assert client.post(f"/api/production/job/{jid}/approve", json={}).is_success
    for sid in ids:
        a = pages(client, sid)
        assert (
            not a[2]["raw"]
            and a[1]["raw"] == "شرح\n\nنص"
            and a[1]["corrected"] == "شرح\n\nتصحيح"
        )
    assert production.protected("A = $x+3$") != production.protected("A = $x+4$")


def test_cancel_inflight_and_resume(client, lecture, monkeypatch):
    lid = lecture[1]["id"]
    pdf = fitz.open()
    pdf.new_page()
    sid = sources.register(lid, "a.pdf", pdf.tobytes())["id"]
    reached = threading.Event()
    release = threading.Event()

    def mock(*args):
        reached.set()
        release.wait(3)
        return {"text": "late"}

    monkeypatch.setattr(engines, "media", mock)
    jid = batch(client, lid, [sid], "printed", "printed")
    assert reached.wait(3)
    assert jid == batch(client, lid, [sid], "printed", "printed")
    assert client.post(f"/api/production/job/{jid}/cancel", json={}).is_success
    release.set()
    monkeypatch.setattr(engines, "media", lambda *args: {"text": "replacement"})
    assert client.post(f"/api/production/job/{jid}/resume", json={}).is_success
    assert wait_job(client, jid)["status"] == "done"
    assert pages(client, sid)[0]["raw"] == "replacement"


def test_audio_checkpoint(client, lecture, monkeypatch):
    monkeypatch.setenv("CTRLTEA_ASR_CHUNK_SECONDS", "1")
    monkeypatch.setenv("COHERE_API_KEY", "test")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(b"\x01\x00" * 32000)
    lid = lecture[1]["id"]
    sid = sources.register(lid, "a.wav", buf.getvalue())["id"]
    answers = iter(["الأول", None, "الثاني"])

    def stub(*a):
        t = next(answers)
        if t is None:
            raise ValueError("خطأ مؤقت")
        return {"text": t}

    monkeypatch.setattr(engines, "media", stub)
    jid = batch(client, lid, [sid], "asr", "asr")
    assert wait_job(client, jid)["part"] == 1 and not pages(client, sid)[0]["raw"]
    assert client.post(f"/api/production/job/{jid}/resume", json={}).is_success
    assert wait_job(client, jid)["status"] == "done"
    assert pages(client, sid)[0]["raw"] == "[0s] الأول\n[1s] الثاني"


def test_model_choice_and_diagnostics(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    monkeypatch.setattr(availability, "checks", {})
    path = "/api/studio/providers/author/"
    assert (
        client.post(path + "model", json={"model": availability.LITE}).json()["model"]
        == availability.LITE
    )
    availability.restore()
    assert gemini.model("author") == availability.LITE
    monkeypatch.setattr(
        availability.httpx,
        "get",
        lambda *a, **kw: httpx.Response(
            200,
            json={
                "name": "models/" + availability.LITE,
                "supportedGenerationMethods": ["generateContent"],
            },
        ),
    )
    cfg = client.post(path + "test").json()
    assert cfg["listed"] and not cfg["last_success"]
    assert client.post(path + "sample", json={}).status_code == 422

    def fake(req, name):
        assert req.context == {"sample": "OK"}
        return '{"answer":"OK"}'

    monkeypatch.setattr(gemini, "generate", fake)
    assert client.post(path + "sample", json={"consent": True}).json()["last_success"]
    for code, body, kind in [
        (429, b"free_tier per_day", "free_quota"),
        (403, b"billing", "billing"),
        (401, b"", "authentication"),
        (429, b"", "rate_limit"),
        (503, b"", "temporary"),
    ]:
        assert availability.google_error(code, body).code == kind
    for suffix in ("", "/exports", "/sources", "/jobs"):
        assert client.get("/api/lectures/missing" + suffix).status_code == 404


def test_restart_requires_explicit_resume(client, lecture):
    lid = lecture[1]["id"]
    sid = sources.register(lid, "handout.txt", b"first\fsecond")["id"]
    jid = batch(client, lid, [sid], "native")
    assert wait_job(client, jid)["status"] == "done"
    # Restore a snapshot of the worker just before processing the second page.
    with store.transaction() as db:
        db.execute("UPDATE jobs SET status='running',result=NULL WHERE id=?", (jid,))
        db.execute("UPDATE work_clock SET started=? WHERE job_id=?", (store.now(), jid))
        db.execute("UPDATE work_items SET state='pending',output='' WHERE job_id=? AND seq=2", (jid,))
        db.execute("UPDATE pages SET raw='',method='' WHERE source_id=? AND number=2", (sid,))
    sources.update_page(sid, 1, "تعديل محفوظ", False)
    store.init()
    row = wait_job(client, jid)
    assert row["status"] == "interrupted" and row["succeeded"] == 1
    assert client.post(f"/api/production/job/{jid}/resume", json={}).is_success
    assert wait_job(client, jid)["status"] == "done"
    a, b = pages(client, sid)
    assert a["corrected"] == "تعديل محفوظ" and b["raw"] == "second"


def test_space_queue_uses_provider_events(monkeypatch):
    from types import SimpleNamespace
    from ctrltea import remote
    from gradio_client.utils import Status

    events = [Status.IN_QUEUE, Status.PROCESSING]
    labels = []
    job = SimpleNamespace(
        done=lambda: not events,
        status=lambda: SimpleNamespace(code=events.pop(0), rank=2),
        result=lambda timeout: "text",
    )
    monkeypatch.setattr(remote.time, "sleep", lambda seconds: None)
    assert remote.space_result(job, labels.append) == "text"
    assert "طابور" in labels[0] and "تعالج" in labels[1]
