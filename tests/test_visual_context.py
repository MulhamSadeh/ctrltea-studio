"""T06: Visual context delivery with explicit user consent, text-only unseen reporting, and checkpoint resume."""
import base64
import io
import json
import time

import fitz
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from ctrltea import authoring, engines, production, sources, store
from ctrltea.api import app


def _make_pdf(pages):
    with fitz.open() as doc:
        for text, color in pages:
            page = doc.new_page(width=240, height=120)
            if text:
                page.insert_text((12, 24), text, fontsize=9)
            if color is not None:
                page.draw_rect((20, 36, 220, 106), color=color, fill=color)
        return doc.tobytes()


def _pixel(b64_png):
    with Image.open(io.BytesIO(base64.b64decode(b64_png))) as img:
        assert img.format == "PNG"
        img.load()
        return img.convert("RGB").getpixel((img.width // 2, img.height // 2))


def _figure_block(sid, page, quote=""):
    return {
        "id": f"fig-{page}",
        "kind": "figure",
        "origin": "source",
        "figure": {
            "kind": "block_diagram",
            "caption": f"رسم الصفحة {page}",
            "nodes": [
                {"id": "a", "label": "G", "x": 100, "y": 100},
                {"id": "b", "label": "Y", "x": 300, "y": 100},
            ],
            "edges": [{"start": "a", "end": "b", "kind": "arrow"}],
        },
        "refs": [{"source_id": sid, "page": page, "quote": quote}],
    }


def _wait(client, jid):
    for _ in range(160):
        row = next(j for j in client.get("/api/production/activity").json() if j["id"] == jid)
        if row["status"] not in ("queued", "running"):
            return row
        time.sleep(0.05)
    pytest.fail("authoring worker did not finish")


def test_all_image_pdf_requires_consent_then_delivers_images(client, lecture, monkeypatch):
    lid = lecture[1]["id"]
    pdf_bytes = _make_pdf([(None, (1, 0, 0)), (None, (0, 0, 1))])
    sid = sources.register(lid, "scanned.pdf", pdf_bytes, role="primary")["id"]
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    calls = []

    def answer(request):
        ctx = request.context
        calls.append(ctx)
        return json.dumps({
            "run_id": ctx["manifest"]["run_id"],
            "sections": [{
                "id": "s1",
                "title": "رسوم",
                "blocks": [_figure_block(sid, 1), _figure_block(sid, 2)],
            }],
        }, ensure_ascii=False)

    monkeypatch.setattr(engines, "agent", lambda *_: answer)

    # Studio status reports both visual-only pages clearly before sending.
    status = client.get(f"/api/studio/status?lid={lid}").json()
    assert [(p["page"], p["status"]) for p in status["unseen_pages"]] == [
        (1, "visual"),
        (2, "visual"),
    ]

    # Without image consent: rejected with no provider call.
    no_img = {"revision": 0, "consent": True, "include_images": False}
    plan_res = client.post(f"/api/production/{lid}/author-plan", json=no_img)
    assert plan_res.status_code == 422
    assert "لا يوجد نص" in plan_res.json()["message"] and "الصور" in plan_res.json()["message"]
    run_res = client.post(f"/api/studio/{lid}/author", json=no_img)
    assert run_res.status_code == 422
    assert calls == []

    # With image consent: both page images delivered with exact RGB match.
    with_img = {"revision": 0, "consent": True, "include_images": True}
    plan = client.post(f"/api/production/{lid}/author-plan", json=with_img).json()
    assert plan["parts"] == 1 and plan["included_images"] == 2 and plan["unseen_pages"] == []
    res = client.post(f"/api/studio/{lid}/author", json=with_img)
    assert res.status_code == 200, res.text
    (ctx,) = calls
    assert {int(p["page"]): _pixel(p["png"]) for p in ctx["_images"]} == {
        1: (255, 0, 0),
        2: (0, 0, 255),
    }

    # Fabricated literal quote on a visual-only page must still be rejected.
    def bad_answer(request):
        c = request.context
        return json.dumps({
            "run_id": c["manifest"]["run_id"],
            "sections": [{
                "id": "s1",
                "title": "رسوم",
                "blocks": [_figure_block(sid, 2, quote="اقتباس مختلق")],
            }],
        }, ensure_ascii=False)

    monkeypatch.setattr(engines, "agent", lambda *_: bad_answer)
    bad = client.post(f"/api/studio/{lid}/author", json=with_img)
    assert bad.status_code == 422
    assert any(e["code"] == "source.quote" for e in bad.json()["errors"])


def test_mixed_pdf_text_only_vs_images_no_leak(client, lecture, monkeypatch):
    lid = lecture[1]["id"]
    pdf_bytes = _make_pdf([
        ("FIRST page with sufficient control system explanation text.", None),
        (None, (0, 1, 1)),  # control diagram only
        ("THIRD page with sufficient feedback stability explanation text.", None),
    ])
    sid = sources.register(lid, "mixed.pdf", pdf_bytes, role="primary")["id"]
    sources.extract(sid, providers=sources.Providers(ocr=sources.Providers.ocr.__class__(lambda _: "")))
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    calls = []

    def text_only_answer(request):
        ctx = request.context
        calls.append(ctx)
        return json.dumps({
            "run_id": ctx["manifest"]["run_id"],
            "sections": [{
                "id": "s1",
                "title": "تحكم",
                "blocks": [{
                    "id": "n1",
                    "kind": "note",
                    "text": "أول",
                    "refs": [{"source_id": sid, "page": 1, "quote": "FIRST page"}],
                }],
            }],
        }, ensure_ascii=False)

    monkeypatch.setattr(engines, "agent", lambda *_: text_only_answer)

    # Text-only mode: NO images sent, page 2 reported as unseen with reason.
    text_scope = {"revision": 0, "consent": True, "include_images": False}
    plan_txt = client.post(f"/api/production/{lid}/author-plan", json=text_scope).json()
    assert plan_txt["included_images"] == 0
    assert [(p["page"], p["status"]) for p in plan_txt["unseen_pages"]] == [(2, "visual")]
    res_txt = client.post(f"/api/studio/{lid}/author", json=text_scope)
    assert res_txt.status_code == 200, res_txt.text
    assert "_images" not in calls[-1]
    assert set(calls[-1]["pages"][sid]) == {"1", "3"}
    assert [p["page"] for p in calls[-1]["manifest"]["sources"][0]["pages"]] == [1, 3]
    assert [p["page"] for p in calls[-1]["manifest"]["unseen_pages"]] == [2]

    # Text-only mode must reject a reference to unseen page 2.
    def cite_unseen(request):
        c = request.context
        return json.dumps({
            "run_id": c["manifest"]["run_id"],
            "sections": [{"id": "s1", "title": "تحكم", "blocks": [_figure_block(sid, 2)]}],
        }, ensure_ascii=False)

    monkeypatch.setattr(engines, "agent", lambda *_: cite_unseen)
    rejected = client.post(f"/api/studio/{lid}/author", json=text_scope)
    assert rejected.status_code == 422
    assert any(e["code"] == "source.scope" for e in rejected.json()["errors"])

    # Images mode: all 3 pages including cyan diagram page 2 reach the provider.
    def images_answer(request):
        ctx = request.context
        calls.append(ctx)
        return json.dumps({
            "run_id": ctx["manifest"]["run_id"],
            "sections": [{
                "id": "s1",
                "title": "تحكم",
                "blocks": [
                    {"id": "n1", "kind": "note", "text": "أول",
                     "refs": [{"source_id": sid, "page": 1, "quote": "FIRST page"}]},
                    _figure_block(sid, 2, quote=""),
                    {"id": "n3", "kind": "note", "text": "ثالث",
                     "refs": [{"source_id": sid, "page": 3, "quote": "THIRD page"}]},
                ],
            }],
        }, ensure_ascii=False)

    monkeypatch.setattr(engines, "agent", lambda *_: images_answer)
    img_scope = {"revision": 0, "consent": True, "include_images": True}
    plan_img = client.post(f"/api/production/{lid}/author-plan", json=img_scope).json()
    assert plan_img["included_images"] == 3 and plan_img["unseen_pages"] == []
    res_img = client.post(f"/api/studio/{lid}/author", json=img_scope)
    assert res_img.status_code == 200, res_img.text
    assert {int(p["page"]): _pixel(p["png"]) for p in calls[-1]["_images"]} == {
        1: (255, 255, 255),
        2: (0, 255, 255),
        3: (255, 255, 255),
    }


def test_visual_only_multipart_resume_no_drop_no_duplicate(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    with TestClient(app) as client:
        cid = client.post("/api/courses", json={"name": "course"}).json()["id"]
        lid = client.post(f"/api/courses/{cid}/lectures", json={"title": "visual"}).json()["id"]
        colors = [(i * 20 / 255, (255 - i * 20) / 255, 0.4) for i in range(1, 11)]
        sid = sources.register(lid, "ten_diagrams.pdf", _make_pdf([(None, c) for c in colors]))["id"]
        state = {"calls": [], "fail_part2_once": True}

        def answer(req):
            ctx = req.context
            pages = [p["page"] for p in ctx["manifest"]["sources"][0]["pages"]]
            state["calls"].append(pages)
            assert [int(img["page"]) for img in ctx["_images"]] == pages
            if ctx["part"]["index"] == 2 and state["fail_part2_once"]:
                state["fail_part2_once"] = False
                # Trigger validation failure on part 2 so checkpoint 1 stays saved.
                return json.dumps({
                    "run_id": ctx["manifest"]["run_id"],
                    "sections": [{
                        "id": "s2",
                        "title": "الجزء 2",
                        "blocks": [_figure_block(sid, pages[0], quote="مقتطف مختلق")],
                    }],
                }, ensure_ascii=False)
            return json.dumps({
                "run_id": ctx["manifest"]["run_id"],
                "sections": [{
                    "id": f"s{ctx['part']['index']}",
                    "title": f"الجزء {ctx['part']['index']}",
                    "blocks": [_figure_block(sid, p) for p in pages],
                }],
            }, ensure_ascii=False)

        monkeypatch.setattr(engines, "agent", lambda *_: answer)
        scope = {"mode": "append", "consent": True, "revision": 0, "include_images": True}
        plan = client.post(f"/api/production/{lid}/author-plan", json=scope).json()
        assert plan["parts"] == 2 and plan["included_images"] == 10
        body = {
            "task": "author",
            "data": scope,
            "plan_hash": plan["plan_hash"],
            "destination": production.route(engines.status("author")),
        }
        jid = client.post(f"/api/production/{lid}/generate", json=body).json()["id"]
        failed = _wait(client, jid)
        assert failed["status"] == "failed" and failed["plan"]["saved"] == 1
        assert state["calls"] == [[1, 2, 3, 4, 5, 6, 7, 8], [9, 10]]

        # Repair part 2 locally? Even better, verify explicit /resume after a provider error.
        cand_url = f"/api/production/{lid}/job/{jid}/candidate"
        draft = client.get(cand_url).json()
        repaired = json.loads(draft["candidate"])
        repaired["sections"][0]["blocks"] = [_figure_block(sid, 9), _figure_block(sid, 10)]
        rep = client.post(cand_url, json={"version": draft["version"], "candidate": json.dumps(repaired)})
        assert rep.json() == {"ready": True}
        assert len(state["calls"]) == 2  # Part 1 was never re-requested.
        output = client.get(f"/api/production/job/{jid}").json()["result"]["output"]
        cited_pages = [
            ref["page"]
            for s in output["sections"]
            for b in s["blocks"]
            for ref in b["refs"]
        ]
        assert cited_pages == list(range(1, 11))


def test_visual_only_explicit_resume_endpoint_no_drop_no_duplicate(tmp_path, monkeypatch):
    from ctrltea import availability

    monkeypatch.setattr(store, "DATA", tmp_path)
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    with TestClient(app) as client:
        cid = client.post("/api/courses", json={"name": "course"}).json()["id"]
        lid = client.post(f"/api/courses/{cid}/lectures", json={"title": "visual-resume"}).json()["id"]
        colors = [(i * 20 / 255, 0.3, (255 - i * 20) / 255) for i in range(1, 11)]
        sid = sources.register(lid, "ten_pages.pdf", _make_pdf([(None, c) for c in colors]))["id"]
        state = {"calls": [], "fail_part2_once": True}

        def answer(req):
            ctx = req.context
            pages = [p["page"] for p in ctx["manifest"]["sources"][0]["pages"]]
            state["calls"].append(pages)
            assert [int(img["page"]) for img in ctx["_images"]] == pages
            if ctx["part"]["index"] == 2 and state["fail_part2_once"]:
                state["fail_part2_once"] = False
                raise availability.ServiceError("انقطاع مؤقت", "rate_limit")
            return json.dumps({
                "run_id": ctx["manifest"]["run_id"],
                "sections": [{
                    "id": f"s{ctx['part']['index']}",
                    "title": f"الجزء {ctx['part']['index']}",
                    "blocks": [_figure_block(sid, p) for p in pages],
                }],
            }, ensure_ascii=False)

        monkeypatch.setattr(engines, "agent", lambda *_: answer)
        scope = {"mode": "append", "consent": True, "revision": 0, "include_images": True}
        plan = client.post(f"/api/production/{lid}/author-plan", json=scope).json()
        assert plan["parts"] == 2 and plan["included_images"] == 10
        body = {
            "task": "author",
            "data": scope,
            "plan_hash": plan["plan_hash"],
            "destination": production.route(engines.status("author")),
        }
        jid = client.post(f"/api/production/{lid}/generate", json=body).json()["id"]
        failed = _wait(client, jid)
        assert failed["status"] == "failed" and failed["plan"]["saved"] == 1
        assert failed["plan"]["remaining"] == 1

        resumed = client.post(
            f"/api/production/job/{jid}/resume",
            json={"remaining": failed["plan"]["remaining"], "attempt": failed["plan"]["attempt"]},
        )
        assert resumed.is_success, resumed.text
        done = _wait(client, jid)
        assert done["status"] == "done"
        assert state["calls"] == [[1, 2, 3, 4, 5, 6, 7, 8], [9, 10], [9, 10]]
        output = client.get(f"/api/production/job/{jid}").json()["result"]["output"]
        cited_pages = [
            ref["page"]
            for s in output["sections"]
            for b in s["blocks"]
            for ref in b["refs"]
        ]
        assert cited_pages == list(range(1, 11))


def test_cleared_and_excluded_pages_never_leak_images_or_raw_text(client, lecture, monkeypatch):
    lid = lecture[1]["id"]
    raw_secret = "T06_CLEARED_RAW_SECRET"
    excluded_secret = "T06_EXCLUDED_SECRET"
    pdf_bytes = _make_pdf([
        ("FIRST valid page with enough text for extraction here.", None),
        (excluded_secret + " private page content here", (1, 0, 1)),
        (raw_secret + " page text cleared by editor", (0, 1, 0)),
    ])
    sid = sources.register(lid, "guards.pdf", pdf_bytes)["id"]
    sources.extract(sid)
    sources.update_page(sid, 2, None, True)
    sources.update_page(sid, 3, "", False)
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    calls = []

    def answer(req):
        ctx = req.context
        calls.append(ctx)
        return json.dumps({
            "run_id": ctx["manifest"]["run_id"],
            "sections": [{
                "id": "s1",
                "title": "تحكم",
                "blocks": [{
                    "id": "n1",
                    "kind": "note",
                    "text": "أول",
                    "refs": [{"source_id": sid, "page": 1, "quote": "FIRST valid"}],
                }],
            }],
        }, ensure_ascii=False)

    monkeypatch.setattr(engines, "agent", lambda *_: answer)
    scope = {"revision": 0, "consent": True, "include_images": True, "include_raw": True}
    plan = client.post(f"/api/production/{lid}/author-plan", json=scope).json()
    assert plan["included_images"] == 1
    assert [(p["page"], p["status"]) for p in plan["unseen_pages"]] == [(3, "cleared")]
    res = client.post(f"/api/studio/{lid}/author", json=scope)
    assert res.status_code == 200, res.text
    (ctx,) = calls
    blob = json.dumps(ctx, ensure_ascii=False)
    assert excluded_secret not in blob and raw_secret not in blob
    assert [int(img["page"]) for img in ctx["_images"]] == [1]
    assert [p["page"] for p in ctx["manifest"]["sources"][0]["pages"]] == [1]
