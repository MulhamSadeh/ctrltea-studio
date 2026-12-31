from __future__ import annotations
from .providers import LOCAL, Providers, tesseract, quote_matches

import hashlib
from pathlib import Path
import fitz
from . import store
from .models import uid

IMAGES = {"png","jpg","jpeg","webp"}
VISUAL_KINDS = IMAGES | {"pdf"}
AUDIO = {"mp3","mpeg","mpga","wav","aac","m4a","ogg","flac","webm"}
EXTENSIONS = {"."+k for k in (IMAGES | AUDIO | {"txt","md","pdf","docx"})}
EXTRACTION_FAILED = "extraction_failed"
MAX_UPLOAD = 120 * 1024 * 1024


def register(lid, name, content, role="support", priority=1, linked_id=None):
    store.lecture(lid)
    suffix = Path(name).suffix.lower()
    if suffix not in EXTENSIONS:
        raise ValueError("اختر نصاً أو صورة أو تسجيلاً أو PDF أو DOCX مدعوماً")
    if not content or len(content) > MAX_UPLOAD:
        raise ValueError("الملف فارغ أو أكبر من 120 ميغابايت")
    if linked_id:
        parent = store.one("SELECT * FROM sources WHERE id=? AND lecture_id=?", (linked_id, lid))
        if parent["kind"] != "pdf":
            raise ValueError("اربط التفريغ بملف PDF أصلي")
    digest = hashlib.sha256(content).hexdigest()
    duplicate = store.all_rows(
        "SELECT * FROM sources WHERE lecture_id=? AND digest=?", (lid, digest)
    )
    if duplicate:
        return duplicate[0]
    sid = uid()
    relative = f"sources/{sid}{suffix}"
    path = store.DATA / relative
    if suffix[1:] in IMAGES:
        import io
        from PIL import Image
        try:
            with Image.open(io.BytesIO(content)) as img:
                if img.format not in {"PNG","JPEG","WEBP"} or img.width*img.height > 24000000:
                    raise ValueError("صورة غير مدعومة أو كبيرة جداً")
                img.verify()
        except (OSError,Image.DecompressionBombError):
            raise ValueError("ملف الصورة غير صالح") from None
        count=1
    elif suffix[1:] in AUDIO:
        count=1
    elif suffix == ".pdf":
        try:
            with fitz.open(stream=content, filetype="pdf") as pdf:
                if pdf.is_encrypted:
                    raise ValueError("افتح حماية PDF قبل رفعه")
                count = len(pdf)
        except (fitz.FileDataError, RuntimeError) as error:
            raise ValueError("ملف PDF غير صالح") from error
    elif suffix == ".docx":
        import io, zipfile
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as package:
                if "word/document.xml" not in package.namelist():
                    raise ValueError("الملف ليس مستند DOCX")
        except zipfile.BadZipFile as error:
            raise ValueError("ملف DOCX غير صالح") from error
        count = 1
    else:
        try:
            count = content.decode("utf-8-sig").count("\f") + 1
        except UnicodeDecodeError as error:
            raise ValueError("احفظ الملف النصي بترميز UTF-8 ثم أعد رفعه") from error
    try:
        path.write_bytes(content)
        with store.connect() as db:
            db.execute(
                "INSERT INTO sources VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    sid,
                    lid,
                    Path(name.replace("\\", "/")).name,
                    relative,
                    suffix[1:],
                    priority,
                    role,
                    linked_id,
                    digest,
                    store.now(),
                ),
            )
            for n in range(1, count + 1):
                db.execute("INSERT INTO pages(source_id,number) VALUES(?,?)", (sid, n))
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return store.one("SELECT * FROM sources WHERE id=?", (sid,))


def text_usable(text):
    chars = [c for c in text if not c.isspace()]
    if len(chars) < 30:
        return False
    bad = sum(c == "\ufffd" or ord(c) < 32 for c in chars)
    return bad / len(chars) < 0.02 and sum(c.isalnum() for c in chars) / len(chars) > 0.45


def extract(sid, progress=lambda n: None, *, providers: Providers = LOCAL):
    source = store.one("SELECT * FROM sources WHERE id=?", (sid,))
    path = store.DATA / source["path"]
    if source["kind"] in IMAGES | AUDIO:
        progress(100)
        return {"source_id":sid,"pages":1,"manual":True}
    if source["kind"] == "docx":
        from .word_import import parse
        parsed = parse(path.read_bytes(), source["name"])
        with store.connect() as db:
            db.execute("UPDATE pages SET raw=?,method=? WHERE source_id=? AND number=1",
                       (parsed["source_text"], "docx", sid))
        progress(100)
        return {"source_id": sid, "pages": 1, "warnings": parsed["warnings"]}
    pages = store.all_rows("SELECT * FROM pages WHERE source_id=? ORDER BY number", (sid,))
    linked = store.all_rows("SELECT id FROM sources WHERE linked_id=?", (sid,))
    pdf = fitz.open(path) if source["kind"] == "pdf" else None
    failures=[]
    parts = [] if pdf else path.read_text(encoding="utf-8-sig").split("\f")
    try:
        for index, row in enumerate(pages):
            if row["corrected"] is not None or row["raw"] or row["excluded"]:
                progress(round((index + 1) / len(pages) * 100))
                continue
            if pdf:
                page = pdf[row["number"] - 1]
                text = page.get_text(sort=True)
                method = "pdf_text"
                if not text_usable(text):
                    if linked:
                        method, text = "external_transcript", ""
                    else:
                        try:
                            png = page.get_pixmap(dpi=220).tobytes("png")
                            text = providers.transcribe("ocr", png)
                            method = "tesseract" if providers.ocr.recognize is tesseract else "ocr"
                        except ValueError as exc:
                            with store.connect() as db:
                                db.execute(
                                    "UPDATE pages SET raw='',method=? WHERE source_id=? AND number=?",
                                    (EXTRACTION_FAILED, sid, row["number"]),
                                )
                            failures.append((row["number"],str(exc)))
                            continue
            else:
                number = row["number"]
                text = parts[number - 1] if number <= len(parts) else ""
                method = "external_transcript" if source["linked_id"] else "text"
            with store.connect() as db:
                db.execute(
                    "UPDATE pages SET raw=?,method=? WHERE source_id=? AND number=?",
                    (text, method, sid, row["number"]),
                )
            progress(round((index + 1) / len(pages) * 100))
    finally:
        if pdf:
            pdf.close()
    if failures:
        numbers="، ".join(str(f[0]) for f in failures)
        raise ValueError(f"تعذر استخراج الصفحات {numbers}. حُفظت الصفحات الناجحة. {failures[0][1]}")
    return {"source_id": sid, "pages": len(pages)}


def update_page(sid, number, corrected, excluded):
    with store.connect() as db:
        row = db.execute(
            "SELECT number FROM pages WHERE source_id=? AND number=?", (sid, number)
        ).fetchone()
        if not row:
            raise LookupError("صفحة المصدر غير موجودة")
        db.execute(
            "UPDATE pages SET corrected=?,excluded=? WHERE source_id=? AND number=?",
            (corrected, int(excluded), sid, number),
        )


def page_state(row):
    """Classify a source page without restoring raw OCR or hiding failures."""
    if row["excluded"]:
        return "excluded", "استُبعدت هذه الصفحة صراحةً."
    if row["corrected"] is not None:
        if row["corrected"].strip():
            return "text", ""
        return "cleared", "أفرغ المحرّر نص هذه الصفحة قصدًا؛ لم يُستعد النص الخام تلقائيًا."
    if row["raw"].strip():
        return "text", ""
    if row.get("method") == EXTRACTION_FAILED:
        return "extraction_failed", "تعذّر استخراج النص من هذه الصفحة. أعد المعالجة أو أضف وصفًا معتمدًا."
    if row.get("kind") in VISUAL_KINDS:
        return "visual", "صفحة مرئية بلا نص معتمد؛ أرفقت معاينتها للمراجعة، وقد يلزم وصف بشري معتمد لاختتام الإسناد."
    return "empty", "لا يوجد نص معتمد لهذه الصفحة بعد."


def authoring_pages(lid):
    """Apply exclusions to the export view only, including linked transcripts."""
    grouped = {}
    for row in store.effective_pages(lid):
        grouped.setdefault(row["source_id"], []).append(row)
    for rows in grouped.values():
        parent = grouped.get(rows[0]["linked_id"], [])
        if any(p["excluded"] for p in parent):
            allowed = {p["number"] for p in parent if not p["excluded"]}
            # A single transcript for a multi-page PDF may contain the entire file.
            unpaged = len(rows) == 1 and len(parent) > 1 and rows[0]["number"] == 1
            for row in rows:
                if unpaged or row["number"] not in allowed:
                    row["excluded"] = True
        for row in rows:
            if row["excluded"]:
                row["raw"] = row["text"] = ""
                row["corrected"] = None
            else:
                row["text"] = row["corrected"] if row["corrected"] is not None else row["raw"]
            row["status"], row["reason"] = page_state(row)
    return grouped


def page_image(sid, number):
    path = store.source_path(sid)
    if path.suffix[1:].lower() in IMAGES:
        import io
        from PIL import Image,ImageOps
        if number!=1:
            raise ValueError("رقم صفحة غير صالح")
        with Image.open(path) as original:
            if original.width*original.height>24000000:
                raise ValueError("الصورة كبيرة جداً")
            buf=io.BytesIO()
            ImageOps.exif_transpose(original).convert("RGB").save(buf,"PNG")
            return buf.getvalue()
    with fitz.open(path) as pdf:
        if not 1 <= number <= len(pdf):
            raise ValueError("رقم الصفحة خارج الملف")
        return pdf[number - 1].get_pixmap(dpi=120).tobytes("png")


def source_warnings(document, lid):
    rows = store.effective_pages(lid)
    pages = {(r["source_id"], r["number"]): r for r in rows}
    states = {key: page_state(row) for key, row in pages.items()}
    issues = []
    covered = set()
    covered_visual = set()
    for section in document.sections:
        for block in section.blocks:
            verified_question = False
            for ref in block.refs:
                key = (ref.source_id, ref.page)
                if key not in pages:
                    raise ValueError(f"مرجع غير موجود في العنصر {block.title or block.kind}")
                row = pages[key]
                status, _ = states[key]
                if status == "excluded":
                    issues.append({"block_id": block.id, "severity": "warning",
                                   "message": "المرجع يشير إلى صفحة مستبعدة"})
                    continue
                if status == "cleared":
                    issues.append({"block_id": block.id, "severity": "warning",
                                   "message": "المرجع يشير إلى صفحة أفرغ المحرّر نصها قصدًا؛ لم يُستعد النص الخام تلقائيًا."})
                    continue
                if status == "extraction_failed":
                    issues.append({"block_id": block.id, "severity": "warning",
                                   "message": "المرجع يشير إلى صفحة تعذّر استخراج نصها؛ أعد المعالجة أو أضف وصفًا معتمدًا."})
                    continue
                if status == "visual":
                    covered_visual.add(key)
                    if ref.quote.strip():
                        issues.append({"block_id": block.id, "severity": "warning",
                                       "message": "لا يمكن مطابقة المقتطف الحرفي مع صفحة مرئية بلا نص معتمد؛ اترك المقتطف فارغًا للإسناد البصري أو أضف تفريغًا معتمدًا."})
                    else:
                        issues.append({"block_id": block.id, "severity": "warning",
                                       "message": "مرجع إلى صفحة مرئية بلا نص معتمد؛ يلزم تحقق بصري أو وصف بشري معتمد لاختتام الإسناد."})
                    continue
                if status == "empty":
                    issues.append({"block_id": block.id, "severity": "warning",
                                   "message": "المرجع يشير إلى صفحة مستبعدة أو فارغة"})
                    continue
                text = row["corrected"] if row["corrected"] is not None else row["raw"]
                if block.problem and block.problem == ref.quote and ref.quote in text:
                    verified_question = True
                if not ref.quote.strip():
                    issues.append({"block_id": block.id, "severity": "warning",
                                   "message": "مرجع بلا مقتطف للتحقق من النقل"})
                elif not quote_matches(ref.quote, text, block.verbatim):
                    issues.append(
                        {
                            "block_id": block.id,
                            "message": "المقتطف لا يطابق النص المعتمد للمصدر",
                            "severity": "warning",
                        }
                    )
                covered.add(key)
            if block.verbatim and not verified_question:
                issues.append(
                    {
                        "block_id": block.id,
                        "message": "تعذر مطابقة السؤال الحرفي مع مقتطف من صفحة معتمدة",
                        "severity": "error",
                    }
                )
            if block.issue and not block.issue_resolved:
                issues.append({"block_id": block.id, "message": block.issue, "severity": "warning"})
            if not block.refs:
                issues.append(
                    {
                        "block_id": block.id,
                        "message": "إضافة بلا مرجع؛ تحتاج مراجعة علمية",
                        "severity": "warning",
                    }
                )
    usable = {key for key, (status, _) in states.items() if status == "text"}
    visual = {key for key, (status, _) in states.items() if status == "visual"}
    page_gaps = [
        {
            "source_id": key[0],
            "page": key[1],
            "status": status,
            "reason": reason,
            "actions": ["reprocess", "describe"] if status == "extraction_failed" else ["describe"],
        }
        for key, (status, reason) in sorted(states.items())
        if status in ("visual", "extraction_failed", "cleared")
    ]
    return {
        "issues": issues,
        "covered_pages": len(covered & usable),
        "source_pages": len(usable),
        "unreferenced_pages": [{"source_id": x[0], "page": x[1]} for x in sorted(usable - covered)],
        "covered_visual_pages": len(covered_visual & visual),
        "visual_pages": len(visual),
        "unreferenced_visual_pages": [{"source_id": x[0], "page": x[1]} for x in sorted(visual - covered_visual)],
        "page_gaps": page_gaps,
        "notice": "التغطية هنا تتبع مراجع الصفحات؛ لا تثبت وحدها اكتمال المعلومات العلمية أو اختتام الإسناد البصري.",
    }
