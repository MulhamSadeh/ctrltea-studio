"""External ZIP handoff through the same endpoint used by the download buttons."""
import io
import json
import re
import zipfile

import pytest

from ctrltea import sources, store
from ctrltea.models import Block, LectureDocument, Section


@pytest.fixture
def packet_url(lecture):
    _, row = lecture
    lid = row["id"]
    source = sources.register(lid, "primary.txt", "نص معتمد".encode(), role="primary")
    sources.extract(source["id"])
    doc = LectureDocument.model_validate(row["document"])
    doc.sections = [
        Section(id="first", title="الأول", blocks=[
            Block(id="manual", kind="note", text="تعديل يدوي"),
            Block(id="edit", kind="explanation", text="شرح"),
        ]),
        Section(id="second", title="الثاني", blocks=[
            Block(id="other", kind="note", text="محفوظ"),
        ]),
    ]
    store.save_document(lid, doc.model_dump(), row["revision"])
    return f"/api/lectures/{lid}/authoring/packet"


@pytest.mark.parametrize("scope, expected", [
    ({}, ["first", "second"]),
    ({"section_ids": ["second"]}, ["second"]),
    ({"block_id": "edit"}, ["first"]),
])
def test_packet_handoff_by_scope(client, packet_url, scope, expected):
    preferences = "أبقِ الرموز كما وردت.\nوضّح خطوات الاشتقاق."
    response = client.post(packet_url, json={**scope, "preferences": preferences})
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as packet:
        assert packet.testzip() is None
        assert packet.read("preferences.txt").decode() == preferences
        start = packet.read("START-HERE.txt").decode()
        assert "START-HERE.txt" in packet.read("README.txt").decode()
        assert "result.json" in start and "quality-report.md" in start
        assert "instructions.txt" in start and "preferences.txt" in start
        assert "references/" in start and any(n.startswith("references/") for n in packet.namelist())
        for path in re.findall(r"[\w-]+\.(?:txt|json|py)\b", start):
            if path != "result.json":
                assert path in packet.namelist()
        manifest = json.loads(packet.read("manifest.json"))
        assert [task["section_id"] for task in manifest["tasks"]] == expected
        is_block = "block_id" in scope
        assert ("block-target.json" in start) == is_block
        assert ("block-target.json" in packet.namelist()) == is_block
        if is_block:
            assert json.loads(packet.read("block-target.json")) == {
                "section_id": "first", "block_id": "edit", "kind": "explanation",
            }
            sections = json.loads(packet.read("current.json"))["sections"]
            assert [s["id"] for s in sections] == ["first"]
            assert [b["id"] for b in sections[0]["blocks"]] == ["edit"]


@pytest.mark.parametrize("scope", [{}, {"section_ids": ["second"]}, {"block_id": "edit"}])
def test_preference_limit_never_truncates_or_creates_a_failed_run(client, packet_url, scope):
    limit = "ت" * 2999 + "📚"
    for data in ({"preferences": limit}, {"preferences": ""}, {}):
        response = client.post(packet_url, json={**scope, **data})
        assert response.status_code == 200
        with zipfile.ZipFile(io.BytesIO(response.content)) as packet:
            assert packet.read("preferences.txt").decode() == data.get("preferences", "")
    before = store.all_rows("SELECT id FROM author_runs ORDER BY id")
    response = client.post(packet_url, json={**scope, "preferences": limit + "ز"})
    assert response.status_code == 422
    assert "3000" in response.json()["message"]
    assert store.all_rows("SELECT id FROM author_runs ORDER BY id") == before


def test_new_lecture_accepts_result_without_a_report(client, lecture):
    lid = lecture[1]["id"]
    source = sources.register(lid, "primary.txt", "نص معتمد".encode(), role="primary")
    sources.extract(source["id"])
    url = f"/api/lectures/{lid}/authoring"
    response = client.post(url + "/packet", json={"preferences": "حافظ على الترتيب"})
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as packet:
        assert "أقسامًا جديدة" in packet.read("START-HERE.txt").decode()
        assert "block-target.json" not in packet.namelist()
        manifest = json.loads(packet.read("manifest.json"))
        assert manifest["tasks"][0]["section_id"] == "new"
    result = {
        "run_id": manifest["run_id"],
        "sections": [{"id": "s", "title": "عنوان", "blocks": [
            {"id": "b", "kind": "note", "text": "نص معتمد",
             "refs": [{"source_id": source["id"], "page": 1, "quote": "نص معتمد"}]},
        ]}],
    }
    preview = client.post(url + "/preview", json={"result": result})
    assert preview.status_code == 200
    saved = client.post(url + "/import", json={"result": result, "revision": preview.json()["revision"]})
    assert saved.status_code == 200
    assert saved.json()["document"]["sections"][0]["blocks"][0]["text"] == "نص معتمد"
