"""Focused T25.7 regressions: distinct reference selection, cover numbering, and SVG figure export."""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import fitz
from docx import Document
from lxml import etree

from ctrltea import exporter, figures, reference_retrieval, sources, store, studio_api
from ctrltea.models import Block, Figure, LectureDocument, Reference, Section


def _pdf_bytes(*pages: str) -> bytes:
    with fitz.open() as doc:
        for text in pages:
            page = doc.new_page(width=595, height=842)
            if text:
                page.insert_text((50, 100), text, fontsize=12)
        return doc.tobytes()


def _docx_bytes(*paragraphs: str) -> bytes:
    doc = Document()
    for p in paragraphs:
        doc.add_paragraph(p)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _upload_final(client, cid: str, lid: str, position: int, data: bytes, ext: str = "docx", expected: int = 0):
    payload = {"confirm": "true", "corrected": "true", "position": str(position)}
    if expected:
        payload["expected"] = str(expected)
        payload["expected_lid"] = lid
    r = client.post(
        f"/api/courses/{cid}/finals",
        files={"file": (f"final-{position}.{ext}", data)},
        data=payload,
    )
    assert r.is_success, r.text
    return r.json()


def test_t25_7_math_normalization_distinguishes_subscripts():
    _, m_neg_unicode = reference_retrieval.extract_concepts("N₋₁ = r")
    _, m_neg_minus = reference_retrieval.extract_concepts("N−1=r")
    _, m_neg_latex = reference_retrieval.extract_concepts("N_{-1} = r")
    _, m_pos_unicode = reference_retrieval.extract_concepts("N₁ = r")
    _, m_pos_latex = reference_retrieval.extract_concepts("N_{1} = r")

    assert "N-1=r" in m_neg_unicode
    assert "N-1=r" in m_neg_minus
    assert "N-1=r" in m_neg_latex
    assert "N1=r" in m_pos_unicode
    assert "N1=r" in m_pos_latex
    assert not (m_neg_unicode & m_pos_unicode)
    assert not (m_neg_latex & m_pos_latex)


def test_t25_7_selection_displaces_redundant_keeps_complementary_and_syncs_packet(client):
    cid = client.post("/api/courses", json={"name": "ControlCourse"}).json()["id"]
    other_cid = client.post("/api/courses", json={"name": "OtherCourse"}).json()["id"]

    l11 = client.post(f"/api/courses/{cid}/lectures", json={"title": "L11", "number": "11"}).json()
    l14 = client.post(f"/api/courses/{cid}/lectures", json={"title": "L14", "number": "14"}).json()
    l15 = client.post(f"/api/courses/{cid}/lectures", json={"title": "L15", "number": "15"}).json()
    l16 = client.post(f"/api/courses/{cid}/lectures", json={"title": "L16", "number": "16"}).json()
    other_l1 = client.post(f"/api/courses/{other_cid}/lectures", json={"title": "Other L1", "number": "1"}).json()

    # L11: strong steady-state exercise + redundant heading repeating the same matched concepts
    _upload_final(
        client,
        cid,
        l11["id"],
        11,
        _docx_bytes(
            "Find error transfer function and calculate steady state error for fixed angle",
            "Steady state error for fixed angle",
        ),
    )
    # L14: Nyquist stability criterion (distinct missing concept from L11)
    _upload_final(
        client,
        cid,
        l14["id"],
        14,
        _docx_bytes("Closed loop linear system is stable iff algebraic sum of encirclements equals unstable poles"),
    )
    # Stale revision check: replace L14 revision 1 with revision 2 containing a distinct marker
    _upload_final(
        client,
        cid,
        l14["id"],
        14,
        _docx_bytes(
            "Closed loop linear system is stable iff algebraic sum of encirclements equals unstable poles rev2",
        ),
        expected=1,
    )
    # Future final (L16 > L15) must be excluded
    _upload_final(
        client,
        cid,
        l16["id"],
        16,
        _docx_bytes("Future closed loop linear system steady state error contour closure"),
    )
    # Unrelated course final must be excluded
    _upload_final(
        client,
        other_cid,
        other_l1["id"],
        1,
        _docx_bytes("Unrelated course closed loop linear system steady state error contour closure"),
    )

    lid = l15["id"]
    primary = sources.register(
        lid,
        "notes.md",
        (
            "Find error transfer function and calculate steady state error for fixed angle. "
            "Closed loop linear system is stable iff algebraic sum of encirclements equals unstable poles. "
            "Contour closure around critical point with discontinuity."
        ).encode(),
        role="primary",
    )
    sources.extract(primary["id"])

    prev = sources.register(
        lid,
        "prev-15.txt",
        "Contour closure around critical point with discontinuity and negative semicircle.".encode(),
        role="previous",
    )
    sources.extract(prev["id"])

    # External authoring.zip/references.json and integrated author_plan approved_references must match
    pkt_res = client.post(f"/api/lectures/{lid}/authoring/packet", json={})
    assert pkt_res.is_success, pkt_res.text
    with zipfile.ZipFile(io.BytesIO(pkt_res.content)) as z:
        ext_refs = json.loads(z.read("references.json"))

    plan = studio_api.author_plan(
        lid,
        studio_api.Scope(revision=0),
        {"provider": "runner", "model": "test", "endpoint": ""},
    )
    int_refs = plan.context["approved_references"]
    assert ext_refs == int_refs
    assert ext_refs["fallback"] is False
    examples = ext_refs["examples"]
    assert len(examples) == 3

    texts = [e["text"] for e in examples]
    assert any("Find error transfer function" in t for t in texts)
    assert any("Contour closure" in t for t in texts)
    assert any("rev2" in t for t in texts)
    # Redundant heading, stale revision 1, future L16, and unrelated course must all be absent
    assert not any(t.strip() == "Steady state error for fixed angle" for t in texts)
    assert not any("Future closed loop" in t for t in texts)
    assert not any("Unrelated course" in t for t in texts)
    assert all(e["course_id"] == cid for e in examples)
    assert all(e["revision"] in (None, 2) for e in examples if e["lecture_id"] == l14["id"])
    assert all(e["role"] == "previous" for e in examples if "Contour closure" in e["text"])

    # Determinism check
    assert reference_retrieval.for_lecture(lid) == ext_refs


def test_t25_7_complementary_same_topic_preserved_and_no_match_fallback(client):
    cid = client.post("/api/courses", json={"name": "MathCourse"}).json()["id"]
    l1 = client.post(f"/api/courses/{cid}/lectures", json={"title": "L1", "number": "1"}).json()
    l2 = client.post(f"/api/courses/{cid}/lectures", json={"title": "L2", "number": "2"}).json()
    l3 = client.post(f"/api/courses/{cid}/lectures", json={"title": "L3", "number": "3"}).json()

    _upload_final(
        client,
        cid,
        l1["id"],
        1,
        _docx_bytes(
            "Stability criterion holds when K > 0 for minimum phase",
            "Stability criterion holds when K < 0 for nonminimum phase",
        ),
    )
    s2 = sources.register(
        l2["id"],
        "notes.md",
        "Stability criterion holds when K > 0 and K < 0 for phase systems.".encode(),
        role="primary",
    )
    sources.extract(s2["id"])
    res = reference_retrieval.for_lecture(l2["id"])
    assert not res["fallback"]
    kept_texts = [e["text"] for e in res["examples"]]
    assert any("K > 0" in t for t in kept_texts)
    assert any("K < 0" in t for t in kept_texts)

    # No relevant matches -> fallback=True, empty examples (never fill with irrelevant text)
    s3 = sources.register(
        l3["id"],
        "unrelated.md",
        "Quantum harmonic oscillator eigenvalue derivation.".encode(),
        role="primary",
    )
    sources.extract(s3["id"])
    empty = reference_retrieval.for_lecture(l3["id"])
    assert empty["fallback"] is True and empty["examples"] == []


def test_t25_7_cover_numbering_gaps_missing_and_conflict(client, tmp_path):
    cid = client.post("/api/courses", json={"name": "تحكم1"}).json()["id"]
    # Course with gaps: lectures 1, 15, and 21 (NOT 1, 2, 3!)
    for num, title in [("1", "مقدمة"), ("15", "المحاضرة الخامسة عشر"), ("21", "المحاضرة 21: تصميم")]:
        lec = client.post(f"/api/courses/{cid}/lectures", json={"title": title, "number": num}).json()
        doc = LectureDocument(
            title=title,
            course="تحكم1",
            number=lec["document"]["number"],
            sections=[
                Section(id="s1", title="القسم الأول", blocks=[Block(kind="explanation", text="محتوى 1.")]),
                Section(id="s2", title="القسم الثاني", blocks=[Block(kind="explanation", text="محتوى 2.")]),
            ],
        )
        docx_path = tmp_path / f"lec-{num}.docx"
        report = exporter.build_docx(doc, docx_path, draft=True)
        expected = f"{int(num):02d}"
        assert report["cover_number"] == expected
        assert "cover_warning" not in report
        with zipfile.ZipFile(docx_path) as z:
            raw_xml = z.read("word/document.xml")
            plain = "".join(etree.fromstring(raw_xml).itertext())
            assert f"المحاضرة {expected}" in plain
            # Section numbering 01 / 02 in contents preserved
            xml_str = raw_xml.decode("utf-8")
            assert ">01<" in xml_str and ">02<" in xml_str

    # Missing number -> omitted subtitle + warning (never default 01)
    missing_lec = client.post(f"/api/courses/{cid}/lectures", json={"title": "المحاضرة الخامسة عشر"}).json()
    assert missing_lec["document"]["number"] == ""
    missing_doc = LectureDocument(
        title="المحاضرة الخامسة عشر",
        course="تحكم1",
        number="",
        sections=[Section(id="s1", title="القسم الأول", blocks=[Block(kind="explanation", text="نص")])],
    )
    missing_docx = tmp_path / "missing.docx"
    missing_report = exporter.build_docx(missing_doc, missing_docx, draft=True)
    assert missing_report["cover_number"] is None
    assert "cover_warning" in missing_report
    with zipfile.ZipFile(missing_docx) as z:
        plain = "".join(etree.fromstring(z.read("word/document.xml")).itertext())
        assert "المحاضرة 01" not in plain

    # Conflicting number (title says 15, number says 01) -> omitted subtitle + warning
    conflict_doc = LectureDocument(
        title="المحاضرة الخامسة عشر",
        course="تحكم1",
        number="01",
        sections=[Section(id="s1", title="القسم الأول", blocks=[Block(kind="explanation", text="نص")])],
    )
    conflict_docx = tmp_path / "conflict.docx"
    conflict_report = exporter.build_docx(conflict_doc, conflict_docx, draft=True)
    assert conflict_report["cover_number"] is None
    assert "تعارض" in conflict_report["cover_warning"]
    with zipfile.ZipFile(conflict_docx) as z:
        plain = "".join(etree.fromstring(z.read("word/document.xml")).itertext())
        assert "المحاضرة 01" not in plain


def test_t25_7_svg_outline_preserves_symbols_and_avoids_duplicate_arabic_caption(client, lecture, tmp_path):
    _, lec = lecture
    sample_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="760" height="440" viewBox="0 0 760 440">'
        '<rect width="760" height="440" fill="white"/>'
        '<line x1="60" y1="220" x2="520" y2="220" stroke="#8B3F25" stroke-width="2" stroke-dasharray="6 4"/>'
        '<text x="300" y="24" font-size="14" font-weight="bold" text-anchor="middle" fill="#8B3F25">'
        'منحني نايكوست عند k=10 (قيمة توضيحية)</text>'
        '<text x="300" y="410" font-size="12" text-anchor="middle" fill="#3E3932">Re G(jω)</text>'
        '<text x="18" y="220" font-size="12" text-anchor="middle" fill="#3E3932" transform="rotate(-90 18 220)">Im G(jω)</text>'
        '<text x="90" y="430" font-size="11" fill="#3E3932">ω &gt; 0</text>'
        '<text x="200" y="430" font-size="11" fill="#B02A2A">critical (−1, 0)</text>'
        '<text x="350" y="430" font-size="11" fill="#3E3932">k = 10, 30, 40</text>'
        "</svg>"
    )

    # With external native RTL caption: duplicate Arabic <text> title removed, all technical text outlined
    out_with_caption = figures.prepare_svg_for_export(sample_svg, caption="منحني نايكوست عند k=10")
    assert "<text" not in out_with_caption
    assert 'stroke-dasharray="6 4"' in out_with_caption
    assert "#8b3f25" in out_with_caption.lower() and "#b02a2a" in out_with_caption.lower()

    # Without external caption: Arabic title is preserved as shaped vector paths (not dropped)
    out_no_caption = figures.prepare_svg_for_export(sample_svg, caption="")
    assert "<text" not in out_no_caption
    assert len(out_no_caption) > len(out_with_caption)

    # End-to-end DOCX + PDF export with real figure block
    src = sources.register(lec["id"], "notes.txt", "nyquist plot k=10".encode())
    sources.extract(src["id"])
    doc = LectureDocument(
        title="المحاضرة الخامسة عشر",
        course="تحكم1",
        number="15",
        sections=[
            Section(
                id="s1",
                title="نايكوست",
                blocks=[
                    Block(
                        kind="figure",
                        figure=Figure(kind="svg", svg=sample_svg, caption="منحني نايكوست عند k=10"),
                        refs=[Reference(source_id=src["id"])],
                    )
                ],
            )
        ],
    )
    out_docx = tmp_path / "plot.docx"
    report = exporter.build_docx(doc, out_docx, draft=True)
    assert report["figures"] == 1 and report["cover_number"] == "15"
    with zipfile.ZipFile(out_docx) as z:
        embedded_svg = z.read("word/media/vector1.svg").decode("utf-8")
        assert "<text" not in embedded_svg
        assert 'stroke-dasharray="6 4"' in embedded_svg
    pdf = exporter.to_pdf(out_docx)
    with fitz.open(pdf) as d:
        assert len(d) == 2
        assert len(d[1].get_images()) >= 1 or len(d[1].get_drawings()) > 10
