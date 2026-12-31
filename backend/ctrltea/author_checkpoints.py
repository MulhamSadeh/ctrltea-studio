"""Private, local SQLite checkpoints. Importing this module performs no I/O."""

import json
from . import accounts, persistence, store
from .author_parts import digest
from .author_validation import AuthoringValidationError


def enabled():
    return persistence.backend() == "sqlite" and not accounts.enabled()


def lookup(jid):
    if not enabled():
        return None
    rows = store.all_rows("SELECT * FROM author_plans WHERE job_id=?", (jid,))
    return rows[0] if rows else None


def require_local():
    if not enabled():
        raise store.Conflict("استعادة أجزاء التأليف متاحة محلياً فقط.")


def register(db, lid, jid, plan):
    require_local()
    # A resume always uses the same job AND run. A new job gets a new plan.
    db.execute(
        """INSERT INTO author_plans(run_id,job_id,base_revision,plan_hash,plan_json,
           provider,model,total_parts,attempt_id,created) VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (plan.run, jid, plan.manifest["base_revision"], plan.signature, json.dumps(plan.metadata),
         plan.cfg["provider"], plan.cfg["model"], len(plan.parts), store.uid(), store.now()),
    )
    db.execute("UPDATE author_runs SET status='assembling' WHERE id=?", (plan.run,))
    # A replacement plan may adopt a validated prefix from the previous
    # unfinished attempt. Never reuse a completed draft for a new generation.
    previous = db.execute(
        """SELECT p.* FROM author_plans p JOIN jobs j ON j.id=p.job_id
           WHERE j.lecture_id=? AND j.status IN ('failed','cancelled','interrupted')
           AND p.job_id<>? ORDER BY p.rowid DESC LIMIT 1""", (lid, jid)
    ).fetchone()
    if previous:
        return len(read_prefix(plan, previous["run_id"], adopt=db))
    return 0


def verify(plan, row):
    if (not row or plan.run != row["run_id"] or plan.signature != row["plan_hash"]
            or len(plan.parts) != row["total_parts"] or digest(json.loads(row["plan_json"])) != plan.signature):
        raise store.Conflict("تغيّر نطاق التأليف أو إعداداته. راجع خطة جديدة قبل الإرسال.")


def dependency(results, keys):
    # Every later part consumes context from the preceding sequence.
    return digest([(k, result["sections"]) for k, result in zip(keys, results)])


def put(db, plan, previous, result, amounts, origin):
    require_local()
    index = len(previous)
    db.execute(
        """INSERT INTO author_checkpoints(run_id,part_index,input_hash,dependency_hash,
           output_hash,result_json,request_bytes,origin,created) VALUES(?,?,?,?,?,?,?,?,?)""",
        (plan.run, index + 1, plan.keys[index], dependency(previous, plan.keys),
         digest(result), json.dumps(result, ensure_ascii=False), amounts["request_bytes"], origin, store.now()),
    )


def read_prefix(plan, run=None, *, adopt=None):
    require_local()
    run = run or plan.run
    rows = store.all_rows("SELECT * FROM author_checkpoints WHERE run_id=? ORDER BY part_index", (run,))
    results = []
    for index, row in enumerate(rows):
        if (index >= len(plan.keys) or row["part_index"] != index + 1
                or row["input_hash"] != plan.keys[index]
                or row["dependency_hash"] != dependency(results, plan.keys)):
            break
        try:
            result = json.loads(row["result_json"])
            if not isinstance(result, dict) or result.get("run_id") != run or digest(result) != row["output_hash"]:
                break
            request, amounts = plan.request(index, results)
            result["run_id"] = plan.run
            result = plan.validate(request, json.dumps(result))
        except (ValueError, TypeError, RecursionError):
            break
        if adopt is not None:
            put(adopt, plan, results, result, amounts, "reused")
        results.append(result)
    return results


def truncate(db, run, count):
    require_local()
    db.execute("DELETE FROM author_checkpoints WHERE run_id=? AND part_index>?", (run, count))


def summary(row):
    require_local()
    specs = json.loads(row["plan_json"])["parts"]
    rows = store.all_rows(
        "SELECT part_index,origin,request_bytes FROM author_checkpoints WHERE run_id=? ORDER BY part_index",
        (row["run_id"],),
    )
    return dict(total=len(specs), saved=len(rows), remaining=len(specs)-len(rows),
                repaired=sum(r["origin"] == "repaired" for r in rows),
                reused=sum(r["origin"] == "reused" for r in rows),
                max_bytes=max(x["request_bytes"] for x in specs),
                max_output=max(x["estimated_output"] for x in specs),
                attempt=row["attempt_id"])


def generate(plan, log, jid, request_cap):
    from . import engines, production, availability
    from .author_validation import error_item

    row = lookup(jid)
    verify(plan, row)
    results = read_prefix(plan)
    if len(results) != summary(row)["saved"] or len(plan.parts) - len(results) > request_cap:
        raise store.Conflict("تغيّرت الأجزاء المحفوظة. راجع عدد الطلبات قبل الاستئناف.")
    agent = engines.agent("author", log) if len(results) < len(plan.parts) else None
    for index in range(len(results), len(plan.parts)):
        request, amounts = plan.request(index, results)
        production.guard(log["config"])
        try:
            try:
                raw = agent(request)
            except availability.ServiceError as failure:
                if not getattr(failure, "partial", None):
                    raise
                raw = failure.partial
                raise AuthoringValidationError([error_item([], str(failure), "provider.truncated")]) from None
            production.guard()
            result = plan.validate(request, raw)
        except AuthoringValidationError as exc:
            exc.candidate = raw
            exc.scope = dict(manifest=request.context["manifest"], target=plan.target,
                             part=index + 1, parts=len(plan.parts), key=plan.keys[index],
                             dependency=dependency(results, plan.keys))
            raise
        # The provider call and conversion never hold a database write lock.
        with store.transaction() as db:
            production.guard()
            put(db, plan, results, result, amounts, "generated")
        results.append(result)
    return plan.merge(results)
