"""Local SQLite checkpoints for resumable multi-batch final review."""

from __future__ import annotations

import copy
import json

from . import author_parts, editorial, engines, gemini, review_parts, store, study, studio_api as studio
from .author_parts import digest
from .models import uid


PLANNER_VERSION = 1


def enabled() -> bool:
    from . import author_checkpoints

    return author_checkpoints.enabled()


def require_local() -> None:
    if not enabled():
        raise store.Conflict("استعادة دفعات المراجعة متاحة محلياً فقط.")


def lookup(jid: str):
    if not enabled():
        return None
    rows = store.all_rows("SELECT * FROM review_plans WHERE job_id=?", (jid,))
    return rows[0] if rows else None


def settings(cfg: dict) -> dict:
    return {
        "provider": cfg["provider"],
        "model": cfg["model"],
        "endpoint": cfg["endpoint"],
        "version": PLANNER_VERSION,
        "prompt": digest(editorial.prompt("review")),
        "schema": digest(studio._review_contract()),
        "limits": [
            review_parts.MAX_IMAGES,
            review_parts.CONTENT_LIMIT,
            review_parts.ISSUE_LIMIT,
            gemini.author_limit(False),
            gemini.author_limit(True),
        ],
    }


def _options(data: dict) -> dict:
    return {k: v for k, v in data.items() if k != "consent"}


def build_plan(lid: str, data: studio.Scope, cfg: dict):
    doc = study.at_revision(lid, data.revision)
    lookup_map = studio.targets(doc)
    if not lookup_map:
        raise ValueError("أضف محتوى قبل الفحص.")
    context = studio.source_context(lid, include_images=data.include_images)
    style = studio.authoring.style_info()
    style["references"] = studio.authoring.reference_retrieval.for_lecture(lid)
    fp = studio.authoring.fingerprint(lid)
    source_roles = [
        {
            "source_id": s["id"],
            "name": s["name"],
            "role": s["role"],
            "priority": s["priority"],
            "linked_id": s["linked_id"],
            "kind": s["kind"],
        }
        for s in store.all_rows(
            "SELECT id,name,role,priority,linked_id,kind FROM sources WHERE lecture_id=? ORDER BY priority,created",
            (lid,),
        )
        if s["id"] in context["pages"]
    ]
    doc_payload = doc.model_dump(exclude_defaults=True)
    active_claims, excluded_claims = review_parts.filter_claims(
        lid, [c.model_dump() for c in data.claims]
    )
    plan = review_parts.plan_review(
        lid,
        context=context,
        document=doc_payload,
        preferences=data.preferences,
        style=style,
        source_roles=source_roles,
        system_prompt=editorial.prompt("review"),
        schema=studio._review_contract(),
        include_images=data.include_images,
    )
    meta_settings = settings(cfg)
    opts = _options(data.model_dump())
    scan_keys = []
    for index, batch in enumerate(plan.batches):
        scan_keys.append(
            digest([
                meta_settings,
                opts,
                fp,
                style["sha256"],
                digest(doc_payload),
                source_roles,
                active_claims,
                "scan",
                index + 1,
                batch.spans,
                [digest(img) for img in batch.images],
            ])
        )
    has_synthesis = len(plan.batches) > 1
    metadata = {
        "settings": meta_settings,
        "options": digest(opts),
        "style_sha256": style["sha256"],
        "fingerprint": fp,
        "scan_count": len(plan.batches),
        "synthesis": has_synthesis,
        "total_batches": len(plan.batches) + int(has_synthesis),
        "total_images": plan.total_images,
        "scan_images": [len(b.images) for b in plan.batches],
        "max_bytes": max(b.request_bytes for b in plan.batches),
        "scan_keys": scan_keys,
    }
    signature = digest(metadata)
    return dict(
        lid=lid,
        doc=doc,
        claims=active_claims,
        excluded_claims=excluded_claims,
        plan=plan,
        lookup=lookup_map,
        fingerprint=fp,
        style=style,
        metadata=metadata,
        signature=signature,
        scan_keys=scan_keys,
        total_batches=metadata["total_batches"],
        scan_count=metadata["scan_count"],
        has_synthesis=has_synthesis,
    )


def _synth_key(bundle: dict, scan_results: list[dict], *, legacy=False) -> str:
    parts = [
        bundle["signature"],
        "synthesis",
        [digest(r) for r in scan_results],
    ]
    if not legacy:
        request = studio.synthesis_request({})
        parts.extend([request.system, request.schema])
    return digest(parts)


def register(db, lid: str, jid: str, bundle: dict, cfg: dict, base_revision: int, snap: str) -> None:
    require_local()
    db.execute(
        """INSERT INTO review_plans(
           job_id,lecture_id,base_revision,snapshot,style_sha256,plan_hash,plan_json,
           provider,model,total_batches,scan_batches,attempt_id,created
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            jid,
            lid,
            base_revision,
            snap,
            bundle["style"]["sha256"],
            bundle["signature"],
            json.dumps(bundle["metadata"], ensure_ascii=False),
            cfg["provider"],
            cfg["model"],
            bundle["total_batches"],
            bundle["scan_count"],
            uid(),
            store.now(),
        ),
    )


def verify(bundle: dict, row: dict) -> None:
    if (
        not row
        or bundle["signature"] != row["plan_hash"]
        or bundle["total_batches"] != row["total_batches"]
        or bundle["style"]["sha256"] != row["style_sha256"]
        or digest(json.loads(row["plan_json"])) != row["plan_hash"]
    ):
        raise store.Conflict("تغيّرت مواد المراجعة أو الأسلوب أو الإعدادات. ابدأ فحصاً جديداً.")


def _valid_saved(bundle: dict, jid: str) -> tuple[dict[int, dict], dict | None]:
    rows = store.all_rows(
        "SELECT * FROM review_checkpoints WHERE job_id=? ORDER BY batch_index",
        (jid,),
    )
    by_idx = {r["batch_index"]: r for r in rows}
    scan_results: dict[int, dict] = {}
    has_coverage = bool(bundle["plan"].batches and any(b.pages for b in bundle["plan"].batches))
    for i in range(1, bundle["scan_count"] + 1):
        row = by_idx.get(i)
        if not row or row["state"] != "done" or row["role"] != "scan":
            continue
        if row["input_hash"] != bundle["scan_keys"][i - 1]:
            continue
        try:
            payload = json.loads(row["result_json"])
            if not isinstance(payload, dict) or digest(payload) != row["output_hash"]:
                continue
            validated = studio.Report.model_validate(payload, strict=True).model_dump()
            studio._validate_issues(validated["issues"], bundle["lookup"], has_coverage)
        except (ValueError, TypeError, RecursionError):
            continue
        scan_results[i] = validated

    synth_result = None
    if bundle["has_synthesis"] and len(scan_results) == bundle["scan_count"]:
        synth_idx = bundle["scan_count"] + 1
        row = by_idx.get(synth_idx)
        ordered = [scan_results[i] for i in range(1, bundle["scan_count"] + 1)]
        if row and row["state"] == "done" and row["role"] == "synthesis":
            legacy = row["input_hash"] == _synth_key(bundle, ordered, legacy=True)
            if legacy or row["input_hash"] == _synth_key(bundle, ordered):
                try:
                    payload = json.loads(row["result_json"])
                    if isinstance(payload, dict) and digest(payload) == row["output_hash"]:
                        model = studio.Report if legacy else studio.SynthesisReport
                        validated = model.model_validate(payload, strict=True).model_dump()
                        studio._validate_issues(validated["issues"], bundle["lookup"], has_coverage)
                        synth_result = validated
                except (ValueError, TypeError, RecursionError):
                    synth_result = None
    return scan_results, synth_result


def count_saved(bundle: dict, jid: str) -> int:
    scans, synth = _valid_saved(bundle, jid)
    return len(scans) + int(synth is not None)


def clear_invalid(db, bundle: dict, jid: str) -> None:
    scans, synth = _valid_saved(bundle, jid)
    keep = set(scans.keys())
    if synth is not None:
        keep.add(bundle["scan_count"] + 1)
    rows = store.all_rows("SELECT batch_index FROM review_checkpoints WHERE job_id=?", (jid,))
    for row in rows:
        if row["batch_index"] not in keep:
            db.execute(
                "DELETE FROM review_checkpoints WHERE job_id=? AND batch_index=?",
                (jid, row["batch_index"]),
            )


def summary(row: dict) -> dict:
    require_local()
    meta = json.loads(row["plan_json"])
    rows = store.all_rows(
        "SELECT batch_index,state,role FROM review_checkpoints WHERE job_id=? ORDER BY batch_index",
        (row["job_id"],),
    )
    saved = sum(1 for r in rows if r["state"] == "done")
    failed = [r["batch_index"] for r in rows if r["state"] == "failed"]
    total = int(row["total_batches"])
    return {
        "total": total,
        "saved": saved,
        "remaining": max(0, total - saved),
        "repaired": 0,
        "reused": 0,
        "failed": len(failed),
        "failed_indices": failed,
        "scan_count": meta["scan_count"],
        "synthesis": meta["synthesis"],
        "max_bytes": meta["max_bytes"],
        "max_output": meta["max_bytes"],
        "attempt": row["attempt_id"],
    }


def _record_done(db, jid: str, batch_index: int, role: str, input_hash: str, result: dict, request_bytes: int) -> None:
    db.execute(
        """INSERT OR REPLACE INTO review_checkpoints(
           job_id,batch_index,role,input_hash,output_hash,result_json,request_bytes,state,error,created
        ) VALUES(?,?,?,?,?,?,?,'done','',?)""",
        (
            jid,
            batch_index,
            role,
            input_hash,
            digest(result),
            json.dumps(result, ensure_ascii=False),
            request_bytes,
            store.now(),
        ),
    )


def _record_failed(db, jid: str, batch_index: int, role: str, input_hash: str, err_text: str) -> None:
    db.execute(
        """INSERT OR REPLACE INTO review_checkpoints(
           job_id,batch_index,role,input_hash,output_hash,result_json,request_bytes,state,error,created
        ) VALUES(?,?,?,?,'','',0,'failed',?,?)""",
        (jid, batch_index, role, input_hash, err_text[:400], store.now()),
    )


def execute(bundle: dict, log: dict, jid: str, request_cap: int, *, args: dict) -> dict:
    from . import production

    row = lookup(jid)
    verify(bundle, row)
    scan_results, synth_result = _valid_saved(bundle, jid)
    plan = bundle["plan"]
    total_scans = bundle["scan_count"]
    has_synthesis = bundle["has_synthesis"]
    has_coverage = bool(plan.batches and any(b.pages for b in plan.batches))
    remaining = bundle["total_batches"] - (len(scan_results) + int(synth_result is not None))
    if remaining > request_cap:
        raise store.Conflict("تغيّرت الدفعات المحفوظة. راجع عدد الطلبات قبل الاستئناف.")

    for index, batch in enumerate(plan.batches):
        batch_idx = index + 1
        if batch_idx in scan_results:
            continue
        batch_ctx = review_parts.build_scan_context(
            batch.pages,
            batch.raw,
            batch.images,
            batch.spans,
            document=plan.document,
            preferences=plan.preferences,
            style=plan.style,
            source_roles=plan.sources,
            index=index,
            total=total_scans,
            claims=bundle["claims"],
        )
        production.guard(log["config"])
        production.tick(jid, f"مراجعة الدفعة {batch_idx} من {total_scans}", part=batch_idx, parts=bundle["total_batches"])
        try:
            raw_report = studio.ask("review", log, batch_ctx, studio.Report)
            part_report = copy.deepcopy(raw_report)
            studio._validate_issues(part_report["issues"], bundle["lookup"], has_coverage)
        except production.Stopped:
            raise
        except Exception as exc:
            with store.transaction() as db:
                production.guard()
                _record_failed(db, jid, batch_idx, "scan", bundle["scan_keys"][index], production.message(exc))
            raise
        with store.transaction() as db:
            production.guard()
            _record_done(db, jid, batch_idx, "scan", bundle["scan_keys"][index], raw_report, batch.request_bytes)
        scan_results[batch_idx] = part_report

    ordered_scans = [scan_results[i] for i in range(1, total_scans + 1)]
    all_issues, deferred_coverage = review_parts.split_scans(ordered_scans)
    if has_synthesis:
        synth_idx = total_scans + 1
        if synth_result is None:
            synth_ctx = review_parts.build_synthesis_context(
                plan, all_issues, deferred_coverage, claims=bundle["claims"]
            )
            s_key = _synth_key(bundle, ordered_scans)
            production.guard(log["config"])
            production.tick(jid, "تجميع نتائج المراجعة وفحص الاتساق", part=synth_idx, parts=bundle["total_batches"])
            try:
                raw_synth = studio.ask("review", log, synth_ctx, studio.SynthesisReport)
                synth_result = copy.deepcopy(raw_synth)
                studio._validate_issues(synth_result["issues"], bundle["lookup"], has_coverage)
            except production.Stopped:
                raise
            except Exception as exc:
                with store.transaction() as db:
                    production.guard()
                    _record_failed(db, jid, synth_idx, "synthesis", s_key, production.message(exc))
                raise
            req_bytes = len(gemini.serialize(studio.synthesis_request(synth_ctx), "review"))
            with store.transaction() as db:
                production.guard()
                _record_done(db, jid, synth_idx, "synthesis", s_key, raw_synth, req_bytes)
        all_issues.extend(review_parts.reconcile_coverage(
            plan, deferred_coverage, synth_result, bundle["claims"]
        ))

    merged_issues, dedup_count = review_parts.merge_issues(all_issues)
    total_issues = len(merged_issues)
    overflow = total_issues > review_parts.ISSUE_LIMIT
    style = bundle["style"]
    coverage_report = review_parts.build_coverage_report(
        bundle["lid"],
        bundle["doc"],
        merged_issues,
        claims=bundle["claims"],
        excluded_claims=bundle["excluded_claims"],
        unseen_pages=plan.unseen_pages,
        complete=True,
        failed_batches=0,
    )
    report = {
        "issues": merged_issues,
        "digest": bundle["fingerprint"],
        "style_sha256": style["sha256"],
        "style_source": style["source"],
        "style_version_id": style["version_id"],
        "coverage": has_coverage,
        "coverage_report": coverage_report,
        "complete": True,
        "batches": {
            "scan_count": total_scans,
            "scan_images": [len(b.images) for b in plan.batches],
            "total_images": plan.total_images,
            "synthesis": has_synthesis,
            "completed": bundle["total_batches"],
            "total": bundle["total_batches"],
            "failed": 0,
        },
        "unseen_pages": plan.unseen_pages,
        "deduplicated_count": dedup_count,
        "issue_limit": review_parts.ISSUE_LIMIT,
        "issue_overflow": overflow,
        "total_issues": total_issues,
        "overflow_count": max(0, total_issues - review_parts.ISSUE_LIMIT),
        "id": log.get("id") or jid,
    }
    if overflow:
        report["overflow_notice"] = (
            f"تجاوزت الملاحظات المدمجة حد {review_parts.ISSUE_LIMIT} ملاحظة في الطلب الواحد "
            f"({total_issues} ملاحظة)؛ لم تُسقط أي ملاحظة. راجعها جميعاً قبل الاعتماد."
        )
    return report
