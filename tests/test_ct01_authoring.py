"""CT-01 offline reproduction from section 5 of the Studio handoff."""

import json

import pytest

from ctrltea import store
from ctrltea.author_validation import AuthoringValidationError
from ctrltea.providers import Providers


def test_ct01_repeated_math_errors_preserve_field_locations(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    (store.DATA / "math").mkdir()
    manifest = {
        "run_id": "r",
        "tasks": [{"section_id": "new"}],
        "sources": [{"source_id": "src", "pages": [{"page": 1}]}],
    }
    context = {"pages": {"src": {"1": "نص"}}}

    def propose(text):
        blocks = [
            {
                "id": f"b{i}",
                "kind": "explanation",
                "text": text,
                "refs": [{"source_id": "src", "page": 1, "quote": "نص"}],
            }
            for i in range(4)
        ]
        payload = {
            "run_id": "r",
            "sections": [{"id": "s", "title": "عنوان", "blocks": blocks}],
        }
        provider = Providers(author=lambda request: json.dumps(payload))
        return provider.propose(manifest, context, instructions="offline test")

    with pytest.raises(AuthoringValidationError) as caught:
        propose(r"\frac{1}{2}")
    exc = caught.value
    assert len(exc.errors) == 4
    assert "4" in str(exc) and "ترميز" not in str(exc)
    for i, error in enumerate(exc.errors):
        assert error["path"] == ["sections", 0, "blocks", i, "text"]
        assert error["section_id"] == "s" and error["block_id"] == f"b{i}"
        assert error["code"] == "math.delimiter"
        assert error["range"] == [0, 5]
    assert propose(r"\(\frac{1}{2}\)")["run_id"] == "r"


@pytest.mark.parametrize("conversion", [False, True])
def test_every_math_field_keeps_its_own_path(tmp_path, monkeypatch, conversion):
    from ctrltea.author_validation import math_errors
    from ctrltea.models import Block, Figure, LectureDocument, Section

    monkeypatch.setattr(store, "DATA", tmp_path)
    (tmp_path / "math").mkdir()
    bad = r"نص \(\notacommand{x}\)" if conversion else r"نص \frac{1}{2}"
    ref = {"source_id": "src", "quote": bad}
    blocks = [
        Block(kind="note", title=bad, text=bad, refs=[ref]),
        Block(kind="exercise", problem=bad, givens=bad, result=bad, steps=["a", bad]),
        Block(kind="list", items=["a", bad]),
        Block(kind="table", headers=["a", bad], rows=[["a", "b"], [bad, bad]]),
        Block(kind="figure", figure=Figure(kind="step", caption=bad), refs=[ref]),
        Block(kind="code", text=bad),
        Block(kind="equation", latex=r"\notacommand{x}"),
    ]
    doc = LectureDocument(sections=[Section(title=bad, blocks=blocks)])
    errors = math_errors(doc)
    paths = [
        [0, "title"], [0, "text"], [1, "problem"], [1, "givens"], [1, "result"],
        [1, "steps", 1], [2, "items", 1], [3, "headers", 1],
        [3, "rows", 1, 0], [3, "rows", 1, 1], [4, "figure", "caption"], [6, "latex"],
    ]
    assert [e["path"] for e in errors] == [["sections", 0, "blocks", *p] for p in paths]
    assert all(e["code"] == ("math.conversion" if conversion else "math.delimiter")
               for e in errors[:-1])
    assert errors[-1]["code"] == "math.conversion"
    assert errors[0]["range"][0] == 3
    assert blocks[5].text == blocks[0].refs[0].quote == bad


def approved_state(lid):
    return (
        store.one("SELECT revision,doc,updated FROM lectures WHERE id=?", (lid,)),
        store.all_rows("SELECT * FROM revisions WHERE lecture_id=?", (lid,)),
        store.all_rows("SELECT * FROM lecture_approvals WHERE lecture_id=?", (lid,)),
    )


@pytest.fixture
def failed_job(client, lecture, monkeypatch):
    from ctrltea import engines, production, sources
    from ctrltea.models import Block, LectureDocument, Section
    import time

    def start(*, multipart=False, malformed=False, selected=False):
        row = lecture[1]
        lid = row["id"]
        text = "شاهد" + ("x" * 35000 + "\fشاهد" + "y" * 35000 if multipart else "")
        src = sources.register(lid, "lesson.txt", text.encode())
        sources.extract(src["id"])
        doc = LectureDocument.model_validate(row["document"])
        doc.sections = [Section(id="original", title="أصل", blocks=[
            Block(id="keep", kind="note", text="محفوظ", issue="راجع", issue_resolved=True),
            Block(id="edit", kind="note", text="نص"),
        ])]
        saved = store.save_document(lid, doc.model_dump(), row["revision"])
        with store.transaction() as db:
            db.execute("INSERT INTO lecture_approvals VALUES(?,?,?,?,?)",
                       (lid, saved["revision"], "olive", "export", store.now()))
        before = approved_state(lid)
        calls = []

        def author(req):
            manifest = req.context["manifest"]
            calls.append(manifest["run_id"])
            page = manifest["sources"][0]["pages"][0]["page"]
            if malformed:
                return '{"a":1,"a":2,"markup":"<svg onload=alert(1)>"}'
            bad = not multipart or page == 2
            blocks = [
                {"id": "edit" if selected else f"b{i}", "kind": "note",
                 "text": r"PRIVATE \frac{1}{2}" if bad else "سليم",
                 "refs": [{"source_id": src["id"], "page": page, "quote": "شاهد"}]}
                for i in range(1 if selected else 4)
            ]
            return json.dumps({"run_id": calls[-1], "sections": [
                {"id": "original" if selected else "fresh", "title": "عنوان", "blocks": blocks}
            ]}, ensure_ascii=False)

        monkeypatch.setenv("GEMINI_API_KEY", "fake")
        monkeypatch.setattr(engines, "agent", lambda *_: author)
        body = dict(task="author", destination=production.route(engines.status("author")),
                    data=dict(mode="all" if selected else "append", consent=True,
                              block_ids=["edit"] if selected else [], revision=saved["revision"]))
        result = client.post(f"/api/production/{lid}/generate", json=body)
        assert result.is_success, result.text
        jid = result.json()["id"]
        for _ in range(120):
            job = store.one("SELECT * FROM jobs WHERE id=?", (jid,))
            if job["status"] not in ("running", "queued"):
                break
            time.sleep(0.06)
        assert job["status"] == "failed" and job["result"] is None
        assert json.loads(job["error"])["code"] == "author_validation", job["error"]
        assert "PRIVATE" not in job["error"] and "<svg" not in job["error"]
        assert approved_state(lid) == before
        return lid, jid, before, calls, f"/api/production/{lid}/job/{jid}/candidate"
    return start


def corrected(row):
    return dict(candidate=row["candidate"].replace(r"\\frac{1}{2}", r"\\(\\frac{1}{2}\\)"),
                version=row["version"])


def test_failed_job_repair_and_preview_never_save(client, failed_job):
    lid, jid, before, calls, url = failed_job()
    detail_url = f"/api/production/job/{jid}"
    activity = client.get("/api/production/activity")
    assert activity.json()[0]["validation"] == dict(count=4, part=1, parts=1, recoverable=True)
    detail = client.get(detail_url)
    assert "PRIVATE" not in activity.text + detail.text
    diagnostics = detail.json()["diagnostics"]
    assert [e["path"] for e in diagnostics] == [
        ["sections", 0, "blocks", i, "text"] for i in range(4)]
    assert all(e["part"] == 1 for e in diagnostics)
    assert client.post(detail_url + "/resume", json={}).status_code == 409
    assert client.get(url.replace(lid, "other")).status_code == 404
    store.init()  # additive setup is idempotent and keeps recoverable data
    row = client.get(url).json()
    assert row["diagnostics"] == diagnostics
    repair = corrected(row)
    bad = dict(repair, candidate=repair["candidate"].replace("شاهد", "غائب"))
    invalid = client.post(url, json=bad).json()
    assert not invalid["ready"] and invalid["diagnostics"][0]["code"] == "source.quote"
    assert client.post(url, json=repair).status_code == 409
    assert approved_state(lid) == before
    repair["version"] = invalid["version"]
    assert client.post(url, json=repair).json() == {"ready": True}
    assert client.get(url).status_code == 404
    result = client.get(detail_url).json()["result"]["output"]
    assert result == json.loads(repair["candidate"])
    assert approved_state(lid) == before
    path = f"/api/lectures/{lid}/authoring"
    preview = client.post(path + "/preview", json={"result": result}).json()
    assert len(preview["document"]["sections"]) == 2
    assert approved_state(lid) == before
    assert len(calls) == 1
    # Only an explicit import changes the saved document.
    approved = client.post(path + "/import", json={"result": result, "revision": preview["revision"]})
    assert approved.is_success and approved.json()["revision"] == before[0]["revision"] + 1


def test_last_repaired_part_enters_preview_only_as_a_complete_result(client, failed_job):
    lid, jid, before, calls, url = failed_job(multipart=True)
    row = client.get(url).json()
    assert (row["part"], row["parts"]) == (2, 2)
    repair = corrected(row)
    data = {"result": json.loads(repair["candidate"]), "revision": before[0]["revision"]}
    path = f"/api/lectures/{lid}/authoring"
    assert client.post(path + "/import", json=data).status_code == 409
    assert client.post(url, json=repair).json() == {"ready": True}
    assert client.get(url).status_code == 404
    assert client.post(path + "/import", json=data).status_code == 409
    output = client.get(f"/api/production/job/{jid}").json()["result"]["output"]
    assert len(output["sections"]) == 2
    assert client.post(path + "/preview", json={"result": output}).is_success
    assert len(calls) == 2 and approved_state(lid) == before


def test_untrusted_raw_response_expiry_and_stale_sources(client, failed_job):
    from ctrltea import sources
    lid, jid, before, calls, url = failed_job(malformed=True)
    row = client.get(url).json()
    assert row["diagnostics"][0]["code"] == "json.invalid" and "<svg" in row["candidate"]
    sid = store.one("SELECT id FROM sources WHERE lecture_id=?", (lid,))["id"]
    sources.update_page(sid, 1, "تغيير", False)
    assert client.post(url, json=corrected(row)).status_code == 409
    with store.transaction() as db:
        db.execute("UPDATE author_quarantine SET expires=? WHERE job_id=?", (store.now(), jid))
    assert client.get(url).status_code == 404
    assert not client.get("/api/production/activity").json()[0]["validation"]["recoverable"]
    assert not store.all_rows("SELECT * FROM author_quarantine")
    assert approved_state(lid) == before and len(calls) == 1


def test_repair_selected_block_preserves_approved_sibling(client, failed_job):
    lid, jid, before, calls, url = failed_job(selected=True)
    repair = corrected(client.get(url).json())
    assert client.post(url, json=repair).json()["ready"]
    output = client.get(f"/api/production/job/{jid}").json()["result"]["output"]
    preview = client.post(f"/api/lectures/{lid}/authoring/preview", json={"result": output}).json()
    keep, edit = preview["document"]["sections"][0]["blocks"]
    assert keep["issue_resolved"] and keep["text"] == "محفوظ"
    assert edit["text"] == r"PRIVATE \(\frac{1}{2}\)"
    assert len(calls) == 1 and approved_state(lid) == before


def test_stale_revision_and_job_cleanup(client, failed_job):
    lid, jid, before, calls, url = failed_job()
    edit = corrected(client.get(url).json())
    document = store.lecture(lid)["document"]
    document["title"] = "تحرير لاحق"
    store.save_document(lid, document, before[0]["revision"])
    newer = approved_state(lid)
    assert client.post(url, json=edit).status_code == 409
    assert approved_state(lid) == newer and len(calls) == 1
    with store.transaction() as db:
        db.execute("DELETE FROM jobs WHERE id=?", (jid,))
    assert not store.all_rows("SELECT * FROM author_quarantine")


def test_additive_sqlite_upgrade_preserves_existing_lecture(tmp_path, monkeypatch):
    import sqlite3

    monkeypatch.setattr(store, "DATA", tmp_path)
    with sqlite3.connect(tmp_path / "studio.sqlite3") as db:
        db.executescript("""
            CREATE TABLE courses(id TEXT PRIMARY KEY, name TEXT, doctor TEXT, created TEXT);
            CREATE TABLE lectures(id TEXT PRIMARY KEY, course_id TEXT, title TEXT,
                                  doc TEXT, revision INTEGER, updated TEXT, theme TEXT);
            INSERT INTO courses VALUES('course','course','','');
            INSERT INTO lectures VALUES('lid','course','old','{"sections":[]}',17,'old','olive');
        """)
    before = store.lecture("lid")
    store.init()
    store.init()
    assert store.lecture("lid") == before
    assert store.all_rows("SELECT * FROM author_quarantine") == []


@pytest.mark.parametrize("accounts_on,backend", [(True, "sqlite"), (False, "postgres")])
def test_candidate_endpoints_personal_sqlite_only(monkeypatch, accounts_on, backend):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from ctrltea import accounts, persistence, production

    monkeypatch.setattr(accounts, "enabled", lambda: accounts_on)
    monkeypatch.setattr(persistence, "backend", lambda: backend)
    app = FastAPI()
    app.include_router(production.router)
    url = "/api/production/lid/job/jid/candidate"
    with TestClient(app) as client:
        assert client.get(url).status_code == 404
        assert client.post(url, json={"candidate": "{}", "version": 1}).status_code == 404
        assert client.delete(url, params={"version": 1}).status_code == 404
