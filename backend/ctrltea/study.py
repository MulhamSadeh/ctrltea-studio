"""Source-preserving study notes. Models select evidence, never rewrite its math."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from typing import Literal

from . import gemini, store
from .models import Block, LectureDocument, Model
from .providers import Agent, Request
from pydantic import Field

PROMPTS = Path(__file__).with_name("prompts")
SUMMARY = (PROMPTS / "summary.txt").read_text(encoding="utf-8")
REVISE = (PROMPTS / "revise.txt").read_text(encoding="utf-8")
PICKS = {"type":"object", "properties":{"picks":{"type":"array","items":{"type":"integer"}}},
         "required":["picks"]}
TEXT = {"type":"object", "properties":{"text":{"type":"string"}}, "required":["text"]}
LEVELS = {"brief": .22, "standard": .48, "detailed": .76}
# Avoid breaking conditions, numeric statements, symbols and inline math into snippets.
TECHNICAL = re.compile(r"[\d\\$=<>±≤≥≠%]|بشرط|شرط|عندما|إذا|فقط|إلا|ما لم|\b(if|when|unless|only)\b", re.I)


class Source(Model):
    lecture_id: str
    revision: int = Field(ge=0)
    section_id: str | None = None
    block_ids: list[str] | None = Field(default=None, min_length=1)


class Selection(Model):
    sources: list[Source] = Field(min_length=1, max_length=50)
    purpose: Literal["exam", "revision"] = "revision"
    level: Literal["brief", "standard", "detailed"] = "standard"
    engine: Literal["local", "gemini"] = "local"
    consent: bool = False
    regenerate: bool = False


def at_revision(lid, revision):
    row = store.lecture(lid)
    if row["revision"] != revision:
        raise store.Conflict("تغيّر المصدر. حدّث المكتبة وراجع النطاق أولًا.")
    return LectureDocument.model_validate(row["document"])


def content(block: Block):
    parts = [block.text, *block.items, block.problem, block.givens]
    if block.figure:
        parts.append(block.figure.caption or block.title or "راجع الرسم الأصلي")
    if block.headers:
        parts.extend(" | ".join(row) for row in [block.headers, *block.rows])
    return "\n".join(filter(None, parts))


def normalize(text):
    return re.sub(r"[\u064b-\u065f\u0670ـ]", "", text).translate(str.maketrans("أإآ", "ااا")).casefold()


def library(query):
    needle = normalize(query.strip())
    rows = store.all_rows("""SELECT l.id,l.course_id,l.updated,l.revision,l.doc,c.name AS course
                             FROM lectures l JOIN courses c ON l.course_id=c.id ORDER BY l.updated DESC""")
    approved={r["lecture_id"]:r["export_id"] for r in store.all_rows(
        "SELECT a.lecture_id,a.export_id FROM lecture_approvals a JOIN lectures l ON a.lecture_id=l.id AND a.revision=l.revision AND a.theme=l.theme")}
    for row in rows:
        row["approval"]=approved.get(row["id"])
        doc = LectureDocument.model_validate_json(row.pop("doc"))
        blocks = [b for section in doc.sections for b in section.blocks]
        fields = [s.title for s in doc.sections]
        texts = [" ".join([b.title,content(b),b.latex,*b.steps,b.result]).strip() for b in blocks]
        excerpt = next((v for v in texts + fields if v and needle in normalize(v)), "")
        if needle and not excerpt and needle not in normalize(" ".join([row["course"],doc.title,doc.number,doc.doctor])):
            continue
        excerpt = excerpt or next(iter(texts), "")
        start = max(0,normalize(excerpt).find(needle)-40)
        yield dict(row, title=doc.title, number=doc.number, excerpt=excerpt[start:start+160],
                   count=len(blocks), sections=len(doc.sections), done=sum(s.complete for s in doc.sections),
                   pending=sum(bool(b.issue and not b.issue_resolved) for b in blocks),
                   unreferenced=sum(not b.refs for b in blocks))


@dataclass
class Segment:
    note: dict
    pinned: bool


def collect(selection):
    segments = []
    lectures = []
    if len(set(s.lecture_id for s in selection.sources)) != len(selection.sources):
        raise ValueError("اختر كل محاضرة مرة واحدة.")
    for src in selection.sources:
        doc = at_revision(src.lecture_id, src.revision)
        selected = set(src.block_ids or [])
        found = set()
        lectures.append(dict(id=src.lecture_id, title=doc.title, number=doc.number, revision=src.revision))
        for section in doc.sections:
            if src.section_id is not None and section.id != src.section_id:
                continue
            for b in section.blocks:
                if selected and b.id not in selected:
                    continue
                found.add(b.id)
                text = content(b)
                pinned = (b.kind in {"code","list","rule","definition","equation","warning","table","figure"}
                          or b.kind=="exercise"
                          or bool(TECHNICAL.search(text)) or bool(b.issue and not b.issue_resolved))
                units = [text]
                if not pinned and b.kind in {"note","explanation","example"}:
                    units = re.split(r"(?<=[.!؟?])\s+|\n{2,}", text.strip())
                # Keep exact statements and their order. Repeated prose inside one block
                # does not need another candidate, citation or model token.
                for unit in dict.fromkeys(units):
                    if not unit.strip() and not (b.latex or b.title):
                        continue
                    note = dict(lid=src.lecture_id, sid=section.id, bid=b.id, section=section.title,
                                kind=b.kind, title=b.title, text=unit, latex=b.latex,
                                answer="\n".join(filter(None,[*b.steps,b.result])),
                                issue=b.issue if not b.issue_resolved else "")
                    if b.kind=="table":
                        note["table"] = {"headers":b.headers, "rows":b.rows}
                        note["text"] = b.text
                    segments.append(Segment(note,pinned))
        if not any(seg.note["lid"]==src.lecture_id for seg in segments) or selected - found:
            raise ValueError("لا توجد عناصر في النطاق أو تغير أحد المعرّفات.")
    return lectures, segments


def assemble(selection: Selection, segments: list[Segment], agent: Agent | None):
    candidates = [s.note for s in segments if not s.pinned]
    lids = {s["lid"] for s in candidates}
    budget = max(len(lids), math.ceil(len(candidates)*LEVELS[selection.level]))
    picks = []
    used_model = False
    if budget < len(candidates) and agent:
        # Send only the optional text, no database IDs, citations, files or private comments.
        groups = {src.lecture_id:i for i,src in enumerate(selection.sources)}
        data = [[i,groups[n["lid"]],n["section"],n["kind"],n["title"],n["text"]]
                for i,n in enumerate(candidates)]
        result = gemini.invoke(agent, Request(SUMMARY, {
            "purpose":selection.purpose, "budget":budget, "candidates":data,
        }, PICKS))
        picks = result.get("picks")
        if (set(result)!={"picks"} or not isinstance(picks,list) or not 0<len(picks)<=budget
                or any(type(i) is not int or not 0<=i<len(candidates) for i in picks)
                or len(set(picks))!=len(picks)
                or {candidates[i]["lid"] for i in picks} != lids):
            raise ValueError("اختيار المزوّد غير مطابق للنطاق. لم يُحفظ الملخص.")
        used_model = True
    else:
        # Round-robin across lectures, prioritizing the first statement of each block.
        groups = {}
        occurrences = {}
        for i,n in enumerate(candidates):
            identity = (n["lid"], n["bid"])
            previous = occurrences.get(identity,0)
            occurrences[identity] = previous+1
            groups.setdefault(n["lid"],[]).append((previous,i))
        picks = sorted((rank,i) for group in groups.values() for rank,(_,i) in enumerate(sorted(group)))
        picks = [i for _,i in picks[:budget]]
    chosen = set(picks)
    notes = {}
    index = 0
    for segment in segments:
        if not segment.pinned:
            index += 1
            if index-1 not in chosen:
                continue
        n = segment.note
        key = (n["lid"], n["bid"])
        if key in notes:
            notes[key]["text"] += "\n" + n["text"]
        else:
            notes[key] = n.copy()
    return list(notes.values()), used_model


def key_for(selection, segments):
    config = selection.model_dump(exclude={"consent","regenerate"})
    model = gemini.model() if selection.engine=="gemini" else "local"
    payload = [SUMMARY,LEVELS,model,config,[(s.pinned,s.note) for s in segments]]
    return sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def revise(block: Block, action: str, agent: Agent, preferences="") -> str:
    if not block.text.strip() or block.verbatim or block.kind=="code":
        raise ValueError("التدقيق متاح للنصوص غير الحرفية فقط.")
    result = gemini.invoke(agent, Request(REVISE, {"action":action,"text":block.text,"preferences":preferences}, TEXT))
    text = result.get("text")
    if set(result)!={"text"} or not isinstance(text,str) or not text.strip() or len(text)>len(block.text)*3+300:
        raise ValueError("لم ينتج المزوّد نصًا صالحًا.")
    protected = (
        r"\\\([\s\S]*?\\\)|\\\[[\s\S]*?\\\]|\$\$[\s\S]*?\$\$|\$[^$]+\$"
        r"|[+−-]?\d+(?:[.,٫]\d+)?(?:\s*(?:[a-zA-Z%°Ωµμ]+|[ء-ي]+))?"
        r"|[A-Za-zα-ωΑ-Ω]+|[=<>≤≥±≠\\$^*/+−-]"
    )
    if (re.findall(protected,text)!=re.findall(protected,block.text)
            and (TECHNICAL.search(block.text) or TECHNICAL.search(text))):
        raise ValueError("غيّر الاقتراح قيمًا أو معادلات محمية. لم يُطبّق.")
    return text
