"""Resumable jobs for the local SQLite studio, executed by its single worker."""

from contextvars import ContextVar
from datetime import datetime, timedelta
import hashlib, json, re
from typing import Literal
import fitz
from fastapi import APIRouter, Depends, Response
from pydantic import Field
from . import store, engines, sources, audio, authoring, study, studio_api as studio
from .study_api import local_only
from . import author_checkpoints as checkpoints, author_parts, review_checkpoints
from .models import Model
from .providers import tesseract, validate_candidate, fenced_json, _decode
from .author_validation import AuthoringValidationError, error_item

router = APIRouter(prefix="/api/production", dependencies=[Depends(local_only)])
active = ContextVar("production_guard", default=None)


def guard(config=None):
    if fn := active.get():
        fn(config)


class Stopped(Exception):
    pass


class Batch(Model):
    sources: list[str] = Field(min_length=1, max_length=500)
    method: Literal[
        "auto",
        "native",
        "printed",
        "handwritten",
        "gemini_ocr",
        "tesseract",
        "asr",
        "gemini_audio",
        "clean",
    ] = "auto"
    scan: Literal["printed", "handwritten", "gemini_ocr", "tesseract"] = "printed"
    pages: str = Field(default="", max_length=4000)
    paragraphs: str = Field(default="", max_length=1000)
    replace: bool = False
    failed_only: bool = False
    consent: bool = False
    destination: str = ""


class Run(Model):
    plan_hash: str | None = None
    task: Literal["author", "review", "style"]
    data: dict
    destination: str


class Approval(Model):
    attempt: str | None = None
    remaining: int | None = None
    items: list[int] | None = None


def route(cfg):
    return "|".join([cfg["provider"], cfg["model"], cfg["endpoint"]])


def numbers(string, maximum):
    if not string.strip():
        return set(range(1, maximum + 1))
    found = set()
    for part in re.split("[,،]", string):
        m = re.fullmatch(r"\s*(\d{1,7})\s*(?:[-–]\s*(\d{1,7}))?\s*", part)
        if not m:
            raise ValueError("اكتب الأرقام مثل 1-3، 6")
        a = int(m[1])
        b = int(m[2] or m[1])
        if not 1 <= a <= b <= maximum:
            raise ValueError(f"النطاق خارج الحدود. آخر رقم متاح {maximum}.")
        found.update(range(a, b + 1))
    return found


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def content(row):
    return row["corrected"] if row["corrected"] is not None else row["raw"]


def protected(value):
    return re.findall(
        r"\x60{3}[\s\S]*?\x60{3}|\x60[^\x60]*\x60|\\\([\s\S]*?\\\)|\\\[[\s\S]*?\\\]|\$[^$]+\$|[a-zA-Z_]+|[\d.,٫]+|[=<>≤≥±≠\\$^*/+−∑√∞∫≈→π%-]",
        value,
    )


def clean(text, prefs, log):
    if prefs.strip():
        parts = re.split(r"(\n\s*\n)", text)
        for n in sorted(numbers(prefs, (len(parts) + 1) // 2)):
            index = (n - 1) * 2
            if parts[index].strip():
                parts[index] = clean(parts[index], "", log)
        return "".join(parts)
    guard(log["config"])
    result = studio.ask("clean", log, {"page": text}, studio.Text)["text"]
    code = lambda s: re.findall(
        r"(?m)^(?: {4}|\t|#include|def |class |import |function |//|SELECT |INSERT |if\s*\(|for\s*\().*$",
        s,
    )
    if (
        not result.strip()
        or code(text) != code(result)
        or protected(text) != protected(result)
    ):
        raise ValueError("تغيّر مصطلح أو رقم أو رمز محمي. احتفظنا بالأصل.")
    return result


def ensure_task(task, dest, consent):
    cfg = engines.status(task)
    if not cfg["ready"]:
        raise ValueError(cfg["reason"])
    if not consent or route(cfg) != dest:
        raise ValueError("راجع وجهة الإرسال ووافق على معالجة النطاق المحدّد.")
    return cfg


def snapshot(lid, task):
    if task == "style":
        return digest(store.all_rows("SELECT id,digest FROM style_refs ORDER BY rowid"))
    return digest(
        [
            authoring.fingerprint(lid),
            authoring.profile(),
            store.lecture(lid)["revision"],
        ]
    )


def enqueue(lid, kind, args, items):
    from .jobs import enqueue as create

    with store.transaction() as db:
        busy = db.execute(
            "SELECT id,payload FROM jobs WHERE lecture_id=? AND kind=? AND status IN ('queued','running')",
            (lid, kind),
        ).fetchall()
        for row in busy:
            if json.loads(row["payload"]) == args:
                return {"id": row["id"]}
            raise ValueError("تجري مهمة من النوع نفسه لهذه المحاضرة. تابعها في النشاط.")
        job = create(lid, kind, args)
        db.execute(
            "INSERT INTO work_clock (job_id,total) VALUES (?,?)",
            (job["id"], len(items)),
        )
        db.executemany(
            "INSERT INTO work_items(job_id,seq,sid,num,baseline) VALUES (?,?,?,?,?)",
            [(job["id"], i, *item) for i, item in enumerate(items, 1)],
        )
        return {"id": job["id"]}


@router.get("/source/{sid}/failed")
def failed_pages(sid: str):
    # The latest attempted outcome for each page, independent of file order.
    return [
        r["num"]
        for r in store.all_rows(
            """
        SELECT num FROM (SELECT num,state,row_number() OVER(PARTITION BY num ORDER BY rowid DESC) AS rank
        FROM work_items WHERE sid=? AND state!='pending') WHERE rank=1 AND state='failed' ORDER BY num""",
            (sid,),
        )
    ]


@router.post("/{lid}/batch")
def batch(lid: str, data: Batch):
    selected = list(dict.fromkeys(data.sources))
    task = data.scan if data.method == "auto" else data.method
    items = []
    needs = False
    with store.transaction():
        for sid in selected:
            src = store.one(
                "SELECT * FROM sources WHERE id=? AND lecture_id=?", (sid, lid)
            )
            rows = store.all_rows(
                "SELECT * FROM pages WHERE source_id=? ORDER BY number", (sid,)
            )
            wanted = numbers(data.pages, max(r["number"] for r in rows))
            if (
                data.method in ("asr", "gemini_audio")
                and src["kind"] not in sources.AUDIO
            ):
                raise ValueError("اختر التسجيلات الصوتية فقط.")
            if src["kind"] in sources.AUDIO and data.method not in (
                "asr",
                "gemini_audio",
                "clean",
            ):
                raise ValueError("حدّد التسجيلات منفصلة واختر تفريغ الصوت.")
            if data.method in (
                "printed",
                "handwritten",
                "gemini_ocr",
                "tesseract",
            ) and src["kind"] not in sources.IMAGES | {"pdf"}:
                raise ValueError("تتطلب قراءة الصور ملف PDF أو صورة.")
            if data.failed_only:
                wanted.intersection_update(failed_pages(sid))
            for r in rows:
                if r["number"] not in wanted or r["excluded"]:
                    continue
                if data.method == "clean":
                    if not content(r).strip():
                        continue
                elif not data.replace and (
                    r["raw"].strip() or r["corrected"] is not None
                ):
                    continue
                items.append((sid, r["number"], digest(r)))
                needs |= data.method != "auto" or src["kind"] in sources.IMAGES | {
                    "pdf"
                }
        if not items:
            raise ValueError(
                "لا توجد صفحات متبقية ضمن النطاق. اختر إعادة المعالجة لتوليد اقتراح منفصل للصفحات المعالجة."
            )
        args = data.model_dump()
        if needs and task not in ("native", "tesseract"):
            cfg = ensure_task(task, data.destination, data.consent)
            if task in ("asr", "gemini_audio"):
                args["seconds"] = audio.chunk_seconds(cfg["provider"])
        else:
            args["destination"] = ""
        return enqueue(lid, "batch", args, items)


@router.post("/{lid}/author-plan")
def preview_plan(lid: str, data: studio.Scope):
    plan = studio.author_plan(lid, data, engines.status("author"), "0" * 32)
    return dict(plan_hash=plan.signature, parts=len(plan.parts),
                max_bytes=max(x["request_bytes"] for x in plan.sizes),
                max_output=max(x["estimated_output"] for x in plan.sizes),
                included_images=len(plan.images),
                unseen_pages=plan.context.get("unseen_pages", []))


@router.post("/{lid}/review-plan")
def preview_review_plan(lid: str, data: studio.Scope):
    bundle = review_checkpoints.build_plan(lid, data, engines.status("review"))
    meta = bundle["metadata"]
    return dict(
        plan_hash=bundle["signature"],
        parts=meta["total_batches"],
        scan_count=meta["scan_count"],
        synthesis=meta["synthesis"],
        max_bytes=meta["max_bytes"],
        max_output=meta["max_bytes"],
        included_images=meta["total_images"],
        unseen_pages=bundle["plan"].unseen_pages,
    )


@router.post("/{lid}/generate")
def generate(lid: str, body: Run):
    data = (
        studio.StyleRequest if body.task == "style" else studio.Scope
    ).model_validate(body.data)
    config = ensure_task(body.task, body.destination, data.consent)
    with store.transaction() as db:
        args = dict(task=body.task, data=data.model_dump(), destination=body.destination,
                    snapshot=snapshot(lid, body.task))
        job = enqueue(lid, "generation", args, [])
        if body.task == "author" and not checkpoints.lookup(job["id"]):
            plan = studio.author_plan(lid, data, config)
            if body.plan_hash is not None and body.plan_hash != plan.signature:
                raise store.Conflict("تغيّر نطاق الطلب. راجع عدد الأجزاء قبل الإرسال.")
            checkpoints.register(db, lid, job["id"], plan)
        elif body.task == "review" and not review_checkpoints.lookup(job["id"]):
            bundle = review_checkpoints.build_plan(lid, data, config)
            if body.plan_hash is not None and body.plan_hash != bundle["signature"]:
                raise store.Conflict("تغيّر نطاق المراجعة أو الأسلوب. راجع عدد الدفعات قبل الإرسال.")
            review_checkpoints.register(
                db, lid, job["id"], bundle, config, data.revision, args["snapshot"]
            )
        return job


def inline_author(lid, data):
    from .jobs import Worker

    with store.transaction() as db:
        if db.execute("""SELECT 1 FROM jobs WHERE lecture_id=? AND kind='generation'
                         AND status IN ('queued','running')""", (lid,)).fetchone():
            raise store.Conflict("توجد مهمة قيد التنفيذ.")
        job = generate(lid, Run(task="author", data=data.model_dump(),
                                destination=route(engines.status("author"))))
        row = Worker.claim(db, store.one("SELECT * FROM jobs WHERE id=?", (job["id"],)))
    return Worker().perform(row, inline=True)["output"]


def check_author(row, args):
    cfg = engines.status("author")
    plan = checkpoints.lookup(row["id"])
    metadata = json.loads(plan["plan_json"]) if plan else {}
    options = {k: v for k, v in args["data"].items() if k != "consent"}
    if (not plan or args["destination"] != route(cfg)
            or args["snapshot"] != snapshot(row["lecture_id"], "author")
            or metadata["settings"] != author_parts.settings(cfg)
            or metadata["options"] != author_parts.digest(options)):
        raise store.Conflict("تغيّرت مواد التأليف أو الإعدادات. راجع خطة جديدة.")


def reload_plan(row):
    args = json.loads(row["payload"])
    check_author(row, args)
    plan_row = checkpoints.lookup(row["id"])
    plan = studio.author_plan(row["lecture_id"], studio.Scope(**args["data"]),
                              engines.status("author"), plan_row["run_id"])
    checkpoints.verify(plan, plan_row)
    return plan


def tick(jid, label, **values):
    with store.transaction() as db:
        running(db, jid)
        fields = "".join(", " + key + "=?" for key in values)
        db.execute(
            f"UPDATE work_clock SET label=?{fields} WHERE job_id=?",
            (label, *values.values(), jid),
        )


def check_review(row, args):
    cfg = engines.status("review")
    rplan = review_checkpoints.lookup(row["id"])
    metadata = json.loads(rplan["plan_json"]) if rplan else {}
    opts = review_checkpoints._options(args["data"])
    if (
        not rplan
        or args["destination"] != route(cfg)
        or args["snapshot"] != snapshot(row["lecture_id"], "review")
        or rplan["snapshot"] != snapshot(row["lecture_id"], "review")
        or rplan["style_sha256"] != studio.authoring.style_info()["sha256"]
        or metadata["settings"] != review_checkpoints.settings(cfg)
        or metadata["options"] != author_parts.digest(opts)
    ):
        raise store.Conflict("تغيّرت مواد المراجعة أو الأسلوب أو الإعدادات. ابدأ فحصاً جديداً.")


def running(db, jid, attempt=None):
    if attempt and not (
        db.execute("SELECT 1 FROM author_plans WHERE job_id=? AND attempt_id=?", (jid, attempt)).fetchone()
        or db.execute("SELECT 1 FROM review_plans WHERE job_id=? AND attempt_id=?", (jid, attempt)).fetchone()
    ):
        raise Stopped()
    if not db.execute(
        "SELECT 1 FROM jobs WHERE id=? AND status='running'", (jid,)
    ).fetchone():
        raise Stopped()


def progress(jid):
    return store.one(
        """SELECT count(*) total,count(CASE WHEN state='failed' THEN 1 END) failed,
       count(CASE WHEN state IN ('saved','proposal','approved') THEN 1 END) succeeded,
       count(CASE WHEN state='proposal' THEN 1 END) proposals FROM work_items WHERE job_id=?""",
        (jid,),
    )


def run_audio(jid, src, args, log):
    sid = src["id"]
    if args["seconds"] != audio.chunk_seconds(log["config"]["provider"]):
        raise ValueError(
            "تغيّرت إعدادات تقطيع الصوت. استعد الحدود السابقة قبل الاستئناف."
        )
    cached = {
        r["idx"]: json.loads(r["data"])
        for r in store.all_rows(
            "SELECT idx,data FROM audio_parts WHERE job_id=? AND sid=?", (jid, sid)
        )
    }

    def notify(done, total, label):
        guard()
        tick(jid, label, parts=total, part=done)

    def save(index, part):
        with store.transaction() as db:
            running(db, jid)
            db.execute(
                "INSERT OR REPLACE INTO audio_parts VALUES(?,?,?,?)",
                (jid, sid, index, json.dumps(part, ensure_ascii=False)),
            )
            db.execute("UPDATE work_clock SET part=? WHERE job_id=?", (index + 1, jid))

    return audio.transcribe(store.source_path(sid), log, sid, cached, save, notify)


def process(jid, item, args, src, page, docs):
    sid, num = src["id"], item["num"]
    task = args["method"]
    path = store.source_path(sid)
    if task == "clean":
        with engines.execution(task, src["lecture_id"], item["baseline"], True) as log:
            return clean(content(page), args["paragraphs"], log), task
    if task in ("auto", "native"):
        if src["kind"] == "pdf":
            if sid not in docs:
                docs[sid] = fitz.open(path)
            text = docs[sid][num - 1].get_text(sort=True)
            if text.strip() and (task == "native" or sources.text_usable(text)):
                return text, "pdf_text"
        elif src["kind"] == "docx":
            from .word_import import parse

            return parse(path.read_bytes(), src["name"])["source_text"], "docx"
        elif src["kind"] in ("txt", "md"):
            if sid not in docs:
                docs[sid] = path.read_text(encoding="utf-8-sig").split("\f")
            return docs[sid][num - 1], "text"
        if task == "native":
            raise ValueError("لا توجد طبقة نصية. اختر قراءة الصور لهذه الصفحة.")
        task = args["scan"]
    if task in ("asr", "gemini_audio"):
        with engines.execution(task, src["lecture_id"], item["baseline"], True) as log:
            guard(log["config"])
            return run_audio(jid, src, args, log), task
    png = sources.page_image(sid, num)
    if task == "tesseract":
        return tesseract(png), task
    with engines.execution(task, src["lecture_id"], item["baseline"], True) as log:
        guard(log["config"])
        def report(label):
            guard()
            tick(jid, f"{src['name']} · صفحة {num} · {label}")

        return engines.media(task, png, "image/png", log, report)["text"], task


def message(exc):
    if isinstance(exc, UnicodeError):
        return "تعذّرت قراءة الترميز. احفظ النص بصيغة UTF-8."
    if isinstance(exc, (ValueError, LookupError, store.Conflict)) and type(
        exc
    ).__name__ not in ("ValidationError", "JSONDecodeError"):
        text = str(exc)
        if re.search("[ء-ي]", text) and not re.search(
            'Traceback|File "|https?://', text
        ):
            return text[:470]
    return "لم تكتمل المعالجة. تحقّق من الملف والإعدادات ثم أعد المحاولة. بقيت النتائج المحفوظة."


def execute(row, args):
    jid, lid = row["id"], row["lecture_id"]

    def check(cfg=None):
        with store.connect() as db:
            running(db, jid, row.get("attempt"))
        if row.get("attempt"):
            if checkpoints.lookup(jid):
                check_author(row, args)
            elif review_checkpoints.lookup(jid):
                check_review(row, args)
        if cfg and args["destination"] != route(cfg):
            raise ValueError("تغيّر المزوّد. راجع الإعدادات قبل إعادة الطلب.")

    token = active.set(check)
    docs = {}
    try:
        if row["kind"] == "generation":
            task = args["task"]
            check(engines.status(task))
            if snapshot(lid, task) != args["snapshot"]:
                raise ValueError(
                    "تغيّرت مواد المحاضرة أو الإعدادات. ابدأ طلباً جديداً."
                )
            tick(
                jid,
                {
                    "author": "تأليف المحاضرة",
                    "review": "مراجعة المحتوى",
                    "style": "تحليل الأسلوب",
                }[task],
            )
            if task == "author":
                if not row.get("attempt"):
                    raise store.Conflict("هذه المهمة سابقة لنظام الأجزاء. ابدأ خطة جديدة.")
                result = studio.generate_author(lid, row, studio.Scope(**args["data"]))
            elif task == "style":
                result = studio.analyze(studio.StyleRequest(**args["data"]))
            elif task == "review":
                rplan = review_checkpoints.lookup(jid)
                if rplan:
                    data = studio.Scope(**args["data"])
                    cap = args.get("request_cap", rplan["total_batches"])
                    bundle = review_checkpoints.build_plan(lid, data, engines.status("review"))
                    if cap == 0:
                        from contextlib import nullcontext
                        ctx_mgr = nullcontext({"config": engines.status("review"), "id": store.uid()})
                    else:
                        ctx_mgr = engines.execution("review", lid, data.revision, data.consent)
                    with ctx_mgr as log:
                        result = review_checkpoints.execute(bundle, log, jid, cap, args=args)
                else:
                    result = studio.review(lid, studio.Scope(**args["data"]))
            else:
                result = getattr(studio, task)(lid, studio.Scope(**args["data"]))
            check()
            return dict(task=task, output=result)
        items = store.all_rows(
            "SELECT * FROM work_items WHERE job_id=? AND state='pending' ORDER BY seq",
            (jid,),
        )
        for item in items:
            check()
            sid, num = item["sid"], item["num"]
            try:
                src = store.one(
                    "SELECT * FROM sources WHERE id=? AND lecture_id=?", (sid, lid)
                )
                page = store.one(
                    "SELECT * FROM pages WHERE source_id=? AND number=?", (sid, num)
                )
                if digest(page) != item["baseline"]:
                    raise ValueError(
                        "تغيّر النص منذ اختيار الصفحة. حُفظ تعديلك. حدّدها في طلب جديد."
                    )
                tick(jid, f"{src['name']} · صفحة {num}", part=0, parts=0)
                value, method = process(jid, item, args, src, page, docs)
                if not value.strip():
                    raise ValueError(
                        "لم تُكتشف كتابة. جرّب طريقة أخرى أو اكتب النص يدوياً."
                    )
                with store.transaction() as db:
                    running(db, jid)
                    latest = store.one(
                        "SELECT * FROM pages WHERE source_id=? AND number=?", (sid, num)
                    )
                    if digest(latest) != item["baseline"]:
                        raise ValueError(
                            "تغيّرت الصفحة أثناء المعالجة. حُفظ تعديلك دون استبدال."
                        )
                    proposal = (
                        method == "clean"
                        or page["corrected"] is not None
                        or bool(page["raw"].strip())
                    )
                    if not proposal:
                        db.execute(
                            "UPDATE pages SET raw=?,method=? WHERE source_id=? AND number=?",
                            (value, method, sid, num),
                        )
                    db.execute(
                        "UPDATE work_items SET state=?,method=?,original=?,output=?,error='' WHERE job_id=? AND seq=?",
                        (
                            "proposal" if proposal else "saved",
                            method,
                            content(page),
                            value,
                            jid,
                            item["seq"],
                        ),
                    )
            except Stopped:
                raise
            except Exception as exc:
                with store.transaction() as db:
                    running(db, jid)
                    db.execute(
                        "UPDATE work_items SET state='failed',error=? WHERE job_id=? AND seq=?",
                        (message(exc), jid, item["seq"]),
                    )
                if getattr(exc, "code", "") in (
                    "free_quota",
                    "billing",
                    "permission",
                    "authentication",
                    "rate_limit",
                    "not_listed",
                    "queue",
                    "stopped",
                ) or any(t in str(exc) for t in ("الحصة", "429", "المساحة متوقفة", "صلاحيات الحساب", "لا تعلن المساحة")):
                    raise ValueError(
                        message(exc) + " توقّف الإرسال. استأنف المتبقي لاحقاً."
                    ) from None
        stats = progress(jid)
        if stats["failed"]:
            raise ValueError(
                f"تعثرت {stats['failed']} من {stats['total']} صفحة أو تسجيل. حُفظت النتائج الناجحة. يمكنك إعادة المتعثر فقط."
            )
        return stats
    finally:
        active.reset(token)
        for doc in docs.values():
            if isinstance(doc, fitz.Document):
                doc.close()


def validation_failure(errors, scope):
    # Only public fields belong in jobs.error. Never copy a provider response,
    # arbitrary schema values or Pandoc stderr into activity/logs.
    diagnostics = []
    for item in errors:
        code = item.get("code", "author.validation")
        path = item.get("path", [])
        message_ar = item["message"]
        if code.startswith("schema.") and code not in {
            "schema.required", "schema.minLength", "schema.minItems", "schema.type",
            "schema.enum", "schema.const", "schema.oneOf",
        }:
            message_ar = "راجع نوع الحقل وقيمته والحقول المطلوبة في بنية النتيجة."
        elif code == "author.validation":
            message_ar = "راجع بنية النتيجة ومعرّفات الأقسام والعناصر."
        diagnostic = error_item(path, message_ar, code, part=scope["part"])
        if "range" in item:
            diagnostic["range"] = item["range"]
        for key in ("section_id", "block_id"):
            # IDs are unconstrained strings in the legacy result schema.
            if re.fullmatch(r"[\w.-]{1,128}", item.get(key, "")):
                diagnostic[key] = item[key]
        diagnostics.append(diagnostic)
    return dict(
        code="author_validation", diagnostics=diagnostics, count=len(errors),
        part=scope["part"], parts=scope["parts"],
        message=(f"لم تجتز نتيجة التأليف الفحص. عدد الأخطاء: {len(errors)}"
                 if errors else "اجتاز الجزء الفحص المحلي. التأليف غير مكتمل."),
    )


def quarantine(db, row, exc):
    scope = exc.scope
    if scope and isinstance(exc.candidate, str):
        if any(e["code"] in ("provider.truncated", "json.fenced") for e in exc.errors):
            scope["original"] = exc.candidate
            scope["truncated"] = exc.errors[0]["code"] == "provider.truncated"
        run = scope["manifest"]["run_id"]
        # The trusted run comes from the packet, never the untrusted response.
        db.execute(
            "UPDATE author_runs SET status='quarantined' WHERE id=? AND lecture_id=?",
            (run, row["lecture_id"]),
        )
        expires = (datetime.fromisoformat(store.now()) + timedelta(days=7)).isoformat()
        db.execute(
            "INSERT INTO author_quarantine(job_id,run_id,candidate,scope,expires) VALUES(?,?,?,?,?)",
            (row["id"], run, exc.candidate, json.dumps(scope), expires),
        )
    failure = validation_failure(exc.errors, scope or {"part": 1, "parts": 1})
    if exc.errors and exc.errors[0]["code"] in ("provider.truncated", "json.fenced", "json.empty"):
        failure["message"] = exc.errors[0]["message"]
    return failure


class Repair(Model):
    candidate: str = Field(max_length=2_000_000)
    version: int = Field(ge=1)


def candidate_row(lid, jid):
    return store.one(
        """SELECT q.*,j.error,j.payload FROM author_quarantine q
        JOIN jobs j ON j.id=q.job_id JOIN author_runs r ON r.id=q.run_id
        WHERE j.lecture_id=? AND j.id=? AND j.status='failed' AND j.kind='generation'
        AND r.lecture_id=j.lecture_id AND r.status='quarantined' AND q.expires>?""",
        (lid, jid, store.now()),
    )


def private_diagnostics(lid, raw, failure):
    # Source text belongs only in the private repair view, never in jobs.error.
    mismatches = [d for d in failure["diagnostics"] if d["code"] == "source.quote"]
    if mismatches:
        pages = studio.source_context(lid)["pages"]
        root = _decode(raw)
        for issue in mismatches:
            ref = root
            for key in issue["path"][:-1]:
                ref = ref[key]
            page = ref.get("page", 1)
            text = pages.get(ref["source_id"], {}).get(str(page), "")
            quote = ref.get("quote", "")
            start = max(0, text.find(quote[:12]) - 60)
            issue["evidence"] = dict(page=page, source=ref["source_id"], excerpt=text[start:start+480])
    return failure


@router.get("/{lid}/job/{jid}/candidate")
def candidate(lid: str, jid: str, response: Response):
    response.headers["Cache-Control"] = "no-store"
    row = candidate_row(lid, jid)
    scope = json.loads(row["scope"])
    return dict(private_diagnostics(lid, row["candidate"], json.loads(row["error"])),
                extracted=fenced_json(row["candidate"]), original=scope.get("original"),
                candidate=row["candidate"], version=row["version"],
                validated=bool(row["validated"]), expires=row["expires"])


@router.delete("/{lid}/job/{jid}/candidate")
def discard_candidate(lid: str, jid: str, version: int):
    with store.transaction() as db:
        row = candidate_row(lid, jid)
        if row["version"] != version:
            raise store.Conflict("تغيّرت المسودة. أعد فتحها قبل الحذف.")
        db.execute("DELETE FROM author_quarantine WHERE job_id=?", (jid,))
    return {"ok": True}


def check_repair(lid, jid, version):
    row = candidate_row(lid, jid)
    args = json.loads(row["payload"])
    if row["version"] != version or snapshot(lid, "author") != args["snapshot"]:
        raise store.Conflict("تغيّرت المسودة أو المحاضرة أو مصادرها. لم يُعتمد شيء.")
    return json.loads(row["scope"]), args["data"]


def repair_part(lid, jid, data, scope):
    """Promote one local edit. Only explicit resume can request further parts."""
    row = store.one("SELECT * FROM jobs WHERE id=?", (jid,))
    plan = reload_plan(row)
    prefix = checkpoints.read_prefix(plan)
    index = scope["part"] - 1
    if (len(prefix) != index or index >= len(plan.parts) or scope["key"] != plan.keys[index]
            or scope["dependency"] != checkpoints.dependency(prefix, plan.keys)):
        raise store.Conflict("تغيّر سياق الجزء. لا يمكن دمج التعديل.")
    request, amounts = plan.request(index, prefix)
    result = plan.validate(request, data.candidate)
    remaining = len(plan.parts) - index - 1
    if not remaining:
        merged = plan.merge(prefix + [result])
        doc = study.at_revision(lid, plan.manifest["base_revision"])
        output = studio.prepare_proposal(lid, merged, doc, plan.manifest, plan.target,
                                         set(plan.options["block_ids"]), validating_plan=True)
    with store.transaction() as db:
        latest, _ = check_repair(lid, jid, data.version)
        check_author(row, json.loads(row["payload"]))
        if latest != scope or checkpoints.read_prefix(plan) != prefix:
            raise store.Conflict("تغيّرت الأجزاء أثناء التصحيح.")
        checkpoints.put(db, plan, prefix, result, amounts, "repaired")
        db.execute("DELETE FROM author_quarantine WHERE job_id=?", (jid,))
        if remaining:
            db.execute("UPDATE author_runs SET status='assembling' WHERE id=?", (plan.run,))
            db.execute("UPDATE jobs SET status='interrupted',error=NULL,updated=? WHERE id=?",
                       (store.now(), jid))
            db.execute("UPDATE work_clock SET label=? WHERE job_id=?",
                       ("حُفظ التصحيح محلياً. استأنف الأجزاء المتبقية عند الاستعداد.", jid))
            return {"ready": False, "validated": True, "remaining": remaining}
        db.execute("UPDATE author_runs SET status='pending' WHERE id=?", (plan.run,))
        db.execute("""UPDATE jobs SET status='done',error=NULL,progress=100,updated=?,result=?
                      WHERE id=?""", (store.now(), json.dumps(dict(task="author", output=output)), jid))
        return {"ready": True}


@router.post("/{lid}/job/{jid}/candidate")
def repair_candidate(lid: str, jid: str, data: Repair):
    scope, request = check_repair(lid, jid, data.version)
    manifest = scope["manifest"]
    partial = scope["parts"] > 1
    errors = []
    try:
        if scope.get("truncated"):
            original = scope["original"]
            same = data.candidate.strip() == original.strip()
            try:
                same = same or _decode(data.candidate) == _decode(original)
            except (ValueError, RecursionError):
                pass
            if same:
                raise AuthoringValidationError([error_item([], "أكمل الرد المبتور أو استبدله قبل الفحص.", "provider.truncated")])
        if "key" in scope:
            return repair_part(lid, jid, data, scope)
        # Legacy CT-01 quarantines have no durable prefix. Keep partial import blocked.
        # Preflight conversion before taking the write lock, then recheck the
        # job, version and snapshot before publishing or storing any edits.
        result = validate_candidate(
            data.candidate, manifest, studio.source_context(lid)["pages"], scope["target"]
        )
        with store.transaction() as db:
            check_repair(lid, jid, data.version)
            doc = study.at_revision(lid, request["revision"])
            if not partial:
                # A failed merge rolls back this transition, keeping import blocked.
                db.execute("UPDATE author_runs SET status='pending' WHERE id=?", (manifest["run_id"],))
            output = studio.prepare_proposal(
                lid, result, doc, manifest, scope["target"], set(request["block_ids"]),
                partial=partial,
            )
            if not partial:
                db.execute(
                    """UPDATE jobs SET status='done',error=NULL,progress=100,updated=?,result=?
                       WHERE id=?""",
                    (store.now(), json.dumps(dict(task="author", output=output)), jid),
                )
                db.execute("DELETE FROM author_quarantine WHERE job_id=?", (jid,))
                return {"ready": True}
    except AuthoringValidationError as exc:
        errors = exc.errors

    failure = validation_failure(errors, scope)
    with store.transaction() as db:
        check_repair(lid, jid, data.version)
        db.execute(
            """UPDATE author_quarantine SET candidate=?,version=version+1,validated=?
               WHERE job_id=?""", (data.candidate, not errors, jid),
        )
        db.execute("UPDATE jobs SET error=?,updated=? WHERE id=?",
                   (json.dumps(failure), store.now(), jid))
    return dict(private_diagnostics(lid, data.candidate, failure), ready=False,
                extracted=fenced_json(data.candidate), validated=not errors, version=data.version + 1)


@router.get("/activity")
def activity(lid: str = ""):
    select = "SELECT j.id,j.lecture_id,j.kind,j.created,j.updated,j.status,j.progress,j.error,j.payload,l.title,c.* FROM jobs j JOIN lectures l ON l.id=j.lecture_id LEFT JOIN work_clock c ON c.job_id=j.id "
    with store.connect() as db:
        now = store.now()
        if db.execute("SELECT 1 FROM author_quarantine WHERE expires<=? LIMIT 1", (now,)).fetchone():
            db.execute("DELETE FROM author_quarantine WHERE expires<=?", (now,))
        available = {r[0] for r in db.execute("SELECT job_id FROM author_quarantine WHERE expires>?", (now,))}
        results = store.all_rows(
            select
            + ("WHERE j.lecture_id=? " if lid else "")
            + "ORDER BY j.status IN ('running','queued') DESC,j.updated DESC LIMIT 50",
            (lid,) if lid else (),
        )
        for row in results:
            args = json.loads(row.pop("payload"))
            row["action"] = args.get("task", args.get("method", row["kind"]))
            row["destination"] = args.get("destination", "")
            error = json.loads(row["error"]) if row["error"] else {}
            row["error_code"] = error.get("code")
            row["error"] = error.get("message", "")[:480]
            if error.get("code") == "author_validation":
                row["validation"] = dict(count=error["count"], part=error["part"],
                                         parts=error["parts"], recoverable=row["id"] in available)
            if "Traceback" in row["error"]:
                row["error"] = "تعذّرت المهمة. راجع الإعدادات ثم أعد المحاولة."
            if row["action"] == "author":
                plan = checkpoints.lookup(row["id"])
                if plan:
                    row["plan"] = checkpoints.summary(plan)
            elif row["action"] == "review":
                rplan = review_checkpoints.lookup(row["id"])
                if rplan:
                    row["plan"] = review_checkpoints.summary(rplan)
            if row["kind"] == "batch":
                row.update(progress(row["id"]))
            row["elapsed"] = elapsed(row)
    return results


def elapsed(row):
    return max(
        0,
        (row.get("seconds") or 0)
        + (
            (
                datetime.fromisoformat(store.now())
                - datetime.fromisoformat(row["started"])
            ).total_seconds()
            if row.get("started") and row["status"] == "running"
            else 0
        ),
    )


@router.get("/job/{jid}")
def detail(jid: str):
    row = store.one("SELECT kind,status,result,error FROM jobs WHERE id=?", (jid,))
    items = store.all_rows(
        """SELECT i.*,s.name FROM work_items i LEFT JOIN sources s ON s.id=i.sid WHERE job_id=? ORDER BY seq""",
        (jid,),
    )
    error = json.loads(row["error"]) if row["error"] else {}
    return dict(
        error_code=error.get("code"),
        diagnostics=error.get("diagnostics", []),
        items=items,
        result=(
            json.loads(row["result"])
            if row["status"] == "done" and row["result"]
            else None
        ),
    )


@router.get("/job/{jid}/resume-plan")
def resume_plan(jid: str):
    """Count reusable parts again before asking for consent, including after a crash."""
    row = store.one("SELECT * FROM jobs WHERE id=?", (jid,))
    if row["status"] not in ("failed", "cancelled", "interrupted"):
        raise store.Conflict("المهمة غير قابلة للاستئناف.")
    saved = checkpoints.lookup(jid)
    if saved:
        plan = reload_plan(row)
        count = len(checkpoints.read_prefix(plan))
        return dict(attempt=saved["attempt_id"], remaining=len(plan.parts) - count)
    rsaved = review_checkpoints.lookup(jid)
    if rsaved:
        args = json.loads(row["payload"])
        check_review(row, args)
        bundle = review_checkpoints.build_plan(
            row["lecture_id"], studio.Scope(**args["data"]), engines.status("review")
        )
        review_checkpoints.verify(bundle, rsaved)
        count = review_checkpoints.count_saved(bundle, jid)
        return dict(attempt=rsaved["attempt_id"], remaining=bundle["total_batches"] - count)
    raise store.Conflict("المهمة غير قابلة للاستئناف.")


@router.post("/job/{jid}/{action}")
def manage(jid: str, action: Literal["cancel", "resume", "approve"], data: Approval):
    with store.transaction() as db:
        row = store.one("SELECT * FROM jobs WHERE id=?", (jid,))
        if action == "cancel":
            if row["status"] not in ("running", "queued") or (
                row["kind"] not in ("batch", "generation")
                and row["status"] == "running"
            ):
                raise ValueError("لا يمكن إيقاف المهمة في هذه المرحلة.")
            finish(db, jid)
            db.execute(
                "UPDATE jobs SET status='cancelled',updated=? WHERE id=?",
                (store.now(), jid),
            )
        elif action == "resume":
            if db.execute("SELECT 1 FROM author_quarantine WHERE job_id=? AND expires>?",
                          (jid, store.now())).fetchone():
                raise store.Conflict("أصلح المسودة محلياً أو احذفها قبل إعادة الإرسال.")
            db.execute("DELETE FROM author_quarantine WHERE job_id=?", (jid,))
            if row["status"] not in ("cancelled", "failed", "interrupted"):
                raise ValueError("المهمة غير قابلة للاستئناف.")
            if db.execute(
                "SELECT 1 FROM jobs WHERE lecture_id=? AND kind=? AND status IN ('queued','running')",
                (row["lecture_id"], row["kind"]),
            ).fetchone():
                raise ValueError("انتظر انتهاء المهمة الحالية.")
            saved_plan = checkpoints.lookup(jid)
            if saved_plan:
                if data.attempt is not None and data.attempt != saved_plan["attempt_id"]:
                    raise store.Conflict("تغيّرت حالة المهمة. حدّث النشاط.")
                plan = reload_plan(row)
                saved = len(checkpoints.read_prefix(plan))
                remaining = len(plan.parts) - saved
                expected = data.remaining if data.remaining is not None else checkpoints.summary(saved_plan)["remaining"]
                if expected != remaining:
                    raise store.Conflict("تغيّر عدد الطلبات المتبقية. راجع الخطة قبل الاستئناف.")
                checkpoints.truncate(db, plan.run, saved)
                args = json.loads(row["payload"])
                args["request_cap"] = remaining
                db.execute("UPDATE jobs SET payload=? WHERE id=?", (json.dumps(args), jid))
                db.execute("UPDATE author_plans SET attempt_id=? WHERE job_id=?", (store.uid(), jid))
                db.execute("UPDATE author_runs SET status='assembling' WHERE id=?", (plan.run,))
            saved_review = review_checkpoints.lookup(jid)
            if saved_review:
                if data.attempt is not None and data.attempt != saved_review["attempt_id"]:
                    raise store.Conflict("تغيّرت حالة المهمة. حدّث النشاط.")
                args = json.loads(row["payload"])
                check_review(row, args)
                bundle = review_checkpoints.build_plan(
                    row["lecture_id"], studio.Scope(**args["data"]), engines.status("review")
                )
                review_checkpoints.verify(bundle, saved_review)
                review_checkpoints.clear_invalid(db, bundle, jid)
                saved_count = review_checkpoints.count_saved(bundle, jid)
                remaining = bundle["total_batches"] - saved_count
                expected = data.remaining if data.remaining is not None else review_checkpoints.summary(saved_review)["remaining"]
                if expected != remaining:
                    raise store.Conflict("تغيّر عدد الدفعات المتبقية. راجع الخطة قبل الاستئناف.")
                args["request_cap"] = remaining
                db.execute("UPDATE jobs SET payload=? WHERE id=?", (json.dumps(args), jid))
                db.execute("UPDATE review_plans SET attempt_id=? WHERE job_id=?", (store.uid(), jid))
            db.execute(
                "UPDATE work_items SET state='pending',error='' WHERE job_id=? AND state='failed'",
                (jid,),
            )
            db.execute(
                "UPDATE jobs SET status='queued',updated=?,error=NULL,progress=0 WHERE id=?",
                (store.now(), jid),
            )
        else:
            for r in store.all_rows(
                "SELECT * FROM work_items WHERE job_id=? AND state='proposal'", (jid,)
            ):
                if data.items is not None and r["seq"] not in data.items:
                    continue
                page = store.one(
                    "SELECT * FROM pages WHERE source_id=? AND number=?",
                    (r["sid"], r["num"]),
                )
                if digest(page) != r["baseline"]:
                    raise ValueError(
                        "تغيّرت صفحة بعد تجهيز الاقتراح. لم يُعتمد شيء. راجع الصفحات منفردة."
                    )
                db.execute(
                    "UPDATE pages SET corrected=? WHERE source_id=? AND number=?",
                    (r["output"], r["sid"], r["num"]),
                )
                db.execute(
                    "UPDATE work_items SET state='approved' WHERE job_id=? AND seq=?",
                    (jid, r["seq"]),
                )
    return {"ok": True}


def finish(db, jid):
    row = db.execute("SELECT * FROM work_clock WHERE job_id=?", (jid,)).fetchone()
    if row:
        seconds = elapsed(dict(row, status="running"))
        db.execute(
            "UPDATE work_clock SET seconds=?,started=NULL WHERE job_id=?",
            (seconds, jid),
        )
