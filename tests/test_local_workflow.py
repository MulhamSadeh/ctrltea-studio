"""Regression cases for the personal SQLite workflow."""
import io
import zipfile

import pytest

from ctrltea import authoring, sources, store
from ctrltea.author_validation import AuthoringValidationError
from ctrltea.models import Block, LectureDocument, Section


@pytest.mark.parametrize("filename,data", [("bad.txt", b"\xff"), ("bad.docx", b"PK")])
def test_bad_source_leaves_no_files(lecture, filename, data):
    if filename.endswith(".docx"):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("other", data)
        data = buffer.getvalue()
    with pytest.raises(ValueError):
        sources.register(lecture[1]["id"], filename, data)
    assert not list((store.DATA / "sources").iterdir())


def test_local_writes_require_same_origin(client):
    response = client.post("/api/courses", headers={"Origin": "http://localhost:9030"},
                           json={"name": "unrelated tab"})
    assert response.status_code == 403
    assert client.get("/api/courses").json() == []


@pytest.mark.parametrize("kind", [[], {}])
def test_malformed_block_displays_field_error(kind):
    from ctrltea.author_validation import validate_result
    with pytest.raises(AuthoringValidationError) as error:
        validate_result({"run_id": "job", "sections": [
            {"id": "s", "title": "عنوان", "blocks": [{"id": "b", "kind": kind}]}
        ]}, compatibility=True)
    assert error.value.errors[0]["path"][:4] == ["sections", 0, "blocks", 0]


def test_author_packet_preserves_only_unchanged_human_reviews(lecture):
    row = lecture[1]
    lid = row["id"]
    source = sources.register(lid, "source.txt", "المصدر".encode())
    sources.extract(source["id"])
    doc = LectureDocument.model_validate(row["document"])
    doc.sections = [Section(id="section", title="عنوان", palette="olive", blocks=[
        Block(id=k, kind="note", text="النص", issue="راجع", issue_resolved=True)
        for k in ("same", "edited")])]
    saved = store.save_document(lid, doc.model_dump(), row["revision"])
    run, _ = authoring.packet(lid)
    payload = {"run_id": run, "sections": [{"id": "section", "title": "عنوان", "blocks": [
        {"id": k, "kind": "note", "text": t, "issue": "راجع"}
        for k, t in [("same", "النص"), ("edited", "جديد")]]}]}
    result = authoring.import_result(lid, payload, saved["revision"])
    section = result["document"]["sections"][0]
    assert [b["issue_resolved"] for b in section["blocks"]] == [True, False]
    assert section["palette"] == "olive"


def test_excluded_pages_are_not_evidence_for_verbatim_questions(lecture):
    lid = lecture[1]["id"]
    src = sources.register(lid, "pages.txt", b"first\fsecond")
    sources.extract(src["id"])
    sources.update_page(src["id"], 2, None, True)
    block = Block(kind="exercise", problem="second", verbatim=True, origin="book_question",
                  refs=[{"source_id": src["id"], "page": 2, "quote": "second"}])
    doc = LectureDocument(sections=[Section(title="test", blocks=[block])])
    report = sources.source_warnings(doc, lid)
    assert any(i["severity"] == "error" for i in report["issues"])


def test_block_regeneration_is_scoped_and_never_overwrites_a_newer_edit(lecture, client):
    import json
    from ctrltea.author_validation import validate_result

    row = lecture[1]
    lid = row["id"]
    src = sources.register(lid, "lesson.txt", "شاهد".encode())
    sources.extract(src["id"])
    doc = LectureDocument.model_validate(row["document"])
    doc.sections = [Section(id="s", title="عنوان", complete=True, blocks=[
        Block(id="before", kind="note", text="خاص"),
        Block(id="target", kind="note", text="نص"),
    ])]
    saved = store.save_document(lid, doc.model_dump(), row["revision"])
    path = f"/api/lectures/{lid}/authoring"
    response = client.post(path + "/packet", json={"block_id": "target"})
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as packet:
        context = json.loads(packet.read("current.json"))
        assert [b["id"] for b in context["sections"][0]["blocks"]] == ["target"]
        manifest = json.loads(packet.read("manifest.json"))
        schema = json.loads(packet.read("schema.json"))
        target = json.loads(packet.read("block-target.json"))
    block = {"id": "target", "kind": "note", "text": "تحرير",
             "refs": [{"source_id": src["id"], "page": 1, "quote": "شاهد"}]}
    section = {"id": "s", "title": "عنوان آخر", "blocks": [block]}
    payload = {"run_id": manifest["run_id"], "sections": [section]}
    validate_result(payload, schema, manifest, target=target)
    block["id"] = "before"
    with pytest.raises(AuthoringValidationError):
        validate_result(payload, schema, manifest, target=target)
    assert client.post(path + "/preview", json={"result": payload}).status_code == 422
    block["id"] = "target"
    doc.sections[0].blocks[0].text = "تحرير يدوي"
    saved = store.save_document(lid, doc.model_dump(), saved["revision"])
    preview = authoring.proposal(lid, payload)
    assert not preview["conflicts"]
    result = authoring.import_result(lid, payload, saved["revision"])
    doc.sections[0].blocks[1] = Block.model_validate(block)
    assert result["document"] == doc.model_dump()
    with pytest.raises(store.Conflict):
        authoring.import_result(lid, payload, result["revision"], True)


def test_account_routes_are_inactive_in_personal_mode(client):
    assert client.get("/api/auth/status").json() == {"enabled": False}
    assert client.get("/api/auth/me").status_code == 404


def test_release_excludes_private_files(tmp_path, monkeypatch):
    from scripts import package_release
    monkeypatch.setattr(package_release, "ROOT", tmp_path)
    for name in ("backend/ctrltea/pdf_math.py", "frontend/dist/index.html", "profiles/a.png",
                 "private/note.txt", "mail/user.eml", "custom/studio.sqlite3", "server.log"):
        file = tmp_path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("test")
    output = tmp_path / "release.zip"
    package_release.package(output)
    with zipfile.ZipFile(output) as release:
        assert sorted(release.namelist()) == [
            "ctrltea-studio/backend/ctrltea/pdf_math.py", "ctrltea-studio/frontend/dist/index.html"]


def test_absent_optional_font_has_setup_guidance(tmp_path, monkeypatch):
    from ctrltea import font_embedding
    from docx import Document
    monkeypatch.setattr(font_embedding, "ROOT", tmp_path)
    with pytest.raises(ValueError, match="assets/fonts"):
        font_embedding.embed(Document())
