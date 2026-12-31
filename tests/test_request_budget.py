"""CT-13 exercises real serializations with synthetic provider responses only."""
import io
import json

import pytest

from ctrltea import author_parts as parts, editorial, engines, gemini, production, sources, store
from ctrltea.author_validation import AuthoringValidationError
from ctrltea.providers import Request


def plan_for(pages, *, images=None, raw=None, current=None, tasks=None, target=None):
    manifest = dict(run_id="r", base_revision=0, tasks=tasks or [{"section_id": "new"}],
                    sources=[dict(source_id="src", pages=[{"page": n} for n in pages])])
    context = dict(pages={"src": {str(n): t for n, t in pages.items()}}, raw=raw or {},
                   style="خط", preferences="وصية", fields={}, current=current or {"sections": []})
    return parts.Plan(manifest, context, target, engines.status("author"), {}, images)


def test_utf8_request_matches_body_sent_to_transport(monkeypatch, tmp_path):
    # The real adapter records usage even when its HTTP transport is mocked.
    monkeypatch.setattr(store, "DATA", tmp_path)
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    sent = []

    def respond(request, timeout):
        sent.append(request.data)
        return io.BytesIO(b'{"candidates":[{"finishReason":"STOP","content":{"parts":[{"text":"ok"}]}}]}')

    monkeypatch.setattr(gemini.transport, "open", respond)
    plan = plan_for({1: 'عربي "س" \\alpha\n'}, raw={"src": {"1": "أصل"}})
    req, budget = plan.request(0, [])
    assert gemini.generate(req, "author") == "ok"
    assert budget["request_bytes"] == len(sent[0])
    assert sent[0] == gemini.serialize(req, "author")
    assert len(sent[0]) > len(sent[0].decode())
    body = json.loads(sent[0])
    texts = body["contents"][0]["parts"]
    assert json.loads(texts[1]["text"]) == req.schema
    assert json.loads(texts[0]["text"])["raw"] == {"src": {"1": "أصل"}}
    assert body["systemInstruction"]["parts"][0]["text"] == req.system
    assert editorial.prompt("academic") in req.system


def test_practical_output_budget_splits_far_below_transport():
    plan = plan_for({i: "x"*30000 for i in range(1, 6)})
    assert len(plan.parts) == 5
    for part in plan.sizes:
        assert part["request_bytes"] < 200_000
        assert part["estimated_output"] <= parts.OUTPUT_LIMIT
        assert part["content_bytes"] <= parts.CONTENT_LIMIT


def test_independent_content_limit_counts_raw_and_current():
    plan = plan_for({1: "A", 2: "B"}, raw={"src": {"1": "a"*50000, "2": "b"*50000}})
    assert len(plan.parts) == 2
    sections = [dict(id=i, blocks=[dict(id="b"+i, text="x"*50000)]) for i in ("a", "b")]
    plan = plan_for({1: "evidence"}, tasks=[{"section_id": i} for i in ("a", "b")],
                    current={"sections": sections})
    assert len(plan.parts) == 2
    assert [plan.request(i, [])[0].context["current"]["sections"] for i in (0, 1)] == [
        sections[:1], sections[1:]]
    with pytest.raises(ValueError):
        plan.validate(plan.request(0, [])[0], json.dumps({"run_id":"r", "sections":[
            dict(id="b", title="wrong", blocks=[dict(id="bb", kind="note", text="t", origin="clarification")])]}))


def test_image_count_and_serialized_data_ceiling(monkeypatch):
    def image(pages):
        return [dict(source_id="src", page=int(next(iter(pages["src"]))), png="A"*4000)]

    assert gemini.author_limit([]) == 1_350_000
    assert gemini.author_limit([1]) == 14_400_000
    plan = plan_for({n: "page" for n in range(1, 10)}, images=image)
    assert [len(x[1]) for x in plan.parts] == [8, 1]
    req, amounts = plan.request(0, [])
    assert amounts["request_bytes"] == len(gemini.serialize(req, "author"))
    assert gemini.serialize(req, "author").count(b"A"*4000) == 8
    # Make the byte ceiling bind before the eight-image cap.
    monkeypatch.setattr(gemini, "author_limit", lambda images: amounts["request_bytes"] - 1500)
    monkeypatch.setattr(parts, "CONTEXT_RESERVE", 0)
    assert len(plan_for({i: "page" for i in range(1, 9)}, images=image).parts) == 2


@pytest.mark.parametrize("with_image", [True, False])
def test_unsendable_request_rejected_before_transport(monkeypatch, with_image):
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    monkeypatch.setattr(gemini.transport, "open", lambda *a, **k: pytest.fail("unexpected send"))
    ctx = ({"_images": [dict(source_id="s", page=1, png="a"*14_400_000)]}
           if with_image else {"value": "a"*1_350_000})
    with pytest.raises(ValueError, match="النطاق"):
        gemini.generate(Request("prompt", ctx, {}), "author")


def test_runner_uses_identical_utf8_body(monkeypatch):
    monkeypatch.setenv("CTRLTEA_AUTHOR_RUNNER", "/usr/bin/true")
    plan = plan_for({3: "تجربة"})
    req, amounts = plan.request(0, [])
    captured = []
    def run(*a, **kw):
        captured.append(kw["input"])
        return type("Response", (), {"stdout": b"{}"})()
    monkeypatch.setattr(engines.subprocess, "run", run)
    engines.agent("author", {})(req)
    assert len(captured[0]) == amounts["request_bytes"]


def test_oversized_corrected_page_real_coordinates_and_merged_quote(client, lecture, monkeypatch):
    lid = lecture[1]["id"]
    sid = sources.register(lid, "page.txt", b"omit\fraw text")["id"]
    sources.extract(sid)
    sources.update_page(sid, 1, None, True)
    paragraphs = ["نص أول " + "أ"*15000, "نص ثان " + "ب"*15000, "نص ثالث " + "ج"*15000]
    full = "\n\n".join(paragraphs)
    sources.update_page(sid, 2, full, False)
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    calls = []

    def answer(req):
        ctx = req.context
        m = ctx["manifest"]
        page, = m["sources"][0]["pages"]
        assert page["page"] == 2 and list(ctx["pages"][sid]) == ["2"]
        text = ctx["pages"][sid]["2"]
        assert full[page["start"]:page["end"]] == text
        assert ctx["raw"][sid]["2"] == "raw text"
        calls.append(text)
        quote = text[:9]
        block = dict(id="b", kind="note", text=quote, refs=[dict(source_id=sid, page=2, quote=quote)])
        return json.dumps(dict(run_id=m["run_id"], sections=[
            dict(id="s", title=str(len(calls)), blocks=[block])]))

    monkeypatch.setattr(engines, "agent", lambda *_: answer)
    response = client.post(f"/api/studio/{lid}/author", json=dict(revision=0, consent=True, include_raw=True))
    assert response.is_success, response.text
    result = response.json()
    assert len(calls) == 3 and "".join(calls) == full
    assert [s["title"] for s in result["sections"]] == ["1", "2", "3"]
    for s in result["sections"]:
        ref = s["blocks"][0]["refs"][0]
        assert ref["page"] == 2 and ref["quote"] in full
    assert client.post(f"/api/lectures/{lid}/authoring/preview", json=dict(result=result)).is_success
    assert store.lecture(lid)["revision"] == 0


def test_out_of_slice_and_out_of_full_page_quotes_rejected():
    plan = plan_for({7: "a"*32000 + "\n\n" + "b"*32000})
    block = dict(id="b", kind="note", text="note", refs=[dict(source_id="src", page=7, quote="bbb")])
    result = dict(run_id="r", sections=[dict(id="s", title="s", blocks=[block])])
    with pytest.raises(AuthoringValidationError):
        plan.validate(plan.request(0, [])[0], json.dumps(result))
    block["refs"][0]["quote"] = "missing"
    with pytest.raises(AuthoringValidationError):
        plan.merge([result, result])


def test_unsplittable_paragraph_and_oversized_continuation_fail_closed(client, lecture, monkeypatch):
    lid = lecture[1]["id"]
    sid = sources.register(lid, "problem.txt", b"x"*150000)["id"]
    sources.extract(sid)
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    monkeypatch.setattr(engines, "agent", lambda *_: pytest.fail("unexpected provider"))
    route = production.route(engines.status("author"))
    response = client.post(f"/api/production/{lid}/generate", json=dict(
        task="author", data=dict(revision=0, consent=True), destination=route))
    assert response.status_code == 422 and not store.all_rows("SELECT * FROM jobs")
    plan = plan_for({1: "a"*30000, 2: "b"*30000})
    exercise = dict(kind="exercise", problem="x"*100000, steps=["one", "two"])
    with pytest.raises(ValueError, match="تقسيم"):
        plan.request(1, [dict(sections=[dict(title="prior", blocks=[exercise])])])


def test_page_order_and_image_contents_are_part_of_checkpoint_identity():
    def loader(data):
        return lambda p: [dict(source_id="src", page=int(next(iter(p["src"]))), png=data)]
    pages = {1: "A", 2: "B"}
    first = plan_for(pages, images=loader("YQ=="))
    assert first.keys != plan_for({2: "B", 1: "A"}, images=loader("YQ==")).keys
    assert first.keys != plan_for(pages, images=loader("Yg==")).keys
    assert first.keys == plan_for(pages, images=loader("YQ==")).keys


def test_preflight_invalidated_before_send(client, lecture, monkeypatch):
    lid = lecture[1]["id"]
    sid = sources.register(lid, "page.txt", b"before")["id"]
    sources.extract(sid)
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    monkeypatch.setattr(engines, "agent", lambda *_: pytest.fail("unexpected provider"))
    route = production.route(engines.status("author"))
    data = dict(revision=0, consent=True)
    old = client.post(f"/api/production/{lid}/author-plan", json=data).json()
    sources.update_page(sid, 1, "after", False)
    response = client.post(f"/api/production/{lid}/generate", json=dict(
        task="author", data=data, plan_hash=old["plan_hash"], destination=route))
    assert response.status_code == 409
    for table in ("author_runs", "author_plans", "jobs"):
        assert not store.all_rows(f"SELECT * FROM {table}")
