"""Small offline integration check. No real API calls, downloads or model weights."""

import json
import pytest
from ctrltea import engines, sources, store
from ctrltea.vectors import sanitize


def test_studio(client, lecture, monkeypatch):
    _, lesson = lecture
    lid = lesson["id"]
    source = sources.register(lid, "input.txt", "التابع معلوم".encode())
    sid = source["id"]
    sources.extract(sid)
    assert (
        client.post(f"/api/studio/{lid}/author", json={"revision": 0}).status_code
        == 422
    )
    monkeypatch.setenv("GEMINI_API_KEY", "fake-only")

    def agent(task, log):
        def answer(req):
            if task == "author":
                return json.dumps(
                    dict(
                        run_id=req.context["manifest"]["run_id"],
                        sections=[
                            dict(
                                id="sec",
                                title="اختبار",
                                blocks=[
                                    dict(
                                        id="b",
                                        kind="explanation",
                                        text="التابع",
                                        refs=[
                                            dict(source_id=sid, page=1, quote="التابع")
                                        ],
                                    )
                                ],
                            )
                        ],
                    )
                )
            if task == "review":
                return json.dumps(
                    dict(
                        issues=[
                            dict(
                                target="b",
                                category="style",
                                severity="low",
                                description="وضح",
                                evidence="التابع",
                                suggestion="وضّح الوصف",
                                field="text",
                                replacement="التابع معلوم",
                            )
                        ]
                    )
                )
            return json.dumps({"text": "التابع معلوم"})

        return answer

    monkeypatch.setattr(engines, "agent", agent)

    def post(path, **data):
        r = client.post("/api/" + path, json=data)
        assert r.status_code == 200, r.text
        return r.json()

    assert post(f"studio/pages/{sid}/1", task="clean", consent=True)["text"]
    draft = post(f"studio/{lid}/author", revision=0, consent=True)
    assert store.lecture(lid)["revision"] == 0
    saved = post(f"lectures/{lid}/authoring/import", revision=0, result=draft)
    report = post(f"studio/{lid}/review", revision=saved["revision"], consent=True)
    assert report["coverage"] and store.lecture(lid)["revision"] == saved["revision"]
    post(f"studio/{lid}/review/" + report["id"], choices={"0": "تعديل بشري"})
    assert (
        store.lecture(lid)["document"]["sections"][0]["blocks"][0]["text"]
        == "تعديل بشري"
    )
    assert (
        client.post(
            f"/api/studio/{lid}/review/" + report["id"],
            json={"choices": {"0": "غير مسموح"}},
        ).status_code
        == 422
    )
    sources.update_page(sid, 1, "تصحيح جديد", False)
    assert (
        client.post(
            f"/api/lectures/{lid}/authoring/preview", json={"result": draft}
        ).status_code
        == 409
    )


def test_vector():
    assert "path" in sanitize('<svg viewBox="0 0 100 50"><path d="M1 1L4 5"/></svg>')
    for tag in (
        "<script/>",
        '<image href="https://invalid"/>',
        '<path fill="url(#bad)"/>',
        '<g onload="a"/>',
    ):
        with pytest.raises(ValueError):
            sanitize('<svg viewBox="0 0 100 100">' + tag + "</svg>")


def test_scoped_rewrite_and_append(client, lecture, monkeypatch):
    from ctrltea.models import LectureDocument

    row = lecture[1]
    lid = row["id"]
    source = sources.register(lid, "lecture.txt", "نص مرجعي".encode())
    sources.extract(source["id"])
    doc = LectureDocument(
        sections=[
            dict(
                id="s",
                title="عنوان يدوي",
                blocks=[
                    dict(id=i, kind="note", text="يدوي" + i) for i in ("a", "b", "c")
                ],
            )
        ]
    )
    store.save_document(lid, doc.model_dump(), 0)
    monkeypatch.setenv("GEMINI_API_KEY", "dummy")

    def answer(req):
        scope = req.context.get("selected_blocks", {"extra": ["d"]})
        return json.dumps(
            dict(
                run_id=req.context["manifest"]["run_id"],
                sections=[
                    dict(
                        id=sid,
                        title="اقتراح",
                        blocks=[
                            dict(
                                id=bid,
                                kind="note",
                                text="نص",
                                refs=[dict(source_id=source["id"], page=1, quote="نص")],
                            )
                            for bid in ids
                        ],
                    )
                    for sid, ids in scope.items()
                ],
            )
        )

    monkeypatch.setattr(engines, "agent", lambda *a: answer)
    for rev, scope in [(1, dict(block_ids=["a", "c"])), (2, dict(mode="append"))]:
        r = client.post(
            f"/api/studio/{lid}/author", json=dict(revision=rev, consent=True, **scope)
        )
        assert r.status_code == 200, r.text
        saved = client.post(
            f"/api/lectures/{lid}/authoring/import",
            json=dict(result=r.json(), revision=rev),
        )
        assert saved.status_code == 200, saved.text
    first, second = store.lecture(lid)["document"]["sections"]
    assert first["title"] == "عنوان يدوي" and first["blocks"][1]["text"] == "يدويb"
    assert second["id"] == "extra"
