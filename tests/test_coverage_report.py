"""T10: Separate page inventory from idea/claim coverage, T03 statuses, inventory gaps, and legacy compatibility."""
import json
from pathlib import Path

import fitz
import pytest

from ctrltea import authoring, engines, review_parts, sources, store
from ctrltea.models import Block, LectureDocument, Reference, Section


def _mixed_pdf():
    with fitz.open() as doc:
        p1 = doc.new_page(width=260, height=120)
        p1.insert_text((12, 24), "FIRST page with control question part A and part B.", fontsize=9)
        p2 = doc.new_page(width=260, height=120)
        p2.draw_rect((20, 20, 220, 100), color=(0, 1, 1), fill=(0, 1, 1))
        return doc.tobytes()


def test_referenced_page_with_missing_branch_reports_gap_never_100_percent(client, lecture, monkeypatch):
    lid = lecture[1]["id"]
    sid = sources.register(lid, "exam.txt", "سؤال: (أ) أوجد القطب. (ب) ارسم الاستجابة.\fصفحة مستبعدة.".encode(), role="primary")["id"]
    sources.extract(sid)
    sources.update_page(sid, 2, None, True)
    doc = LectureDocument(
        title="اختبار",
        sections=[Section(id="s1", title="التحكم", blocks=[
            Block(id="b1", kind="exercise", problem="(أ) أوجد القطب.",
                  refs=[Reference(source_id=sid, page=1, quote="(أ) أوجد القطب.")]),
        ])],
    )
    saved = store.save_document(lid, doc.model_dump(), 0)
    claims = [
        {"id": "C1", "source_id": sid, "page": 1, "requirement": "الفرع (أ)"},
        {"id": "C2", "source_id": sid, "page": 1, "requirement": "الفرع (ب)"},
        {"id": "C_EX", "source_id": sid, "page": 2, "requirement": "مطلب مستبعد"},
    ]
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    captured = []

    def agent(req):
        captured.append(req.context)
        return json.dumps({
            "issues": [
                {
                    "target": "b1",
                    "category": "coverage",
                    "severity": "low",
                    "description": "الفرع (أ) وارد ومكتمل",
                    "evidence": "(أ) أوجد القطب.",
                    "suggestion": "لا تعديل",
                    "field": "",
                    "replacement": "",
                    "source_id": sid,
                    "page": 1,
                    "claim_id": "C1",
                    "coverage_status": "مكتمل",
                },
                {
                    "target": "",  # inventory-level gap without inventing a fake block ID
                    "category": "coverage",
                    "severity": "high",
                    "description": "الفرع (ب) مفقود من المحاضرة",
                    "evidence": "(ب) ارسم الاستجابة.",
                    "suggestion": "أضف حل الفرع (ب)",
                    "field": "",
                    "replacement": "",
                    "source_id": sid,
                    "page": 1,
                    "claim_id": "C2",
                    "coverage_status": "مفقود",
                },
            ]
        }, ensure_ascii=False)

    monkeypatch.setattr(engines, "agent", lambda *_: agent)
    res = client.post(
        f"/api/studio/{lid}/review",
        json={"revision": saved["revision"], "consent": True, "claims": claims},
    )
    assert res.status_code == 200, res.text
    report = res.json()

    # Excluded claim was never sent to the provider and excluded from required counts.
    assert [c["id"] for c in captured[0]["claims"]] == ["C1", "C2"]

    cr = report["coverage_report"]
    assert cr["page_inventory"]["referenced_text_pages"] == 1
    assert cr["page_inventory"]["text_pages"] == 1
    assert cr["page_inventory"]["excluded_pages"] == 1
    assert cr["has_claim_inventory"] is True
    assert cr["claim_counts"] == {
        "total": 2,
        "مكتمل": 1,
        "جزئي": 0,
        "مفقود": 1,
        "تعذّر التحقق": 0,
        "excluded": 1,
    }
    assert "100%" not in json.dumps(cr, ensure_ascii=False)
    assert "فجوات" in cr["verdict"]
    assert "النموذج" in cr["assessment_notice"]

    gap = next(i for i in report["issues"] if i["claim_id"] == "C2")
    assert gap["target"] == "" and gap["scope"] == "inventory"
    assert gap["source_id"] == sid and gap["page"] == 1 and gap["coverage_status"] == "مفقود"

    # Acknowledging inventory gap succeeds cleanly (no edit applied to a nonexistent target).
    ack = client.post(
        f"/api/studio/{lid}/review/{report['id']}",
        json={"choices": {"0": None, "1": None}},
    )
    assert ack.status_code == 200 and ack.json() == {"changed": False}

    # Inventory gap must NOT accept auto text replacement.
    bad_inv = [{
        "target": "", "category": "coverage", "severity": "high",
        "description": "x", "evidence": "x", "suggestion": "x",
        "field": "text", "replacement": "غير مسموح",
    }]
    from ctrltea import studio_api
    with pytest.raises(ValueError):
        studio_api._validate_issues(bad_inv, studio_api.targets(doc), True)


def test_unseen_visual_page_and_no_claim_inventory(client, lecture, monkeypatch):
    lid = lecture[1]["id"]
    sid = sources.register(lid, "mixed.pdf", _mixed_pdf(), role="primary")["id"]
    sources.extract(sid, providers=sources.Providers(ocr=sources.Providers.ocr.__class__(lambda _: "")))
    doc = LectureDocument(
        title="مختلط",
        sections=[Section(id="s1", title="قسم", blocks=[
            Block(id="b1", kind="note", text="أول", refs=[Reference(source_id=sid, page=1, quote="FIRST page")]),
        ])],
    )
    saved = store.save_document(lid, doc.model_dump(), 0)
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    monkeypatch.setattr(engines, "agent", lambda *_: lambda req: json.dumps({"issues": []}))

    res = client.post(
        f"/api/studio/{lid}/review",
        json={"revision": saved["revision"], "consent": True, "include_images": False},
    )
    assert res.status_code == 200, res.text
    cr = res.json()["coverage_report"]
    assert cr["has_claim_inventory"] is False
    assert cr["claim_counts"] is None
    assert cr["page_inventory"]["visual_pages"] == 1
    assert cr["page_inventory"]["unseen_pages"] == 1
    assert "غير مرئية" in cr["verdict"]
    assert "100%" not in cr["verdict"]


def test_failed_batch_coverage_report_never_marked_complete(lecture):
    lid = lecture[1]["id"]
    sid = sources.register(lid, "notes.txt", "نص".encode(), role="primary")["id"]
    sources.extract(sid)
    doc = LectureDocument(sections=[Section(id="s1", title="س", blocks=[
        Block(id="b1", kind="note", text="نص", refs=[Reference(source_id=sid, page=1, quote="نص")]),
    ])])
    cr = review_parts.build_coverage_report(
        lid,
        doc,
        [{"claim_id": "C1", "coverage_status": "مكتمل", "category": "coverage", "target": "b1", "description": "ok"}],
        claims=[{"id": "C1", "source_id": sid, "page": 1, "requirement": "فكرة"}],
        complete=False,
        failed_batches=1,
    )
    assert "غير مكتمل" in cr["verdict"] and "دفعة" in cr["verdict"]


def test_missing_model_judgment_defaults_to_unverifiable_never_complete(client, lecture, monkeypatch):
    lid = lecture[1]["id"]
    sid = sources.register(lid, "notes.txt", "فكرة أولى وفكرة ثانية".encode(), role="primary")["id"]
    sources.extract(sid)
    doc = LectureDocument(sections=[Section(id="s1", title="س", blocks=[
        Block(id="b1", kind="note", text="فكرة", refs=[Reference(source_id=sid, page=1, quote="فكرة أولى")]),
    ])])
    saved = store.save_document(lid, doc.model_dump(), 0)
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    monkeypatch.setattr(engines, "agent", lambda *_: lambda req: json.dumps({
        "issues": [{
            "target": "b1", "category": "coverage", "severity": "low",
            "description": "الأولى مغطاة", "evidence": "فكرة أولى",
            "suggestion": "لا تعديل", "field": "", "replacement": "",
            "claim_id": "C1", "coverage_status": "مكتمل",
        }]
    }, ensure_ascii=False))
    res = client.post(
        f"/api/studio/{lid}/review",
        json={
            "revision": saved["revision"],
            "consent": True,
            "claims": [
                {"id": "C1", "source_id": sid, "page": 1, "requirement": "الأولى"},
                {"id": "C2", "source_id": sid, "page": 1, "requirement": "الثانية"},
            ],
        },
    )
    assert res.status_code == 200, res.text
    cr = res.json()["coverage_report"]
    by_id = {r["id"]: r["status"] for r in cr["claims"]}
    assert by_id == {"C1": "مكتمل", "C2": "تعذّر التحقق"}
    assert cr["claim_counts"]["تعذّر التحقق"] == 1


def test_legacy_report_compatibility_and_non_coverage_requires_target(client, lecture):
    lid = lecture[1]["id"]
    sid = sources.register(lid, "notes.txt", "نص".encode(), role="primary")["id"]
    sources.extract(sid)
    doc = LectureDocument(sections=[Section(id="s1", title="س", blocks=[
        Block(id="b1", kind="note", text="نص", refs=[Reference(source_id=sid, page=1, quote="نص")]),
    ])])
    saved = store.save_document(lid, doc.model_dump(), 0)

    rid = "legacy-t10-run"
    legacy = {
        "id": rid,
        "coverage": True,
        "digest": authoring.fingerprint(lid),
        "issues": [{
            "target": "b1", "category": "style", "severity": "low", "field": "text",
            "description": "قديم", "evidence": "نص", "suggestion": "تحسين",
            "before": "نص", "replacement": "نص محدّث",
        }],
    }
    with store.connect() as db:
        db.execute(
            "INSERT INTO studio_runs VALUES(?,?,?,?,?,?,?,?,?,?)",
            (rid, "review", "old-model", lid, str(saved["revision"]), store.now(), 5, None, "null",
             json.dumps(legacy, ensure_ascii=False)),
        )
    loaded = client.get(f"/api/studio/runs/{rid}").json()["result"]
    assert "coverage_report" not in loaded
    assert client.post(f"/api/studio/{lid}/review/{rid}", json={"choices": {"0": "نص محدّث"}}).status_code == 200

    # Non-coverage issue with empty target must still be rejected.
    from ctrltea import studio_api
    with pytest.raises(ValueError):
        studio_api._validate_issues(
            [{
                "target": "", "category": "style", "severity": "low",
                "description": "x", "evidence": "x", "suggestion": "x",
                "field": "", "replacement": "",
            }],
            studio_api.targets(doc),
            True,
        )

    # Confirm Studio.tsx renders coverage summary, T03 statuses, and inventory-gap label.
    studio_tsx = (Path(__file__).resolve().parents[1] / "frontend/src/Studio.tsx").read_text(encoding="utf-8")
    for token in ("coverage_report", "مكتمل", "جزئي", "مفقود", "تعذّر التحقق", "جرد المصادر (بلا عنصر مقابل)"):
        assert token in studio_tsx
