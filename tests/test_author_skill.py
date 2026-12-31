"""Confirm that manual packet users receive the canonical author skill and references."""
import io
import json
import posixpath
import re
import zipfile

import pytest

from ctrltea import authoring, editorial, engines, sources, studio_api
from ctrltea.providers import Providers


PRINCIPLE = "محاضرة امتحانية شاملة، تحافظ على القيمة الأكاديمية للمادة، بأقل قدر ممكن من الحشو والتكرار."


@pytest.fixture
def packet(lecture):
    _, document = lecture
    source = sources.register(document["id"], "primary.txt", "نص معتمد".encode(), role="primary")
    sources.extract(source["id"])
    _, raw = authoring.packet(document["id"])
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        yield archive


def test_packet_ships_canonical_rules_and_every_linked_reference(packet):
    manual = packet.read("instructions.txt").decode()
    skill = (authoring.SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert skill.split("\n---\n", 1)[1].lstrip() == manual
    assert manual.startswith("# تأليف ملزمة Ctrl+Tea · AQ-04 · Local v4\n")
    links = set(re.findall(r"\]\((references/[\w-]+\.md)\)", manual))
    assert links == {name for name in packet.namelist() if name.startswith("references/")}
    assert links
    for name in links:
        assert packet.read(name) == (authoring.SKILL_DIR / name).read_bytes()
    for name in {"instructions.txt", *links}:
        for href in re.findall(r"\]\(([^)]+)\)", packet.read(name).decode()):
            path = posixpath.normpath(posixpath.join(posixpath.dirname(name), href))
            assert path in packet.namelist(), (name, href)


def test_external_instructions_cover_scope_evidence_and_drawing_checks(packet):
    manual = packet.read("instructions.txt").decode()
    schema = json.loads(packet.read("schema.json"))
    assert set(schema["properties"]) == set(schema["required"]) == {"run_id", "sections"}
    assert schema["additionalProperties"] is False
    for key in (*schema["required"], "block-target.json", "section_id", "block_id", "kind"):
        assert f"`{key}`" in manual
    assert "العنصر المطلوب وحده" in manual and "complete=false" in manual
    assert "نجاح المدقّق لا يثبت الصحة العلمية" in manual

    checks = {
        "editorial-v2.txt": ("لا تختلق حلًا", "origin=clarification"),
        "references/source-fidelity.md": ("بترتيب المصدر", "الاستثناءات", "issue", "correction"),
        "references/academic-writing.md": ("verbatim=true", "problem", "quote", "وحداته", "فروعه"),
        "references/control-diagrams.md": ("اتجاه الأسهم", "إشارات الجوامع", "نقاط التفرع", "تغذية راجعة"),
        "references/scientific-diagrams.md": (
            "المعادلة", "القيم المرجعية", "المحاور", "الوحدات", "قص أو تداخل", "تعذّر المعاينة",
        ),
    }
    for name, terms in checks.items():
        content = packet.read(name).decode()
        for term in terms:
            assert term in content, (name, term)


def test_exported_exam_notes_keep_science_and_delay_answers(packet):
    start = packet.read("START-HERE.txt").decode()
    manual = packet.read("instructions.txt").decode()
    guidance = packet.read("editorial-v2.txt").decode()
    writing = packet.read("references/academic-writing.md").decode()
    fidelity = packet.read("references/source-fidelity.md").decode()
    profile = packet.read("style.txt").decode()
    for entry in (start, manual):
        assert "editorial-v2.txt" in entry and "references/academic-writing.md" in entry
    assert PRINCIPLE in manual
    assert guidance.startswith(PRINCIPLE)
    for term in (
        "العربية الأكاديمية المباشرة", "لا يعني تلخيص المادة", "الكتب الدراسية",
        "لا تطل النص", "لا تضف معلومات علمية خارجية", "القوانين والصيغ والاشتقاقات",
        "الاستثناءات والحالات الخاصة", "ملاحظات المدرّس العلمية وتنبيهاته الامتحانية",
        "بكل تمرين وفروعه وخطوات الحل الضرورية", "عرّف المفهوم عند أول حاجة إليه",
        "اشرح الفكرة مرة واحدة", "لا تكشف نتيجة التمرين قبل اشتقاقها",
    ):
        assert term in guidance
    assert "فاشتقها قبل استخدامها" in writing and "لا تُدرج `steps` ولا `result`" in writing
    assert "بترتيب المصدر" in fidelity and "كل موضع في الجرد" in fidelity
    assert "بعد دمج التكرار" in packet.read("references/quality-report-template.md").decode()
    assert "حافظ على ترتيب المدرّس" not in start
    assert "اتبع ترتيب شرح المدرّس" not in guidance
    assert "ابدأ من موضع الأستاذ" not in profile


@pytest.mark.parametrize("with_reference", [False, True])
def test_multipart_requests_share_packet_rules_even_with_conflicting_style(
    client, lecture, monkeypatch, with_reference
):
    examples = [{"text": "شرح سابق", "data_only": True}] if with_reference else []
    references = {"fallback": not with_reference, "examples": examples}
    monkeypatch.setattr(authoring.reference_retrieval, "for_lecture", lambda *_: references)
    _, row = lecture
    lid = row["id"]
    style = "ابدأ من موضع الأستاذ وكرّر المقدمة في كل قسم."
    preferences = "قدّم الجواب في العنوان."
    assert client.put("/api/studio/style", json={"profile": style}).is_success
    source = sources.register(lid, "lesson.txt", b"a" * 32000 + b"\f" + b"b" * 32000, role="primary")
    sources.extract(source["id"])
    response = client.post(f"/api/lectures/{lid}/authoring/packet", json={"preferences": preferences})
    assert response.is_success
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.read("style.txt").decode() == style
        assert archive.read("preferences.txt").decode() == preferences
        assert json.loads(archive.read("references.json")) == references
        assert "حدود الدفعات" in archive.read("instructions.txt").decode()
        guidance = archive.read("editorial-v2.txt").decode()
        writing = archive.read("references/academic-writing.md").decode()
    for rule in ("موضعًا أساسيًا واحدًا", "شرط الفصل", "قبل الحكم", "رؤوس الأعمدة", "خصّص caption"):
        assert rule in guidance
    scope = studio_api.Scope(revision=row["revision"], preferences=preferences)
    plan = studio_api.author_plan(lid, scope, engines.status("author"))
    assert len(plan.parts) == 2
    for index in range(len(plan.parts)):
        request, _ = plan.request(index, [])
        assert request.context["style"] == style and request.context["preferences"] == preferences
        assert style not in request.system and preferences not in request.system
        assert request.context["approved_references"] == references
        assert guidance in request.system and writing in request.system
        assert "طبّق preferences ضمن نطاق المهمة وبما يوافق هذه القواعد" in request.system
        assert "لا تستبق نتيجة فرع" in request.system
        assert "إبقاء ترتيب المصدر" not in request.system
        assert editorial.prompt("contract") in request.system


@pytest.mark.parametrize("extra", [None, "توجيه إضافي للمؤلف"])
def test_direct_provider_receives_self_contained_rules(packet, extra):
    manifest = json.loads(packet.read("manifest.json"))
    src, = manifest["sources"]
    page, = src["pages"]
    text = packet.read(page["file"]).decode()
    context = {"pages": {src["source_id"]: {"1": text}}}

    def author(request):
        assert request.system.count(PRINCIPLE) == 1
        assert packet.read("editorial-v2.txt").decode() in request.system
        assert "quality-report.md" not in request.system
        if extra:
            assert extra in request.system
        block = dict(id="b", kind="note", text=text,
                     refs=[dict(source_id=src["source_id"], page=1, quote=text)])
        return json.dumps(dict(run_id=manifest["run_id"], sections=[
            dict(id="s", title="عنوان", blocks=[block])]))

    Providers(author=author).propose(manifest, context, instructions=extra)
