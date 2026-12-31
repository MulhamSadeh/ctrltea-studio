"""Plan bounded multi-batch final review calls and merge issues without silent drops."""

from __future__ import annotations

import base64
from collections import defaultdict
from dataclasses import dataclass
import json
import re

from . import author_parts, gemini, sources, store
from .providers import Request, quote_matches

MAX_IMAGES = author_parts.MAX_IMAGES
CONTENT_LIMIT = author_parts.CONTENT_LIMIT
ISSUE_LIMIT = 100
COVERAGE_STATUSES = ("مكتمل", "جزئي", "مفقود", "تعذّر التحقق")


@dataclass(frozen=True)
class ReviewBatch:
    spans: list[tuple[str, str, int, int]]
    pages: dict[str, dict[str, str]]
    raw: dict[str, dict[str, str]]
    images: list[dict]
    request_bytes: int
    content_bytes: int


@dataclass(frozen=True)
class ReviewPlan:
    batches: list[ReviewBatch]
    unseen_pages: list[dict]
    total_images: int
    style: dict
    document: dict
    preferences: str
    sources: list[dict]


def _size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _split_text_ranges(text: str, limit: int) -> list[tuple[int, int]]:
    """Split text on readable boundaries (paragraphs -> lines -> spaces -> chars) with exact offsets."""
    if not text:
        return [(0, 0)]
    if _size(text) <= limit:
        return [(0, len(text))]

    def pack_boundaries(start: int, end: int, pattern: str) -> list[tuple[int, int]]:
        pieces = []
        pos = start
        for m in re.finditer(pattern, text[start:end]):
            cut = start + m.end()
            if cut > pos:
                pieces.append((pos, cut))
                pos = cut
        if pos < end:
            pieces.append((pos, end))
        return pieces

    def split_span(start: int, end: int, levels: tuple[str, ...]) -> list[tuple[int, int]]:
        if _size(text[start:end]) <= limit:
            return [(start, end)]
        if not levels:
            # Hard fallback for a single unbroken token exceeding the byte budget.
            chunks = []
            pos = start
            while pos < end:
                lo, hi = pos + 1, end
                best = pos + 1
                while lo <= hi:
                    mid = (lo + hi) // 2
                    if _size(text[pos:mid]) <= limit:
                        best = mid
                        lo = mid + 1
                    else:
                        hi = mid - 1
                chunks.append((pos, best))
                pos = best
            return chunks
        pieces = pack_boundaries(start, end, levels[0])
        if len(pieces) <= 1:
            return split_span(start, end, levels[1:])
        out: list[tuple[int, int]] = []
        cur_start, cur_end = None, None
        for a, b in pieces:
            if _size(text[a:b]) > limit:
                if cur_start is not None:
                    out.append((cur_start, cur_end))
                    cur_start = cur_end = None
                out.extend(split_span(a, b, levels[1:]))
                continue
            if cur_start is None:
                cur_start, cur_end = a, b
            elif _size(text[cur_start:b]) <= limit:
                cur_end = b
            else:
                out.append((cur_start, cur_end))
                cur_start, cur_end = a, b
        if cur_start is not None:
            out.append((cur_start, cur_end))
        return out

    # Reuse author_parts.paragraphs first so paragraph boundaries match authoring.
    para_ranges = list(author_parts.paragraphs(text))
    result: list[tuple[int, int]] = []
    cur_start, cur_end = None, None
    for a, b in para_ranges:
        if _size(text[a:b]) > limit:
            if cur_start is not None:
                result.append((cur_start, cur_end))
                cur_start = cur_end = None
            result.extend(split_span(a, b, (r"\r?\n", r"[ \t]+")))
            continue
        if cur_start is None:
            cur_start, cur_end = a, b
        elif _size(text[cur_start:b]) <= limit:
            cur_end = b
        else:
            result.append((cur_start, cur_end))
            cur_start, cur_end = a, b
    if cur_start is not None:
        result.append((cur_start, cur_end))
    return result


def load_page_image(sid: str, number: int, kind: str) -> dict | None:
    if kind not in sources.VISUAL_KINDS:
        return None
    if not store.all_rows(
        "SELECT 1 FROM pages WHERE source_id=? AND number=? AND excluded=0",
        (sid, number),
    ):
        return None
    try:
        png = sources.page_image(sid, number)
    except (OSError, RuntimeError, ValueError, OverflowError):
        raise ValueError(
            f"تعذّر عرض صورة الصفحة {number} بأمان. أعد المعالجة أو ألغ إرفاق الصور أو أضف وصفًا معتمدًا."
        ) from None
    return {
        "source_id": sid,
        "page": str(number),
        "png": base64.b64encode(png).decode("ascii"),
    }


def build_scan_context(
    batch_pages: dict,
    batch_raw: dict,
    batch_images: list[dict],
    spans: list[tuple[str, str, int, int]],
    *,
    document: dict,
    preferences: str,
    style: dict,
    source_roles: list[dict],
    index: int,
    total: int,
    claims: list[dict] | None = None,
) -> dict:
    ctx = {
        "pages": batch_pages,
        "raw": batch_raw,
        "document": document,
        "preferences": preferences,
        "style": style["profile"],
        "approved_references": style.get("references", {}),
        "sources": source_roles,
        "batch": {
            "role": "scan",
            "index": index + 1,
            "total": total,
            "coverage_deferred": total > 1,
            "spans": [
                {"source_id": sid, "page": int(n), "start": a, "end": b}
                for sid, n, a, b in spans
            ],
        },
    }
    if claims:
        ctx["claims"] = claims
    if batch_images:
        ctx["_images"] = batch_images
    return ctx


def build_synthesis_context(
    plan: ReviewPlan,
    batch_issues: list[dict],
    deferred_coverage: list[dict],
    claims: list[dict] | None = None,
) -> dict:
    seen_pages = [
        {"source_id": sid, "page": int(n), "start": a, "end": b}
        for batch in plan.batches
        for sid, n, a, b in batch.spans
    ]
    ctx = {
        "pages": {},
        "raw": {},
        "document": plan.document,
        "preferences": plan.preferences,
        "style": plan.style["profile"],
        "sources": plan.sources,
        "batch": {
            "role": "synthesis",
            "total": len(plan.batches),
            "batches_completed": len(plan.batches),
            "coverage_deferred": False,
            "seen_pages": seen_pages,
            "unseen_pages": plan.unseen_pages,
            "batch_issues": batch_issues,
            # Keep editor-only data (especially long "before" text) out of the wire payload.
            "deferred_coverage": [
                {k: v for k, v in finding.items() if k not in ("scope", "before")}
                for finding in deferred_coverage
            ],
        },
    }
    if claims:
        ctx["claims"] = claims
    return ctx


def _too_large() -> ValueError:
    return ValueError(
        "تعذّر تقسيم المراجعة بأمان ضمن ميزانية الطلب. قلّل حجم المحاضرة أو ألغ إرفاق الصور."
    )


def plan_review(
    lid: str,
    *,
    context: dict,
    document: dict,
    preferences: str,
    style: dict,
    source_roles: list[dict],
    system_prompt: str,
    schema: dict,
    include_images: bool = False,
) -> ReviewPlan:
    source_kinds = {
        r["id"]: r["kind"]
        for r in store.all_rows("SELECT id,kind FROM sources WHERE lecture_id=?", (lid,))
    }
    source_order = [
        r["id"]
        for r in store.all_rows(
            "SELECT id FROM sources WHERE lecture_id=? ORDER BY priority,created", (lid,)
        )
    ]
    pages_map = context.get("pages", {})
    raw_map = context.get("raw", {})
    unseen_pages = list(context.get("unseen_pages", []))

    ordered_units: list[tuple[str, str, int, int, str, dict | None]] = []
    loaded_images = 0
    for sid in source_order:
        if sid not in pages_map:
            continue
        kind = source_kinds.get(sid, "")
        for n_str in sorted(pages_map[sid], key=lambda x: int(x)):
            text = pages_map[sid][n_str]
            img = load_page_image(sid, int(n_str), kind) if include_images else None
            if img is not None:
                loaded_images += 1
            ranges = _split_text_ranges(text, CONTENT_LIMIT)
            for idx, (a, b) in enumerate(ranges):
                # Attach the page image once with the first chunk of that page.
                ordered_units.append((sid, n_str, a, b, text[a:b], img if idx == 0 else None))

    def pack_units(units) -> ReviewBatch | None:
        pages_slice: dict[str, dict[str, str]] = {}
        raw_slice: dict[str, dict[str, str]] = {}
        images: list[dict] = []
        spans: list[tuple[str, str, int, int]] = []
        for sid, n_str, a, b, chunk, img in units:
            existing = pages_slice.setdefault(sid, {}).get(n_str, "")
            pages_slice[sid][n_str] = existing + chunk
            spans.append((sid, n_str, a, b))
            if n_str in raw_map.get(sid, {}):
                raw_slice.setdefault(sid, {})[n_str] = raw_map[sid][n_str]
            if img is not None:
                images.append(img)
        if len(images) > MAX_IMAGES:
            return None
        content_bytes = _size(pages_slice) + _size(raw_slice)
        # Keep the per-batch text chunk bounded by CONTENT_LIMIT when multi-chunk.
        if len(units) > 1 and content_bytes > CONTENT_LIMIT:
            return None
        # Measure the exact serialized wire request including document, style, preferences, sources, schema, and images.
        ctx = build_scan_context(
            pages_slice,
            raw_slice,
            images,
            spans,
            document=document,
            preferences=preferences,
            style=style,
            source_roles=source_roles,
            index=0,
            total=999,
        )
        wire = len(gemini.serialize(Request(system_prompt, ctx, schema), "review"))
        if wire > gemini.author_limit(images):
            return None
        return ReviewBatch(
            spans=spans,
            pages=pages_slice,
            raw=raw_slice,
            images=images,
            request_bytes=wire,
            content_bytes=content_bytes,
        )

    batches: list[ReviewBatch] = []
    if not ordered_units:
        # Document-only lecture with no text or visual pages: still allow 1 review pass.
        empty_batch = pack_units([])
        if empty_batch is None:
            raise _too_large()
        batches.append(empty_batch)
    else:
        group = []
        current_batch = None
        for unit in ordered_units:
            candidate = pack_units(group + [unit])
            if candidate is not None:
                group.append(unit)
                current_batch = candidate
                continue
            if current_batch is not None:
                batches.append(current_batch)
                group = []
                current_batch = None
            single = pack_units([unit])
            if single is None:
                raise _too_large()
            group = [unit]
            current_batch = single
        if current_batch is not None:
            batches.append(current_batch)

    return ReviewPlan(
        batches=batches,
        unseen_pages=unseen_pages,
        total_images=loaded_images,
        style=style,
        document=document,
        preferences=preferences,
        sources=source_roles,
    )


def _norm(value: str) -> str:
    return " ".join(value.split())


def split_scans(scans: list[dict]) -> tuple[list[dict], list[dict]]:
    """Derive stable IDs from ordered, validated scans without modifying saved responses."""
    immediate, deferred = [], []
    for batch, report in enumerate(scans, 1):
        for index, issue in enumerate(report["issues"], 1):
            if len(scans) > 1 and issue["category"] == "coverage":
                deferred.append(dict(issue, finding_id=f"{batch}:{index}"))
            else:
                immediate.append(issue)
    return immediate, deferred


def _verified_resolution(plan, finding, resolution, claims, blocks):
    """Only literal evidence in both the scanned source and lecture content can close a gap."""
    cid = finding["claim_id"]
    matches = [c for c in claims if c["id"] == cid]
    if cid and len(matches) != 1:
        return None
    claim = matches[0] if matches else {}
    sid, page = resolution["source_id"], resolution["page"]
    if any(s["source_id"] == sid and s.get("role") == "previous" for s in plan.sources):
        return None
    quote = resolution["quote"]
    if (
        not sid or not quote.strip()
        or (finding["source_id"] or claim.get("source_id")) != sid
        or (finding["page"] or claim.get("page")) != page
        or (claim and (claim["source_id"], claim["page"]) != (sid, page))
        or _norm(quote) != (_norm(finding["evidence"]) or _norm(claim.get("requirement", "")))
    ):
        return None
    block = blocks.get(resolution["target"])
    if not block:
        return None
    # Never match a ref.quote, editor annotation, replacement, style sample or raw OCR.
    field = next((name for name in ("text", "problem", "givens", "result", "latex")
                  if quote_matches(quote, block.get(name, ""))), None)
    if not field:
        return None
    for batch_number, batch in enumerate(plan.batches, 1):
        if quote_matches(quote, batch.pages.get(sid, {}).get(str(page), "")):
            return dict(resolution, source_batch=batch_number, target_field=field)
    return None


def _subjects(issue):
    """Detect incompatible judgments without grouping distinct ideas by page alone."""
    if issue.get("finding_id"):
        yield ("finding", issue["finding_id"])
    if issue["claim_id"]:
        yield ("claim", issue["claim_id"])
    else:
        for field in ("description", "evidence"):
            value = _norm(issue[field])
            if value:
                yield (issue["source_id"], issue["page"], field, value)


def reconcile_coverage(plan: ReviewPlan, deferred: list[dict], synthesis: dict, claims: list[dict]) -> list[dict]:
    """Reconcile against the local ledger, never against the size of the model's reply."""
    groups = defaultdict(list)
    echoes = defaultdict(list)
    statuses = defaultdict(set)
    attempts = defaultdict(list)
    result = []
    for finding in deferred:
        groups[_issue_key(finding)].append(finding)
    for issue in synthesis["issues"]:
        if issue["category"] != "coverage":
            result.append(issue)
            continue
        key = _issue_key(issue)
        echoes[key].append(issue)
        groups.setdefault(key, [])
    for resolution in synthesis.get("resolutions", []):
        attempts[resolution["finding_id"]].append(resolution)
    subjects = {}
    for key, findings in groups.items():
        subjects[key] = {s for item in findings + echoes[key] for s in _subjects(item)}
        status = (findings or echoes[key])[0]["coverage_status"] or "جزئي"
        for subject in subjects[key]:
            statuses[subject].add(status)

    blocks = {b["id"]: b for s in plan.document.get("sections", []) for b in s.get("blocks", [])}
    for key, findings in groups.items():
        repeated = echoes[key]
        item = (findings or repeated)[0]
        conflict = any(len(statuses[s]) > 1 for s in subjects[key])
        if not findings and not conflict:
            result.extend(repeated)
            continue
        proposed = [r for f in findings for r in attempts[f["finding_id"]]]
        proof = None
        if not conflict and not repeated:
            for resolution in proposed:
                proof = _verified_resolution(plan, item, resolution, claims, blocks)
                if proof:
                    break

        issue = dict(item)
        finding_ids = {f["finding_id"] for f in findings}
        if conflict:
            outcome = "contradictory"
            note = "أحكام متعارضة على المطلب نفسه. راجع الأدلة قبل حسم التغطية."
            if findings and not repeated:
                note += " لم يحسم التجميع هذه الملاحظة."
        elif proof:
            outcome = "resolved"
            note = "حُسمت الملاحظة بمطابقة الاقتباس مع نص المصدر وعنصر المحاضرة."
            issue.update(coverage_status="مكتمل", target=proof["target"], scope="block",
                         source_id=proof["source_id"], page=proof["page"],
                         description=note, evidence=proof["quote"], suggestion="لا تعديل مقترح.",
                         field="", before="", replacement="")
        elif repeated and not proposed and all(
            not echo.get("finding_id") or echo["finding_id"] in finding_ids
            for echo in repeated
        ):
            # Affirming an existing completed row does not clear a gap. A contrary
            # status for the same subject was handled by the conflict branch above.
            outcome = "confirmed"
            note = "أعاد التجميع الملاحظة. يبقى الحكم للمحرّر."
        else:
            outcome = "unresolved"
            note = ("لم يحسم التجميع هذه الملاحظة. يلزم التحقق من الدليل قبل إغلاقها."
                    if proposed or repeated else
                    "لم يحسم التجميع هذه الملاحظة ولم يذكرها في النتيجة. يلزم تحقق المحرّر.")
        if outcome in ("unresolved", "contradictory"):
            issue.update(coverage_status="تعذّر التحقق", field="", before="", replacement="")
        issue["reconciliation"] = {
            "id": findings[0]["finding_id"] if findings else f"synthesis:{len(result) + 1}",
            "outcome": outcome, "note": note, "findings": findings,
            "synthesis": repeated, "attempts": proposed, "proof": proof,
        }
        result.append(issue)
    return result


def _issue_key(issue: dict) -> tuple:
    return (
        issue.get("target", ""),
        issue.get("category", ""),
        issue.get("severity", ""),
        issue.get("field", ""),
        issue.get("source_id", ""),
        issue.get("page"),
        issue.get("claim_id", ""),
        issue.get("coverage_status", ""),
        _norm(issue.get("description", "")),
        _norm(issue.get("evidence", "")),
        _norm(issue.get("suggestion", "")),
        _norm(issue.get("replacement", "")),
    )


def merge_issues(raw_issues: list[dict]) -> tuple[list[dict], int]:
    """Keep distinct edits and judgments; aggregate supporting evidence for the same claim."""
    seen = {}
    merged: list[dict] = []
    dedup_count = 0
    for issue in raw_issues:
        key = _issue_key(issue)
        trace = issue.get("reconciliation")
        if trace:
            dedup_count += max(0, len(trace["findings"]) - 1)
            if issue.get("claim_id") and trace["findings"] and not trace["proof"]:
                # Only collapse identical original judgments with different supporting
                # excerpts. Never group by a shared provisional display status.
                original = trace["findings"][0]
                key = (_issue_key(dict(original, evidence="")), trace["outcome"])
            else:
                key += (trace["id"],)
        if key in seen:
            if trace:
                previous = seen[key]["reconciliation"]
                for field in ("findings", "synthesis", "attempts"):
                    previous[field].extend(trace[field])
            dedup_count += 1
            continue
        seen[key] = issue
        merged.append(issue)
    return merged, dedup_count


def filter_claims(lid: str, claims: list[dict]) -> tuple[list[dict], int]:
    """Drop claims pointing at explicitly excluded pages from required coverage."""
    excluded = {
        (sid, p["number"])
        for sid, rows in sources.authoring_pages(lid).items()
        for p in rows
        if p["excluded"]
    }
    allowed = []
    excluded_count = 0
    for claim in claims:
        if (claim["source_id"], claim["page"]) in excluded:
            excluded_count += 1
            continue
        allowed.append(claim)
    return allowed, excluded_count


def build_coverage_report(
    lid: str,
    doc_model,
    issues: list[dict],
    *,
    claims: list[dict] | None = None,
    excluded_claims: int = 0,
    unseen_pages: list[dict] | None = None,
    complete: bool = True,
    failed_batches: int = 0,
) -> dict:
    """Separate page inventory & processing status from idea/claim coverage (T03 statuses)."""
    warnings = sources.source_warnings(doc_model, lid)
    grouped = sources.authoring_pages(lid)
    excluded_pages = sum(1 for rows in grouped.values() for p in rows if p["excluded"])
    extraction_failed = [
        {"source_id": sid, "name": p["name"], "page": p["number"], "reason": p["reason"]}
        for sid, rows in grouped.items()
        for p in rows
        if not p["excluded"] and p["status"] == "extraction_failed"
    ]
    cleared_pages = [
        {"source_id": sid, "name": p["name"], "page": p["number"], "reason": p["reason"]}
        for sid, rows in grouped.items()
        for p in rows
        if not p["excluded"] and p["status"] == "cleared"
    ]
    unseen = list(unseen_pages or [])
    page_inventory = {
        "text_pages": warnings["source_pages"],
        "referenced_text_pages": warnings["covered_pages"],
        "visual_pages": warnings["visual_pages"],
        "referenced_visual_pages": warnings["covered_visual_pages"],
        "extraction_failed_pages": len(extraction_failed),
        "cleared_pages": len(cleared_pages),
        "unseen_pages": len(unseen),
        "excluded_pages": excluded_pages,
        "extraction_failed_items": extraction_failed,
        "cleared_items": cleared_pages,
        "unseen_items": unseen,
        "notice": "جرد الصفحات يتتبع وجود المراجع وحالة المعالجة فقط؛ وجود مرجع للصفحة لا يثبت اكتمال الأفكار أو فروع الأسئلة.",
    }

    # Reconcile explicit claim inventory against review issues using T03's four statuses.
    by_claim = {}
    for issue in issues:
        cid = issue.get("claim_id", "")
        if cid and issue.get("category") == "coverage":
            by_claim.setdefault(cid, []).append(issue)
    severity_rank = {"مفقود": 3, "جزئي": 2, "تعذّر التحقق": 1, "مكتمل": 0}
    claim_rows = []
    has_claims = bool(claims)
    for claim in claims or []:
        matches = by_claim.get(claim["id"], [])
        statuses = [
            m["coverage_status"]
            for m in matches
            if m.get("coverage_status") in COVERAGE_STATUSES
        ]
        pending = next((m for m in matches if m.get("reconciliation", {}).get("outcome")
                        in ("unresolved", "contradictory")), None)
        if pending:
            status = "تعذّر التحقق"
            target = pending["target"]
            note = pending["reconciliation"]["note"]
        elif statuses:
            status = max(statuses, key=lambda s: severity_rank[s])
            primary_issue = next(m for m in matches if m.get("coverage_status") == status)
            target = primary_issue.get("target", "")
            note = primary_issue.get("description", "")
        elif matches:
            primary_issue = matches[0]
            status = "جزئي" if primary_issue.get("category") == "coverage" else "تعذّر التحقق"
            target = primary_issue.get("target", "")
            note = primary_issue.get("description", "")
        else:
            status = "تعذّر التحقق"
            target = ""
            note = "لم يُصدر النموذج حكمًا صريحًا على هذا المطلب."
        claim_rows.append({
            "id": claim["id"],
            "source_id": claim["source_id"],
            "page": claim["page"],
            "requirement": claim["requirement"],
            "target": target,
            "status": status,
            "note": note,
        })

    claim_counts = None
    if has_claims:
        claim_counts = {
            "total": len(claim_rows),
            "مكتمل": sum(1 for r in claim_rows if r["status"] == "مكتمل"),
            "جزئي": sum(1 for r in claim_rows if r["status"] == "جزئي"),
            "مفقود": sum(1 for r in claim_rows if r["status"] == "مفقود"),
            "تعذّر التحقق": sum(1 for r in claim_rows if r["status"] == "تعذّر التحقق"),
            "excluded": excluded_claims,
        }

    open_coverage_issues = [
        i for i in issues if i.get("category") == "coverage" and i.get("coverage_status") != "مكتمل"
    ]
    unresolved = sum(i.get("reconciliation", {}).get("outcome") == "unresolved" for i in open_coverage_issues)
    contradictory = sum(i.get("reconciliation", {}).get("outcome") == "contradictory" for i in open_coverage_issues)
    has_gaps = bool(
        open_coverage_issues
        or (claim_counts and (claim_counts["جزئي"] or claim_counts["مفقود"] or claim_counts["تعذّر التحقق"]))
    )

    if not complete or failed_batches > 0:
        verdict = "غير مكتمل — تعثرت دفعة أو أكثر؛ لا يمكن الحكم بتغطية المحاضرة."
    elif unresolved or contradictory:
        verdict = "التغطية غير محسومة — توجد ملاحظات أولية أو متعارضة تحتاج مراجعة المحرّر."
    elif has_gaps:
        verdict = "توجد فجوات تغطية مفتوحة تحتاج مراجعة المحرّر."
    elif unseen or extraction_failed:
        verdict = "توجد صفحات غير مرئية أو تعذّر استخراجها؛ التغطية غير محسومة."
    elif not has_claims:
        verdict = "غير محسوم — لم يتوفّر جرد مطالب صريح؛ وجود المراجع لا يثبت الاكتمال."
    else:
        verdict = "مطابق للجرد المسلّم حسب نتيجة المراجعة الآلية — قرار الاعتماد للمحرّر وحده."

    return {
        "page_inventory": page_inventory,
        "has_claim_inventory": has_claims,
        "claims": claim_rows,
        "claim_counts": claim_counts,
        "open_coverage_issues": len(open_coverage_issues),
        "unresolved_findings": unresolved,
        "contradictory_findings": contradictory,
        "verdict": verdict,
        "assessment_notice": "هذه النتيجة تعرض حالة المعالجة وما أبلغ به النموذج فقط؛ دقة اكتشاف الفجوات تعتمد على النموذج وتتطلب مراجعة بشرية.",
    }
