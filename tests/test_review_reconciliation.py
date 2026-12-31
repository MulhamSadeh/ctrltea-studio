"""T13.4: verify coverage integrity across direct, queued, and resumed reviews."""
import json

import pytest
from fastapi.testclient import TestClient

from ctrltea import availability, engines, production, review_checkpoints, sources, store, studio_api
from ctrltea.api import app
from test_review_resume import _setup, _wait


def _case(client, monkeypatch, with_claim=True):
    lid, sid, revision = _setup(client, monkeypatch, pages=9)
    sources.update_page(sid, 1, "(a) Find pole. (b) Sketch step.", False)
    sources.update_page(sid, 9, "محتوى المحاضرة", False)
    scope = dict(revision=revision, consent=True, include_images=True)
    gap = dict(
        target="", category="coverage", severity="high", field="", replacement="",
        description="الفرع الثاني مفقود", evidence="(b) Sketch step.", suggestion="راجع الفرع",
        source_id=sid, page=1, claim_id="", coverage_status="مفقود",
    )
    if with_claim:
        gap["claim_id"] = "B"
        scope["claims"] = [dict(id="B", source_id=sid, page=1, requirement=gap["evidence"])]
    return lid, scope, gap


def _start(client, lid, scope):
    plan = client.post(f"/api/production/{lid}/review-plan", json=scope).json()
    assert plan["parts"] == 3
    response = client.post(f"/api/production/{lid}/generate", json={
        "task": "review", "data": scope, "plan_hash": plan["plan_hash"],
        "destination": production.route(engines.status("review")),
    })
    assert response.is_success, response.text
    return response.json()["id"]


def _run_both(client, monkeypatch, lid, scope, scans, synth):
    calls = []

    def agent(req):
        batch = req.context["batch"]
        calls.append(batch.get("index", "synthesis"))
        if batch["role"] == "scan":
            return json.dumps({"issues": scans[batch["index"] - 1]})
        assert req.context["pages"] == {} and "_images" not in req.context
        assert len(batch["deferred_coverage"]) == sum(map(len, scans))
        assert req.schema["properties"]["issues"]["maxItems"] == 100
        return json.dumps(synth)

    monkeypatch.setattr(engines, "agent", lambda *_: agent)
    direct = client.post(f"/api/studio/{lid}/review", json=scope)
    assert direct.is_success, direct.text
    jid = _start(client, lid, scope)
    assert _wait(client, jid)["status"] == "done"
    saved = client.get(f"/api/production/job/{jid}").json()["result"]["output"]
    assert calls == [1, 2, "synthesis"] * 2
    assert dict(direct.json(), id=saved["id"]) == saved
    bundle = review_checkpoints.build_plan(lid, studio_api.Scope(**scope), engines.status("review"))
    assert review_checkpoints.execute(bundle, {"id": saved["id"]}, jid, 0, args={}) == saved
    return saved


@pytest.mark.parametrize("with_claim", [True, False])
def test_omission_is_not_resolution(client, monkeypatch, with_claim):
    lid, scope, gap = _case(client, monkeypatch, with_claim)
    report = _run_both(client, monkeypatch, lid, scope, [[gap], []], {"issues": []})
    issue, = report["issues"]
    assert issue["evidence"] == gap["evidence"] and issue["scope"] == "inventory"
    trace = issue["reconciliation"]
    assert trace["outcome"] == "unresolved" and "لم يحسم التجميع" in trace["note"]
    assert trace["findings"][0]["coverage_status"] == "مفقود"
    assert trace["findings"][0]["finding_id"] == "1:1"
    assert issue["coverage_status"] == "تعذّر التحقق"
    cr = report["coverage_report"]
    assert cr["unresolved_findings"] == cr["open_coverage_issues"] == 1
    assert "غير محسومة" in cr["verdict"]
    if with_claim:
        assert cr["claims"][0]["note"] == trace["note"]
        assert cr["claim_counts"]["تعذّر التحقق"] == 1 and not cr["claim_counts"]["مفقود"]
    else:
        assert cr["claim_counts"] is None


def test_partial_echo_deduplicates_but_keeps_distinct_same_page_findings(client, monkeypatch):
    lid, scope, gap = _case(client, monkeypatch, False)
    other = dict(gap, description="نقص آخر", evidence="(a) Find pole.")
    report = _run_both(client, monkeypatch, lid, scope, [[gap, other], [gap]], {"issues": [gap]})
    first, second = report["issues"]
    assert report["deduplicated_count"] == 1
    assert first["reconciliation"]["outcome"] == "confirmed"
    assert [f["finding_id"] for f in first["reconciliation"]["findings"]] == ["1:1", "2:1"]
    assert second["reconciliation"]["outcome"] == "unresolved"
    assert second["evidence"] == other["evidence"]
    assert report["coverage_report"]["open_coverage_issues"] == 2


def test_equivalent_claim_retains_different_evidence(client, monkeypatch):
    lid, scope, gap = _case(client, monkeypatch)
    second = dict(gap, evidence="دليل ثان")
    report = _run_both(client, monkeypatch, lid, scope, [[gap], [second]], {"issues": []})
    issue, = report["issues"]
    assert [f["evidence"] for f in issue["reconciliation"]["findings"]] == [gap["evidence"], second["evidence"]]
    assert report["coverage_report"]["open_coverage_issues"] == 1
    assert report["deduplicated_count"] == 1


def test_completed_claim_visible_but_not_open(client, monkeypatch):
    lid, scope, gap = _case(client, monkeypatch)
    completed = dict(gap, coverage_status="مكتمل", target="b1", page=9,
                     description="مكتمل", evidence="محتوى المحاضرة")
    scope["claims"][0].update(page=9, requirement=completed["evidence"])
    report = _run_both(client, monkeypatch, lid, scope, [[], [completed]],
                       {"issues": [dict(completed, finding_id="2:1")]})
    cr = report["coverage_report"]
    assert cr["claims"][0]["status"] == "مكتمل"
    assert cr["claim_counts"]["مكتمل"] == 1 and cr["open_coverage_issues"] == 0
    assert "مطابق للجرد" in cr["verdict"]


@pytest.mark.parametrize("with_claim", [True, False])
def test_unsupported_synthesis_positive_cannot_close_a_gap(client, monkeypatch, with_claim):
    lid, scope, gap = _case(client, monkeypatch, with_claim)
    positive = dict(gap, target="b1", coverage_status="مكتمل", evidence="ادعاء غير موثّق",
                    description="يظهر في المحتوى", finding_id="1:1")
    report = _run_both(client, monkeypatch, lid, scope, [[gap], []], {"issues": [positive]})
    if with_claim:
        assert report["coverage_report"]["claim_counts"]["تعذّر التحقق"] == 1
    assert report["coverage_report"]["contradictory_findings"] == 2
    assert [i["evidence"] for i in report["issues"]] == [gap["evidence"], positive["evidence"]]


@pytest.mark.parametrize("echo", ["positive", "both", "none"])
@pytest.mark.parametrize("with_claim", [True, False])
def test_disagreement_preserves_both_judgments(client, monkeypatch, echo, with_claim):
    lid, scope, gap = _case(client, monkeypatch, with_claim)
    other = dict(gap, target="b1", coverage_status="مكتمل", evidence="دليل مخالف")
    if with_claim:
        other["description"] = "يوجد في آخر المحاضرة"
    items = {"positive": [other], "both": [gap, other], "none": []}[echo]
    report = _run_both(client, monkeypatch, lid, scope, [[gap], [other]], {"issues": items})
    cr = report["coverage_report"]
    assert cr["contradictory_findings"] == cr["open_coverage_issues"] == 2
    assert "غير محسومة" in cr["verdict"]
    if with_claim:
        assert cr["claim_counts"]["تعذّر التحقق"] == 1 and not cr["claim_counts"]["مكتمل"]
    traces = [i["reconciliation"] for i in report["issues"]]
    assert all(t["outcome"] == "contradictory" for t in traces)
    assert [(t["findings"][0]["coverage_status"], t["findings"][0]["evidence"]) for t in traces] == [
        ("مفقود", gap["evidence"]), ("مكتمل", other["evidence"])
    ]


@pytest.mark.parametrize("invalid", [None, "source_id", "page", "target", "quote", "finding_id", "not_in_doc", "not_in_source"])
def test_explicit_resolution_requires_source_and_lecture_evidence(client, monkeypatch, invalid):
    lid, scope, gap = _case(client, monkeypatch)
    gap.update(page=9, evidence="محتوى المحاضرة")
    if invalid == "not_in_doc":
        gap.update(page=1, evidence="(b) Sketch step.")
    if invalid == "not_in_source":
        sources.update_page(gap["source_id"], 9, "نص مختلف", False)
    scope["claims"][0].update(page=gap["page"], requirement=gap["evidence"])
    proof = dict(finding_id="1:1", source_id=gap["source_id"], page=gap["page"],
                 target="b1", quote=gap["evidence"])
    if invalid in proof:
        proof[invalid] = 8 if invalid == "page" else "wrong"
    report = _run_both(client, monkeypatch, lid, scope, [[gap], []], {"issues": [], "resolutions": [proof]})
    issue, = report["issues"]
    trace = issue["reconciliation"]
    cr = report["coverage_report"]
    assert trace["findings"][0]["description"] == gap["description"]
    if invalid:
        assert trace["outcome"] == "unresolved" and trace["proof"] is None
        assert cr["claim_counts"]["تعذّر التحقق"] == cr["open_coverage_issues"] == 1
    else:
        assert trace["outcome"] == "resolved"
        assert trace["proof"] == dict(proof, source_batch=2, target_field="text")
        assert cr["claims"][0]["status"] == "مكتمل" and cr["claims"][0]["target"] == "b1"
        assert cr["open_coverage_issues"] == 0 and cr["claim_counts"]["مكتمل"] == 1
        assert "مطابق للجرد" in cr["verdict"]


def test_synthesis_cannot_erase_deferred_overflow(client, monkeypatch):
    lid, scope, gap = _case(client, monkeypatch, False)
    items = [dict(gap, description=f"branch {i}", evidence=f"evidence {i}") for i in range(101)]
    report = _run_both(client, monkeypatch, lid, scope, [items[:60], items[60:]], {"issues": items[:100]})
    assert report["issue_overflow"] and report["overflow_count"] == 1
    assert [i["evidence"] for i in report["issues"]] == [i["evidence"] for i in items]
    assert report["issues"][-1]["reconciliation"]["outcome"] == "unresolved"
    assert report["coverage_report"]["open_coverage_issues"] == 101


def test_interrupted_synthesis_and_legacy_local_replay(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "DATA", tmp_path)
    calls = []

    def agent(req):
        batch = req.context["batch"]
        calls.append(batch.get("index", "synthesis"))
        if batch["role"] == "synthesis" and len(calls) <= 6:
            raise availability.ServiceError("temporary", "انقطاع")
        return json.dumps({"issues": [gap] if batch.get("index") == 1 else []})

    monkeypatch.setattr(engines, "agent", lambda *_: agent)
    with TestClient(app) as client:
        lid, scope, gap = _case(client, monkeypatch)
        assert client.post(f"/api/studio/{lid}/review", json=scope).status_code == 422
        failed = store.one("SELECT error,result FROM studio_runs WHERE task='review'")
        assert failed["error"] and json.loads(failed["result"]) is None
        jid = _start(client, lid, scope)
        job = _wait(client, jid)
        assert job["status"] == "failed" and job["plan"]["failed_indices"] == [3]
        assert job["plan"]["saved"] == 2

    with TestClient(app) as client:
        resume = client.get(f"/api/production/job/{jid}/resume-plan").json()
        assert resume["remaining"] == 1
        assert client.post(f"/api/production/job/{jid}/resume", json=resume).is_success
        assert _wait(client, jid)["status"] == "done"
        report = client.get(f"/api/production/job/{jid}").json()["result"]["output"]
        assert calls == [1, 2, "synthesis"] * 2 + ["synthesis"]
        issue, = report["issues"]
        assert issue["reconciliation"]["outcome"] == "unresolved"
        assert report["coverage_report"]["open_coverage_issues"] == 1

        # A crash after saving synthesis requires no calls, including for a v1 checkpoint.
        bundle = review_checkpoints.build_plan(lid, studio_api.Scope(**scope), engines.status("review"))
        scans, synth = review_checkpoints._valid_saved(bundle, jid)
        assert synth is not None
        old_key = review_checkpoints.digest([bundle["signature"], "synthesis",
                                             [review_checkpoints.digest(scans[i]) for i in (1, 2)]])
        with store.transaction() as db:
            review_checkpoints._record_done(db, jid, 3, "synthesis", old_key, {"issues": []}, 123)
        replay = review_checkpoints.execute(bundle, {"id": report["id"]}, jid, 0, args={})
        assert replay == report and len(calls) == 7
