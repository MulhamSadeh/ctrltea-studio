"""T07: Review receives approved/default style, preferences, and source roles separately from scientific evidence."""
import hashlib
import json

from ctrltea import authoring, editorial, engines, production, sources, store
from ctrltea.models import Block, LectureDocument, Reference, Section


APPROVED_MARKER = "T07_APPROVED_STYLE_MARKER_ALPHA"
UNAPPROVED_MARKER = "T07_UNAPPROVED_DRAFT_MARKER_BETA"
PREFERENCES = "حافظ على الرموز الأصلية واختصر الحشو."


def _seed_lecture(lecture):
    lid = lecture[1]["id"]
    primary = sources.register(lid, "main.txt", "نص أساسي للمحاضرة".encode(), role="primary", priority=1)["id"]
    support = sources.register(lid, "support.txt", "نص داعم للتحقق".encode(), role="support", priority=2)["id"]
    hidden = sources.register(lid, "hidden.txt", "محتوى مستبعد تماما".encode(), role="support", priority=3)["id"]
    for sid in (primary, support, hidden):
        sources.extract(sid)
    sources.update_page(hidden, 1, None, True)
    doc = LectureDocument(
        title="تحكم",
        sections=[Section(id="s1", title="مقدمة", blocks=[
            Block(id="b1", kind="explanation", text="نص أساسي للمحاضرة",
                  refs=[Reference(source_id=primary, page=1, quote="نص أساسي للمحاضرة")]),
        ])],
    )
    saved = store.save_document(lid, doc.model_dump(), 0)
    return lid, primary, support, hidden, saved["revision"]


def _review_response(text="نص أساسي للمحاضرة محسن"):
    return json.dumps({
        "issues": [{
            "target": "b1",
            "category": "style",
            "severity": "low",
            "description": "تحسين صياغة",
            "evidence": "نص أساسي للمحاضرة",
            "suggestion": "وضّح العبارة",
            "field": "text",
            "replacement": text,
        }]
    }, ensure_ascii=False)


def test_review_sends_approved_style_only_not_unapproved_and_not_as_source(client, lecture, monkeypatch):
    lid, primary, support, hidden, rev = _seed_lecture(lecture)
    approved_text = f"دليل الأسلوب المعتمد: {APPROVED_MARKER}"
    assert client.put("/api/studio/style", json={"profile": approved_text}).status_code == 200
    # Store an unapproved style reference record (never approved via PUT /api/studio/style).
    with store.connect() as db:
        db.execute(
            "INSERT INTO style_refs VALUES(?,?,?,?,?)",
            (
                "ref-unapproved",
                "draft-style.pdf",
                hashlib.sha256(UNAPPROVED_MARKER.encode()).hexdigest(),
                b"%PDF-1.4",
                json.dumps([{"page": 1, "text": UNAPPROVED_MARKER}], ensure_ascii=False),
            ),
        )

    status = client.get(f"/api/studio/status?lid={lid}").json()
    assert status["style_source"] == "approved"
    assert status["style_version_id"]
    assert status["style_sha256"] == hashlib.sha256(approved_text.encode("utf-8")).hexdigest()

    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    requests = []

    def agent(req):
        requests.append(req)
        return _review_response()

    monkeypatch.setattr(engines, "agent", lambda *_: agent)
    res = client.post(
        f"/api/studio/{lid}/review",
        json={"revision": rev, "consent": True, "preferences": PREFERENCES},
    )
    assert res.status_code == 200, res.text
    report = res.json()
    assert report["style_source"] == "approved"
    assert report["style_version_id"] == status["style_version_id"]
    assert report["style_sha256"] == status["style_sha256"]

    (req,) = requests
    ctx = req.context
    assert ctx["style"] == approved_text
    assert APPROVED_MARKER in ctx["style"] and UNAPPROVED_MARKER not in ctx["style"]
    assert UNAPPROVED_MARKER not in json.dumps(ctx, ensure_ascii=False)
    assert ctx["preferences"] == PREFERENCES

    # Style guide is strictly separated from scientific sources and page evidence.
    assert APPROVED_MARKER not in json.dumps(ctx["pages"], ensure_ascii=False)
    assert APPROVED_MARKER not in json.dumps(ctx["sources"], ensure_ascii=False)
    assert APPROVED_MARKER not in json.dumps(ctx["raw"], ensure_ascii=False)
    assert [(s["source_id"], s["role"], s["priority"]) for s in ctx["sources"]] == [
        (primary, "primary", 1),
        (support, "support", 2),
    ]
    assert hidden not in {s["source_id"] for s in ctx["sources"]}
    assert "style" in req.system and "preferences" in req.system and "sources" in req.system
    # Review must never mutate the user's approved style text.
    assert authoring.profile() == approved_text


def test_review_default_style_and_consent_rejection(client, lecture, monkeypatch):
    lid, _, _, _, rev = _seed_lecture(lecture)
    status = client.get(f"/api/studio/status?lid={lid}").json()
    default_profile = editorial.prompt("profile")
    assert status["style_source"] == "default"
    assert status["style_version_id"] is None
    assert status["profile"] == default_profile

    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    requests = []
    monkeypatch.setattr(engines, "agent", lambda *_: lambda req: (requests.append(req), _review_response())[1])

    # Rejecting consent sends nothing.
    denied = client.post(
        f"/api/studio/{lid}/review",
        json={"revision": rev, "consent": False, "preferences": PREFERENCES},
    )
    assert denied.status_code == 422
    assert requests == []

    # With consent and no approved version, the default profile is sent and pinned.
    res = client.post(
        f"/api/studio/{lid}/review",
        json={"revision": rev, "consent": True, "preferences": PREFERENCES},
    )
    assert res.status_code == 200, res.text
    report = res.json()
    assert report["style_source"] == "default"
    assert report["style_version_id"] is None
    assert report["style_sha256"] == hashlib.sha256(default_profile.encode("utf-8")).hexdigest()
    assert requests[0].context["style"] == default_profile
    assert requests[0].context["preferences"] == PREFERENCES


def test_style_change_blocks_applying_stale_review(client, lecture, monkeypatch):
    lid, _, _, _, rev = _seed_lecture(lecture)
    style_v1 = f"النسخة الأولى المعتمدة: {APPROVED_MARKER}"
    style_v2 = "النسخة الثانية المعتمدة بأسلوب مختلف كليًا."
    assert client.put("/api/studio/style", json={"profile": style_v1}).status_code == 200
    snap_v1 = production.snapshot(lid, "review")

    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    monkeypatch.setattr(engines, "agent", lambda *_: lambda req: _review_response())
    res = client.post(f"/api/studio/{lid}/review", json={"revision": rev, "consent": True})
    assert res.status_code == 200, res.text
    rid = res.json()["id"]

    # Approve a new style version -> production snapshot changes AND applying old report is blocked.
    assert client.put("/api/studio/style", json={"profile": style_v2}).status_code == 200
    assert production.snapshot(lid, "review") != snap_v1
    before = store.lecture(lid)
    apply_res = client.post(f"/api/studio/{lid}/review/{rid}", json={"choices": {"0": "نص معدّل"}})
    assert apply_res.status_code == 409
    assert "الأسلوب" in apply_res.json()["message"]
    assert store.lecture(lid) == before


def test_legacy_review_report_without_style_metadata_still_compatible(client, lecture):
    lid, _, _, _, rev = _seed_lecture(lecture)
    rid = "legacy-review-run"
    legacy_report = {
        "id": rid,
        "coverage": True,
        "digest": authoring.fingerprint(lid),
        "issues": [{
            "target": "b1",
            "category": "style",
            "severity": "low",
            "field": "text",
            "description": "ملاحظة قديمة",
            "evidence": "نص أساسي للمحاضرة",
            "suggestion": "تحسين",
            "before": "نص أساسي للمحاضرة",
            "replacement": "نص محدّث من تقرير قديم",
        }],
    }
    with store.connect() as db:
        db.execute(
            "INSERT INTO studio_runs VALUES(?,?,?,?,?,?,?,?,?,?)",
            (rid, "review", "legacy-model", lid, str(rev), store.now(), 10, None, "null",
             json.dumps(legacy_report, ensure_ascii=False)),
        )
    loaded = client.get(f"/api/studio/runs/{rid}").json()
    assert loaded["result"] == legacy_report
    applied = client.post(
        f"/api/studio/{lid}/review/{rid}",
        json={"choices": {"0": "نص محدّث من تقرير قديم"}},
    )
    assert applied.status_code == 200, applied.text
    assert applied.json() == {"changed": True}
    assert store.lecture(lid)["document"]["sections"][0]["blocks"][0]["text"] == "نص محدّث من تقرير قديم"
