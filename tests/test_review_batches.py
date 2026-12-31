"""T08: Multi-batch final review planning, cross-batch synthesis, exact dedup, 100+ overflow, and partial-failure blocking."""
import json

import fitz
import pytest
from pydantic import ValidationError

from ctrltea import authoring, engines, review_parts, sources, store, studio_api
from ctrltea.models import Block, LectureDocument, Reference, Section


STYLE_MARKER = "T08_PINNED_STYLE_MARKER"


def _make_pdf(count):
    with fitz.open() as doc:
        for i in range(count):
            page = doc.new_page(width=180, height=90)
            color = ((i * 13) % 256 / 255, (i * 29) % 256 / 255, 0.5)
            page.draw_rect((10, 10, 170, 80), color=color, fill=color)
        return doc.tobytes()


def _make_lecture(lecture, text="نص المحاضرة الأساسي"):
    lid = lecture[1]["id"]
    sid = sources.register(lid, "main.txt", text.encode(), role="primary", priority=1)["id"]
    sources.extract(sid)
    doc = LectureDocument(
        title="تحكم",
        sections=[Section(id="s1", title="مقدمة", blocks=[
            Block(id="b1", kind="explanation", text="نص المحاضرة الأساسي",
                  refs=[Reference(source_id=sid, page=1, quote=text[:10])]),
        ])],
    )
    saved = store.save_document(lid, doc.model_dump(), 0)
    return lid, sid, saved["revision"]


def _issue(target="b1", category="style", severity="low", field="text",
           description="وصف", evidence="نص", suggestion="اقترح", replacement="بديل"):
    return dict(
        target=target, category=category, severity=severity, field=field,
        description=description, evidence=evidence, suggestion=suggestion, replacement=replacement,
    )


@pytest.mark.parametrize(
    "count,expected_images,expected_synthesis",
    [
        (0, [0], False),
        (8, [8], False),
        (9, [8, 1], True),
        (17, [8, 8, 1], True),
    ],
)
def test_review_image_batching_0_8_9_17(client, lecture, monkeypatch, count, expected_images, expected_synthesis):
    lid = lecture[1]["id"]
    style_text = f"أسلوب ثابت: {STYLE_MARKER}"
    assert client.put("/api/studio/style", json={"profile": style_text}).status_code == 200

    if count == 0:
        sid = sources.register(lid, "notes.txt", "نص قصير فقط".encode(), role="primary")["id"]
        sources.extract(sid)
        quote = "نص قصير"
    else:
        sid = sources.register(lid, "slides.pdf", _make_pdf(count), role="primary")["id"]
        quote = ""

    doc = LectureDocument(
        title="مراجعة",
        sections=[Section(id="s1", title="قسم", blocks=[
            Block(id="b1", kind="note", text="محتوى", refs=[Reference(source_id=sid, page=1, quote=quote)]),
        ])],
    )
    saved = store.save_document(lid, doc.model_dump(), 0)
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    requests = []

    def agent(req):
        requests.append(req)
        return json.dumps({"issues": []}, ensure_ascii=False)

    monkeypatch.setattr(engines, "agent", lambda *_: agent)
    res = client.post(
        f"/api/studio/{lid}/review",
        json={"revision": saved["revision"], "consent": True, "include_images": count > 0},
    )
    assert res.status_code == 200, res.text
    report = res.json()
    assert report["complete"] is True
    assert report["batches"]["scan_images"] == expected_images
    assert report["batches"]["scan_count"] == len(expected_images)
    assert report["batches"]["total_images"] == count
    assert report["batches"]["synthesis"] is expected_synthesis
    assert report["batches"]["failed"] == 0

    scan_reqs = [r for r in requests if r.context["batch"]["role"] == "scan"]
    synth_reqs = [r for r in requests if r.context["batch"]["role"] == "synthesis"]
    assert [len(r.context.get("_images", [])) for r in scan_reqs] == expected_images
    assert len(synth_reqs) == int(expected_synthesis)
    assert all("الإضافة الفريدة" in r.system and "ذكر العنوان" in r.system for r in requests)
    if synth_reqs:
        assert "عبر حدود الدفعات والأقسام" in synth_reqs[0].system
        assert "لا تُعِد الشرح المحذوف" in synth_reqs[0].system
        assert "_images" not in synth_reqs[0].context

    # Every scan batch AND synthesis must receive the exact same pinned style.
    assert all(r.context["style"] == style_text for r in requests)
    if count > 0:
        sent_pages = [int(img["page"]) for r in scan_reqs for img in r.context["_images"]]
        assert sent_pages == list(range(1, count + 1))


def test_review_oversized_text_and_last_batch_evidence(client, lecture, monkeypatch):
    # Two paragraphs totaling > CONTENT_LIMIT bytes, with the key fact only in the last batch.
    para1 = "مقدمة طويلة عن نظام التحكم " + ("أ" * 40000)
    para2 = "استمرار الشرح التفصيلي " + ("ب" * 40000)
    para3 = "المعلومة الحاسمة: FINAL_BATCH_FACT موجودة هنا في نهاية المصدر."
    full_text = f"{para1}\n\n{para2}\n\n{para3}"
    lid, sid, rev = _make_lecture(lecture, full_text)
    style_text = f"دليل ثابت: {STYLE_MARKER}"
    assert client.put("/api/studio/style", json={"profile": style_text}).status_code == 200
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    requests = []

    def agent(req):
        requests.append(req)
        batch = req.context["batch"]
        if batch["role"] == "scan":
            assert batch["coverage_deferred"] is True
            page_text = req.context["pages"][sid]["1"]
            if "FINAL_BATCH_FACT" not in page_text:
                return json.dumps({
                    "issues": [_issue(category="coverage", description="FINAL_BATCH_FACT مفقودة",
                                      evidence="غير ظاهرة في هذه الدفعة", suggestion="تحقق",
                                      field="", replacement="")],
                }, ensure_ascii=False)
            return json.dumps({"issues": []}, ensure_ascii=False)
        # Synthesis sees offsets, not the actual text of the final paragraph.
        assert batch["role"] == "synthesis"
        assert len(batch["deferred_coverage"]) >= 1
        assert batch["seen_pages"][-1]["end"] == len(full_text)
        assert req.context["pages"] == {}
        return json.dumps({"issues": []}, ensure_ascii=False)

    monkeypatch.setattr(engines, "agent", lambda *_: agent)
    res = client.post(f"/api/studio/{lid}/review", json={"revision": rev, "consent": True})
    assert res.status_code == 200, res.text
    report = res.json()
    assert report["batches"]["scan_count"] >= 2
    assert report["batches"]["synthesis"] is True
    assert all(r.context["style"] == style_text for r in requests)
    # Offsets reconstruct the full text continuously without gaps or overlaps.
    spans = [s for r in requests if r.context["batch"]["role"] == "scan" for s in r.context["batch"]["spans"]]
    assert spans[0]["start"] == 0 and spans[-1]["end"] == len(full_text)
    for prev, nxt in zip(spans, spans[1:]):
        assert prev["end"] == nxt["start"]
    assert "FINAL_BATCH_FACT" in requests[-2].context["pages"][sid]["1"]
    # The last source chunk contains the fact, but omission cannot prove lecture coverage.
    issue, = report["issues"]
    assert issue["coverage_status"] == "تعذّر التحقق"
    assert issue["reconciliation"]["outcome"] == "unresolved"
    assert issue["evidence"] == "غير ظاهرة في هذه الدفعة"
    assert report["coverage_report"]["open_coverage_issues"] == 1


def test_review_dedup_exact_only_and_same_field_distinct_issues(client, lecture, monkeypatch):
    lid = lecture[1]["id"]
    sid = sources.register(lid, "slides.pdf", _make_pdf(9), role="primary")["id"]
    doc = LectureDocument(
        title="مراجعة",
        sections=[Section(id="s1", title="قسم", blocks=[
            Block(id="b1", kind="explanation", text="النص الأصلي",
                  refs=[Reference(source_id=sid, page=1, quote="")]),
        ])],
    )
    saved = store.save_document(lid, doc.model_dump(), 0)
    monkeypatch.setenv("GEMINI_API_KEY", "fake")

    dup_a = _issue(description="تكرار  حقيقي", evidence="النص", suggestion="أصلح", replacement="مقترح مكرر")
    dup_b = _issue(description="تكرار حقيقي", evidence="النص", suggestion="أصلح", replacement="مقترح مكرر")
    fix_one = _issue(category="style", description="تحسين الصياغة", replacement="صياغة أولى")
    fix_two = _issue(category="science", description="دقة المصطلح", replacement="صياغة ثانية")

    def agent(req):
        batch = req.context["batch"]
        if batch["role"] == "scan" and batch["index"] == 1:
            return json.dumps({"issues": [dup_a, fix_one]}, ensure_ascii=False)
        if batch["role"] == "scan" and batch["index"] == 2:
            return json.dumps({"issues": [dup_b, fix_two]}, ensure_ascii=False)
        return json.dumps({"issues": []}, ensure_ascii=False)

    monkeypatch.setattr(engines, "agent", lambda *_: agent)
    res = client.post(
        f"/api/studio/{lid}/review",
        json={"revision": saved["revision"], "consent": True, "include_images": True},
    )
    assert res.status_code == 200, res.text
    report = res.json()
    assert report["deduplicated_count"] == 1
    assert len(report["issues"]) == 3  # 1 deduped + 2 distinct issues on (b1, text)

    # Choosing TWO different fixes on the same field must be rejected.
    bad = client.post(
        f"/api/studio/{lid}/review/{report['id']}",
        json={"choices": {"0": None, "1": "صياغة أولى", "2": "صياغة ثانية"}},
    )
    assert bad.status_code == 422

    # Choosing ONE fix on (b1, text) and leaving others null succeeds.
    ok = client.post(
        f"/api/studio/{lid}/review/{report['id']}",
        json={"choices": {"0": None, "1": "صياغة أولى", "2": None}},
    )
    assert ok.status_code == 200, ok.text
    assert store.lecture(lid)["document"]["sections"][0]["blocks"][0]["text"] == "صياغة أولى"


def test_review_101_issues_preserved_without_silent_drop(client, lecture, monkeypatch):
    # Single Report schema still enforces max_length=100.
    with pytest.raises(ValidationError):
        studio_api.Report.model_validate({"issues": [_issue(description=f"m{i}") for i in range(101)]})

    lid = lecture[1]["id"]
    sid = sources.register(lid, "slides.pdf", _make_pdf(9), role="primary")["id"]
    doc = LectureDocument(
        title="مراجعة",
        sections=[Section(id="s1", title="قسم", blocks=[
            Block(id="b1", kind="explanation", text="النص الأصلي",
                  refs=[Reference(source_id=sid, page=1, quote="")]),
        ])],
    )
    saved = store.save_document(lid, doc.model_dump(), 0)
    monkeypatch.setenv("GEMINI_API_KEY", "fake")

    def agent(req):
        batch = req.context["batch"]
        if batch["role"] == "scan" and batch["index"] == 1:
            return json.dumps({"issues": [_issue(description=f"d1-{i}") for i in range(60)]}, ensure_ascii=False)
        if batch["role"] == "scan" and batch["index"] == 2:
            return json.dumps({"issues": [_issue(description=f"d2-{i}") for i in range(41)]}, ensure_ascii=False)
        return json.dumps({"issues": []}, ensure_ascii=False)

    monkeypatch.setattr(engines, "agent", lambda *_: agent)
    res = client.post(
        f"/api/studio/{lid}/review",
        json={"revision": saved["revision"], "consent": True, "include_images": True},
    )
    assert res.status_code == 200, res.text
    report = res.json()
    assert len(report["issues"]) == 101
    assert report["total_issues"] == 101
    assert report["issue_limit"] == 100
    assert report["issue_overflow"] is True
    assert report["overflow_count"] == 1
    assert "101" in report["overflow_notice"]


def test_review_batch_failure_never_appears_complete_and_blocks_apply(client, lecture, monkeypatch):
    lid = lecture[1]["id"]
    sid = sources.register(lid, "slides.pdf", _make_pdf(9), role="primary")["id"]
    doc = LectureDocument(
        title="مراجعة",
        sections=[Section(id="s1", title="قسم", blocks=[
            Block(id="b1", kind="explanation", text="النص الأصلي",
                  refs=[Reference(source_id=sid, page=1, quote="")]),
        ])],
    )
    saved = store.save_document(lid, doc.model_dump(), 0)
    monkeypatch.setenv("GEMINI_API_KEY", "fake")

    def failing_agent(req):
        batch = req.context["batch"]
        if batch["role"] == "scan" and batch["index"] == 2:
            raise RuntimeError("transient batch failure")
        return json.dumps({"issues": [_issue(description="جزئي")]}, ensure_ascii=False)

    monkeypatch.setattr(engines, "agent", lambda *_: failing_agent)
    with pytest.raises(RuntimeError):
        client.post(
            f"/api/studio/{lid}/review",
            json={"revision": saved["revision"], "consent": True, "include_images": True},
        )
    run_row = store.one("SELECT id,error,result FROM studio_runs WHERE task='review' ORDER BY rowid DESC LIMIT 1")
    assert run_row["error"]
    assert client.post(
        f"/api/studio/{lid}/review/{run_row['id']}",
        json={"choices": {}},
    ).status_code == 422

    # Explicitly incomplete report stored in DB must also be refused by decide().
    partial_id = "partial-review-run"
    partial_report = {
        "id": partial_id,
        "coverage": True,
        "complete": False,
        "batches": {"scan_count": 2, "completed": 1, "total": 2, "failed": 1},
        "digest": authoring.fingerprint(lid),
        "issues": [_issue()],
    }
    with store.connect() as db:
        db.execute(
            "INSERT INTO studio_runs VALUES(?,?,?,?,?,?,?,?,?,?)",
            (partial_id, "review", "fake-model", lid, str(saved["revision"]), store.now(), 10, None, "null",
             json.dumps(partial_report, ensure_ascii=False)),
        )
    apply_res = client.post(
        f"/api/studio/{lid}/review/{partial_id}",
        json={"choices": {"0": "بديل"}},
    )
    assert apply_res.status_code == 409
    assert "غير مكتمل" in apply_res.json()["message"]
