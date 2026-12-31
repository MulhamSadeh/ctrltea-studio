"""T12: Preserve LTR operator order for digit-leading Latin equations in RTL Arabic DOCX/PDF export."""
import zipfile

import fitz
from lxml import etree

from ctrltea import exporter, mathml, store
from ctrltea.models import Block, LectureDocument, Section


def _line_tokens(pdf_page, needle):
    """Return left-to-right ordered (x0, text) tokens on the PDF line containing needle."""
    lines = {}
    for w in pdf_page.get_text("words"):
        y = round(w[1] / 6) * 6
        lines.setdefault(y, []).append((w[0], w[4]))
    for y in sorted(lines):
        ordered = sorted(lines[y])
        texts = [t for _, t in ordered]
        if needle in texts:
            return ordered
    raise AssertionError(f"Token {needle!r} not found in PDF lines: {list(lines.values())}")


def _assert_ltr_sequence(tokens, expected):
    xs = []
    search_from = 0
    for token in expected:
        for idx in range(search_from, len(tokens)):
            if tokens[idx][1] == token:
                xs.append(tokens[idx][0])
                search_from = idx + 1
                break
        else:
            raise AssertionError(f"Expected sequence {expected} not found in order within {tokens}")
    assert xs == sorted(xs), f"Tokens {expected} out of LTR order: {list(zip(expected, xs))}"


def test_t12_mixed_arabic_standalone_step_and_native_equations(client, lecture, tmp_path):
    lid = lecture[1]["id"]
    doc = LectureDocument(
        title="اختبار الاتجاه T12",
        course="التحكم الآلي",
        number="01",
        sections=[Section(id="s1", title="معادلات", blocks=[
            Block(
                id="p1",
                kind="explanation",
                title="فقرة مختلطة",
                text="عند الحل نضع 1 + G(s) = 0 ثم نستنتج القطب.",
            ),
            Block(
                id="eq1",
                kind="equation",
                title="معادلة أصلية",
                latex=r"T(s)=\frac{G(s)}{1+G(s)}",
            ),
            Block(
                id="q1",
                kind="exercise",
                title="خطوات الحل",
                problem=r"أوجد القطب عندما \(G(s)=\frac{4}{s+2}\).",
                steps=["1 + G(s) = 0", "2 + 3 = 5", "s + 6 = 0"],
                result="s = -6",
            ),
        ])],
    )
    store.save_document(lid, doc.model_dump(), 0)
    report = exporter.export_lecture(lid, draft=True)
    folder = store.DATA / "exports" / report["export_id"]
    docx_path = folder / "lecture.docx"
    pdf_path = folder / "lecture.pdf"

    # 1) DOCX XML keeps RTL paragraphs, LTR math runs, and clean native OMML.
    with zipfile.ZipFile(docx_path) as z:
        assert z.testzip() is None
        root = etree.fromstring(z.read("word/document.xml"))
        omaths = root.findall(".//m:oMath", mathml.NS)
        assert len(omaths) == 2
        for omath in omaths:
            assert "\u200e" not in "".join(omath.itertext())
            assert "\u2066" not in "".join(omath.itertext())
        all_text = "".join(root.itertext())
        assert "1 + G(s) = 0" in all_text
        # Paragraph containing the mixed Arabic equation remains bidi=1 (RTL).
        mixed_p = next(
            p for p in root.findall(".//w:p", mathml.NS)
            if "عند الحل نضع" in "".join(p.itertext())
        )
        bidi = mixed_p.find("w:pPr/w:bidi", mathml.NS)
        assert bidi is not None and bidi.get("{" + mathml.NS["w"] + "}val") == "1"

    # 2) Rendered PDF has exact LTR operator order and RTL surrounding Arabic.
    with fitz.open(pdf_path) as pdf:
        assert len(pdf) >= 2
        page = pdf[1]
        full_pdf_text = page.get_text("text")
        assert "\u2066" not in full_pdf_text and "\u2069" not in full_pdf_text

        # Find all lines containing 'G(s)' -> one mixed Arabic paragraph and one standalone step.
        lines = {}
        for w in page.get_text("words"):
            y = round(w[1] / 6) * 6
            lines.setdefault(y, []).append((w[0], w[4]))
        gs_lines = [sorted(lines[y]) for y in sorted(lines) if any(t == "G(s)" for _, t in lines[y])]
        assert len(gs_lines) == 2, f"Expected mixed + step G(s) lines, got {gs_lines}"

        # Mixed Arabic line: '1 + G(s) = 0' is LTR, with 'عند' to its right and 'ثم' to its left.
        mixed_line = next(line for line in gs_lines if any(t == "عند" for _, t in line))
        _assert_ltr_sequence(mixed_line, ["1", "+", "G(s)", "=", "0"])
        x_end_eq = next(x for x, t in mixed_line if t == "0")
        x_start_eq = next(x for x, t in mixed_line if t == "1")
        x_arabic_before = next(x for x, t in mixed_line if t == "عند")
        x_arabic_after = next(x for x, t in mixed_line if t == "ثم")
        assert x_arabic_before > x_end_eq
        assert x_arabic_after < x_start_eq

        # Standalone equation step: '1 + G(s) = 0' strictly LTR.
        step_line = next(line for line in gs_lines if not any(t == "عند" for _, t in line))
        _assert_ltr_sequence(step_line, ["1", "+", "G(s)", "=", "0"])

        # Pure digit equation step and letter-leading step also strictly LTR.
        _assert_ltr_sequence(_line_tokens(page, "3"), ["2", "+", "3", "=", "5"])
        _assert_ltr_sequence(_line_tokens(page, "6"), ["s", "+", "6", "=", "0"])


def test_t13_1_currency_ranges_and_mixed_equations_preserve_ltr_order(client, lecture):
    from ctrltea.text_layout import direction_runs

    # Each currency expression is segmented as one logical LTR unit.
    for expr in ("$5–$10", "$5", "$10.50", "€10–€20"):
        assert list(direction_runs(f"السعر {expr} فقط.")) == [
            (False, "السعر "),
            (True, expr),
            (False, " فقط."),
        ]

    lid = lecture[1]["id"]
    doc = LectureDocument(
        title="اختبار العملات T13.1",
        course="التحكم الآلي",
        number="01",
        sections=[Section(id="s1", title="العملات والمعادلات", blocks=[
            Block(id="c1", kind="explanation", title="نطاق دولار", text="السعر بين $5–$10 للنسخة الواحدة."),
            Block(id="c2", kind="explanation", title="دولار مفرد", text="رسوم التسليم $5 فقط."),
            Block(id="c3", kind="explanation", title="دولار عشري", text="السعر المعدّل $10.50 شامل الضريبة."),
            Block(id="c4", kind="explanation", title="نطاق يورو", text="التكلفة المتوقعة €10–€20 حالياً."),
            Block(
                id="c5",
                kind="explanation",
                title="عملة ومعادلات معاً",
                text=r"عند الحل نضع 1 + G(s) = 0 مع \(T(s)=\frac{G(s)}{1+G(s)}\) والسعر $5–$10 ثم €10–€20.",
            ),
        ])],
    )
    store.save_document(lid, doc.model_dump(), 0)
    report = exporter.export_lecture(lid, draft=True)
    folder = store.DATA / "exports" / report["export_id"]
    docx_path = folder / "lecture.docx"
    pdf_path = folder / "lecture.pdf"

    # DOCX XML keeps exact currency strings, RTL paragraphs, and clean OMML.
    with zipfile.ZipFile(docx_path) as z:
        assert z.testzip() is None
        root = etree.fromstring(z.read("word/document.xml"))
        all_text = "".join(root.itertext())
        for expected in ("$5–$10", "$5", "$10.50", "€10–€20", "1 + G(s) = 0"):
            assert expected in all_text
        omaths = root.findall(".//m:oMath", mathml.NS)
        assert len(omaths) == 1
        assert "\u200e" not in "".join(omaths[0].itertext())
        # Mixed paragraph containing both currency and equations remains RTL (bidi=1).
        mixed_p = next(
            p for p in root.findall(".//w:p", mathml.NS)
            if "عند الحل نضع" in "".join(p.itertext())
        )
        assert mixed_p.find("w:pPr/w:bidi", mathml.NS).get("{" + mathml.NS["w"] + "}val") == "1"

    # Rendered PDF preserves exact logical order for every currency expression and equation.
    with fitz.open(pdf_path) as pdf:
        assert len(pdf) >= 2
        page = pdf[1]
        lines = {}
        for w in page.get_text("words"):
            y = round(w[1] / 6) * 6
            lines.setdefault(y, []).append((w[0], w[4]))
        all_lines = [sorted(lines[y]) for y in sorted(lines)]

        def line_texts(needle):
            found = [line for line in all_lines if any(t == needle for _, t in line)]
            assert found, f"Missing {needle!r} in PDF lines: {[[t for _, t in ln] for ln in all_lines]}"
            return found

        # Standalone currency cases: single intact LTR tokens, never reversed as 10$–5$.
        assert line_texts("$5–$10")
        assert line_texts("$5")
        assert line_texts("$10.50")
        assert line_texts("€10–€20")
        full_text = page.get_text("text")
        assert "10$–5$" not in full_text and "20€–10€" not in full_text

        # Mixed Arabic line with currency + equation: both stay LTR inside RTL prose.
        mixed_line = next(ln for ln in line_texts("G(s)") if any(t == "عند" for _, t in ln))
        _assert_ltr_sequence(mixed_line, ["1", "+", "G(s)", "=", "0"])
        assert next(x for x, t in mixed_line if t == "عند") > next(x for x, t in mixed_line if t == "0")

