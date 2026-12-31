"""T11: End-to-end isolated acceptance tests covering the full Ctrl+Tea workflow with mock providers."""
import io
import json
import re
import subprocess
import sys
import zipfile

import fitz
import pytest
from lxml import etree
from PIL import Image

from ctrltea import authoring, engines, exporter, mathml, sources, store
from ctrltea.author_validation import AuthoringValidationError, result_schema, validate_result
from ctrltea.models import Block, LectureDocument, Reference, Section


EXCLUDED_SECRET = "T11_PRIVATE_EXCLUDED_PAGE"
STYLE_MARKER = "T11_CUSTOM_STYLE_MARKER"
LAW_TEXT = "Closed-loop law: T(s) = G(s) / (1 + G(s)) where G(s) = 4 / (s + 2). (a) Find the pole. (b) Sketch the step response."
PAGE4_TEXT = "Steady-state error check for unity negative feedback systems."


def _control_pdf():
    with fitz.open() as doc:
        p1 = doc.new_page(width=400, height=180)
        p1.insert_text((15, 25), LAW_TEXT, fontsize=8)
        p2 = doc.new_page(width=400, height=180)
        p2.draw_rect((40, 40, 320, 140), color=(0, 1, 1), fill=(0, 1, 1))  # control diagram only
        p3 = doc.new_page(width=400, height=180)
        p3.insert_text((15, 25), f"{EXCLUDED_SECRET} - confidential exam page content.", fontsize=8)
        p3.draw_rect((40, 40, 200, 120), color=(1, 0, 1), fill=(1, 0, 1))
        p4 = doc.new_page(width=400, height=180)
        p4.insert_text((15, 25), PAGE4_TEXT, fontsize=8)
        return doc.tobytes()


def _pixel(png):
    with Image.open(io.BytesIO(png)) as img:
        assert img.format == "PNG"
        img.load()
        return img.convert("RGB").getpixel((img.width // 2, img.height // 2))


def test_t11_new_zip_and_legacy_result_import(client, lecture):
    lid = lecture[1]["id"]
    sid = sources.register(lid, "legacy.txt", "مادة محاضرة قديمة".encode(), role="primary")["id"]
    sources.extract(sid)
    run, raw = authoring.packet(lid)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        names = set(archive.namelist())
        assert {"START-HERE.txt", "instructions.txt", "schema.json", "manifest.json",
                "validate_result.py", "schema-examples.json", "README.txt"} <= names
        manual = archive.read("instructions.txt").decode("utf-8")
        for ref in re.findall(r"\]\((references/[\w-]+\.md)\)", manual):
            assert ref in names and archive.read(ref)
        assert "references/quality-report-template.md" in names

    # Legacy result without extra metadata or report still imports cleanly.
    legacy_payload = {
        "run_id": run,
        "sections": [{
            "id": "sec-legacy",
            "title": "قسم قديم",
            "blocks": [{
                "id": "blk-legacy",
                "kind": "explanation",
                "text": "مادة محاضرة قديمة",
                "refs": [{"source_id": sid, "page": 1, "quote": "مادة محاضرة قديمة"}],
            }],
        }],
    }
    saved = client.post(
        f"/api/lectures/{lid}/authoring/import",
        json={"result": legacy_payload, "revision": 0},
    )
    assert saved.status_code == 200, saved.text


def test_t11_full_control_cycle_law_visual_two_branch_excluded_export(client, lecture, tmp_path, monkeypatch):
    lid = lecture[1]["id"]
    sid = sources.register(lid, "control_t11.pdf", _control_pdf(), role="primary")["id"]
    sources.extract(sid, providers=sources.Providers(ocr=sources.Providers.ocr.__class__(lambda _: "")))
    sources.update_page(sid, 3, None, True)  # Exclude page 3

    custom_style = f"أسلوب مخصص للتدقيق: {STYLE_MARKER}"
    assert client.put("/api/studio/style", json={"profile": custom_style}).status_code == 200

    # 1) Export manual ZIP and inspect contents.
    run, zip_bytes = authoring.packet(lid, preferences="حافظ على الرموز والتسلسل.")
    packet_dir = tmp_path / "packet"
    packet_dir.mkdir()
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
        assert archive.testzip() is None
        files = {name: archive.read(name) for name in archive.namelist()}
        archive.extractall(packet_dir)

    assert not any(name.startswith("originals/") or "page-0003" in name for name in files)
    assert all(EXCLUDED_SECRET.encode() not in data for data in files.values())
    assert STYLE_MARKER.encode() in files["style.txt"]
    manifest = json.loads(files["manifest.json"])
    (src_entry,) = manifest["sources"]
    assert [(p["page"], p["status"]) for p in src_entry["pages"]] == [
        (1, "text"),
        (2, "visual"),
        (4, "text"),
    ]
    assert _pixel(files[src_entry["pages"][1]["image"]]) == (0, 255, 255)

    # 2) Author a sample result following packet instructions (intentionally omitting branch b).
    result = {
        "run_id": run,
        "sections": [{
            "id": "s-ctrl",
            "title": "تحليل نظام التغذية الراجعة",
            "complete": False,
            "blocks": [
                {
                    "id": "eq1",
                    "kind": "equation",
                    "title": "قانون الحلقة المغلقة",
                    "latex": r"T(s)=\frac{G(s)}{1+G(s)}",
                    "refs": [{"source_id": sid, "page": 1, "quote": "T(s) = G(s) / (1 + G(s))"}],
                },
                {
                    "id": "fig1",
                    "kind": "figure",
                    "origin": "source",
                    "figure": {
                        "kind": "block_diagram",
                        "caption": "مخطط التغذية الراجعة من الصفحة 2",
                        "nodes": [
                            {"id": "r", "label": "R(s)", "x": 80, "y": 100},
                            {"id": "g", "label": "G(s)", "x": 240, "y": 100},
                            {"id": "y", "label": "Y(s)", "x": 400, "y": 100},
                        ],
                        "edges": [
                            {"start": "r", "end": "g", "kind": "arrow"},
                            {"start": "g", "end": "y", "kind": "arrow"},
                        ],
                    },
                    "refs": [{"source_id": sid, "page": 2, "quote": ""}],
                },
                {
                    "id": "q1",
                    "kind": "exercise",
                    "title": "سؤال التغذية الراجعة",
                    "problem": "(a) Find the pole.",
                    "steps": ["1 + G(s) = 0", "s + 6 = 0"],
                    "result": "s = -6",
                    "refs": [{"source_id": sid, "page": 1, "quote": "(a) Find the pole."}],
                },
                {
                    "id": "n4",
                    "kind": "explanation",
                    "title": "خطأ الحالة المستقرة",
                    "text": "يتحقق النظام من خطأ الحالة المستقرة للتغذية الراجعة السالبة الوحدوية.",
                    "refs": [{"source_id": sid, "page": 4, "quote": PAGE4_TEXT}],
                },
            ],
        }],
    }
    (packet_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")

    # 3) Offline structural validation.
    proc = subprocess.run(
        [sys.executable, "validate_result.py", "result.json",
         "--schema", "schema.json", "--manifest", "manifest.json"],
        cwd=packet_dir, text=True, capture_output=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["valid"] is True

    # 4) Preview & import into isolated temp DB.
    preview = authoring.proposal(lid, result)
    assert any("صفحة مرئية بلا نص معتمد" in i["message"] for i in preview["checks"]["issues"])
    saved = authoring.import_result(lid, result, preview["revision"])
    rev = saved["revision"]

    # 5) Stale revision & verbatim tampering & scoped wrong ID checks.
    with pytest.raises(store.Conflict):
        authoring.import_result(lid, result, preview["revision"])
    bad_verbatim = {
        "run_id": run,
        "sections": [{
            "id": "s-ctrl",
            "title": "س",
            "blocks": [{
                "id": "qv",
                "kind": "exercise",
                "problem": "سؤال محرّف",
                "verbatim": True,
                "refs": [{"source_id": sid, "page": 1, "quote": "(a) Find the pole."}],
            }],
        }],
    }
    with pytest.raises(AuthoringValidationError) as v_err:
        validate_result(bad_verbatim, result_schema(run), manifest)
    assert v_err.value.errors[0]["code"] == "source.verbatim"

    # Scoped block packet rejects wrong block ID and leaves untouched siblings intact.
    _, block_zip = authoring.packet(lid, block_id="n4")
    with zipfile.ZipFile(io.BytesIO(block_zip)) as bz:
        b_manifest = json.loads(bz.read("manifest.json"))
        b_schema = json.loads(bz.read("schema.json"))
        b_target = json.loads(bz.read("block-target.json"))
    wrong_id_result = {
        "run_id": b_manifest["run_id"],
        "sections": [{
            "id": "s-ctrl", "title": "س",
            "blocks": [{"id": "q1", "kind": "explanation", "text": "خطأ", "refs": [{"source_id": sid, "page": 4, "quote": PAGE4_TEXT}]}],
        }],
    }
    with pytest.raises(AuthoringValidationError):
        validate_result(wrong_id_result, b_schema, b_manifest, target=b_target)

    # 6) Review with mock provider + explicit claims: missing branch (b) is surfaced even though page 1 is referenced.
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    review_reqs = []

    def review_agent(req):
        review_reqs.append(req)
        return json.dumps({
            "issues": [
                {
                    "target": "q1", "category": "coverage", "severity": "low",
                    "description": "الفرع (a) موجود", "evidence": "(a) Find the pole.",
                    "suggestion": "لا تعديل", "field": "", "replacement": "",
                    "source_id": sid, "page": 1, "claim_id": "C1a", "coverage_status": "مكتمل",
                },
                {
                    "target": "", "category": "coverage", "severity": "high",
                    "description": "الفرع (b) مفقود رغم وجود مرجع للصفحة 1",
                    "evidence": "(b) Sketch the step response.",
                    "suggestion": "أضف الفرع (b) وحله", "field": "", "replacement": "",
                    "source_id": sid, "page": 1, "claim_id": "C1b", "coverage_status": "مفقود",
                },
            ]
        }, ensure_ascii=False)

    monkeypatch.setattr(engines, "agent", lambda *_: review_agent)
    rev_res = client.post(
        f"/api/studio/{lid}/review",
        json={
            "revision": rev,
            "consent": True,
            "include_images": True,
            "claims": [
                {"id": "C1a", "source_id": sid, "page": 1, "requirement": "الفرع (a)"},
                {"id": "C1b", "source_id": sid, "page": 1, "requirement": "الفرع (b)"},
                {"id": "C3ex", "source_id": sid, "page": 3, "requirement": "صفحة مستبعدة"},
            ],
        },
    )
    assert rev_res.status_code == 200, rev_res.text
    report = rev_res.json()
    assert all(STYLE_MARKER in r.context["style"] for r in review_reqs)
    assert all(STYLE_MARKER not in json.dumps(r.context["pages"], ensure_ascii=False) for r in review_reqs)
    assert all(STYLE_MARKER not in json.dumps(r.context["sources"], ensure_ascii=False) for r in review_reqs)
    assert all(EXCLUDED_SECRET not in json.dumps(r.context, ensure_ascii=False) for r in review_reqs)
    cr = report["coverage_report"]
    assert cr["page_inventory"]["referenced_text_pages"] == cr["page_inventory"]["text_pages"] == 2
    assert cr["claim_counts"]["مفقود"] == 1
    assert cr["claim_counts"]["excluded"] == 1
    assert "100%" not in json.dumps(cr, ensure_ascii=False)

    # 7) Export DOCX + PDF and verify structurally.
    exp = exporter.export_lecture(lid, draft=True)
    folder = store.DATA / "exports" / exp["export_id"]
    docx_path = folder / "lecture.docx"
    pdf_path = folder / "lecture.pdf"
    assert docx_path.is_file() and docx_path.stat().st_size > 0
    assert pdf_path.is_file() and pdf_path.stat().st_size > 0

    with zipfile.ZipFile(docx_path) as dz:
        assert dz.testzip() is None
        xml_bytes = dz.read("word/document.xml")
        root = etree.fromstring(xml_bytes)
        # Native OMML equation present.
        assert len(root.findall(".//m:oMath", mathml.NS)) >= 1
        # Embedded figure media present.
        assert any(name.startswith("word/media/") for name in dz.namelist())
        # Arabic text and RTL bidi flags present.
        assert "تحليل نظام التغذية الراجعة" in "".join(root.itertext())
        assert b"w:bidi" in xml_bytes or b"w:rtl" in xml_bytes

    with fitz.open(pdf_path) as pdf:
        assert len(pdf) >= 1
        png = pdf[0].get_pixmap(dpi=100).tobytes("png")
        assert png.startswith(b"\x89PNG")


def test_t11_all_image_pdf_and_style_in_integrated_author(client, lecture, monkeypatch):
    lid = lecture[1]["id"]
    custom_style = f"أسلوب مخصص: {STYLE_MARKER}"
    assert client.put("/api/studio/style", json={"profile": custom_style}).status_code == 200
    with fitz.open() as doc:
        for color in ((1, 0, 0), (0, 0, 1)):
            doc.new_page(width=240, height=120).draw_rect((20, 20, 220, 100), color=color, fill=color)
        pdf_bytes = doc.tobytes()
    sid = sources.register(lid, "pure_images.pdf", pdf_bytes, role="primary")["id"]

    # Manual ZIP works without fake OCR and marks human-description limits.
    _, raw = authoring.packet(lid)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    (entry,) = manifest["sources"]
    assert [p["page"] for p in entry["pages"]] == [1, 2]
    assert all(p["status"] == "visual" and p["requires_human_description"] is True for p in entry["pages"])

    # Integrated author receives custom style marker outside pages/sources.
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    author_reqs = []

    def author_agent(req):
        author_reqs.append(req)
        return json.dumps({
            "run_id": req.context["manifest"]["run_id"],
            "sections": [{
                "id": "s1", "title": "رسوم",
                "blocks": [{
                    "id": "fig1", "kind": "figure", "origin": "source",
                    "figure": {
                        "kind": "block_diagram", "caption": "مخطط",
                        "nodes": [{"id": "a", "label": "G", "x": 80, "y": 80},
                                  {"id": "b", "label": "Y", "x": 220, "y": 80}],
                        "edges": [{"start": "a", "end": "b", "kind": "arrow"}],
                    },
                    "refs": [{"source_id": sid, "page": 1, "quote": ""}],
                }],
            }],
        }, ensure_ascii=False)

    monkeypatch.setattr(engines, "agent", lambda *_: author_agent)
    res = client.post(
        f"/api/studio/{lid}/author",
        json={"revision": 0, "consent": True, "include_images": True},
    )
    assert res.status_code == 200, res.text
    assert STYLE_MARKER in author_reqs[0].context["style"]
    assert STYLE_MARKER not in json.dumps(author_reqs[0].context["pages"], ensure_ascii=False)
