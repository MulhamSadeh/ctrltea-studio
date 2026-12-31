"""Offline recovery, invalidation and cancellation tests for T04–T06."""
import json
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from ctrltea import (accounts, author_checkpoints as cp, author_parts, editorial,
                     engines, persistence, production, sources, store)
from ctrltea.api import app


def wait(client, jid):
    for _ in range(160):
        row = next(j for j in client.get("/api/production/activity").json() if j["id"] == jid)
        if row["status"] not in ("queued", "running"):
            return row
        time.sleep(0.05)
    pytest.fail("authoring worker did not finish")


def setup(client, monkeypatch):
    cid = client.post("/api/courses", json={"name": "course"}).json()["id"]
    lid = client.post(f"/api/courses/{cid}/lectures", json={"title": "lesson"}).json()["id"]
    text = "\f".join(f"شاهد {i} " + "x" * 32000 for i in range(1, 4))
    sid = sources.register(lid, "lesson.txt", text.encode())["id"]
    sources.extract(sid)
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    state = SimpleNamespace(lid=lid, sid=sid, calls=[], runs=[], bad=2, hook=None, frames=[])

    def answer(req):
        ctx = req.context
        m = ctx["manifest"]
        page = m["sources"][0]["pages"][0]["page"]
        assert ctx["part"]["total"] == 3 and ctx["part"]["index"] == page
        state.calls.append(page)
        state.runs.append(m["run_id"])
        state.frames.append(ctx["part"])
        if state.hook:
            state.hook(page)
        block = dict(id="b", kind="note", text=r"\frac{1}{2}" if state.bad == page else "صحيح",
                     refs=[dict(source_id=sid, page=page, quote=f"شاهد {page}")])
        if page == 1 and state.bad != 1:
            block.update(kind="exercise", problem="أوجد الجهد", givens="R=3", steps=["I=2"])
        return json.dumps(dict(run_id=m["run_id"], sections=[
            dict(id="s", title=str(page), blocks=[block])]), ensure_ascii=False)

    monkeypatch.setattr(engines, "agent", lambda *_: answer)
    return state


def start(client, state, **values):
    data = dict(mode="append", consent=True, revision=store.lecture(state.lid)["revision"])
    data.update(values)
    url = f"/api/production/{state.lid}"
    plan = client.post(url + "/author-plan", json=data).json()
    assert plan["parts"] == 3
    body = dict(task="author", data=data, plan_hash=plan["plan_hash"],
                destination=production.route(engines.status("author")))
    response = client.post(url + "/generate", json=body)
    assert response.is_success, response.text
    return response.json()["id"]


def repair(client, state, jid):
    url = f"/api/production/{state.lid}/job/{jid}/candidate"
    draft = client.get(url).json()
    obj = json.loads(draft["candidate"])
    obj["sections"][0]["blocks"][0]["text"] = r"\(\frac{1}{2}\)"
    return client.post(url, json=dict(version=draft["version"], candidate=json.dumps(obj)))


def resume(client, jid, plan):
    return client.post(f"/api/production/job/{jid}/resume",
                       json=dict(remaining=plan["remaining"], attempt=plan["attempt"]))


def test_t04_restart_repair_resume_and_approve_once(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    with TestClient(app) as client:
        state = setup(client, monkeypatch)
        before = store.lecture(state.lid)
        jid = start(client, state)
        failed = wait(client, jid)
        assert failed["status"] == "failed" and failed["plan"]["saved"] == 1
        assert state.calls == [1, 2]
        run = cp.lookup(jid)["run_id"]
        assert len(state.frames[1]["unfinished_exercises"]) == 1
        assert state.frames[1]["unfinished_exercises"][0]["givens"] == "R=3"
        assert "شاهد" not in cp.lookup(jid)["plan_json"]
    with TestClient(app) as client:
        assert wait(client, jid)["plan"]["saved"] == 1
        assert state.calls == [1, 2]
        assert repair(client, state, jid).json() == {"ready": False, "validated": True, "remaining": 1}
        paused = wait(client, jid)
        assert paused["status"] == "interrupted" and paused["plan"]["saved"] == 2
        assert client.get(f"/api/production/job/{jid}").json()["result"] is None
        first = json.loads(store.one("SELECT result_json FROM author_checkpoints WHERE part_index=1")["result_json"])
        url = f"/api/lectures/{state.lid}/authoring"
        assert client.post(url + "/import", json={"result": first}).status_code == 409
        assert state.calls == [1, 2] and store.lecture(state.lid) == before
    with TestClient(app) as client:
        assert wait(client, jid)["plan"]["remaining"] == 1
        assert state.calls == [1, 2]
        assert resume(client, jid, paused["plan"]).is_success
        assert wait(client, jid)["status"] == "done"
        assert state.calls == [1, 2, 3] and state.runs == [run] * 3
        assert state.frames[2]["prior_sections"] == ["1", "2"]
        assert state.frames[2]["previous_blocks"][-1]["text"] == r"\(\frac{1}{2}\)"
        assert [x["origin"] for x in store.all_rows(
            "SELECT origin FROM author_checkpoints ORDER BY part_index")] == ["generated", "repaired", "generated"]
        result = client.get(f"/api/production/job/{jid}").json()["result"]["output"]
        assert [s["title"] for s in result["sections"]] == ["1", "2", "3"]
        assert client.post(url + "/preview", json=dict(result=result)).is_success
        assert store.lecture(state.lid) == before
        request = dict(result=result, revision=before["revision"])
        assert client.post(url + "/import", json=request).is_success
        assert client.post(url + "/import", json=request).status_code == 409
        assert store.lecture(state.lid)["revision"] == before["revision"] + 1
        assert len(state.calls) == 3


@pytest.mark.parametrize("change,expected", [
    ("first", [1, 2, 3]), ("middle", [2, 3]), ("last", [3]), ("preferences", [1, 2, 3]),
    ("model", [1, 2, 3]), ("revision", [1, 2, 3]), ("prompt", [1, 2, 3]),
    ("schema", [1, 2, 3]), ("dependency", [2, 3]),
])
def test_t05_invalidation_and_prefix_reuse(client, monkeypatch, change, expected):
    state = setup(client, monkeypatch)
    state.bad = 3
    jid = start(client, state)
    assert wait(client, jid)["plan"]["saved"] == 2
    assert state.calls == [1, 2, 3]
    options = {}
    if change in ("first", "middle", "last"):
        n = ("first", "middle", "last").index(change) + 1
        sources.update_page(state.sid, n, f"شاهد {n} " + "y" * 32000, False)
    elif change == "model":
        monkeypatch.setattr(engines.gemini, "model", lambda *a: "changed")
    elif change == "preferences":
        options["preferences"] = "جديد"
    elif change == "revision":
        lecture = store.lecture(state.lid)
        store.save_document(state.lid, lecture["document"], lecture["revision"])
    elif change == "prompt":
        monkeypatch.setattr(editorial, "author_rules", lambda: "different")
    elif change == "schema":
        old = author_parts.result_schema
        monkeypatch.setattr(author_parts, "result_schema", lambda r: dict(old(r), title="changed"))
    elif change == "dependency":
        with store.transaction() as db:
            db.execute("UPDATE author_checkpoints SET dependency_hash='damaged' WHERE part_index=2")
    if change != "preferences":
        assert repair(client, state, jid).status_code == 409
    state.bad = 0
    new = start(client, state, **options)
    assert wait(client, new)["status"] == "done"
    assert state.calls[3:] == expected
    assert cp.lookup(jid)["run_id"] != cp.lookup(new)["run_id"]
    assert store.lecture(state.lid)["revision"] == int(change == "revision")


def test_t06_cancel_double_resume_refresh_and_late_result(client, monkeypatch):
    state = setup(client, monkeypatch)
    reached, release = threading.Event(), threading.Event()

    def hold(page):
        if page == 2 and state.calls.count(2) == 1:
            reached.set()
            assert release.wait(6)

    state.hook = hold
    state.bad = 0
    jid = start(client, state)
    try:
        assert reached.wait(6)
        assert client.post(f"/api/production/job/{jid}/cancel", json={}).is_success
        plan = wait(client, jid)["plan"]
        assert plan["saved"] == 1
        assert resume(client, jid, plan).is_success
        assert not resume(client, jid, plan).is_success
        for _ in range(3):
            assert client.get("/api/production/activity").json()[0]["plan"]["saved"] == 1
        assert cp.lookup(jid)["attempt_id"] != plan["attempt"]
    finally:
        release.set()
    assert wait(client, jid)["status"] == "done"
    assert state.calls == [1, 2, 2, 3]
    assert len(store.all_rows("SELECT * FROM author_plans")) == 1
    assert len(store.all_rows("SELECT * FROM author_checkpoints")) == 3
    assert store.lecture(state.lid)["revision"] == 0


@pytest.mark.parametrize("account,backend", [(False, "postgres"), (True, "sqlite")])
def test_optional_modes_do_not_access_checkpoint_storage(monkeypatch, account, backend):
    monkeypatch.setattr(accounts, "enabled", lambda: account)
    monkeypatch.setattr(persistence, "backend", lambda: backend)
    monkeypatch.setattr(store, "connect", lambda: pytest.fail("unexpected database access"))
    assert not cp.enabled() and cp.lookup("missing") is None
    with pytest.raises(store.Conflict):
        cp.read_prefix(None)


def test_corrupt_checkpoint_needs_updated_consent(client, monkeypatch):
    state = setup(client, monkeypatch)
    jid = start(client, state)
    assert wait(client, jid)["status"] == "failed"
    assert repair(client, state, jid).json()["remaining"] == 1
    old = wait(client, jid)["plan"]
    with store.transaction() as db:
        db.execute("UPDATE author_checkpoints SET result_json='{}' WHERE part_index=2")
    assert resume(client, jid, old).status_code == 409
    updated = client.get(f"/api/production/job/{jid}/resume-plan").json()
    assert updated["remaining"] == 2
    assert state.calls == [1, 2]
    state.bad = 0
    assert resume(client, jid, updated).is_success
    assert wait(client, jid)["status"] == "done"
    assert state.calls == [1, 2, 2, 3]


def test_restart_after_final_checkpoint_finishes_locally_without_api_key(client, monkeypatch):
    state = setup(client, monkeypatch)
    state.bad = 0
    jid = start(client, state)
    assert wait(client, jid)["status"] == "done"
    run = cp.lookup(jid)["run_id"]
    # Recreate the state at a shutdown between the last checkpoint and job completion.
    with store.transaction() as db:
        db.execute("UPDATE jobs SET status='running',result=NULL WHERE id=?", (jid,))
        db.execute("UPDATE author_runs SET status='assembling' WHERE id=?", (run,))
    store.init()
    monkeypatch.delenv("GEMINI_API_KEY")
    monkeypatch.setattr(engines, "agent", lambda *_: pytest.fail("unexpected author invocation"))
    status = wait(client, jid)
    assert status["status"] == "interrupted" and status["plan"]["remaining"] == 0
    assert resume(client, jid, status["plan"]).is_success
    assert wait(client, jid)["status"] == "done"
    assert cp.lookup(jid)["run_id"] == run and state.calls == [1, 2, 3]
    assert store.lecture(state.lid)["revision"] == 0


def test_change_during_inference_rejects_late_checkpoint(client, monkeypatch):
    state = setup(client, monkeypatch)
    state.bad = 0

    def change(page):
        if page == 2:
            sources.update_page(state.sid, 2, "مراجعة يدوية", False)
    state.hook = change
    jid = start(client, state)
    job = wait(client, jid)
    assert job["status"] == "failed" and job["plan"]["saved"] == 1
    assert client.get(f"/api/production/job/{jid}/resume-plan").status_code == 409
    assert state.calls == [1, 2] and store.lecture(state.lid)["revision"] == 0


def test_changed_model_after_preview_blocks_stale_import(client, monkeypatch):
    state = setup(client, monkeypatch)
    state.bad = 0
    jid = start(client, state)
    assert wait(client, jid)["status"] == "done"
    result = client.get(f"/api/production/job/{jid}").json()["result"]["output"]
    url = f"/api/lectures/{state.lid}/authoring"
    assert client.post(url + "/preview", json={"result": result}).is_success
    monkeypatch.setattr(engines.gemini, "model", lambda *a: "changed")
    assert client.post(url + "/import", json={"result": result, "revision": 0}).status_code == 409
    assert store.lecture(state.lid)["revision"] == 0 and state.calls == [1, 2, 3]
