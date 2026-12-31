"""Personal studio. Every inference returns a draft. Writes require a human action."""

import hashlib
import io
import json
from pathlib import Path
from typing import Literal
import zipfile

import fitz
from fastapi import APIRouter, Depends, UploadFile
from pydantic import Field, ValidationError

from . import (
    authoring,
    audio,
    editorial,
    engines,
    gemini,
    sources,
    store,
    study,
    word_import,
    usage,
)
from .author_validation import (
    compatibility_payload,
    error_item,
    math_errors,
    AuthoringValidationError,
)
from .models import Model, LectureDocument, uid
from .providers import Providers, Request
from .study_api import local_only
from .vectors import sanitize

router = APIRouter(prefix="/api/studio", dependencies=[Depends(local_only)])


class Consent(Model):
    consent: bool = False


class StyleRequest(Consent):
    images: bool = False


class Style(Model):
    profile: str = Field(min_length=10, max_length=6000)


class Claim(Model):
    id: str = Field(min_length=1, max_length=80)
    source_id: str = Field(min_length=1, max_length=120)
    page: int = Field(ge=1)
    requirement: str = Field(min_length=1, max_length=1000)


class Scope(Consent):
    revision: int
    preferences: str = Field(default="", max_length=3000)
    mode: Literal["all", "selected", "append", "unfinished"] = "unfinished"
    section_ids: list[str] = Field(default_factory=list)
    block_id: str | None = None
    block_ids: list[str] = Field(default_factory=list, max_length=100)
    include_raw: bool = False
    include_images: bool = False
    claims: list[Claim] = Field(default_factory=list, max_length=500)


class Issue(Model):
    target: str = Field(max_length=200)
    category: Literal["science", "coverage", "style", "format"]
    severity: Literal["high", "medium", "low"]
    description: str = Field(min_length=1, max_length=2000)
    evidence: str = Field(max_length=2000)
    suggestion: str = Field(min_length=1, max_length=2000)
    field: Literal["", "title", "text", "latex", "problem", "givens", "result"]
    replacement: str = Field(max_length=30000)
    source_id: str = Field(default="", max_length=120)
    page: int | None = Field(default=None, ge=1)
    claim_id: str = Field(default="", max_length=80)
    coverage_status: Literal["", "مكتمل", "جزئي", "مفقود", "تعذّر التحقق"] = ""


class Report(Model):
    issues: list[Issue] = Field(max_length=100)


class Resolution(Model):
    finding_id: str = Field(max_length=80)
    source_id: str = Field(max_length=120)
    page: int = Field(ge=1)
    target: str = Field(max_length=200)
    quote: str = Field(max_length=2000)


class SynthesisIssue(Issue):
    finding_id: str = Field(default="", max_length=80)


class SynthesisReport(Report):
    issues: list[SynthesisIssue] = Field(max_length=100)
    resolutions: list[Resolution] = Field(default_factory=list, max_length=100)


class Decisions(Model):
    choices: dict[int, str | None]


def ask(name, log, context, model):
    if model is SynthesisReport:
        req = synthesis_request(context)
    else:
        contract = _review_contract() if model is Report else model.model_json_schema()
        req = Request(editorial.prompt(name), context, contract)
    obj = gemini.invoke(engines.agent(name, log), req)
    try:
        return model.model_validate(obj, strict=True).model_dump()
    except ValidationError:
        raise ValueError("النتيجة لا تطابق عقد المهمة. لم تُطبّق أي تعديلات.") from None


@router.get("/status")
def status(lid: str = ""):
    runs = store.all_rows(
        """SELECT id,task,model,revision,created,ms,error,usage
                         FROM studio_runs WHERE lid=? OR lid='' ORDER BY rowid DESC LIMIT 25""",
        (lid,),
    )
    unseen = []
    if lid:
        for sid, rows in sources.authoring_pages(lid).items():
            for p in rows:
                if p["excluded"] or p["status"] not in ("visual", "extraction_failed", "cleared"):
                    continue
                unseen.append({
                    "source_id": sid,
                    "name": p["name"],
                    "page": p["number"],
                    "status": p["status"],
                    "reason": p["reason"],
                })
    style = authoring.style_info()
    return dict(
        providers=[engines.status(t) for t in engines.TASKS],
        runs=runs,
        profile=style["profile"],
        style_source=style["source"],
        style_version_id=style["version_id"],
        style_sha256=style["sha256"],
        refs=store.all_rows("SELECT id,name FROM style_refs"),
        unseen_pages=unseen,
    )


@router.get("/providers")
def providers():
    return [engines.status(t) for t in engines.TASKS]


class LocalLimits(Model):
    provider: Literal["Gemini", "Cohere", "Hugging Face"]
    model: str = Field(pattern=r"^[a-zA-Z0-9._/-]{1,140}$")
    daily_requests: int | None = Field(default=None, strict=True, gt=0, le=10**12)
    rpm: int | None = Field(default=None, strict=True, gt=0, le=10**12)
    daily_tokens: int | None = Field(default=None, strict=True, gt=0, le=10**12)


@router.get("/usage")
def usage_status():
    return usage.report(providers())


@router.put("/usage/limits")
def set_limits(data: LocalLimits):
    with store.transaction() as db:
        db.execute("""INSERT OR REPLACE INTO api_limits
            (provider,model,daily_requests,rpm,daily_tokens) VALUES(?,?,?,?,?)""",
            (data.provider, data.model, data.daily_requests, data.rpm, data.daily_tokens))
    return usage_status()


@router.post("/providers/{task}/test")
def test_provider(task: str):
    return engines.check(task)


class ModelChoice(Model):
    model: str


@router.post("/providers/{task}/model")
def choose_model(task: str, data: ModelChoice):
    from . import availability

    availability.select(task, data.model.strip())
    return engines.status(task)


@router.post("/providers/{task}/sample")
def try_sample(task: str, data: Consent):
    if not data.consent or engines.status(task)["provider"] != "Gemini":
        raise ValueError("يتطلب اختبار التوليد موافقة صريحة.")
    return engines.sample(task)


class SpaceChoice(Model):
    space: str
    api_name: str = ""


@router.post("/providers/{task}/space")
def choose_space(task: str, data: SpaceChoice):
    engines.choose_space(task, data.space.strip(), data.api_name.strip())
    return engines.status(task)


@router.get("/pages/{sid}/1/progress")
def progress(sid: str):
    return audio.progress(sid)


@router.get("/runs/{rid}")
def load_run(rid: str):
    row = store.one("SELECT * FROM studio_runs WHERE id=?", (rid,))
    row["result"] = json.loads(row["result"])
    return row


@router.post("/style/references")
async def upload_reference(file: UploadFile):
    content = await file.read(30_000_001)
    if not content or len(content) > 30_000_000:
        raise ValueError("حجم المرجع غير صالح. الحد 30 MB.")
    name = Path(file.filename or "").name
    pages = []
    try:
        if name.lower().endswith(".pdf"):
            with fitz.open(stream=content, filetype="pdf") as doc:
                for p in doc:
                    pages.append(
                        dict(
                            page=p.number + 1,
                            text=p.get_text(sort=True),
                            images=len(p.get_images()),
                            drawings=len(p.get_drawings()),
                        )
                    )
        elif name.lower().endswith(".docx"):
            pages = [dict(text=word_import.parse(content, name)["source_text"])]
        else:
            raise ValueError("ارفع PDF أو DOCX.")
    except (RuntimeError, zipfile.BadZipFile, fitz.FileDataError):
        raise ValueError("تعذر قراءة المرجع.") from None
    if not pages:
        raise ValueError("الملف بلا صفحات.")
    with store.connect() as db:
        db.execute(
            "INSERT OR IGNORE INTO style_refs VALUES (?,?,?,?,?)",
            (
                uid(),
                name,
                hashlib.sha256(content).hexdigest(),
                content,
                json.dumps(pages, ensure_ascii=False),
            ),
        )
    return {"ok": True}


@router.delete("/style/references/{key}")
def forget(key: str):
    with store.connect() as db:
        db.execute("DELETE FROM style_refs WHERE id=?", (key,))
    return {"ok": True}


@router.post("/style/analyze")
def analyze(data: StyleRequest):
    refs = store.all_rows(
        "SELECT id,name,digest,extracted FROM style_refs ORDER BY rowid"
    )
    if not refs:
        raise ValueError("أضف مرجع أسلوب نهائياً أولاً.")
    with engines.execution(
        "style", "", ",".join(r["digest"] for r in refs), data.consent
    ) as log:
        import base64

        images = []
        for i, ref in enumerate(refs):
            if data.images and ref["name"].lower().endswith(".pdf"):
                raw = store.one(
                    "SELECT content FROM style_refs WHERE id=?", (ref["id"],)
                )["content"]
                with fitz.open(stream=raw, filetype="pdf") as doc:
                    for n in sorted(set([min(1, len(doc) - 1), len(doc) // 2])):
                        if len(images) >= 12:
                            raise ValueError(
                                "اختر ستة ملفات PDF على الأكثر أو ألغ إرفاق العينات."
                            )
                        p = doc[n]
                        scale = 1150 / max(p.rect.width, p.rect.height)
                        jpg = p.get_pixmap(matrix=fitz.Matrix(scale, scale)).tobytes(
                            "jpg"
                        )
                        images.append(
                            dict(
                                source_id=str(i + 1),
                                page=n + 1,
                                png=base64.b64encode(jpg).decode(),
                                mime="image/jpeg",
                            )
                        )
            elif not any(p["text"].strip() for p in json.loads(ref["extracted"])):
                raise ValueError(
                    "يتضمن الاختيار مرجعاً مصوّراً، فعّل إرفاق العينات أو أضف طبقة نصية."
                )
        log["result"] = ask(
            "style",
            log,
            dict(
                previous=authoring.profile(),
                _images=images,
                references=[json.loads(r["extracted"]) for r in refs],
            ),
            Style,
        )
        return log["result"]


@router.put("/style")
def approve_style(data: Style):
    if not data.profile.strip():
        raise ValueError("ملف فارغ")
    with store.connect() as db:
        db.execute(
            "INSERT INTO style_versions VALUES(?,?,?)",
            (uid(), data.profile, store.now()),
        )
    return data


def source_context(lid, include_raw=False, include_images=False):
    pages = {}
    raw = {}
    unseen = []
    for sid, rows in sources.authoring_pages(lid).items():
        for p in rows:
            if p["excluded"]:
                continue
            status = p["status"]
            if status == "text":
                text = p["text"]
                pages.setdefault(sid, {})[str(p["number"])] = text
                if include_raw and text != p["raw"]:
                    raw.setdefault(sid, {})[str(p["number"])] = p["raw"]
            elif include_images and status in ("visual", "extraction_failed"):
                pages.setdefault(sid, {})[str(p["number"])] = ""
            elif status in ("visual", "extraction_failed", "cleared"):
                unseen.append({
                    "source_id": sid,
                    "name": p["name"],
                    "page": p["number"],
                    "status": status,
                    "reason": p["reason"],
                })
    result = dict(pages=pages, raw=raw)
    if unseen:
        result["unseen_pages"] = unseen
    return result


@router.post("/{lid}/author")
def author(lid: str, data: Scope):
    # Synchronous callers use the same durable job as the activity panel.
    from . import production
    return production.inline_author(lid, data)


def author_plan(lid, data, config, run_id=None):
    from .author_parts import Plan

    doc = study.at_revision(lid, data.revision)
    ids = [s.id for s in doc.sections]
    chosen = None
    selected = set(data.block_ids)
    if selected:
        if data.block_id or selected - {
            b.id for s in doc.sections for b in s.blocks
        }:
            raise ValueError("تحديد العناصر غير صالح.")
        chosen = [
            s.id
            for s in doc.sections
            if any(b.id in selected for b in s.blocks)
        ]
    elif not data.block_id:
        if data.mode == "selected":
            if not data.section_ids or set(data.section_ids) - set(ids):
                raise ValueError("حدّد الأقسام المطلوبة في قائمة الحزمة.")
            chosen = data.section_ids
        elif data.mode == "all":
            chosen = ids
    run, packet = authoring.packet(
        lid,
        chosen,
        block_id=data.block_id,
        integrated=True,
        include_images=data.include_images,
        run_id=run_id,
        append=data.mode == "append" and not data.block_id and not selected,
    )
    context = source_context(lid, data.include_raw, include_images=data.include_images)
    with zipfile.ZipFile(io.BytesIO(packet)) as z:
        manifest = json.loads(z.read("manifest.json"))
        context.update(
            current=json.loads(z.read("current.json")),
            preferences=data.preferences,
            style=z.read("style.txt").decode(),
            approved_references=json.loads(z.read("references.json")),
            fields=json.loads(z.read("block-fields.json")),
        )
        target = (
            json.loads(z.read("block-target.json")) if data.block_id else None
        )
        if selected:
            context["selected_blocks"] = {
                s.id: [b.id for b in s.blocks if b.id in selected]
                for s in doc.sections
                if s.id in chosen
            }
    return Plan(manifest, context, target, config, data.model_dump(exclude={"consent"}),
                originals if data.include_images else None)


def generate_author(lid, job, data):
    from . import author_checkpoints as checkpoints

    jid = job["id"]
    row = checkpoints.lookup(jid)
    cap = json.loads(job["payload"]).get("request_cap", row["total_parts"])
    if cap == 0:
        # A crash after the last checkpoint requires a local merge only.
        from contextlib import nullcontext
        execution = nullcontext({"config": engines.status("author")})
    else:
        execution = engines.execution("author", lid, data.revision, data.consent)
    with execution as log:
        job["log_id"] = log.get("id")
        plan = author_plan(lid, data, log["config"], row["run_id"])
        result = checkpoints.generate(plan, log, jid, cap)
        doc = study.at_revision(lid, data.revision)
        return prepare_proposal(lid, result, doc, plan.manifest, plan.target,
                                set(data.block_ids), validating_plan=True)


def prepare_proposal(lid, result, doc, manifest, target, selected, *, partial=False, validating_plan=False):
    """Check scope and merge a fully validated candidate without saving a lecture."""
    def scope_error(message):
        return AuthoringValidationError([error_item(["sections"], message, "author.scope")])

    if selected:
        chosen = {task["section_id"] for task in manifest["tasks"]}
        selected_blocks = {
            s.id: {b.id for b in s.blocks if b.id in selected}
            for s in doc.sections if s.id in chosen
        }
        # Merge only exact targets, retaining the original order, metadata and siblings.
        changed = {}
        for sec in result["sections"]:
            allowed = selected_blocks.get(sec["id"], [])
            for block in sec["blocks"]:
                if block["id"] not in allowed:
                    raise scope_error("المزوّد عدّل عنصراً خارج النطاق.")
                changed[block["id"]] = block
        if set(changed) != selected:
            raise scope_error("لم تُعد جميع العناصر.")
        projected = compatibility_payload(
            {"sections": [s.model_dump() for s in doc.sections if s.id in chosen]}
        )
        for sec in projected["sections"]:
            for i, old in enumerate(sec["blocks"]):
                old.pop("issue_resolved", None)
                if old["id"] in selected:
                    new = changed[old["id"]]
                    if new["kind"] != old["kind"]:
                        raise scope_error("تغيّر نوع العنصر المطلوب.")
                    sec["blocks"][i] = new
        result = dict(result, sections=projected["sections"])
    if not target and manifest["tasks"][0]["section_id"] != "new":
        expected = {t["section_id"] for t in manifest["tasks"]}
        if {s["id"] for s in result["sections"]} != expected:
            raise scope_error("لم تُعد جميع الأقسام المطلوبة.")
        baseline = {s.id: {b.id for b in s.blocks} for s in doc.sections}
        for section in result["sections"]:
            if baseline[section["id"]] - {b["id"] for b in section["blocks"]}:
                raise scope_error("حذف المزوّد عناصر قائمة أو غيّر معرّفاتها. راجع النطاق.")
    if not partial:
        authoring.proposal(lid, result, validating_plan=validating_plan)
    return result


def originals(pages):
    import base64

    images = []
    for sid, numbers in pages.items():
        kind = store.one("SELECT kind FROM sources WHERE id=?", (sid,))["kind"]
        if kind in sources.IMAGES | {"pdf"}:
            for n in numbers:
                # The selection may predate a page exclusion. Never render it for a provider.
                if not store.all_rows(
                    "SELECT 1 FROM pages WHERE source_id=? AND number=? AND excluded=0",
                    (sid, int(n)),
                ):
                    continue
                if len(images) >= 8:
                    raise ValueError(
                        "أرفق ثماني صفحات مصورة على الأكثر أو ألغ خيار الصور."
                    )
                try:
                    png = sources.page_image(sid, int(n))
                except (OSError, RuntimeError, ValueError, OverflowError):
                    raise ValueError(f"تعذّر عرض صورة الصفحة {int(n)} بأمان. أعد المعالجة أو ألغ إرفاق الصور أو أضف وصفًا معتمدًا.") from None
                images.append(
                    dict(
                        source_id=sid,
                        page=n,
                        png=base64.b64encode(png).decode(),
                    )
                )
    return images


def targets(doc):
    return {item.id: item for sec in doc.sections for item in [sec, *sec.blocks]}


def _validate_issues(issues, lookup, has_coverage_sources):
    for issue in issues:
        target_id = issue["target"]
        field = issue["field"]
        # Allow recording inventory-level coverage gaps without inventing a fake block target.
        if issue["category"] == "coverage" and target_id == "":
            if not has_coverage_sources or field or issue["replacement"].strip():
                raise ValueError("فجوة الجرد بلا عنصر مقابل لا تقبل تعديلاً نصياً تلقائياً وتتطلب مصدراً متاحاً.")
            issue["before"] = ""
            issue["scope"] = "inventory"
            continue
        item = lookup.get(target_id)
        if not item or (issue["category"] == "coverage" and not has_coverage_sources):
            raise ValueError("ملاحظة بلا هدف أو مصدر للتغطية.")
        if field and (
            not getattr(item, field, None)
            or not issue["replacement"].strip()
            or getattr(item, "verbatim", False)
        ):
            raise ValueError("المقترح لا يطابق حقلاً قابلاً للتحرير.")
        issue["before"] = getattr(item, field, "")
        issue["scope"] = "block" if hasattr(item, "kind") else "section"


def _review_contract(model=Report):
    contract = model.model_json_schema()
    definitions = contract.pop("$defs")
    item = "SynthesisIssue" if model is SynthesisReport else "Issue"
    contract["properties"]["issues"]["items"] = definitions[item]
    if model is SynthesisReport:
        contract["properties"]["resolutions"]["items"] = definitions["Resolution"]
    return contract


def synthesis_request(context):
    # Keep the scan contract and its saved plan fingerprints unchanged.
    prompt = editorial.prompt("review") + "\n" + editorial.prompt("review-synthesis")
    return Request(prompt, context, _review_contract(SynthesisReport))


@router.post("/{lid}/review")
def review(lid: str, data: Scope):
    from . import review_parts

    with store.transaction():
        doc = study.at_revision(lid, data.revision)
        lookup = targets(doc)
        if not lookup:
            raise ValueError("أضف محتوى قبل الفحص.")
        context = source_context(lid, include_images=data.include_images)
        digest = authoring.fingerprint(lid)
        style = authoring.style_info()
        style["references"] = authoring.reference_retrieval.for_lecture(lid)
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
    with engines.execution("review", lid, data.revision, data.consent) as log:
        plan = review_parts.plan_review(
            lid,
            context=context,
            document=doc_payload,
            preferences=data.preferences,
            style=style,
            source_roles=source_roles,
            system_prompt=editorial.prompt("review"),
            schema=_review_contract(),
            include_images=data.include_images,
        )
        total_scans = len(plan.batches)
        has_coverage = bool(context["pages"])
        active_claims, excluded_claims = review_parts.filter_claims(
            lid, [c.model_dump() for c in data.claims]
        )
        scans = []
        for index, batch in enumerate(plan.batches):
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
                claims=active_claims,
            )
            part_report = ask("review", log, batch_ctx, Report)
            _validate_issues(part_report["issues"], lookup, has_coverage)
            scans.append(part_report)

        all_issues, deferred_coverage = review_parts.split_scans(scans)
        synthesis_ran = False
        if total_scans > 1:
            synthesis_ctx = review_parts.build_synthesis_context(
                plan, all_issues, deferred_coverage, claims=active_claims
            )
            synthesis_report = ask("review", log, synthesis_ctx, SynthesisReport)
            _validate_issues(synthesis_report["issues"], lookup, has_coverage)
            all_issues.extend(review_parts.reconcile_coverage(
                plan, deferred_coverage, synthesis_report, active_claims
            ))
            synthesis_ran = True

        merged_issues, dedup_count = review_parts.merge_issues(all_issues)
        total_issues = len(merged_issues)
        overflow = total_issues > review_parts.ISSUE_LIMIT
        coverage_report = review_parts.build_coverage_report(
            lid,
            doc,
            merged_issues,
            claims=active_claims,
            excluded_claims=excluded_claims,
            unseen_pages=plan.unseen_pages,
            complete=True,
            failed_batches=0,
        )
        report = {
            "issues": merged_issues,
            "digest": digest,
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
                "synthesis": synthesis_ran,
                "completed": total_scans + int(synthesis_ran),
                "total": total_scans + int(synthesis_ran),
                "failed": 0,
            },
            "unseen_pages": plan.unseen_pages,
            "deduplicated_count": dedup_count,
            "issue_limit": review_parts.ISSUE_LIMIT,
            "issue_overflow": overflow,
            "total_issues": total_issues,
            "overflow_count": max(0, total_issues - review_parts.ISSUE_LIMIT),
            "id": log["id"],
        }
        if overflow:
            report["overflow_notice"] = (
                f"تجاوزت الملاحظات المدمجة حد {review_parts.ISSUE_LIMIT} ملاحظة في الطلب الواحد "
                f"({total_issues} ملاحظة)؛ لم تُسقط أي ملاحظة. راجعها جميعاً قبل الاعتماد."
            )
        log["result"] = report
        return report


@router.post("/{lid}/review/{rid}")
def decide(lid: str, rid: str, data: Decisions):
    with store.transaction() as db:
        row = load_run(rid)
        report = row["result"]
        if (
            row["task"] != "review"
            or row["lid"] != lid
            or row["error"]
            or not report
            or "decisions" in report
        ):
            raise ValueError("تقرير غير متاح.")
        if (
            report.get("complete") is False
            or report.get("batches", {}).get("failed", 0) > 0
        ):
            raise store.Conflict("تقرير المراجعة غير مكتمل. أعد الفحص كاملاً قبل تطبيق أي تعديل.")
        doc = study.at_revision(lid, int(row["revision"]))
        if report["digest"] != authoring.fingerprint(lid):
            raise store.Conflict("تغيّرت المصادر. أعد الفحص.")
        if (
            report.get("style_sha256") is not None
            and report["style_sha256"] != authoring.style_info()["sha256"]
        ):
            raise store.Conflict("تغيّر ملف الأسلوب المعتمد. أعد الفحص.")
        lookup = targets(doc)
        if set(data.choices) != set(range(len(report["issues"]))):
            raise ValueError("حدّد قراراً لكل ملاحظة.")
        touched = set()
        for i, value in data.choices.items():
            if value is None:
                continue
            issue = report["issues"][i]
            key, field = issue["target"], issue["field"]
            item = lookup[key]
            if (
                not field
                or not value.strip()
                or (key, field) in touched
                or getattr(item, field) != issue["before"]
            ):
                raise ValueError("اختر تعديلاً واحداً لكل حقل أو عدّله يدوياً.")
            touched.add((key, field))
            setattr(item, field, value)
            if hasattr(item, "issue_resolved"):
                item.issue_resolved = False
        if touched:
            doc = LectureDocument.model_validate(doc.model_dump())
            errors = math_errors(doc)
            if errors:
                raise AuthoringValidationError(errors)
            sources.source_warnings(doc, lid)
            store.save_document(
                lid, doc.model_dump(), int(row["revision"]), "تصحيحات مراجعة معتمدة"
            )
        report["decisions"] = data.choices
        db.execute(
            "UPDATE studio_runs SET result=? WHERE id=?",
            (json.dumps(report, ensure_ascii=False), rid),
        )
        return {"changed": bool(touched)}


class PageRequest(Consent):
    task: Literal[
        "printed", "handwritten", "clean", "asr", "svg", "gemini_ocr", "gemini_audio"
    ]
    destination: str | None = None
    crop: list[float] | None = Field(default=None, min_length=4, max_length=4)


class Text(Model):
    text: str = Field(min_length=1, max_length=200000)


@router.post("/pages/{sid}/{number}")
def page_proposal(sid: str, number: int, data: PageRequest):
    src = store.one("SELECT * FROM sources WHERE id=?", (sid,))
    page = store.one(
        "SELECT * FROM pages WHERE source_id=? AND number=?", (sid, number)
    )
    value = page["corrected"] if page["corrected"] is not None else page["raw"]
    task = data.task
    revision = hashlib.sha256(json.dumps(page, sort_keys=True).encode()).hexdigest()
    with engines.execution(task, src["lecture_id"], revision, data.consent) as log:
        if (
            data.destination is not None
            and log["config"]["endpoint"] != data.destination
        ):
            raise ValueError("تغيّر المزوّد. حدّث الصفحة وراجع وجهة الإرسال.")
        if task == "clean":
            if not value.strip():
                raise ValueError("أدخل نصاً أو استخرجه أولاً.")
            result = ask(task, log, {"page": value}, Text)
            import re

            protected = (
                r"\\\([\s\S]*?\\\)|\$[^$]+\$|[a-zA-Z]+|[\d.,٫]+|[=<>≤≥±≠\\$^*/+−-]"
            )
            if re.findall(protected, value) != re.findall(protected, result["text"]):
                raise ValueError("تغيّر رقم أو مصطلح أو رمز محمي. صحّح الصفحة يدوياً.")
        elif task in ("asr", "gemini_audio"):
            if src["kind"] not in sources.AUDIO or number != 1:
                raise ValueError("اختر التسجيل الأصلي.")
            result = {
                "text": audio.transcribe(store.source_path(sid), log, sid),
                "chunks": log["result"]["chunks"],
            }
        else:
            if src["kind"] not in sources.IMAGES | {"pdf"}:
                raise ValueError("اختر صورة أو صفحة PDF.")
            png = sources.page_image(sid, number)
            if task == "svg" and data.crop:
                from PIL import Image

                x, y, r, b = data.crop
                if not (0 <= x < r <= 1 and 0 <= y < b <= 1):
                    raise ValueError("حدود القص غير صالحة.")
                with Image.open(io.BytesIO(png)) as image:
                    out = io.BytesIO()
                    image.crop(
                        (
                            x * image.width,
                            y * image.height,
                            r * image.width,
                            b * image.height,
                        )
                    ).save(out, "PNG")
                    png = out.getvalue()
            obj = engines.media(task, png, "image/png", log)
            result = (
                {"svg": sanitize(obj["svg"])}
                if task == "svg"
                else {"text": obj["text"]}
            )
        log["result"] = dict(result, source_id=sid, page=number)
        return dict(result, before=value)
