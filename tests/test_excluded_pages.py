"""Exercise the external ZIP and the integrated author's actual request offline."""
import base64
import io
import json
import zipfile

import fitz
import pytest
from PIL import Image

from ctrltea import authoring, engines, sources, store, studio_api
from ctrltea.models import Block, LectureDocument, Reference, Section


SECRET = "T04_PRIVATE_SECOND_PAGE"
CORRECTION = "T04_PRIVATE_CORRECTION"
ATTACHMENT = "T04_PRIVATE_ATTACHMENT"


@pytest.fixture
def pdf(lecture):
    lid = lecture[1]["id"]
    with fitz.open() as doc:
        for label, color in zip(("FIRST", SECRET, "THIRD"), ((0, 0, 1), (1, 0, 1), (0, 1, 0))):
            page = doc.new_page(width=340, height=120)
            page.insert_text((15, 25), f"{label} - control system example with negative feedback", fontsize=8)
            page.draw_rect((30, 40, 120, 100), color=color, fill=color)
        doc.embfile_add("private.txt", ATTACHMENT.encode())
        doc.set_metadata({"subject": SECRET})
        original = doc.tobytes()
    sid = sources.register(lid, "control.pdf", original, role="primary")["id"]
    sources.extract(sid)
    yield lid, sid, original
    assert store.source_path(sid).read_bytes() == original


def pixel(png):
    with Image.open(io.BytesIO(png)) as image:
        assert image.format == "PNG"
        image.load()
        return image.convert("RGB").getpixel((image.width // 5, image.height // 2))


def packet(lid):
    _, raw = authoring.packet(lid)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        assert archive.testzip() is None
        files = {path: archive.read(path) for path in archive.namelist()}
    return files, json.loads(files["manifest.json"])["sources"]


def test_exclude_pdf_page_from_zip_and_provider(pdf, client, monkeypatch):
    lid, sid, _ = pdf
    sources.update_page(sid, 1, "FIRST corrected", False)
    sources.update_page(sid, 2, CORRECTION, True)
    assert pixel(sources.page_image(sid, 2)) == (255, 0, 255)
    assert SECRET in store.one("SELECT raw FROM pages WHERE source_id=? AND number=2", (sid,))["raw"]
    files, (entry,) = packet(lid)
    assert not any(name.startswith("originals/") or "page-0002" in name for name in files)
    assert all(marker.encode() not in data for data in files.values()
               for marker in (SECRET, CORRECTION, ATTACHMENT))
    assert [p["page"] for p in entry["pages"]] == [1, 3]
    assert files[entry["pages"][0]["file"]] == b"FIRST corrected"
    assert b"THIRD" in files[entry["pages"][1]["file"]]
    colors = {1: (0, 0, 255), 3: (0, 255, 0)}
    assert {p["page"]: pixel(files[p["file"]]) for p in entry["page_images"]} == colors
    assert entry["original_notice"]

    calls = []

    def answer(request):
        context = request.context
        calls.append(context)
        return json.dumps({
            "run_id": context["manifest"]["run_id"],
            "sections": [{"id": "s", "title": "Control", "blocks": [
                {"id": "b", "kind": "note", "text": "FIRST",
                 "refs": [{"source_id": sid, "page": 1, "quote": "FIRST"}]},
            ]}],
        })

    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    monkeypatch.setattr(engines, "agent", lambda *_: answer)
    response = client.post(f"/api/studio/{lid}/author", json={
        "revision": 0, "consent": True, "include_images": True, "include_raw": True,
    })
    assert response.status_code == 200, response.text
    context, = calls
    assert all(marker not in json.dumps(context) for marker in (SECRET, CORRECTION, ATTACHMENT))
    assert set(context["pages"][sid]) == {"1", "3"}
    assert context["pages"][sid]["1"] == "FIRST corrected"
    assert list(context["raw"][sid]) == ["1"] and "FIRST" in context["raw"][sid]["1"]
    assert {int(p["page"]): pixel(base64.b64decode(p["png"])) for p in context["_images"]} == colors
    assert studio_api.originals({sid: {"2": "stale"}}) == []


def test_full_exclusion_and_untouched_source(pdf):
    lid, sid, original = pdf
    files, _ = packet(lid)
    assert files[f"originals/{sid}/control.pdf"] == original
    for number in (1, 2, 3):
        sources.update_page(sid, number, CORRECTION, True)
    with pytest.raises(ValueError, match="لا يوجد نص"):
        authoring.packet(lid)
    other = sources.register(lid, "other.txt", b"allowed")["id"]
    sources.extract(other)
    files, entries = packet(lid)
    hidden = next(entry for entry in entries if entry["source_id"] == sid)
    assert not hidden["pages"] and hidden["original_notice"]
    assert not any(f"/{sid}/" in path for path in files)
    assert files[f"originals/{other}/other.txt"] == b"allowed"
    assert studio_api.source_context(lid, True) == {"pages": {other: {"1": "allowed"}}, "raw": {}}


def test_render_failure_never_falls_back_to_original(pdf, monkeypatch):
    lid, sid, _ = pdf
    sources.update_page(sid, 2, None, True)

    def unavailable(*args):
        raise RuntimeError("private diagnostic")

    monkeypatch.setattr(sources, "page_image", unavailable)
    files, (entry,) = packet(lid)
    assert not any(path.startswith("originals/") for path in files)
    assert entry["page_images"] == []
    assert "تعذّر" in entry["original_notice"] and "private diagnostic" not in entry["original_notice"]
    assert [p["page"] for p in entry["pages"]] == [1, 3]


def test_exclusion_during_render_discards_stale_zip(pdf, monkeypatch):
    lid, sid, _ = pdf
    sources.update_page(sid, 2, None, True)
    render = sources.page_image

    def exclude_while_rendering(source_id, number):
        sources.update_page(source_id, number, None, True)
        return render(source_id, number)

    monkeypatch.setattr(sources, "page_image", exclude_while_rendering)
    with pytest.raises(store.Conflict, match="تغيّرت صفحات"):
        authoring.packet(lid)
    assert not store.all_rows("SELECT id FROM author_runs WHERE lecture_id=?", (lid,))


def test_partial_text_only_exports_approved_pages(lecture):
    lid = lecture[1]["id"]
    original = f"one\f{SECRET}\fthree".encode()
    sid = sources.register(lid, "notes.txt", original)["id"]
    sources.extract(sid)
    sources.update_page(sid, 2, CORRECTION, True)
    sources.update_page(sid, 3, "edited", False)
    files, (entry,) = packet(lid)
    assert entry["original_notice"]
    assert not any(name.startswith("originals/") for name in files)
    assert {p["page"]: files[p["file"]] for p in entry["pages"]} == {1: b"one", 3: b"edited"}
    assert store.source_path(sid).read_bytes() == original


def test_linked_transcript_and_saved_quotes_do_not_reintroduce_excluded_page(pdf):
    lid, sid, _ = pdf
    linked = sources.register(lid, "linked.txt", f"one\f{SECRET}\fthree".encode(), linked_id=sid)["id"]
    sources.extract(linked)
    unpaged = sources.register(lid, "combined.txt", f"one {SECRET} three".encode(), linked_id=sid)["id"]
    sources.extract(unpaged)
    sources.update_page(sid, 2, CORRECTION, True)
    doc = LectureDocument(sections=[Section(id="old", title="Old", complete=True, blocks=[
        Block(kind="note", text=SECRET, refs=[Reference(source_id=linked, page=2, quote=SECRET)])
    ])])
    store.save_document(lid, doc.model_dump(), 0)
    _, raw = authoring.packet(lid, append=True)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        assert not any(SECRET.encode() in archive.read(path) for path in archive.namelist())
        assert json.loads(archive.read("current.json"))["sections"] == []
    context = studio_api.source_context(lid, True)
    assert context["pages"][linked] == {"1": "one", "3": "three"}
    assert unpaged not in context["pages"] and unpaged not in context["raw"]
    with pytest.raises(ValueError, match="صفحة مستبعدة"):
        authoring.packet(lid, ["old"])
    assert store.lecture(lid)["document"]["sections"][0]["blocks"][0]["text"] == SECRET
