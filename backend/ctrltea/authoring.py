from __future__ import annotations

import io
import copy
import json
import zipfile
from pathlib import Path
from . import store, editorial, sources, reference_retrieval
from .models import LectureDocument, Section, uid
from .sources import source_warnings
from .author_validation import (
    result_schema,
    validate_result,
    compatibility_payload,
    check_current_evidence,
    AuthoringValidationError,
)

SKILL_DIR = Path(__file__).parent / "skills" / "ctrltea-lecture-authoring"
# Manual packets and discoverable clients consume the same versioned rules.
INSTRUCTIONS = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8").split("\n---\n", 1)[1].lstrip()
PREFERENCES_LIMIT = 3000


def _start_here(*, block: bool, new: bool) -> str:
    if block:
        scope = "أعد فقط العنصر المحدد في block-target.json داخل قسمه بالمعرّف والنوع نفسيهما."
    elif new:
        scope = "أنشئ أقسامًا جديدة بمعرّفات فريدة."
    else:
        scope = "أعد الأقسام المطلوبة في manifest.json وحدها كاملة بمعرّفاتها."
    return (
        "اقرأ instructions.txt ثم editorial-v2.txt ومرجع التحرير references/academic-writing.md والمراجع ذات الصلة قبل الكتابة. "
        "راجع توجيهات المحرّر في preferences.txt والعمل المحفوظ في current.json.\n"
        f"حدّد المهام والصفحات المسموح بها من manifest.json. {scope}\n"
        "اربط كل دفعة تأليف بصفحات المحاضرة الحالية ذات الصلة. لا تخصّص دفعة لمراجع previous وحدها.\n"
        "انسخ references/quality-report-template.md إلى quality-report.md وابدأ بجرد المطالب بترتيب المصدر قبل الكتابة.\n"
        "اكتب محاضرة امتحانية شاملة دون حشو أو تكرار. "
        "قدّم ما يلزم لفهم كل فكرة عند الحاجة وأخّر نتيجة التمرين حتى اشتقاقها. خصّص exercise للسؤال ولو سُمّي مثالًا، وافصل الحل عن نصّه. احصر example في التوضيح القصير. "
        "طابق كل فكرة وسؤال ورسم بالمصدر. حافظ على طريقة المدرّس ومصطلحاته والتعديلات اليدوية. "
        "لا تخمّن معلومة ناقصة أو تدّعِ فحصًا لم تنفّذه.\n"
        "سلّم result.json وفق schema.json والتزم بالحقول المحددة في block-fields.json. "
        "شغّل validate_result.py كما في instructions.txt. "
        "قبل التسليم أكمل المطابقة في الاتجاهين وسجّل الفجوات ونتائج الفحوص الفعلية في التقرير. أرفقه منفصلًا عن النتيجة.\n"
    )


def _target(document, block_id):
    for section in document["sections"]:
        for block in section["blocks"]:
            if block["id"] == block_id:
                return {"section_id": section["id"], "block_id": block_id, "kind": block["kind"]}
    return None


def fingerprint(lid):
    from hashlib import sha256
    rows = sorted(store.effective_pages(lid), key=lambda r:(r["source_id"],r["number"]))
    rows.extend(reference_retrieval.versions(lid))
    return sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest()


def style_info():
    from hashlib import sha256

    if store.persistence.backend() == "sqlite":
        rows = store.all_rows(
            "SELECT id,profile FROM style_versions ORDER BY rowid DESC LIMIT 1"
        )
        if rows:
            text = rows[0]["profile"]
            return {
                "profile": text,
                "source": "approved",
                "version_id": rows[0]["id"],
                "sha256": sha256(text.encode("utf-8")).hexdigest(),
            }
    text = editorial.prompt("profile")
    return {
        "profile": text,
        "source": "default",
        "version_id": None,
        "sha256": sha256(text.encode("utf-8")).hexdigest(),
    }


def profile():
    return style_info()["profile"]


def _page_gap(number, status, reason, actions, image=None):
    item = {
        "page": number,
        "status": status,
        "reason": reason,
        "actions": actions,
    }
    if image is not None:
        item["image"] = image
    return item


def _attach_source(archive, source, pages, entry, restricted_ids):
    sid = source["id"]
    is_visual = source["kind"] in sources.VISUAL_KINDS
    gaps = []
    if pages and sid not in restricted_ids and source["linked_id"] not in restricted_ids:
        render_targets = [
            p for p in pages
            if is_visual and p["status"] in ("visual", "extraction_failed")
        ]
        rendered = {}
        render_failed = {}
        if render_targets:
            entry["page_images"] = []
            for p in render_targets:
                number = p["number"]
                try:
                    png = sources.page_image(sid, number)
                except (OSError, RuntimeError, ValueError, OverflowError):
                    reason = f"تعذّر عرض صورة الصفحة {number} بأمان. أعد المعالجة أو أضف وصفًا معتمدًا."
                    render_failed[number] = reason
                    continue
                filename = f"sources/{sid}/page-{number:04}.png"
                archive.writestr(filename, png)
                rendered[number] = filename
                entry["page_images"].append({"page": number, "file": filename})
        corrupt_single = source["kind"] in sources.IMAGES and 1 in render_failed
        cleared_text_only = (not is_visual) and any(p["status"] == "cleared" for p in pages)
        if corrupt_single:
            entry["original_notice"] = "تعذّر عرض الصورة الأصلية بأمان. أعد المعالجة أو ارفع نسخة صالحة أو أضف وصفًا معتمدًا."
        elif cleared_text_only:
            entry["original_notice"] = "حُجب الأصل لأن المحرّر أفرغ نص صفحة أو أكثر قصدًا؛ أُرفقت النصوص المعتمدة المتاحة فقط دون استعادة النص الخام."
        else:
            archive.write(store.DATA / source["path"], f'originals/{sid}/{source["name"]}')
            if render_failed:
                failed_nums = "، ".join(str(n) for n in sorted(render_failed))
                entry["original_notice"] = f"تعذّر عرض معاينة الصفحات {failed_nums} بأمان."
        for p in pages:
            number = p["number"]
            status = p["status"]
            if status == "text":
                continue
            if number in render_failed:
                gaps.append(_page_gap(number, "render_failed", render_failed[number], ["reprocess", "describe"]))
                continue
            if status == "visual" and number in rendered:
                entry["pages"].append({
                    "page": number,
                    "file": None,
                    "corrected": False,
                    "status": "visual",
                    "image": rendered[number],
                    "requires_human_description": True,
                })
                gaps.append(_page_gap(number, "visual", p["reason"], ["describe"], image=rendered[number]))
            elif status == "extraction_failed":
                if number in rendered:
                    entry["pages"].append({
                        "page": number,
                        "file": None,
                        "corrected": False,
                        "status": "extraction_failed",
                        "image": rendered[number],
                        "requires_human_description": True,
                    })
                gaps.append(_page_gap(
                    number,
                    "extraction_failed",
                    p["reason"],
                    ["reprocess", "describe"],
                    image=rendered.get(number),
                ))
            elif status == "cleared":
                gaps.append(_page_gap(number, "cleared", p["reason"], ["describe"]))
        entry["pages"].sort(key=lambda item: item["page"])
        if gaps:
            entry["gaps"] = gaps
        return

    allowed = [p for p in pages if not p["excluded"]]
    if not allowed:
        entry["original_notice"] = "حُجب الأصل لعدم وجود صفحات مسموحة يمكن فصلها بأمان."
    elif source["kind"] != "pdf":
        entry["original_notice"] = "حُجب الأصل بسبب الاستبعاد. أُرفقت النصوص المعتمدة المتاحة للصفحات المسموحة فقط."
        for p in allowed:
            if p["status"] == "cleared":
                gaps.append(_page_gap(p["number"], "cleared", p["reason"], ["describe"]))
            elif p["status"] == "extraction_failed":
                gaps.append(_page_gap(p["number"], "extraction_failed", p["reason"], ["reprocess", "describe"]))
    else:
        # Render new pixels only. Copying PDF objects can retain hidden data and attachments.
        entry["original_notice"] = "حُجب الأصل بسبب الاستبعاد. صور الصفحات المسموحة مرقّمة كما في المصدر."
        entry["page_images"] = []
        by_page = {item["page"]: item for item in entry["pages"]}
        for p in allowed:
            number = p["number"]
            status = p["status"]
            try:
                png = sources.page_image(sid, number)
            except (OSError, RuntimeError, ValueError, OverflowError):
                entry["original_notice"] += f" تعذّر عرض الصفحة {number} بأمان."
                gaps.append(_page_gap(
                    number,
                    "render_failed",
                    f"تعذّر عرض صورة الصفحة {number} بأمان. أعد المعالجة أو أضف وصفًا معتمدًا.",
                    ["reprocess", "describe"],
                ))
                continue
            filename = f"sources/{sid}/page-{number:04}.png"
            archive.writestr(filename, png)
            entry["page_images"].append({"page": number, "file": filename})
            if number in by_page:
                by_page[number]["image"] = filename
            elif status in ("visual", "extraction_failed"):
                entry["pages"].append({
                    "page": number,
                    "file": None,
                    "corrected": False,
                    "status": status,
                    "image": filename,
                    "requires_human_description": True,
                })
                actions = ["reprocess", "describe"] if status == "extraction_failed" else ["describe"]
                gaps.append(_page_gap(number, status, p["reason"], actions, image=filename))
            elif status == "cleared":
                gaps.append(_page_gap(number, "cleared", p["reason"], ["describe"], image=filename))
        entry["pages"].sort(key=lambda item: item["page"])
    if gaps:
        entry["gaps"] = gaps


def packet(lid, section_ids=None, *, block_id=None, append=False, preferences="", integrated=False, include_images=False, run_id=None):
    if not isinstance(preferences, str):
        raise ValueError("يجب أن تكون توجيهات المحرّر نصًا.")
    if len(preferences) > PREFERENCES_LIMIT:
        raise ValueError(f"تجاوزت توجيهات المحرّر حد {PREFERENCES_LIMIT} محرف. اختصرها قبل تنزيل الحزمة.")
    lecture = store.lecture(lid)
    doc = LectureDocument.model_validate(lecture["document"])
    target = None
    if block_id is not None:
        target = _target(lecture["document"], block_id)
        if not target or section_ids:
            raise ValueError("اختر عنصرًا موجودًا وحده لإعادة التأليف.")
        section_ids = [target["section_id"]]
    selected = (
        [s for s in doc.sections if s.id in section_ids]
        if section_ids
        else [s for s in doc.sections if not s.complete]
    )
    if append:
        selected=[]
    if doc.sections and not selected and not append:
        raise ValueError("كل الأقسام مكتملة. أعد فتح قسم أو اختره صراحة لإعادة تأليفه.")
    run = run_id or uid()
    tasks = [s.id for s in selected] or ["new"]
    snapshot = None if integrated else fingerprint(lid)
    pages_by_source = sources.authoring_pages(lid)
    excluded = {
        (sid, p["number"]) for sid, pages in pages_by_source.items()
        for p in pages if p["excluded"]
    }
    restricted_ids = {sid for sid, _ in excluded}
    current_pages = [p for pages in pages_by_source.values() for p in pages
                     if not p["excluded"] and p["role"] != "previous"]
    has_text = any(p["status"] == "text" for p in current_pages)
    allow_visual = (not integrated) or include_images
    has_visual = allow_visual and any(
        p["status"] in ("visual", "extraction_failed")
        for p in current_pages
    )
    if not (has_text or has_visual):
        if any(p["status"] == "cleared" for p in current_pages):
            raise ValueError("لا يوجد نص معتمد أو صفحة مرئية مسموحة للتأليف. أفرغ المحرّر الصفحات المتاحة قصدًا ولم يُستعد النص الخام تلقائيًا.")
        if integrated and not include_images and any(
            p["status"] in ("visual", "extraction_failed") for p in current_pages
        ):
            raise ValueError("لا يوجد نص معتمد للتأليف النصي. فعّل إرفاق الصور أو استخرج النص أو ارفع تفريغًا أولًا.")
        if any(p["role"] == "previous" for pages in pages_by_source.values() for p in pages):
            raise ValueError("لا يمكن التأليف من مراجع سابقة وحدها. أضف مصدرًا للمحاضرة الحالية.")
        raise ValueError("لا يوجد نص معتمد أو صفحة مرئية مسموحة للتأليف. استخرج النص أو ارفع تفريغًا أولًا.")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("START-HERE.txt", _start_here(block=target is not None, new=not selected) + "\nراجع references.json مع قواعد editorial-v2.txt.")
        z.writestr("instructions.txt", INSTRUCTIONS)
        z.writestr("editorial-v2.txt", editorial.lecture_guidance())
        z.writestr("style.txt", profile())
        z.writestr("references.json", json.dumps(reference_retrieval.for_lecture(lid,pages_by_source),ensure_ascii=False))
        z.writestr("preferences.txt",preferences)
        for reference in sorted((SKILL_DIR / "references").glob("*.md")):
            z.write(reference, f"references/{reference.name}")
        z.write(SKILL_DIR / "scripts/check_math.py", "scripts/check_math.py")
        schema = result_schema(run)
        z.writestr("schema.json", json.dumps(schema, ensure_ascii=False, indent=2))
        z.writestr(
            "validate_result.py",
            (store.ROOT / "backend/ctrltea/author_validation.py").read_bytes(),
        )
        from .author_validation import FIELDS, COMMON, REQUIRED

        fields = {
            kind: {
                "allowed": sorted(COMMON | specific),
                "required": ["id", "kind", *REQUIRED[kind]],
            }
            for kind, specific in FIELDS.items()
        }
        z.writestr(
            "block-fields.json", json.dumps(fields, ensure_ascii=False, indent=2)
        )
        context = compatibility_payload({"sections": lecture["document"]["sections"]})
        if target:
            z.writestr("block-target.json", json.dumps(target, ensure_ascii=False))
            section = next(s for s in context["sections"] if s["id"] == target["section_id"])
            section["blocks"] = [b for b in section["blocks"] if b["id"] == block_id]
            context["sections"] = [section]
        # A previous draft can still quote a page excluded after its import.
        safe_sections = []
        for section in context["sections"]:
            if any(
                (ref["source_id"], ref.get("page", 1)) in excluded
                for block in section["blocks"] for ref in block.get("refs", [])
            ):
                if section["id"] in tasks:
                    raise ValueError("يتضمن القسم المطلوب مرجعًا إلى صفحة مستبعدة. راجع مراجع القسم قبل التأليف.")
                continue
            for block in section["blocks"]:
                block.pop("issue_resolved", None)
            safe_sections.append(section)
        z.writestr(
            "current.json",
            json.dumps(
                dict(title=doc.title, course=doc.course, sections=safe_sections),
                ensure_ascii=False,
                indent=2,
            ),
        )
        manifest = {
            "run_id": run,
            "lecture": doc.title,
            "base_revision": lecture["revision"],
            "tasks": [
                {"section_id": s.id, "title": s.title, "status": "pending"}
                for s in selected
            ]
            or [{"section_id": "new", "title": doc.title, "status": "pending"}],
            "sources": [],
        }
        source_rows = store.all_rows(
            "SELECT * FROM sources WHERE lecture_id=? ORDER BY CASE WHEN role='previous' THEN 1 ELSE 0 END, priority", (lid,)
        )
        for s in source_rows:
            pages = pages_by_source.get(s["id"], [])
            included = []
            for p in pages:
                txt = p["text"]
                if not txt.strip():
                    continue
                filename = f'sources/{s["id"]}/page-{p["number"]:04}.txt'
                z.writestr(filename, txt)
                included.append(
                    {
                        "page": p["number"],
                        "file": filename,
                        "corrected": p["corrected"] is not None,
                        "status": "text",
                    }
                )
            entry = {
                "source_id": s["id"],
                "name": s["name"],
                "priority": s["priority"],
                "role": s["role"],
                "linked_id": s["linked_id"],
                "pages": included,
            }
            if not integrated:
                _attach_source(z, s, pages, entry, restricted_ids)
                for gap in entry.get("gaps", []):
                    manifest.setdefault("gaps", []).append({"source_id": s["id"], **gap})
            else:
                gaps = []
                for p in pages:
                    if p["excluded"] or p["status"] == "text":
                        continue
                    number = p["number"]
                    status = p["status"]
                    if include_images and status in ("visual", "extraction_failed"):
                        entry["pages"].append({
                            "page": number,
                            "file": None,
                            "corrected": False,
                            "status": status,
                            "requires_human_description": True,
                        })
                        actions = ["reprocess", "describe"] if status == "extraction_failed" else ["describe"]
                        gaps.append(_page_gap(number, status, p["reason"], actions))
                    elif status in ("visual", "extraction_failed", "cleared"):
                        actions = ["reprocess", "describe"] if status == "extraction_failed" else ["describe"]
                        gaps.append(_page_gap(number, status, p["reason"], actions))
                        manifest.setdefault("unseen_pages", []).append({
                            "source_id": s["id"],
                            "page": number,
                            "status": status,
                            "reason": p["reason"],
                        })
                entry["pages"].sort(key=lambda item: item["page"])
                if gaps:
                    entry["gaps"] = gaps
                    for gap in gaps:
                        manifest.setdefault("gaps", []).append({"source_id": s["id"], **gap})
            manifest["sources"].append(entry)
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        first_source = next((s for s in manifest["sources"]
                             if s["role"] != "previous" and s["pages"]), None)
        if not first_source and any(s["role"] == "previous" and s["pages"] for s in manifest["sources"]):
            raise ValueError("لا يمكن التأليف من مراجع سابقة وحدها. تحقّق من صفحات المحاضرة الحالية.")
        if first_source:
            reference = {
                "source_id": first_source["source_id"],
                "page": first_source["pages"][0]["page"],
            }
            examples = [
                {
                    "id": "shape-equation",
                    "kind": "equation",
                    "latex": r"\frac{a}{b}",
                    "refs": [reference],
                },
                {
                    "id": "shape-exercise",
                    "kind": "exercise",
                    "problem": "نص المسألة من المصدر",
                    "steps": ["خطوة من المصدر"],
                    "result": "النتيجة",
                    "refs": [reference],
                },
                {
                    "id": "shape-list",
                    "kind": "list",
                    "items": ["العنصر الأول من المصدر", "العنصر الثاني من المصدر"],
                    "ordered": False,
                    "refs": [reference],
                },
            ]
            # Validate the examples with the exact contract before shipping them.
            example_result = {
                "run_id": run,
                "sections": [
                    {
                        "id": selected[0].id if selected else "section-1",
                        "title": "أشكال بنيوية فقط — ليست مادة علمية",
                        "blocks": examples,
                    }
                ],
            }
            validate_result(example_result, schema, manifest)
            z.writestr(
                "schema-examples.json",
                json.dumps(example_result, ensure_ascii=False, indent=2),
            )
        z.writestr(
            "README.txt",
            "ابدأ بملف START-HERE.txt. أمثلة schema-examples.json تبيّن البنية فقط عند توفر صفحة نصية أو مرئية قابلة للمعاينة.\n"
            "في manifest.json يربط حقل image وحقل page_images كل رقم صفحة بصورتها المرقّمة داخل sources/ عند إرفاق معاينة.\n"
            "للصفحات المرئية بلا نص معتمد (status=visual أو extraction_failed) اترك quote فارغًا عند الإسناد البصري ولا تختلق نص OCR؛ سجّل الفجوة أو حاجتها لوصف بشري معتمد.\n"
            "احترم الصفحات المصححة إلى فراغ (cleared) في gaps ولا تُعد OCR الخام لها تلقائيًا.\n"
            "عند الاستبعاد راجع original_notice في manifest.json لسبب حجب الأصل، وpage_images لصور PDF المتاحة بأرقامها الأصلية.\n"
            "راجع متطلبات validate_result.py وخطوات إعادة الفحص في references/quality-report-template.md. لا يحتاج الفحص إلى نموذج أو اتصال شبكي.\n",
        )
    # Rendering can take time. Discard a ZIP if a page was excluded meanwhile.
    if snapshot is not None and snapshot != fingerprint(lid):
        raise store.Conflict("تغيّرت صفحات المصادر أثناء تجهيز الحزمة. أعد تنزيلها.")
    if run_id is not None:
        # Planning and restart rebuild the packet without creating another run.
        return run, output.getvalue()
    with store.connect() as db:
        db.execute(
            "INSERT INTO author_runs VALUES(?,?,?,?,?,?)",
            (
                run,
                lid,
                # Section and block IDs share a unique namespace. Keep the
                # scope in the saved run, independent of the untrusted ZIP.
                json.dumps([block_id] if target else tasks),
                "pending",
                store.now(),
                json.dumps(lecture["document"], ensure_ascii=False),
            ),
        )
        if store.persistence.backend()=="sqlite":
            db.execute("INSERT INTO source_snapshots VALUES(?,?)",(run,snapshot or fingerprint(lid)))
        for sid in tasks:
            db.execute(
                "INSERT INTO author_tasks(run_id,section_id) VALUES(?,?)", (run, sid)
            )
    return run, output.getvalue()


def proposal(lid, payload, *, validating_plan=False):
    current = store.lecture(lid)
    payload = copy.deepcopy(payload)
    if not isinstance(payload, dict):
        raise AuthoringValidationError(
            [
                {
                    "path": [],
                    "location": "الملف",
                    "message": "يجب أن تكون النتيجة كائن JSON يحوي run_id وsections.",
                }
            ]
        )
    aliases = {
        r["original_id"]: r["source_id"]
        for r in store.all_rows(
            "SELECT * FROM source_aliases WHERE lecture_id=?", (lid,)
        )
    }
    run_id = payload.get("run_id")
    if "run_id" in payload and not isinstance(run_id, str):
        raise AuthoringValidationError(
            [
                {
                    "path": ["run_id"],
                    "location": "مهمة التأليف",
                    "message": "معرّف مهمة التأليف يجب أن يكون نصًا من manifest.json.",
                }
            ]
        )
    conflicts = []
    if run_id:
        resolved = store.all_rows(
            "SELECT * FROM author_runs WHERE id=? AND lecture_id=?", (run_id, lid)
        )
        if not resolved:
            alias = store.one(
                "SELECT run_id FROM run_aliases WHERE lecture_id=? AND original_id=?",
                (lid, run_id),
            )
            run_id = alias["run_id"]
            resolved = store.all_rows(
                "SELECT * FROM author_runs WHERE id=? AND lecture_id=?", (run_id, lid)
            )
        run = resolved[0]
        if not validating_plan and run["status"] in ("quarantined", "assembling"):
            raise store.Conflict("النتيجة معزولة. لا يمكن استيرادها قبل اكتمال التأليف واجتياز الفحص المحلي.")
        if set(payload) - {"run_id", "sections"}:
            raise ValueError("نتيجة التأليف الجزئية تقبل run_id وsections فقط")
        if store.persistence.backend()=="sqlite":
            if not validating_plan:
                plans = store.all_rows(
                    """SELECT p.total_parts,p.base_revision,j.id,j.lecture_id,j.payload,j.status,j.result,
                       (SELECT COUNT(*) FROM author_checkpoints c WHERE c.run_id=p.run_id) AS saved
                       FROM author_plans p JOIN jobs j ON j.id=p.job_id WHERE p.run_id=?""", (run_id,)
                )
                if plans:
                    from .production import check_author

                    plan = plans[0]
                    check_author(plan, json.loads(plan["payload"]))
                    if (plan["status"] != "done" or plan["saved"] != plan["total_parts"]
                            or current["revision"] != plan["base_revision"]
                            or json.loads(plan["result"])["output"] != payload):
                        raise store.Conflict("المسودة غير مكتملة أو تغيّرت المحاضرة. راجع خطة التأليف.")
            snapshot=store.all_rows("SELECT digest FROM source_snapshots WHERE run_id=?",(run_id,))
            if snapshot and snapshot[0]["digest"]!=fingerprint(lid):
                raise store.Conflict("تغيّر المصدر. أنشئ مهمة جديدة بعد مراجعة النصوص.")
        allowed = json.loads(run["section_ids"])
        base_doc = json.loads(run["base_doc"])
        target = _target(base_doc, allowed[0]) if len(allowed) == 1 else None
        sections = validate_result(
            payload, result_schema(payload["run_id"]), compatibility=True, target=target
        )
        for section in sections:
            for block in section.blocks:
                for ref in block.refs:
                    ref.source_id = aliases.get(ref.source_id, ref.source_id)
        # A manual packet can be submitted without running the bundled validator.
        historical = {r["id"] for r in store.all_rows(
            "SELECT id FROM sources WHERE lecture_id=? AND role='previous'", (lid,)
        )}
        if historical:
            check_current_evidence(sections, historical, {
                (sid, p["number"]) for sid, pages in sources.authoring_pages(lid).items()
                if sid not in historical for p in pages
                if p["status"] in ("text", "visual", "extraction_failed")
            })
        baseline = {s["id"]: s for s in base_doc["sections"]}
        existing = {s["id"]: s for s in current["document"]["sections"]}
        if target:
            section = sections[0]
            key = target["block_id"]
            previous = next(b for b in baseline[section.id]["blocks"] if b["id"] == key)
            latest = existing.get(section.id)
            if not latest or previous not in latest["blocks"]:
                raise store.Conflict("تغيّر العنصر أو نُقل. نزّل حزمة جديدة قبل إعادة التأليف.")
            # Never accept section metadata or sibling edits from a block result.
            merged = copy.deepcopy(latest)
            merged["blocks"][merged["blocks"].index(previous)] = section.blocks[0].model_dump()
            sections = [Section.model_validate(merged)]
        else:
            if allowed==["new"] and any(s.id in existing for s in sections):
                raise store.Conflict("يجب أن تحمل الأقسام الجديدة معرّفات غير مستخدمة.")
            if baseline and allowed!=["new"] and any(s.id not in allowed for s in sections):
                raise ValueError("النتيجة تحتوي قسمًا خارج نطاق مهمة التأليف")
            for s in sections:
                if s.id in existing:
                    s.palette = existing[s.id].get("palette", s.palette)
                if existing.get(s.id) != baseline.get(s.id):
                    conflicts.append(s.id)
        replace = {s.id: s.model_dump() for s in sections}
        merged = [replace.pop(s["id"], s) for s in current["document"]["sections"]]
        merged.extend(replace.values())
        raw = dict(current["document"], sections=merged)
    else:
        raw = payload
        if current["document"]["sections"]:
            conflicts = ["full_document"]
    try:
        doc = LectureDocument.model_validate(raw)
    except Exception as error:
        from pydantic import ValidationError
        from .author_validation import error_item

        if isinstance(error, ValidationError):
            raise AuthoringValidationError(
                [
                    error_item(e["loc"], str(e.get("ctx", {}).get("error", e["msg"])))
                    for e in error.errors()
                ]
            ) from error
        raise
    if not run_id:
        from .author_validation import math_errors

        errors = math_errors(doc)
        if errors:
            raise AuthoringValidationError(errors)
        for section in doc.sections:
            for block in section.blocks:
                for ref in block.refs:
                    ref.source_id = aliases.get(ref.source_id, ref.source_id)
    # Bare legacy documents can still be imported, but an external file cannot
    # create a human approval. A byte-equivalent previously reviewed block is
    # preserved; full project backup/restore retains its own review metadata.
    from .author_validation import error_item

    approved = {
        b.id: b
        for section in LectureDocument.model_validate(current["document"]).sections
        for b in section.blocks
        if b.issue_resolved
    }
    review_errors = []
    for si, section in enumerate(doc.sections):
        for bi, block in enumerate(section.blocks):
            # A packet omits human flags. Restore only an identical reviewed
            # block from this lecture, never an approval from the result.
            if run_id and block.id in approved and block == approved[block.id].model_copy(
                update={"issue_resolved": False}
            ):
                block.issue_resolved = True
            if block.issue_resolved and (
                block.id not in approved
                or block.model_dump() != approved[block.id].model_dump()
            ):
                review_errors.append(
                    error_item(
                        ["sections", si, "blocks", bi, "issue_resolved"],
                        "ملف التأليف لا ينشئ موافقة بشرية. اترك حالة المراجعة false، ثم اعتمد التصحيح من المحرر؛ لاستعادة مراجعات مشروع سابق استخدم استعادة المشروع.",
                    )
                )
    if review_errors:
        raise AuthoringValidationError(review_errors)
    checks = source_warnings(doc, lid)
    return {
        "document": doc.model_dump(),
        "revision": current["revision"],
        "run_id": run_id,
        "conflicts": conflicts,
        "checks": checks,
        "section_count": len(doc.sections),
    }


def _import_result(lid, payload, revision, allow_conflicts=False):
    preview = proposal(lid, payload)
    if preview["conflicts"] and not allow_conflicts:
        raise store.Conflict(
            "الاستيراد سيستبدل محتوى سبق تعديله. راجع المقارنة وأكد الاستبدال."
        )
    saved = store.save_document(
        lid, preview["document"], revision, "استيراد نتيجة التأليف"
    )
    if preview["run_id"]:
        imported = [s["id"] for s in payload["sections"]]
        with store.connect() as db:
            for sid in imported:
                db.execute(
                    "UPDATE author_tasks SET status='imported' WHERE run_id=? AND section_id=?",
                    (preview["run_id"], sid),
                )
            db.execute(
                "UPDATE author_tasks SET status='imported' WHERE run_id=? AND section_id='new'",
                (preview["run_id"],),
            )
            remaining = db.execute(
                "SELECT count(*) FROM author_tasks WHERE run_id=? AND status='pending'",
                (preview["run_id"],),
            ).fetchone()[0]
            db.execute(
                "UPDATE author_runs SET status=? WHERE id=?",
                ("partial" if remaining else "complete", preview["run_id"]),
            )
    return saved


def import_result(lid, payload, revision, allow_conflicts=False):
    with store.transaction():
        return _import_result(lid, payload, revision, allow_conflicts)
