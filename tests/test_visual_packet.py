"""T05: Visual-only pages, page-to-image mapping, render/extraction failures, cleared text, and quote checks."""
import io
import json
import subprocess
import sys
import zipfile

import fitz
import pytest
from PIL import Image

from ctrltea import authoring, sources, store
from ctrltea.author_validation import AuthoringValidationError, result_schema, validate_result
from ctrltea.models import Block, Figure, LectureDocument, Reference, Section
from ctrltea.providers import Providers, Transcriber, validate_candidate


def _make_png(color, size=(120, 80)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _pixel(png):
    with Image.open(io.BytesIO(png)) as img:
        assert img.format == "PNG"
        img.load()
        return img.convert("RGB").getpixel((img.width // 2, img.height // 2))


def _packet_files(lid):
    run, raw = authoring.packet(lid)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        assert archive.testzip() is None
        files = {name: archive.read(name) for name in archive.namelist()}
    return run, files, json.loads(files["manifest.json"])


def _diagram_figure(sid, page, quote=""):
    return {
        "id": f"fig-{page}",
        "kind": "figure",
        "origin": "source",
        "figure": {
            "kind": "block_diagram",
            "caption": "مخطط من المصدر",
            "nodes": [
                {"id": "a", "label": "G(s)", "x": 100, "y": 100},
                {"id": "b", "label": "Y(s)", "x": 300, "y": 100},
            ],
            "edges": [{"start": "a", "end": "b", "kind": "arrow"}],
        },
        "refs": [{"source_id": sid, "page": page, "quote": quote}],
    }


def _make_pdf(pages):
    """Build a PDF from a list of (text_or_None, rgb_0_to_1_or_None)."""
    with fitz.open() as doc:
        for text, color in pages:
            page = doc.new_page(width=340, height=160)
            if text:
                page.insert_text((15, 25), text, fontsize=10)
            if color is not None:
                page.draw_rect((20, 40, 320, 140), color=color, fill=color)
        return doc.tobytes()


def test_all_image_pdf_packet_and_page_mapping(lecture, tmp_path):
    lid = lecture[1]["id"]
    pdf_bytes = _make_pdf([(None, (1, 0, 0)), (None, (0, 0, 1))])
    sid = sources.register(lid, "scanned.pdf", pdf_bytes, role="primary")["id"]

    # No text extraction performed: pure visual PDF must still build a packet.
    run, files, manifest = _packet_files(lid)
    (entry,) = manifest["sources"]
    assert [p["page"] for p in entry["pages"]] == [1, 2]
    assert all(p["status"] == "visual" and p["file"] is None for p in entry["pages"])
    assert all(p["requires_human_description"] is True for p in entry["pages"])

    # Explicit page -> image mapping matches actual rendered pixels in the ZIP.
    expected_colors = {1: (255, 0, 0), 2: (0, 0, 255)}
    assert {p["page"]: _pixel(files[p["image"]]) for p in entry["pages"]} == expected_colors
    assert {p["page"]: p["file"] for p in entry["page_images"]} == {
        p["page"]: p["image"] for p in entry["pages"]
    }
    assert [g["page"] for g in entry["gaps"]] == [1, 2]
    assert all(g["status"] == "visual" and g["actions"] == ["describe"] for g in entry["gaps"])
    assert [g["source_id"] for g in manifest["gaps"]] == [sid, sid]

    # Shipped schema-examples.json and offline validate_result.py both pass.
    packet_dir = tmp_path / "packet"
    packet_dir.mkdir()
    for name, data in files.items():
        dest = packet_dir / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)

    valid_result = {
        "run_id": run,
        "sections": [{"id": "s1", "title": "رسوم", "blocks": [_diagram_figure(sid, 2)]}],
    }
    (packet_dir / "result.json").write_text(
        json.dumps(valid_result, ensure_ascii=False), encoding="utf-8"
    )
    check = subprocess.run(
        [sys.executable, "validate_result.py", "result.json",
         "--schema", "schema.json", "--manifest", "manifest.json"],
        cwd=packet_dir, text=True, capture_output=True,
    )
    assert check.returncode == 0, check.stdout + check.stderr
    assert json.loads(check.stdout)["valid"] is True

    # Importer accepts visual attribution with quote="" and keeps human-verification gap open.
    preview = authoring.proposal(lid, valid_result)
    assert any("صفحة مرئية بلا نص معتمد" in i["message"] for i in preview["checks"]["issues"])
    assert preview["checks"]["covered_visual_pages"] == 1
    assert preview["checks"]["visual_pages"] == 2
    saved = authoring.import_result(lid, valid_result, preview["revision"])
    assert saved["revision"] == preview["revision"] + 1


def test_control_diagram_only_page_between_text_pages(lecture):
    lid = lecture[1]["id"]
    first_text = "FIRST page with sufficient control systems text content here."
    third_text = "THIRD page with sufficient feedback analysis text content here."
    pdf_bytes = _make_pdf([
        (first_text, None),
        (None, (0, 1, 1)),  # control diagram only, no text layer
        (third_text, None),
    ])
    sid = sources.register(lid, "mixed.pdf", pdf_bytes, role="primary")["id"]
    # OCR succeeds with empty text (no fake OCR invented).
    empty_ocr = Providers(ocr=Transcriber(lambda _: ""))
    sources.extract(sid, providers=empty_ocr)

    run, files, manifest = _packet_files(lid)
    (entry,) = manifest["sources"]
    assert f"originals/{sid}/mixed.pdf" in files
    assert [(p["page"], p["status"]) for p in entry["pages"]] == [
        (1, "text"),
        (2, "visual"),
        (3, "text"),
    ]
    img_path = entry["pages"][1]["image"]
    assert entry["page_images"] == [{"page": 2, "file": img_path}]
    assert _pixel(files[img_path]) == (0, 255, 255)
    assert entry["gaps"] == [{
        "page": 2,
        "status": "visual",
        "reason": entry["gaps"][0]["reason"],
        "actions": ["describe"],
        "image": img_path,
    }]

    schema = result_schema(run)
    # Supported attribution: literal quote from page 1 + empty quote for visual page 2.
    good = {
        "run_id": run,
        "sections": [{
            "id": "s1",
            "title": "تحكم",
            "blocks": [
                {
                    "id": "n1",
                    "kind": "note",
                    "text": "ملاحظة من الصفحة الأولى",
                    "refs": [{"source_id": sid, "page": 1, "quote": "FIRST page"}],
                },
                _diagram_figure(sid, 2, quote=""),
            ],
        }],
    }
    validate_result(good, schema, manifest)
    page1_text = files[entry["pages"][0]["file"]].decode()
    page3_text = files[entry["pages"][2]["file"]].decode()
    assert validate_candidate(
        json.dumps(
            {
                "run_id": run,
                "sections": [{
                    "id": "s1",
                    "title": "تحكم",
                    "blocks": [good["sections"][0]["blocks"][0]],
                }],
            }
        ),
        manifest,
        {sid: {"1": page1_text, "3": page3_text}},
    )

    # Fabricated literal quote on visual-only page 2 must be rejected.
    bad_quote = {
        "run_id": run,
        "sections": [{
            "id": "s1",
            "title": "تحكم",
            "blocks": [_diagram_figure(sid, 2, quote="اقتباس حرفي مختلق")],
        }],
    }
    with pytest.raises(AuthoringValidationError) as err:
        validate_result(bad_quote, schema, manifest)
    assert err.value.errors[0]["code"] == "source.quote"
    with pytest.raises(AuthoringValidationError) as err2:
        validate_candidate(json.dumps(bad_quote), manifest, {sid: {"1": page1_text, "3": page3_text}})
    assert err2.value.errors[0]["code"] == "source.quote"

    # Verbatim exercise citing fabricated text on visual page 2 is rejected offline and flagged as error.
    bad_verbatim = {
        "run_id": run,
        "sections": [{
            "id": "s1",
            "title": "تحكم",
            "blocks": [{
                "id": "q1",
                "kind": "exercise",
                "problem": "سؤال مختلق من الرسم",
                "verbatim": True,
                "refs": [{"source_id": sid, "page": 2, "quote": "سؤال مختلق من الرسم"}],
            }],
        }],
    }
    with pytest.raises(AuthoringValidationError) as err3:
        validate_result(bad_verbatim, schema, manifest)
    assert err3.value.errors[0]["code"] == "source.quote"
    doc = LectureDocument(sections=bad_verbatim["sections"])
    report = sources.source_warnings(doc, lid)
    assert any(i["severity"] == "error" for i in report["issues"])


def test_corrupt_image_and_extraction_failure_gaps(lecture):
    lid = lecture[1]["id"]
    txt_sid = sources.register(lid, "notes.txt", "نص معتمد داعم".encode())["id"]
    sources.extract(txt_sid)
    img_sid = sources.register(lid, "broken.png", _make_png((200, 100, 50)))["id"]
    # Corrupt the stored image after registration.
    store.source_path(img_sid).write_bytes(b"NOT_A_VALID_PNG_IMAGE")

    def fail_ocr(_):
        raise ValueError("SECRET_OCR_DIAGNOSTIC")

    pdf_bytes = _make_pdf([(None, (0, 0, 1))])
    pdf_sid = sources.register(lid, "ocr_fail.pdf", pdf_bytes)["id"]
    with pytest.raises(ValueError, match="تعذر استخراج الصفحات 1"):
        sources.extract(pdf_sid, providers=Providers(ocr=Transcriber(fail_ocr)))
    assert store.one("SELECT method FROM pages WHERE source_id=? AND number=1", (pdf_sid,))["method"] == "extraction_failed"

    _, files, manifest = _packet_files(lid)
    by_id = {s["source_id"]: s for s in manifest["sources"]}

    # Corrupt standalone image: no originals leak, render_failed gap with retry/describe options.
    broken = by_id[img_sid]
    assert not any(f"originals/{img_sid}/" in name for name in files)
    assert broken["pages"] == [] and broken["page_images"] == []
    assert "تعذّر" in broken["original_notice"]
    assert broken["gaps"][0]["status"] == "render_failed"
    assert broken["gaps"][0]["actions"] == ["reprocess", "describe"]

    # Extraction failure PDF: distinct from visual/cleared, preview image still available, safe reason.
    failed = by_id[pdf_sid]
    assert "SECRET_OCR_DIAGNOSTIC" not in json.dumps(manifest, ensure_ascii=False)
    assert failed["pages"][0]["status"] == "extraction_failed"
    assert failed["pages"][0]["file"] is None
    assert _pixel(files[failed["pages"][0]["image"]]) == (0, 0, 255)
    assert failed["gaps"][0]["status"] == "extraction_failed"
    assert failed["gaps"][0]["actions"] == ["reprocess", "describe"]

    # Reprocessing with working OCR clears the extraction failure cleanly.
    sources.extract(pdf_sid, providers=Providers(ocr=Transcriber(lambda _: "نص مستخرج بعد إعادة المعالجة")))
    _, files2, manifest2 = _packet_files(lid)
    recovered = next(s for s in manifest2["sources"] if s["source_id"] == pdf_sid)
    assert recovered["pages"][0]["status"] == "text"
    assert "gaps" not in recovered
    assert "نص مستخرج بعد إعادة المعالجة" in files2[recovered["pages"][0]["file"]].decode()


def test_editor_cleared_text_respected_and_distinguished(lecture):
    lid = lecture[1]["id"]
    raw_marker = "RAW_OCR_MUST_NOT_RETURN"
    sid = sources.register(lid, "notes.txt", raw_marker.encode())["id"]
    sources.extract(sid)
    # Editor intentionally clears page 1 text to blank.
    sources.update_page(sid, 1, "", False)
    sources.extract(sid)
    row = store.one("SELECT raw, corrected, method FROM pages WHERE source_id=? AND number=1", (sid,))
    assert row["raw"] == raw_marker and row["corrected"] == ""

    # Only cleared text page in lecture -> rejected with message distinguishing cleared decision.
    with pytest.raises(ValueError, match="لا يوجد نص.*أفرغ المحرّر"):
        authoring.packet(lid)

    # With another valid text page, packet builds, raw OCR never returns, and gap is marked 'cleared'.
    other = sources.register(lid, "other.txt", "محتوى مسموح".encode())["id"]
    sources.extract(other)
    _, files, manifest = _packet_files(lid)
    cleared = next(s for s in manifest["sources"] if s["source_id"] == sid)
    assert cleared["pages"] == []
    assert cleared["gaps"][0]["status"] == "cleared"
    assert cleared["gaps"][0]["actions"] == ["describe"]  # never auto-reprocess cleared pages
    assert cleared["original_notice"]
    assert all(raw_marker.encode() not in data for data in files.values())

    doc = LectureDocument(sections=[Section(title="s", blocks=[
        Block(kind="note", text="x", refs=[Reference(source_id=sid, page=1, quote=raw_marker)])
    ])])
    report = sources.source_warnings(doc, lid)
    assert any("أفرغ المحرّر" in i["message"] for i in report["issues"])


def test_excluded_visual_page_never_leaks_and_keeps_numbering(lecture):
    lid = lecture[1]["id"]
    pdf_bytes = _make_pdf([
        (None, (1, 0, 0)),
        (None, (1, 0, 1)),  # excluded
        (None, (0, 1, 0)),
    ])
    sid = sources.register(lid, "visual_excluded.pdf", pdf_bytes, role="primary")["id"]
    sources.update_page(sid, 2, None, True)

    run, files, manifest = _packet_files(lid)
    (entry,) = manifest["sources"]
    assert not any(name.startswith("originals/") or "page-0002" in name for name in files)
    assert [p["page"] for p in entry["pages"]] == [1, 3]
    assert {p["page"]: _pixel(files[p["image"]]) for p in entry["pages"]} == {
        1: (255, 0, 0),
        3: (0, 255, 0),
    }
    assert [g["page"] for g in entry["gaps"]] == [1, 3]
    assert entry["original_notice"]

    # Reference to excluded page 2 must be rejected.
    bad = {
        "run_id": run,
        "sections": [{"id": "s1", "title": "رسوم", "blocks": [_diagram_figure(sid, 2)]}],
    }
    with pytest.raises(AuthoringValidationError) as err:
        validate_result(bad, result_schema(run), manifest)
    assert err.value.errors[0]["code"] == "source.scope"


def test_standalone_image_only_packet_and_approved_description(lecture):
    lid = lecture[1]["id"]
    sid = sources.register(lid, "diagram.png", _make_png((10, 200, 10)), role="primary")["id"]
    sources.extract(sid)

    _, files, manifest = _packet_files(lid)
    (entry,) = manifest["sources"]
    assert len(entry["pages"]) == 1 and entry["pages"][0]["status"] == "visual"
    assert _pixel(files[entry["pages"][0]["image"]]) == (10, 200, 10)

    # Human approves description -> becomes approved text with corrected=True and gap closes.
    approved = "وصف معتمد لحلقة تحكم مغلقة ذات تغذية راجعة سالبة."
    sources.update_page(sid, 1, approved, False)
    run2, files2, manifest2 = _packet_files(lid)
    (entry2,) = manifest2["sources"]
    assert entry2["pages"][0]["status"] == "text"
    assert entry2["pages"][0]["corrected"] is True
    assert "gaps" not in entry2
    assert files2[entry2["pages"][0]["file"]].decode() == approved
    good = {
        "run_id": run2,
        "sections": [{
            "id": "s1",
            "title": "تحكم",
            "blocks": [{
                "id": "n1",
                "kind": "note",
                "text": approved,
                "refs": [{"source_id": sid, "page": 1, "quote": "حلقة تحكم مغلقة"}],
            }],
        }],
    }
    assert validate_candidate(json.dumps(good), manifest2, {sid: {"1": approved}})
    bad = json.loads(json.dumps(good))
    bad["sections"][0]["blocks"][0]["refs"][0]["quote"] = "اقتباس غير موجود"
    with pytest.raises(AuthoringValidationError) as err:
        validate_candidate(json.dumps(bad), manifest2, {sid: {"1": approved}})
    assert err.value.errors[0]["code"] == "source.quote"
