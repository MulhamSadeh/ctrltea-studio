"""Only explicit, course-scoped uploads may create a final revision."""
import hashlib
import io
import json
import re
import unicodedata
import zipfile
from pathlib import Path

import pymupdf as fitz
from . import knowledge, store, sources, persistence, word_import

SCHEMA = """
CREATE TABLE IF NOT EXISTS final_lectures(
 course_id TEXT NOT NULL, lecture_id TEXT NOT NULL REFERENCES lectures(id) ON DELETE CASCADE,
 revision INTEGER NOT NULL, position INTEGER NOT NULL, title TEXT NOT NULL,
 filename TEXT NOT NULL, digest TEXT NOT NULL, original BLOB NOT NULL,
 approved_by TEXT NOT NULL, approved_at TEXT NOT NULL, active INTEGER NOT NULL,
 extraction TEXT NOT NULL, warning TEXT NOT NULL, passages TEXT NOT NULL,
 index_state TEXT NOT NULL DEFAULT 'pending', ideas TEXT NOT NULL DEFAULT '[]',
 PRIMARY KEY(lecture_id,revision));
CREATE UNIQUE INDEX IF NOT EXISTS single_final ON final_lectures(lecture_id) WHERE active=1;
CREATE UNIQUE INDEX IF NOT EXISTS single_position ON final_lectures(course_id,position) WHERE active=1;
"""
FIELDS = "course_id,lecture_id,revision,position,title,filename,digest,approved_by,approved_at,extraction,warning,index_state"


def listing(cid):
    store.one("SELECT id FROM courses WHERE id=?", (cid,))
    return store.all_rows(f"SELECT {FIELDS} FROM final_lectures WHERE course_id=? AND active=1 ORDER BY position", (cid,))


def extract(name, data):
    if not data or len(data) > sources.MAX_UPLOAD:
        raise ValueError("ملف فارغ أو كبير جداً")
    rows = []
    suffix = Path(name).suffix.lower()
    if suffix == ".docx":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as package:
                if ("word/document.xml" not in package.namelist() or
                        sum(i.file_size for i in package.infolist()) > 200*1024**2 or len(data)>40*1024**2):
                    raise ValueError("مستند غير صالح أو كبير جداً")
                from docx import Document
                Document(io.BytesIO(data))
        except Exception as exc:
            raise ValueError("تحقق من مستند DOCX وحجمه") from exc
        try:
            parsed = word_import.parse(data, name)
        except Exception:
            return [], "تعذّر استخراج Word. تحقق من Pandoc والنص القابل للقراءة."
        for section in parsed["sections"]:
            for block in section["blocks"]:
                text = (block["text"] or block["latex"] or "\n".join(block["items"]) or
                        "\n".join("\t".join(r) for r in [block["headers"], *block["rows"]]))
                if text.strip():
                    rows.append(dict(section=section["title"], paragraph=len(rows)+1,
                                     page=None, kind=block["kind"], text=text))
        return rows, " ".join(parsed["warnings"])
    if suffix != ".pdf" or not data.startswith(b"%PDF"):
        raise ValueError("اختر DOCX أو PDF فقط")
    try:
        with fitz.open(stream=data, filetype="pdf") as pdf:
            if pdf.is_encrypted or not len(pdf):
                raise ValueError()
            for page in pdf:
                blocks = [b[4].strip() for b in page.get_text("blocks") if b[6]==0 and b[4].strip()]
                body = " ".join(blocks)
                if not any(c.isalnum() for c in body) or (page.get_images() and not sources.text_usable(body)):
                    return [], f"الصفحة {page.number+1} بلا نص قابل للاستخراج. تحقق من المسح الضوئي."
                rows.extend(dict(page=page.number+1, paragraph=i, section="", kind="text", text=t)
                            for i,t in enumerate(blocks,1))
    except Exception as exc:
        raise ValueError("ملف PDF تالف أو مشفّر") from exc
    return rows, ""


def number(value):
    digits = value.strip()
    if not digits.isdecimal():
        return None
    digits = "".join(str(unicodedata.decimal(c)) for c in digits).lstrip("0")
    if digits and len(digits) <= 10 and int(digits) <= 2147483647:
        return int(digits)


def course_key(name):
    return "".join(str(unicodedata.decimal(c)) if c.isdecimal() else c
                   for c in unicodedata.normalize("NFC", name) if not c.isspace())


def detect(filename, course):
    match = re.fullmatch(r"\s*(.+?)\s+المحاضرة\s*\(\s*(\d+)\s*\)\s*\.(docx|pdf)\s*",
                         filename, re.IGNORECASE)
    name = match[1].strip() if match else ""
    return dict(course=name, position=number(match[2]) if match else None,
                matches=bool(name and course_key(name) == course_key(course)))


def targets(cid):
    field = "doc::json->>'number'" if persistence.backend() == "postgres" else "json_extract(doc,'$.number')"
    result = {}
    for row in store.all_rows(f"SELECT id,{field} AS num FROM lectures WHERE course_id=?", (cid,)):
        pos = number(str(row["num"]))
        if pos:
            result.setdefault(pos, []).append(row["id"])
    return result


def designate(cid, lid, name, data, expected, actor, *, position=None, corrected=False,
              expected_lid=None, create=None):
    lecture = store.lecture(lid) if lid else None
    if lecture and lecture["course_id"] != cid:
        raise LookupError("محاضرة غير متاحة")
    order = number(lecture["document"]["number"]) if lecture else position
    if not order or not 0 < order <= 2147483647:
        raise ValueError("اضبط رقم المحاضرة قبل الرفع")
    if lecture is None:
        course = store.one("SELECT name FROM courses WHERE id=?", (cid,))
        detected = detect(name, course["name"])
        if not corrected and (not detected["matches"] or not detected["position"]):
            raise ValueError("صحّح اسم الملف أو المقرر أولاً")
    digest = hashlib.sha256(data).hexdigest()
    identical = next((r for r in listing(cid) if r["digest"] == digest), None)
    if identical:
        if lid and identical["lecture_id"] != lid:
            raise store.Conflict("الملف مستخدم بالفعل")
        return dict(identical, skipped=True) if not lid else identical
    rows, warning = extract(name.rstrip(), data)
    with store.transaction() as db:
        lock = " FOR UPDATE" if persistence.backend() == "postgres" else ""
        locked_course = store.one("SELECT name FROM courses WHERE id=?" + lock, (cid,))
        current = listing(cid)
        if lecture is None:
            if locked_course["name"] != course["name"]:
                raise store.Conflict("تغيّر اسم المقرر. حدّث المعاينة")
            existing = next((r for r in current if r["position"] == order), None)
            if (existing and existing["lecture_id"] != expected_lid) or (not existing and expected):
                raise store.Conflict("تغيّر الإصدار. حدّث المعاينة")
            ids = targets(cid).get(order, [])
            if len(ids) > 1:
                raise store.Conflict("الرقم مكرر في المقرر")
            lecture = store.lecture(ids[0]) if ids else create(order)
            lid = lecture["id"]
            if existing and existing["lecture_id"] != lid:
                raise store.Conflict("تغيّر رقم المحاضرة")
        if store.lecture(lid)["revision"] != lecture["revision"]:
            raise store.Conflict("تغيّرت المحاضرة. حدّث القائمة")
        old = next((r for r in current if r["lecture_id"]==lid), None)
        if old and old["digest"]==digest:
            return dict(old, skipped=True) if position is not None else old
        if expected != (old["revision"] if old else 0):
            raise store.Conflict("أكّد استبدال الإصدار الحالي")
        if any(r["lecture_id"]!=lid and (r["position"]==int(order) or r["digest"]==digest) for r in current):
            raise store.Conflict("رقم المحاضرة أو الملف مستخدم بالفعل")
        rev = db.execute("SELECT coalesce(max(revision),0)+1 FROM final_lectures WHERE lecture_id=?", (lid,)).fetchone()[0]
        if old:
            remove(cid,lid,expected)
        db.execute(f"INSERT INTO final_lectures ({FIELDS},original,active,passages) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (cid,lid,rev,int(order),lecture["title"],name,digest,actor,store.now(),
                    "ready" if rows else "failed",warning,"pending",data,1,json.dumps(rows,ensure_ascii=False)))
    knowledge.index(cid,lid,rev)
    return store.one(f"SELECT {FIELDS} FROM final_lectures WHERE course_id=? AND lecture_id=? AND revision=? AND active=1",(cid,lid,rev))


def remove(cid,lid,revision):
    with store.transaction() as db:
        if not db.execute("UPDATE final_lectures SET active=0,index_state='stale' WHERE course_id=? AND lecture_id=? AND revision=? AND active=1",
                          (cid,lid,revision)).rowcount:
            raise store.Conflict("الإصدار غير متاح")
    return {"ok":True}
