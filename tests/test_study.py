"""Public study API with real SQLite and a controlled Gemini HTTP boundary."""
import json
import pytest
from ctrltea import store
from ctrltea.models import Block, Section, LectureDocument


@pytest.fixture
def lesson(lecture):
    row = lecture[1]
    doc = LectureDocument.model_validate(row["document"])
    doc.number = "03"
    doc.sections = [
        Section(id="intro", title="الإشارات", complete=True, blocks=[
            Block(id="d", kind="definition", text="التردّد عدد الدورات في الثانية."),
            Block(id="e", kind="equation", latex=r"T=\frac{1}{f}", text="بشرط أن يكون التردد موجبًا."),
            Block(id="p", kind="explanation", text="تمهيد للموضوع. هذا هو الشرح المركزي. نهاية الدرس."),
            Block(id="x", kind="exercise", problem="المطلوب؟", steps=["الخطوة"], result="12 Hz"),
        ]),
        Section(id="other", title="خاص", blocks=[
            Block(id="n", kind="note", text="PRIVATE", issue="راجع")
        ]),
    ]
    return store.save_document(row["id"], doc.model_dump(), 0)


def scope(row, **kwargs):
    return {"lecture_id":row["id"], "revision":row["revision"], **kwargs}


def generate(client, row, **opts):
    return client.post("/api/study/summaries", json={"sources":[scope(row)], **opts})


def test_library_content_and_review(client, lesson):
    result = client.get("/api/study/library", params={"q":"التردد"}).json()
    item, = result["lectures"]
    assert item["number"] == "03" and item["done"] == 1 and item["pending"] == 1
    assert "الدورات" in item["excerpt"]
    assert client.get("/api/study/library?q=missing").json()["lectures"] == []


def test_scope_edit_accept_cache_version_and_discard(client, lesson):
    sources = [scope(lesson, section_id="intro")]
    response = generate(client, lesson, sources=sources, purpose="exam")
    assert response.status_code == 200
    summary = response.json()
    items = {n["bid"]:n for n in summary["notes"]}
    assert "n" not in items and items["x"]["answer"] == "الخطوة\n12 Hz"
    assert items["e"]["latex"] == r"T=\frac{1}{f}" and "موجب" in items["e"]["text"]
    assert items["d"]["lid"] == lesson["id"]
    url = "/api/study/summaries/" + summary["id"]
    update = {"version":1,"title":"مراجعتي","texts":[n["text"] for n in summary["notes"]],"accepted":True}
    update["texts"][0] += " مراجعة"
    assert client.put(url, json=update).json()["accepted"]
    assert client.put(url, json=update).status_code == 409
    store.init()
    assert client.get(url).json()["notes"][0]["text"].endswith("مراجعة")
    reused = generate(client, lesson, sources=sources, purpose="exam").json()
    assert reused["id"] == summary["id"] and reused["reused"]
    new = generate(client, lesson, sources=sources, purpose="exam", regenerate=True).json()
    assert new["id"] != summary["id"]
    assert client.delete(url+"?version=1").status_code == 409
    assert client.delete(url+"?version=2").is_success
    assert client.get(url).status_code == 404
    assert store.lecture(lesson["id"]) == lesson


def test_multiple_lectures_and_narrow_filter(client, lesson):
    other = client.post("/api/courses/"+lesson["course_id"]+"/lectures", json={"title":"ثانية"}).json()
    other = store.save_document(other["id"], lesson["document"], 0)
    selections = [scope(lesson, block_ids=["d"]),scope(other, block_ids=["e"])]
    result = generate(client, lesson, sources=selections).json()
    assert [(n["lid"],n["bid"]) for n in result["notes"]] == [(lesson["id"],"d"),(other["id"],"e")]
    assert generate(client, lesson, sources=[scope(lesson, block_ids=["bad"])]).status_code == 422
    assert generate(client, lesson, sources=[scope(lesson, revision=0)]).status_code == 409


def test_missing_key_never_sends(client, lesson, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert generate(client, lesson, engine="gemini", consent=True).status_code == 422


def test_gemini_request_is_bounded_and_reused(client, lesson, monkeypatch):
    from ctrltea import gemini
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-test-token")
    sent = []
    def respond(request, timeout):
        sent.append(request)
        return gemini_http({"picks":[1]})
    monkeypatch.setattr(gemini.transport,"open",respond)
    opts = dict(sources=[scope(lesson, block_ids=["p"])], level="brief", engine="gemini")
    assert generate(client, lesson, **opts).status_code == 422 and not sent
    opts["consent"] = True
    row = generate(client, lesson, **opts).json()
    assert row["notes"][0]["text"] == "هذا هو الشرح المركزي."
    assert generate(client, lesson, **opts).json()["reused"]
    req, = sent
    data = json.loads(req.data)
    assert "PRIVATE" not in str(data) and "dummy-test-token" not in str(data)+req.full_url
    assert req.get_header("X-goog-api-key") == "dummy-test-token"
    assert data["systemInstruction"] and "الشرح" in str(data["contents"])
    assert "الشرح المركزي" not in str(data["systemInstruction"])
    assert data["generationConfig"]["responseFormat"]["text"]["schema"]["type"]=="object"


def gemini_http(payload):
    import io
    return io.BytesIO(json.dumps({"candidates":[{"finishReason":"STOP",
        "content":{"parts":[{"text":json.dumps(payload)}]}}]}).encode())


@pytest.mark.parametrize("reply",[{"picks":[900]}, {"picks":[]}, {"picks":[True]}, {"picks":[0],"text":"made up"}])
def test_bad_generation_never_saved(client, lesson, monkeypatch, reply):
    from ctrltea import gemini
    monkeypatch.setenv("GEMINI_API_KEY","test-only")
    monkeypatch.setattr(gemini.transport,"open",lambda *a, **k:gemini_http(reply))
    assert generate(client,lesson,engine="gemini",consent=True).status_code==422
    assert client.get("/api/study/summaries").json()==[]


def test_proofread_preview_only_and_numeric_guard(client, lesson, monkeypatch):
    from ctrltea import gemini
    monkeypatch.setenv("GEMINI_API_KEY","test-only")
    opts = dict(**scope(lesson),block_id="p",action="correct",consent=True)
    for proposal, status in [("الجواب 99",422),("تمهيد. هذا هو الشرح المركزي.",200)]:
        monkeypatch.setattr(gemini.transport,"open",lambda *a, **k:gemini_http({"text":proposal}))
        result=client.post("/api/study/revise",json=opts)
        assert result.status_code==status
    assert result.json()["text"]==proposal
    assert store.lecture(lesson["id"])==lesson


def test_local_prioritizes_coverage_and_preserves_technical(lesson):
    from ctrltea import study
    doc = LectureDocument.model_validate(lesson["document"])
    doc.sections[0].blocks = [
        Block(id="n1", kind="note", text="بداية. بداية. زيادة."),
        Block(id="n2", kind="explanation", text="المفهوم الثاني."),
        Block(id="t", kind="table", headers=["الكمية","القيمة"], rows=[["x","0.012"]]),
        Block(id="x", kind="exercise", problem="أوجد الزمن.",result="5 s"),
    ]
    row=store.save_document(lesson["id"],doc.model_dump(),lesson["revision"])
    spec=study.Selection(sources=[scope(row,section_id="intro")])
    _, segments=study.collect(spec)
    notes,_=study.assemble(spec,segments,None)
    assert [n["bid"] for n in notes]==["n1","n2","t","x"]
    assert notes[0]["text"]=="بداية."
    assert notes[2]["table"]["rows"]==[["x","0.012"]]
    assert notes[3]["answer"]=="5 s"


def test_formula_only_skips_provider_and_reports_stale(client, lesson, monkeypatch):
    from ctrltea import gemini
    monkeypatch.setenv("GEMINI_API_KEY","test-only")
    monkeypatch.setattr(gemini.transport,"open",lambda *a, **k:pytest.fail("unexpected request"))
    data = generate(client,lesson,sources=[scope(lesson,block_ids=["e"])],engine="gemini",consent=True).json()
    assert data["model"] is None
    store.save_document(lesson["id"],lesson["document"],lesson["revision"])
    assert client.get("/api/study/summaries/"+data["id"]).json()["lectures"][0]["stale"]


@pytest.mark.parametrize("formula,altered", [(r"\[a=b\]",r"\[a=c\]"),("T=1/f","T=1/g"),("5 كغ","5 غ")])
def test_formula_and_units_in_prose_are_guarded(formula,altered):
    from ctrltea import study
    block=Block(kind="explanation",text="من العلاقة "+formula)
    with pytest.raises(ValueError):
        study.revise(block,"correct",lambda task:json.dumps({"text":"من العلاقة "+altered}))


def test_tool_processes_do_not_need_model_key(monkeypatch):
    from ctrltea.runtime import tool_environment
    monkeypatch.setenv("GEMINI_API_KEY","test-only")
    assert "GEMINI_API_KEY" not in tool_environment()
