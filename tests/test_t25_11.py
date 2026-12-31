"""Current lecture evidence, question fidelity and Word pagination. Offline only."""
import io
import json
import zipfile

import pytest
from docx import Document

from ctrltea import authoring, sources, studio_api
from ctrltea.author_validation import AuthoringValidationError, validate_result
from ctrltea.exporter import build_docx
from ctrltea.models import Block, LectureDocument, Section
from ctrltea.providers import validate_candidate


def extracted(lid, name, text, role, priority=1):
    sid = sources.register(lid, name, text.encode(), role=role, priority=priority)["id"]
    sources.extract(sid)
    return sid


def test_history_never_becomes_a_writing_task(lecture):
    lid = lecture[1]["id"]
    old = extracted(lid, "old.txt", "a" * 28000 + "\f" + "b" * 28000, "previous", 0)
    with pytest.raises(ValueError, match="سابقة وحدها"):
        authoring.packet(lid)
    current = extracted(lid, "lecture.txt", "x" * 18000 + "\f" + "y" * 18000, "primary")
    plan = studio_api.author_plan(lid, studio_api.Scope(revision=0),
                                 dict(provider="gemini", model="offline", endpoint=""))
    assert len(plan.parts) == 2
    seen = []
    for index in range(len(plan.parts)):
        request, _ = plan.request(index, [])
        assert current in request.context["pages"]
        assert request.context["manifest"]["sources"][0]["role"] == "primary"
        seen.extend((sid, n, text) for sid, pages in request.context["pages"].items()
                    for n, text in pages.items())
    assert sorted(seen) == sorted([(current, "1", "x"*18000), (current, "2", "y"*18000),
                                  (old, "1", "a"*28000), (old, "2", "b"*28000)])


def test_packet_and_import_require_current_evidence(lecture):
    lid = lecture[1]["id"]
    old = extracted(lid, "previous.txt", "historical", "previous", 0)
    current = extracted(lid, "transcript.txt", "current", "transcript")
    run, data = authoring.packet(lid)
    with zipfile.ZipFile(io.BytesIO(data)) as packet:
        manifest = json.loads(packet.read("manifest.json"))
        assert [s["source_id"] for s in manifest["sources"]] == [current, old]
        assert [packet.read(s["pages"][0]["file"]) for s in manifest["sources"]] == [
            b"current", b"historical"]
        example = json.loads(packet.read("schema-examples.json"))
        assert example["sections"][0]["blocks"][0]["refs"][0]["source_id"] == current
        assert "previous" in packet.read("START-HERE.txt").decode()
    block = dict(id="b", kind="note", text="note", refs=[dict(source_id=old, quote="historical")])
    result = dict(run_id=run, sections=[dict(id="s", title="title", blocks=[block])])
    with pytest.raises(AuthoringValidationError) as error:
        validate_result(result, manifest=manifest)
    assert error.value.errors[0]["code"] == "source.previous_only"
    with pytest.raises(AuthoringValidationError):
        authoring.proposal(lid, result)
    block["refs"].append(dict(source_id=current, quote="current"))
    validate_result(result, manifest=manifest)
    assert authoring.proposal(lid, result)["section_count"] == 1


def test_written_and_spoken_questions_have_different_fidelity(lecture):
    lid = lecture[1]["id"]
    spoken = "طيب إذا كان الكسب عشرة، شو بيصير بالخطأ؟"
    formal = "ما أثر ضبط الكسب عند عشرة في الخطأ؟"
    written = "(أ) ارسم المنحني. (ب) ادرس الاستقرار."
    transcript = extracted(lid, "spoken.txt", spoken, "transcript")
    exam = extracted(lid, "exam.txt", written, "primary")
    run, data = authoring.packet(lid)
    with zipfile.ZipFile(io.BytesIO(data)) as packet:
        manifest = json.loads(packet.read("manifest.json"))
        rules = packet.read("editorial-v2.txt").decode()
        assert "انقل السؤال الامتحاني المكتوب حرفيًا" in rules
        assert "لا تجعل وجود تفريغ مكتوب لسؤال شفهي" in rules
        assert "لا تضع مسألة تتطلب حلًا مستقلًا" in rules
    blocks = [
        dict(id="oral", kind="exercise", problem=formal, refs=[dict(source_id=transcript, quote=spoken)]),
        dict(id="exam", kind="exercise", problem=written, verbatim=True,
             refs=[dict(source_id=exam, quote=written)]),
    ]
    result = dict(run_id=run, sections=[dict(id="s", title="الأسئلة", blocks=blocks)])
    pages = {transcript: {"1": spoken}, exam: {"1": written}}
    validate_candidate(json.dumps(result), manifest, pages)
    saved = authoring.proposal(lid, result)["document"]["sections"][0]["blocks"]
    assert [(b["verbatim"], b["problem"]) for b in saved] == [(False, formal), (True, written)]
    blocks[1]["problem"] = "(أ) ارسم المنحني."
    with pytest.raises(AuthoringValidationError):
        validate_candidate(json.dumps(result), manifest, pages)


def test_word_chains_question_to_first_step_but_allows_long_solution_to_flow(client, tmp_path):
    question = Block(kind="exercise", problem="احسب التيار.", givens="الجهد والمقاومة معلومان.",
                     steps=["اختيار القانون", "التعويض", "التبسيط", "التحقق"])
    path = tmp_path / "question.docx"
    build_docx(LectureDocument(title="اختبار", sections=[Section(title="التيار", blocks=[question])]), path)
    doc = Document(path)
    box = next(t for t in doc.tables if "احسب التيار" in t.cell(0, 0).text)
    assert not box._tbl.xpath("./w:tr/w:trPr/w:cantSplit")
    assert all(p.paragraph_format.keep_with_next for p in box.cell(0, 0).paragraphs)
    paragraphs = doc.paragraphs
    i = next(i for i, p in enumerate(paragraphs) if p.text.rstrip(":") == "الحل")
    assert paragraphs[i-1].paragraph_format.keep_with_next
    assert paragraphs[i].paragraph_format.keep_with_next
    assert paragraphs[i+1].text == question.steps[0]
    assert not paragraphs[i+1].paragraph_format.keep_with_next
