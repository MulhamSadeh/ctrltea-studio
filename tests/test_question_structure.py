import io
import re
import zipfile

import fitz
from docx import Document

from ctrltea import authoring, editorial, sources
from ctrltea.exporter import build_docx, to_pdf
from ctrltea.models import Block, LectureDocument, Section


def test_question_guidance_in_new_packet_and_internal_prompts(lecture):
    lid = lecture[1]["id"]
    source = sources.register(lid, "lecture.txt", "طيب، ليش بيزيد التيار؟".encode())
    sources.extract(source["id"])
    _, data = authoring.packet(lid)
    with zipfile.ZipFile(io.BytesIO(data)) as packet:
        assert "exercise" in packet.read("START-HERE.txt").decode()
        assert "`exercise`" in packet.read("instructions.txt").decode()
        assert "السؤال الشفهي" in packet.read("references/academic-writing.md").decode()
        guidance = packet.read("editorial-v2.txt").decode()
        assert guidance in editorial.author_rules()
        for rule in ("مسألة رياضية أو عددية", "سؤال نظري", "اشتقاق أو برهان",
                     "تحليل أو رسم", "توضيح قصير", "السؤال الشفهي", "verbatim", "خارج الصندوق"):
            assert rule in guidance
    for name in ("review", "review-synthesis"):
        review = editorial.prompt(name)
        for rule in ("exercise", "example", "explanation", "الترقيم المتصل",
                     "خارج الصندوق", "كل فرع بجوابه", "علمي أو رياضي"):
            assert rule in review


def test_question_sequence_and_solution_boundaries(client, tmp_path):
    exam = "(أ) احسب مربع العدد ٣. (ب) احسب مكعّبه."
    lecture = LectureDocument(title="أسئلة تطبيقية", sections=[
        Section(title="الكهرباء", blocks=[
            Block(kind="exercise", origin="instructor_example", title="مثال محلول ٨: شدة التيار",
                  problem="احسب شدة التيار.", givens="الجهد ٦ فولت والمقاومة ٢ أوم.",
                  steps=[r"بتطبيق قانون أوم \(I=6/2\)"], result="ثلاثة أمبير"),
            Block(kind="example", text="النحاس مثال على موصل كهربائي."),
            Block(kind="exercise", title="مسألة محلولة", problem="لماذا يزداد التيار عند خفض المقاومة وثبات الجهد؟",
                  steps=["يتناسب التيار عكسيًا مع المقاومة عند ثبات الجهد."]),
        ]),
        Section(title="القوى", blocks=[
            Block(kind="exercise", origin="book_question", title="سؤال ٩: قوى العدد",
                  problem=exam, verbatim=True, refs=[dict(source_id="exam", quote=exam)],
                  steps=["(أ) المربع يساوي تسعة.", "(ب) المكعب يساوي سبعة وعشرين."]),
            Block(kind="exercise", origin="additional_exercise", problem="ما مربع الاثنين؟", result="أربعة"),
            Block(kind="exercise", problem="برهن قاعدة ضرب القوى."),
        ]),
    ])
    before = lecture.model_dump_json()
    path = tmp_path / "questions.docx"
    build_docx(lecture, path)
    assert lecture.model_dump_json() == before
    doc = Document(path)
    boxes = ["".join(t._tbl.xpath(".//w:t/text() | .//m:t/text()")) for t in doc.tables]
    questions = [b for b in boxes if b.startswith("سؤال")]
    assert len(questions) == 5
    assert any(b.startswith("مثال 1") for b in boxes)
    assert exam in questions[2]
    assert sum(p.text.rstrip(":") == "الحل" for p in doc.paragraphs) == 4
    exercises = [b for s in lecture.sections for b in s.blocks if b.kind == "exercise"]
    for i, (box, block) in enumerate(zip(questions, exercises), 1):
        assert box.startswith(f"سؤال {i}:") and block.problem in box
        assert block.givens in box
        assert all(step not in box for step in block.steps)
        assert not block.result or block.result not in box
        assert "مثال محلول" not in box and "مسألة محلولة" not in box
    with fitz.open(to_pdf(path)) as pdf:
        body = "\n".join(page.get_text() for page in pdf[1:])
    parts = re.split(r"سؤال\s*(\d+)", body)
    assert parts[1::2] == ["1", "2", "3", "4", "5"]
    assert re.search(r"مثال\s*1", parts[2])
    for part, prompt, answer in zip(
        parts[2::2],
        ["احسب شدة", "لماذا يزداد", "احسب مربع", "ما مربع"],
        ["قانون أوم", "يتناسب التيار", "المربع يساوي", "أربعة"],
    ):
        statement, solution = part.split("الحل")
        assert prompt in statement and answer in solution and answer not in statement
    assert "المكعب يساوي" in parts[6].split("الحل")[1]
    assert "الحل" not in parts[-1]


def test_publication_checks_reach_review_and_external_report(lecture):
    from ctrltea import studio_api
    from ctrltea.providers import Providers

    lid = lecture[1]["id"]
    source = sources.register(lid, "lesson.txt", "قاعدة علمية مع شرطها".encode())
    sources.extract(source["id"])
    _, data = authoring.packet(lid)
    with zipfile.ZipFile(io.BytesIO(data)) as packet:
        report = packet.read("references/quality-report-template.md").decode()
        assert "جاهزية النشر" in report and "تحقق علمي مستقل" in report
        assert "سؤال شفهي" in packet.read("editorial-v2.txt").decode()
    assert "لا تُلغِ حمايته" in editorial.author_rules()
    synthesis = studio_api.synthesis_request({})
    assert "المسألة الممتدة بين دفعتين" in synthesis.system

    class Captured(Exception):
        pass

    def inspect(request):
        for criterion in ("exercise", "التكرار", "verbatim", "أعد الحساب من المعطيات"):
            assert criterion in request.system and criterion in synthesis.system
        assert "batch.coverage_deferred" not in request.system
        raise Captured

    import pytest
    with pytest.raises(Captured):
        Providers(final_check=inspect).review({}, "a" * 64)
