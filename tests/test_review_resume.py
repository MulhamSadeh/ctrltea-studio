"""T09: Durable resumable multi-batch review, restart recovery, invalidation, and cancel/late-response safety."""
import json
import threading
import time

import fitz
import pytest
from fastapi.testclient import TestClient

from ctrltea import (
    availability,
    editorial,
    engines,
    gemini,
    production,
    review_checkpoints as rcp,
    review_parts,
    sources,
    store,
)
from ctrltea.api import app
from ctrltea.author_parts import digest
from ctrltea.models import Block, LectureDocument, Reference, Section


def _make_pdf(count):
    with fitz.open() as doc:
        for i in range(count):
            page = doc.new_page(width=160, height=80)
            color = ((i * 19) % 256 / 255, (i * 31) % 256 / 255, 0.45)
            page.draw_rect((10, 10, 150, 70), color=color, fill=color)
        return doc.tobytes()


def _issue(description, replacement="تحسين"):
    return {
        "target": "b1",
        "category": "style",
        "severity": "low",
        "field": "text",
        "description": description,
        "evidence": "محتوى المحاضرة",
        "suggestion": "وضّح",
        "replacement": replacement,
    }


def _wait(client, jid):
    for _ in range(180):
        row = next(j for j in client.get("/api/production/activity").json() if j["id"] == jid)
        if row["status"] not in ("queued", "running"):
            return row
        time.sleep(0.05)
    pytest.fail("review worker did not finish")


def _setup(client, monkeypatch, pages=17):
    cid = client.post("/api/courses", json={"name": "course"}).json()["id"]
    lid = client.post(f"/api/courses/{cid}/lectures", json={"title": "review"}).json()["id"]
    sid = sources.register(lid, "slides.pdf", _make_pdf(pages), role="primary")["id"]
    doc = LectureDocument(
        title="تحكم",
        sections=[Section(id="s1", title="قسم", blocks=[
            Block(id="b1", kind="explanation", text="محتوى المحاضرة",
                  refs=[Reference(source_id=sid, page=1, quote="")]),
        ])],
    )
    saved = store.save_document(lid, doc.model_dump(), 0)
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    return lid, sid, saved["revision"]


def _start(client, lid, rev):
    scope = {"revision": rev, "consent": True, "include_images": True, "preferences": "دقة"}
    plan = client.post(f"/api/production/{lid}/review-plan", json=scope)
    assert plan.status_code == 200, plan.text
    body = {
        "task": "review",
        "plan_hash": plan.json()["plan_hash"],
        "data": scope,
        "destination": production.route(engines.status("review")),
    }
    res = client.post(f"/api/production/{lid}/generate", json=body)
    assert res.status_code == 200, res.text
    return res.json()["id"], plan.json()


def test_review_sequential_failure_resume_after_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    calls = []
    fail_second_once = {"flag": True}

    def agent(req):
        batch = req.context["batch"]
        idx = batch.get("index") if batch["role"] == "scan" else None
        calls.append((batch["role"], idx))
        if batch["role"] == "scan" and idx == 2 and fail_second_once["flag"]:
            fail_second_once["flag"] = False
            raise availability.ServiceError("انقطاع شبكة مؤقت", "rate_limit")
        if batch["role"] == "scan":
            return json.dumps({"issues": [_issue(f"ملاحظة الدفعة {idx}", f"بديل {idx}")]}, ensure_ascii=False)
        return json.dumps({"issues": []}, ensure_ascii=False)

    monkeypatch.setattr(engines, "agent", lambda *_: agent)
    with TestClient(app) as client:
        lid, _, rev = _setup(client, monkeypatch, pages=17)
        jid, plan_info = _start(client, lid, rev)
        assert plan_info["scan_count"] == 3 and plan_info["synthesis"] is True and plan_info["parts"] == 4
        failed = _wait(client, jid)
        assert failed["status"] == "failed"
        assert failed["plan"]["saved"] == 1
        assert failed["plan"]["failed"] == 1
        assert failed["plan"]["failed_indices"] == [2]
        assert failed["plan"]["remaining"] == 3
        assert calls == [("scan", 1), ("scan", 2)]

    # Restart worker in a fresh TestClient and resume only failed + pending batches.
    with TestClient(app) as client:
        rp = client.get(f"/api/production/job/{jid}/resume-plan").json()
        assert rp["remaining"] == 3
        res = client.post(f"/api/production/job/{jid}/resume", json=rp)
        assert res.is_success, res.text
        done = _wait(client, jid)
        assert done["status"] == "done"
        assert done["plan"]["saved"] == 4 and done["plan"]["failed"] == 0
        # Batch 1 was never re-requested; batch 2 retried once, batch 3 ran once, synthesis ran once.
        assert calls == [
            ("scan", 1),
            ("scan", 2),
            ("scan", 2),
            ("scan", 3),
            ("synthesis", None),
        ]
        report = client.get(f"/api/production/job/{jid}").json()["result"]["output"]
        assert report["complete"] is True
        assert [i["description"] for i in report["issues"]] == [
            "ملاحظة الدفعة 1",
            "ملاحظة الدفعة 2",
            "ملاحظة الدفعة 3",
        ]
        # Can apply human decision on the completed durable review report.
        apply_res = client.post(
            f"/api/studio/{lid}/review/{report['id']}",
            json={"choices": {"0": "بديل 1", "1": None, "2": None}},
        )
        assert apply_res.status_code == 200, apply_res.text
        assert store.lecture(lid)["document"]["sections"][0]["blocks"][0]["text"] == "بديل 1"


def test_review_batch_1_and_3_saved_batch_2_failed_resume_runs_only_2_and_synthesis(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    calls = []

    def agent(req):
        batch = req.context["batch"]
        idx = batch.get("index") if batch["role"] == "scan" else None
        calls.append((batch["role"], idx))
        if batch["role"] == "scan":
            return json.dumps({"issues": [_issue(f"من الدفعة {idx}")]}, ensure_ascii=False)
        return json.dumps({"issues": []}, ensure_ascii=False)

    monkeypatch.setattr(engines, "agent", lambda *_: agent)
    with TestClient(app) as client:
        lid, _, rev = _setup(client, monkeypatch, pages=17)
        scope = {"revision": rev, "consent": True, "include_images": True, "preferences": "دقة"}
        cfg = engines.status("review")
        from ctrltea import studio_api
        parsed_scope = studio_api.Scope(**scope)
        bundle = rcp.build_plan(lid, parsed_scope, cfg)
        jid = store.uid()
        with store.transaction() as db:
            db.execute(
                "INSERT INTO jobs(id,lecture_id,kind,status,payload,created,updated) VALUES(?,?,?,?,?,?,?)",
                (
                    jid, lid, "generation", "failed",
                    json.dumps({
                        "task": "review",
                        "data": parsed_scope.model_dump(),
                        "destination": production.route(cfg),
                        "snapshot": production.snapshot(lid, "review"),
                    }),
                    store.now(), store.now(),
                ),
            )
            rcp.register(db, lid, jid, bundle, cfg, rev, production.snapshot(lid, "review"))
            # Simulate batches 1 and 3 completed, batch 2 failed.
            for idx in (1, 3):
                payload = {"issues": [_issue(f"من الدفعة {idx}")]}
                rcp._record_done(db, jid, idx, "scan", bundle["scan_keys"][idx - 1], payload, 123)
            rcp._record_failed(db, jid, 2, "scan", bundle["scan_keys"][1], "انقطاع مؤقت")

    # Fresh worker restart: only batch 2 and synthesis should be executed.
    with TestClient(app) as client:
        rp = client.get(f"/api/production/job/{jid}/resume-plan").json()
        assert rp["remaining"] == 2
        res = client.post(f"/api/production/job/{jid}/resume", json=rp)
        assert res.is_success, res.text
        done = _wait(client, jid)
        assert done["status"] == "done"
        assert calls == [("scan", 2), ("synthesis", None)]
        report = client.get(f"/api/production/job/{jid}").json()["result"]["output"]
        assert [i["description"] for i in report["issues"]] == [
            "من الدفعة 1",
            "من الدفعة 2",
            "من الدفعة 3",
        ]


@pytest.mark.parametrize("mutation", ["source", "style"])
def test_review_resume_rejected_when_source_or_style_changes(tmp_path, monkeypatch, mutation):
    monkeypatch.setattr(store, "DATA", tmp_path)
    calls = []

    def agent(req):
        batch = req.context["batch"]
        calls.append((batch["role"], batch.get("index")))
        if batch["role"] == "scan" and batch["index"] == 2:
            raise availability.ServiceError("انقطاع", "rate_limit")
        return json.dumps({"issues": []}, ensure_ascii=False)

    monkeypatch.setattr(engines, "agent", lambda *_: agent)
    with TestClient(app) as client:
        lid, sid, rev = _setup(client, monkeypatch, pages=9)
        jid, _ = _start(client, lid, rev)
        failed = _wait(client, jid)
        assert failed["status"] == "failed" and len(calls) == 2

        if mutation == "source":
            sources.update_page(sid, 1, "وصف جديد بعد الفشل", False)
        else:
            assert client.put("/api/studio/style", json={"profile": "أسلوب جديد مختلف تمامًا."}).status_code == 200

        assert client.get(f"/api/production/job/{jid}/resume-plan").status_code == 409
        res = client.post(
            f"/api/production/job/{jid}/resume",
            json={"remaining": failed["plan"]["remaining"], "attempt": failed["plan"]["attempt"]},
        )
        assert res.status_code == 409
        assert len(calls) == 2  # No further provider calls made.


def test_review_cancel_and_late_response_ignored(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    entered = threading.Event()
    release = threading.Event()

    def slow_agent(req):
        entered.set()
        release.wait(timeout=5)
        return json.dumps({"issues": [_issue("رد متأخر ملغى")]}, ensure_ascii=False)

    monkeypatch.setattr(engines, "agent", lambda *_: slow_agent)
    with TestClient(app) as client:
        lid, _, rev = _setup(client, monkeypatch, pages=9)
        before = store.lecture(lid)
        jid, _ = _start(client, lid, rev)
        assert entered.wait(timeout=5)
        cancel_res = client.post(f"/api/production/job/{jid}/cancel", json={})
        assert cancel_res.is_success, cancel_res.text
        release.set()
        time.sleep(0.4)
        row = store.one("SELECT status,result FROM jobs WHERE id=?", (jid,))
        assert row["status"] == "cancelled"
        assert row["result"] is None
        assert store.all_rows("SELECT * FROM review_checkpoints WHERE job_id=?", (jid,)) == []
        assert store.lecture(lid) == before
