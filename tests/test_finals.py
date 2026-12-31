from io import BytesIO
import docx
import fitz
from ctrltea import store, access


def word(*lines):
    d = docx.Document()
    d.add_heading("Feedback",1)
    for line in lines:
        d.add_paragraph(line)
    out = BytesIO()
    d.save(out)
    return out.getvalue()


def pdf(text=""):
    with fitz.open() as d:
        page=d.new_page()
        if text:
            page.insert_text((50,50),text)
        return d.tobytes()


def path(pair):
    c,l=pair
    return f"/api/courses/{c['id']}/finals/{l['id']}"


def upload(client,pair,data,rev=0,name="edited.docx",confirm=True):
    return client.post(path(pair),files={"file":(name,data)},data={"expected":rev,"confirm":confirm})


def test_manual(client,lecture):
    p=path(lecture)
    index=p.rsplit("/",1)[0]
    assert client.get(index).json()==[]
    data=word("Externally edited text")
    assert upload(client,lecture,data,confirm=False).is_error
    assert upload(client,lecture,b"bad").is_error
    assert upload(client,lecture,data,name="script.txt").is_error
    assert upload(client,lecture,data).json()["extraction"]=="ready"
    assert upload(client,lecture,data).json()["revision"]==1
    store.init()
    assert client.get(p+"/original?revision=1").content==data
    assert "Externally edited" in store.one("SELECT passages FROM final_lectures")["passages"]
    other=client.post("/api/courses",json={"name":"other"}).json()
    assert upload(client,(other,lecture[1]),data).is_error
    assert client.get(path((other,lecture[1]))+"/original?revision=1").is_error
    assert upload(client,lecture,pdf("New text"),0,"new.pdf").status_code==409
    assert upload(client,lecture,pdf("New text"),1,"new.pdf").json()["extraction"]=="ready"
    assert client.get(p+"/original?revision=1").is_error
    assert client.delete(p+"?revision=2").is_error
    assert client.delete(p+"?revision=2&confirm=true").is_success
    assert client.get(index).json()==[]
    assert len(store.all_rows("SELECT revision FROM final_lectures"))==2
    assert not store.all_rows("SELECT * FROM lecture_approvals")


def test_previous(client,lecture):
    lid=lecture[1]["id"]
    res=client.post(f"/api/lectures/{lid}/sources",files={"file":("old.txt",b"old")},data={"role":"previous","defer":True})
    assert res.json()["source"]["role"]=="previous"
    assert not store.all_rows("SELECT * FROM final_lectures")


def test_permissions():
    for name in ("upload_final","remove_final"):
        assert not access.can(dict(role="User",permissions=["sources.view"]),access.POLICY[name],"w")


def another(client,pair,number):
    c=pair[0]
    l=client.post(f"/api/courses/{c['id']}/lectures",json={"title":"Next","number":str(number)}).json()
    return c,l


def test_incremental(client,lecture):
    second=another(client,lecture,2)
    url=f"/api/courses/{lecture[0]['id']}/knowledge"
    def summary():
        return client.get(url).json()
    shared="Definition: feedback if k>0"
    assert upload(client,lecture,word(shared,"Exam exception unless k=2")).is_success
    assert upload(client,second,word(shared,"Definition: feedback if k<0")).is_success
    a,b,c=summary()["ideas"]
    assert a["group"]==c["group"] and a["id"]!=c["id"]
    assert "condition" in a["types"] and "exception" in b["types"]
    assert len(a["evidence"])==2 and a["evidence"][0]["section"]=="Feedback"
    upload(client,lecture,word("Solution method"),1)
    assert b["id"] not in str(summary())
    assert len(summary()["ideas"][1]["evidence"])==1
    client.delete(path(lecture)+"?revision=2&confirm=true")
    with store.connect() as db:
        db.execute("UPDATE final_lectures SET index_state='pending' WHERE active=1")
    store.init()
    assert not summary()["complete"]
    for _ in range(2):
        assert client.post(path(second)+"/retry?revision=1").is_success
        assert len(summary()["ideas"])==2
    other=client.post("/api/courses",json={"name":"other"}).json()
    assert client.get(f"/api/courses/{other['id']}/knowledge").json()["ideas"]==[]


def test_scanned(client,lecture):
    raw=pdf()
    r=upload(client,lecture,raw,name="scan.pdf").json()
    assert r["warning"] and r["index_state"]=="failed"
    assert client.get(path(lecture)+"/original?revision=1").content==raw


def test_packet_continuity(client,lecture):
    import json, zipfile
    from ctrltea import sources, studio_api, authoring
    second=another(client,lecture,2)
    lid=second[1]["id"]
    current="Feedback law applies when k>0"
    for role,content in [("transcript",current),("previous","Feedback law historical example")]:
        s=sources.register(lid,role+".md",content.encode(),role=role)
        sources.extract(s["id"])
    def packet():
        r=client.post(f"/api/lectures/{lid}/authoring/packet",json={})
        with zipfile.ZipFile(BytesIO(r.content)) as z:
            assert b"recall_candidate" in z.read("editorial-v2.txt")
            assert current.encode() in [z.read(n) for n in z.namelist() if n.startswith("sources/")]
            return json.loads(z.read("references.json"))
    assert [r["decision"] for r in packet()["examples"]]==["style_only"]
    upload(client,another(client,lecture,3),word(current+" later"))
    upload(client,lecture,word(current,"Feedback law applies when K<0","Unrelated biology"))
    trace=packet()
    examples=trace["examples"]
    assert {e["text"] for e in examples}=={current,"Feedback law applies when K<0","Feedback law historical example"}
    assert [e["text"] for e in examples if e["decision"]=="recall_candidate"]==[current]
    plan=studio_api.author_plan(lid,studio_api.Scope(revision=0),dict(provider="runner",model="test",endpoint=""))
    assert plan.context["approved_references"]==trace
    before=authoring.fingerprint(lid)
    assert upload(client,lecture,word("Feedback law uses q"),1).is_success
    assert authoring.fingerprint(lid)!=before
    updated=packet()["examples"]
    assert [e["revision"] for e in updated if e["role"]=="final"]==[2]
    assert all(e["decision"]=="style_only" for e in updated)
    print(json.dumps({"synthetic":True,"initial":trace,"replaced":updated},ensure_ascii=False))


def test_retrieval_scope_and_missing(client,lecture):
    from ctrltea import sources, reference_retrieval
    current=another(client,lecture,2)
    lid=current[1]["id"]
    text="Feedback response requires stability"
    other=client.post("/api/courses",json={"name":"unrelated"}).json()
    assert upload(client,another(client,(other,None),1),word(text)).is_success
    assert upload(client,current,word(text)).is_success
    assert upload(client,lecture,word("Orthogonal algebraic transformations")).is_success
    s=sources.register(lid,"notes.md",text.encode(),role="primary")
    sources.extract(s["id"])
    trace=reference_retrieval.for_lecture(lid)
    assert trace["fallback"] and not trace["examples"]
    assert upload(client,lecture,pdf(text),1,"final.pdf").is_success
    e,=reference_retrieval.for_lecture(lid)["examples"]
    assert (e["page"],e["revision"],e["decision"])==(1,2,"recall_candidate")
    assert client.delete(path(lecture)+"?revision=2&confirm=true").is_success
    assert reference_retrieval.for_lecture(lid)["fallback"]


def test_numbered_preview(client):
    cid = client.post("/api/courses", json={"name": "تحكم1"}).json()["id"]
    url = f"/api/courses/{cid}/finals"
    names = [" تحكم١   المحاضرة ( ٠٠٢ ) .PDF", "تحكم1 المحاضرة (0011).docx",
             "بنيان الحواسيب المحاضرة (۷).pdf", "تحكم1.pdf", "تحكم1 المحاضرة (0).pdf"]
    files = client.post(url+"/preview", json=names).json()["files"]
    assert [f["position"] for f in files] == [2, 11, 7, None, None]
    assert [f["matches"] for f in files] == [True, True, False, False, True]
    for name in names[2:]:
        assert client.post(url, files={"file": (name, pdf("Wrong"))},
                           data={"confirm": True, "position": 3}).is_error
    assert client.get(url).json() == []


def test_numbered_batch(client, monkeypatch):
    from ctrltea import knowledge
    cid = client.post("/api/courses", json={"name": "تحكم1"}).json()["id"]
    url = f"/api/courses/{cid}/finals"
    index, calls = knowledge.index, []

    def tracked(*args):
        calls.append(args)
        return index(*args)

    monkeypatch.setattr(knowledge, "index", tracked)
    existing = client.post(url[:-6]+"lectures", json={"title":"First", "number":"٠١"}).json()
    def send(n, content, ext="pdf", **kwargs):
        return client.post(url, files={"file": (f"تحكم1 المحاضرة ({n}).{ext}", content)},
                           data={"confirm": True, "position": n, **kwargs})

    original = pdf("Original")
    for n in range(20, 0, -1):
        if n == 7:
            assert send(n, b"damaged").is_error
            continue
        if n % 2:
            assert send(n, original if n == 1 else pdf(f"Definition {n}")).is_success
        else:
            assert send(n, word(f"Solution {n}"), "docx").is_success
    assert len(client.get(url[:-6]+"lectures").json()) == 19
    assert send(7, pdf("Retry only this one")).is_success
    rows = client.get(url).json()
    assert [r["position"] for r in rows] == list(range(1,21))
    assert all(r["index_state"] == "ready" for r in rows)
    assert rows[0]["lecture_id"] == existing["id"]
    assert send(1, original).json()["revision"] == 1
    assert send(1, pdf("Changed")).status_code == 409
    assert send(1, pdf("Changed"), expected=1, expected_lid="wrong").status_code == 409
    assert len(calls) == 20
    assert send(1, pdf("Changed"), expected=1, expected_lid=existing["id"]).json()["revision"] == 2
    assert len(calls) == 21 and calls[-1] == (cid, existing["id"], 2)
    assert store.one("SELECT active FROM final_lectures WHERE lecture_id=? AND revision=1",
                     (existing["id"],))["active"] == 0
    other = client.post("/api/courses", json={"name":"تحكم2"}).json()["id"]
    assert client.get(f"/api/courses/{other}/knowledge").json()["ideas"] == []
    assert client.post(f"/api/courses/{other}/finals", files={"file":("تحكم1 المحاضرة (1).pdf", original)},
                       data={"position":1, "confirm":True}).is_error


def test_numbered_parallel_and_ambiguous(client, lecture):
    from concurrent.futures import ThreadPoolExecutor

    course, first = lecture
    url = f"/api/courses/{course['id']}/finals"
    another(client, lecture, 1)
    assert client.post(url+"/preview", json=[]).json()["ambiguous"] == [1]
    files = [pdf(f"Definition {n}") for n in range(5)]

    def send(n):
        return client.post(url, files={"file": ("corrected.pdf", files[n])},
                           data={"confirm":True, "corrected":True, "position":n})

    assert send(1).status_code == 409
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(send, [2,3,4]))
    assert all(r.is_success for r in results)
    assert [r["position"] for r in client.get(url).json()] == [2,3,4]
    assert send(2).json()["skipped"]
