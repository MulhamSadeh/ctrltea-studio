"""Personal SQLite-only routes. Never save a lecture from a model response."""
import json
from threading import Lock
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field

from . import engines, accounts, gemini, persistence, store, study
from .models import Model, uid


def local_only():
    if accounts.enabled() or persistence.backend() != "sqlite":
        raise HTTPException(404)


router = APIRouter(prefix="/api/study", dependencies=[Depends(local_only)])
_generation = Lock()


class Edit(Model):
    title: str = Field(min_length=1,max_length=500)
    version: int
    texts: list[str]
    accepted: bool


class Revision(Model):
    lecture_id: str
    revision: int
    block_id: str
    preferences: str = Field("",max_length=2000)
    action: Literal["correct","regenerate"]
    consent: bool = False


@router.get("/library")
def catalog(q: str = Query("",max_length=200)):
    return {"lectures":list(study.library(q)), "gemini":engines.status("summary")["ready"], "model":gemini.model()}


@router.get("/summaries")
def summaries():
    return store.all_rows("SELECT id,title,accepted,updated,version FROM study_notes ORDER BY updated DESC")


@router.get("/summaries/{identifier}")
def detail(identifier: str):
    row = store.one("SELECT id,title,version,updated,accepted,payload FROM study_notes WHERE id=?", (identifier,))
    row.update(json.loads(row.pop("payload")))
    row["accepted"] = bool(row["accepted"])
    for lecture in row["lectures"]:
        current = store.all_rows("SELECT revision FROM lectures WHERE id=?", (lecture["id"],))
        lecture["stale"] = not current or current[0]["revision"] != lecture["revision"]
    return row


def check_consent(consent,task="summary"):
    if not consent:
        raise ValueError("يجب تأكيد إرسال المحتوى المحدد إلى Gemini.")
    if not engines.status(task)["ready"]:
        raise ValueError("لم يُضبط GEMINI_API_KEY أو اسم النموذج. يتوفر التلخيص المحلي.")


@router.post("/summaries")
def create_summary(selection: study.Selection):
    if selection.engine=="gemini":
        check_consent(selection.consent)
    lectures, segments = study.collect(selection)
    key = study.key_for(selection,segments)
    if not _generation.acquire(blocking=False):
        raise store.Conflict("يجري إنشاء ملخص. انتظر اكتماله ثم أعد المحاولة.")
    try:
        if not selection.regenerate:
            known = store.all_rows("SELECT id FROM study_notes WHERE fingerprint=? ORDER BY updated DESC LIMIT 1",(key,))
            if known:
                return dict(detail(known[0]["id"]), reused=True)
        if selection.engine=="gemini":
            revisions = {s.lecture_id:s.revision for s in selection.sources}
            with engines.execution("summary",next(iter(revisions)),json.dumps(revisions),True) as log:
                notes, used_model = study.assemble(selection,segments,engines.agent("summary",log))
                log["result"] = {"inference":used_model}
        else:
            notes, used_model = study.assemble(selection,segments,None)
        payload = dict(notes=notes, lectures=lectures, model=gemini.model() if used_model else None,
                       scope=selection.model_dump(exclude={"consent","regenerate"}))
        identifier = uid()
        title = ("مراجعة امتحان" if selection.purpose=="exam" else "ملخص") + " · " + lectures[0]["title"]
        if len(lectures)>1:
            title += f" (+{len(lectures)-1})"
        with store.transaction() as db:
            for src in selection.sources:
                row = db.execute("SELECT revision FROM lectures WHERE id=?",(src.lecture_id,)).fetchone()
                if not row or row[0] != src.revision:
                    raise store.Conflict("تغيّر المصدر أثناء التلخيص. حدّث المكتبة.")
            db.execute("INSERT INTO study_notes(id,title,fingerprint,payload,updated) VALUES(?,?,?,?,?)",
                       (identifier,title[:500],key,json.dumps(payload,ensure_ascii=False),store.now()))
        return dict(detail(identifier),reused=False)
    finally:
        _generation.release()


@router.put("/summaries/{identifier}")
def update_summary(identifier: str, edit: Edit):
    with store.transaction() as db:
        data = json.loads(store.one("SELECT payload FROM study_notes WHERE id=?",(identifier,))["payload"])
        if not edit.title.strip() or len(edit.texts)!=len(data["notes"]):
            raise ValueError("تحقق من عنوان الملخص وعدد الملاحظات.")
        for note, text in zip(data["notes"],edit.texts):
            if not text.strip() and not (note["latex"] or note.get("table") or note["title"]):
                raise ValueError("لا تترك ملاحظة فارغة.")
            if text!=note["text"]:
                note.setdefault("original",note["text"])
                note["text"]=text
        saved = db.execute("""UPDATE study_notes SET title=?,payload=?,accepted=?,version=version+1,updated=?
                              WHERE id=? AND version=?""",
                           (edit.title.strip(),json.dumps(data,ensure_ascii=False),edit.accepted,
                            store.now(),identifier,edit.version))
        if not saved.rowcount:
            raise store.Conflict("تغيّر الملخص في نافذة أخرى. أعد فتحه قبل الحفظ.")
    return detail(identifier)


@router.delete("/summaries/{identifier}")
def discard_summary(identifier: str, version: int):
    with store.transaction() as db:
        if not db.execute("DELETE FROM study_notes WHERE id=? AND version=?",(identifier,version)).rowcount:
            raise store.Conflict("لم يُحذف الملخص. حدّث المكتبة أولًا.")
    return {"ok":True}


@router.post("/revise")
def revision_preview(data: Revision):
    check_consent(data.consent,"revise")
    doc = study.at_revision(data.lecture_id,data.revision)
    for section in doc.sections:
        for block in section.blocks:
            if block.id == data.block_id:
                with engines.execution("revise",data.lecture_id,data.revision,True) as log:
                    log["result"] = {"text":study.revise(block,data.action,engines.agent("revise",log),data.preferences),"block_id":block.id}
                    return log["result"]
    raise LookupError("العنصر غير موجود")
