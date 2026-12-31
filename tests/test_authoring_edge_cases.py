"""T03 and CT-15/17. Exercise the real validation, export and repair paths offline."""
import io
import json
import time
import zipfile

from lxml import etree
import pytest

from ctrltea import engines, gemini, mathml, production, sources, store
from ctrltea.author_validation import AuthoringValidationError, math_errors
from ctrltea.exporter import build_docx
from ctrltea.models import Block, Section, LectureDocument
from ctrltea.providers import fenced_json, quote_matches, validate_candidate


def document(text):
    return LectureDocument(sections=[Section(title="علم", blocks=[Block(kind="note",text=text)])])


def test_t03_saved_docx_and_currency(client, tmp_path):
    text = r"السعر $5–$10 ثم $x$ و \[y\] و \(z\) و $$a$$"
    doc = document(text)
    before = doc.model_dump_json()
    assert [v for math,v in mathml.segments(text) if math] == ["x","y","z","a"]
    dest = tmp_path / "legacy.docx"
    build_docx(doc,dest)
    with zipfile.ZipFile(dest) as z:
        root = etree.fromstring(z.read("word/document.xml"))
        assert len(root.findall(".//m:oMath",mathml.NS)) == 4
        assert "$5" in "".join(root.itertext()) and "$10" in "".join(root.itertext())
    assert doc.model_dump_json() == before
    assert [e["code"] for e in math_errors(doc)] == ["math.display","math.display"]


@pytest.mark.parametrize("text", [r"$5–$10",r"$5 to $10",r"\$5",r"\\alpha", "شرح\nجديد\tهنا",
                                    r"القيمة $x$ أو \(\alpha\)", r"\(\frac{1}{2}\)"])
def test_t03_harmless(client, text):
    assert not math_errors(document(text))


@pytest.mark.parametrize("text,code", [
    ("\frac{1}{2}", "escape"), ("\theta", "escape"), ("\beta", "escape"),
    (r"\alpha","delimiter"), (r"\unsupportedcommand","delimiter"), ("$x", "delimiter"),
    (r"\(x","delimiter"),(r"$$x$$","display"),(r"\[x\]","display"),
    (r"\(\unsupportedcommand{x}\)","conversion")])
def test_t03_field_ranges_and_round_trip(client, text, code):
    value = json.loads(json.dumps("قيمة " + text))
    doc = document(value)
    errors = math_errors(doc)
    assert len(errors) == 1
    issue = errors[0]
    assert issue["code"] == "math."+code and issue["range"][0] == 5
    assert issue["path"] == ["sections",0,"blocks",0,"text"]
    assert doc.sections[0].blocks[0].text == value


@pytest.mark.parametrize("mark", list("\u00a0\u200b\u200c\u200d\u200e\u200f\ufeff"))
def test_invisible_marks_are_non_verbatim_only(mark):
    page = "الم"+mark+"عادلة\n  ا\u0654 = ٥"
    quote = "المعادلة أ = ٥"
    assert quote_matches(quote,page) and quote_matches(page,quote)
    assert not quote_matches(quote,page,True)
    assert not quote_matches(mark,page)
    assert not quote_matches("المعادلة أ ≠ ٥",page)
    assert not quote_matches("المعادلة أ = 5",page)
    assert not quote_matches("المعادلة ا = ٥",page)


def test_effective_page_and_verbatim(client, lecture):
    lid = lecture[1]["id"]
    sid = sources.register(lid,"source.txt","خطأ".encode())["id"]
    sources.extract(sid)
    text = "السؤال\u200f الأول"
    sources.update_page(sid,1,text,False)
    manifest = dict(run_id="r",sources=[dict(source_id=sid,pages=[dict(page=1)])])
    block = dict(kind="exercise",id="b", problem="السؤال الأول",
                 refs=[dict(source_id=sid,page=1,quote="السؤال الأول")])
    obj = dict(run_id="r", sections=[dict(id="s", title="عنوان",blocks=[block])])
    def validate():
        return validate_candidate(json.dumps(obj),manifest,production.studio.source_context(lid)["pages"])
    assert validate() == obj
    doc = LectureDocument(sections=obj["sections"])
    assert not sources.source_warnings(doc,lid)["issues"]
    block["verbatim"] = True
    with pytest.raises(AuthoringValidationError) as err:
        validate()
    assert err.value.errors[0]["code"] == "source.quote"
    block["problem"] = block["refs"][0]["quote"] = text
    assert validate() == obj
    sources.update_page(sid,1,text,True)
    with pytest.raises(AuthoringValidationError):
        validate()


@pytest.mark.parametrize("raw", ['intro\n```json\n{}\n```','```\n{}\n```\n```\n{}\n```',
                                 '```json\n{"x":1,"x":2}\n```', '```json\n{"x":NaN}\n```'])
def test_fences_with_ambiguity_never_extract(raw):
    assert fenced_json(raw) is None
    with pytest.raises(AuthoringValidationError) as err:
        validate_candidate(raw,{}, {})
    assert err.value.candidate == raw and err.value.errors[0]["code"] == "json.invalid"


@pytest.mark.parametrize("mode", ["truncated","fenced","mismatch"])
def test_local_repair_does_not_change_revision_or_add_calls(client, lecture, monkeypatch, mode):
    lid = lecture[1]["id"]
    page = "محتوى معتمد"
    sid = sources.register(lid,"source.txt",page.encode())["id"]
    sources.extract(sid)
    before = store.lecture(lid)
    sent = []
    def send(req,timeout):
        ctx = json.loads(json.loads(req.data)["contents"][0]["parts"][0]["text"])
        block = dict(id="b",kind="note",text="صحيح",refs=[
            dict(source_id=sid,page=1,quote=page if mode!="mismatch" else "خطأ")])
        raw = json.dumps(dict(run_id=ctx["manifest"]["run_id"],
            sections=[dict(id="s",title="عنوان",blocks=[block])]),ensure_ascii=False)
        if mode == "fenced":
            raw = "```json\n"+raw+"\n```"
        sent.append(raw)
        reason = "MAX_TOKENS" if mode == "truncated" else "STOP"
        return io.BytesIO(json.dumps(dict(candidates=[dict(finishReason=reason,
                    content=dict(parts=[dict(text=raw)]))])).encode())
    monkeypatch.setattr(gemini.transport,"open",send)
    monkeypatch.setenv("GEMINI_API_KEY","fake")
    url = f"/api/production/{lid}"
    job = client.post(url+"/generate",json=dict(task="author",
        destination=production.route(engines.status("author")),
        data=dict(mode="append",consent=True,revision=before["revision"]))).json()["id"]
    for _ in range(150):
        row = store.one("SELECT * FROM jobs WHERE id=?", (job,))
        if row["status"] == "failed":
            break
        time.sleep(0.04)
    assert row["status"] == "failed" and not store.all_rows("SELECT * FROM author_checkpoints")
    url += "/job/"+job+"/candidate"
    data = client.get(url).json()
    assert data["candidate"] == sent[0] and page not in row["error"]
    def repair(raw):
        return client.post(url,json=dict(candidate=raw,version=data["version"])).json()
    if mode == "truncated":
        assert data["diagnostics"][0]["code"] == "provider.truncated"
        data = repair(sent[0])
        assert not data["ready"] and not store.all_rows("SELECT * FROM author_checkpoints")
        raw = sent[0].replace("صحيح","نص مكتمل")
    elif mode == "fenced":
        assert data["diagnostics"][0]["code"] == "json.fenced"
        assert data["original"] == sent[0]
        raw = data["extracted"]
    else:
        assert data["diagnostics"][0]["evidence"]["excerpt"] == page
        raw = sent[0].replace("خطأ",page)
    assert repair(raw)["ready"]
    assert len(sent) == len(store.all_rows("SELECT * FROM api_calls")) == 1
    assert store.lecture(lid) == before
    assert store.one("SELECT * FROM author_checkpoints")["origin"] == "repaired"
