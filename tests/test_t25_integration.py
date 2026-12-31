"""Scientific oracle lives only in the fixture, independent of production prompts."""
from math import sqrt, isclose
from ctrltea import figures, review_parts, studio_api, store
from ctrltea.models import Block, Figure, Series


def test_nyquist_sign_plot_and_review(client,monkeypatch):
    from matplotlib.axes import Axes
    plotted=[]
    plot=Axes.plot
    def capture(self,x,y,*args,**kwargs):
        plotted.append((list(x),list(y)))
        return plot(self,x,y,*args,**kwargs)
    monkeypatch.setattr(Axes,"plot",capture)
    for k in (0.25,1,20):
        w=[-10,-2,-sqrt(2),-1,0,1,sqrt(2),2,10]
        values=[k/((1j*t)**2+2j*t+2) for t in w]
        x=[v.real for v in values]
        y=[v.imag for v in values]
        for t,re in zip(w,x):
            assert isclose(re,k*(2-t*t)/((2-t*t)**2+4*t*t),abs_tol=1e-12)
        assert x[1]<0<x[3] and x[5]>0>x[7]
        assert abs(x[2])+abs(x[6])<1e-12
        block=Block(kind="figure",refs=[{"source_id":"synthetic-transfer-function"}],figure=Figure(kind="plot",xlabel="Re",ylabel="Im",
                    caption="Enters left half-plane for |w| > sqrt(2)",series=[Series(x=x,y=y)]))
        figures.render(block,"cinnamon")
        assert (x,y) in plotted
    wrong=Block(kind="note",text="No encirclement means the locus stays in the right half-plane")
    issue=studio_api.Issue(category="science",severity="high",target=wrong.id,
        field="text",description="Contradicts the plotted real coordinate",evidence="Re G(2j)=-k/10 < 0",
        suggestion="Check sign independently of encirclement",replacement=block.figure.caption).model_dump()
    immediate,deferred=review_parts.split_scans([{"issues":[issue]},{"issues":[]}])
    studio_api._validate_issues(immediate,{wrong.id:wrong},True)
    assert not deferred and immediate[0]["before"]==wrong.text and immediate[0]["replacement"]==block.figure.caption


def test_legacy_migration_and_approval_separation(client,lecture):
    cid,lid=lecture[0]["id"],lecture[1]["id"]
    with store.transaction() as db:
        db.execute("DROP TABLE final_lectures")
        db.execute("INSERT INTO lecture_approvals VALUES(?,?,?,?,?)",(lid,0,"cinnamon","synthetic",store.now()))
    store.init()
    store.init()
    assert store.lecture(lid)["revision"]==0
    assert client.get(f"/api/courses/{cid}/knowledge").json()["ideas"]==[]
    assert client.get(f"/api/courses/{cid}/finals").json()==[]


def test_permission_denial_on_route(client,lecture,monkeypatch):
    from ctrltea import accounts
    from contextlib import contextmanager
    class Workspace:
        def execute(self,*args):
            return self
        def fetchone(self):
            return {"id":"w","state":"private","owner_user_id":"owner"}
    @contextmanager
    def db():
        yield Workspace()
    monkeypatch.setattr(accounts,"enabled",lambda:True)
    monkeypatch.setattr(accounts,"db",db)
    monkeypatch.setattr(accounts,"csrf",lambda _: "token")
    monkeypatch.setattr(accounts,"principal",lambda _:dict(role="User",id="viewer",workspace_id="w",permissions=["sources.view"]))
    path=f"/api/courses/{lecture[0]['id']}/finals/{lecture[1]['id']}"
    for method in ("POST","DELETE"):
        assert client.request(method,path,headers={"x-csrf-token":"token"}).status_code==403


def test_science_resolution_cannot_use_previous():
    from types import SimpleNamespace
    plan=SimpleNamespace(sources=[{"source_id":"history","role":"previous"}])
    assert review_parts._verified_resolution(plan,{"claim_id":""},{"source_id":"history","page":1},[],{}) is None
