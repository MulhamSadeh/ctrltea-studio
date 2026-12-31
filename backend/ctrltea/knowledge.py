"""Incremental, extractive index. A group is a search hint, never a proof."""
import hashlib
import json
import re
import unicodedata

from . import store
from .reference_retrieval import classify_purpose, extract_concepts

TAGS = {
    "condition": r"بشرط|إذا|عندما|شرط|[<>≤≥]|\b(if|when|provided)\b",
    "exception": r"إلا|باستثناء|ما عدا|\b(except|unless)\b",
    "solution": r"طريقة الحل|الحل|\b(solution|method|approach)\b",
    "exam": r"امتحان|اختبار|\bexam\b",
    "definition": r"تعريف|\bdefinition\b",
    "derivation": r"اشتقاق|برهان|\bderivation\b",
    "exercise": r"مسألة|تمرين|\bproblem\b",
    "law": r"قانون|\blaw\b",
}


def key(value):
    return hashlib.sha256(value.encode()).hexdigest()[:24]


def describe(p):
    text = p["text"]
    # Preserve case, signs, numbers and word order for identity. Group related
    # vocabulary separately, including different hypotheses within one topic.
    exact = " ".join(unicodedata.normalize("NFC", text).split())
    purpose = classify_purpose(text,[p])
    tags = sorted({purpose, *(k for k,v in TAGS.items() if re.search(v,text,re.I))})
    tokens, math = extract_concepts(text)
    topic = re.split(r"\b(?:if|when|unless|except)\b|إذا|بشرط|باستثناء",text,maxsplit=1,flags=re.I)[0]
    terms = extract_concepts(topic)[0] - {"definition","تعريف","law","قانون","defined","يعرف"}
    return dict(id=key(exact), group=key(" ".join(sorted(terms)) or exact),
                terms=sorted(tokens), notation=sorted(math), types=tags,
                abstract=text[:220], locator={k:p[k] for k in ("section","paragraph","page")})


def index(cid,lid,revision):
    args = (cid,lid,revision)
    where = " WHERE course_id=? AND lecture_id=? AND revision=? AND active=1"
    row = store.one("SELECT passages,extraction FROM final_lectures"+where,args)
    state, ideas = "failed", []
    if row["extraction"]=="ready":
        try:
            ideas = [describe(p) for p in json.loads(row["passages"])]
            state = "ready" if ideas else "failed"
        except (ValueError,TypeError,KeyError):
            state = "failed"
    with store.connect() as db:
        db.execute("UPDATE final_lectures SET ideas=?,index_state=?"+where,
                   (json.dumps(ideas,ensure_ascii=False),state,*args))


def summary(cid, before=None, exclude=None):
    store.one("SELECT id FROM courses WHERE id=?", (cid,))
    ideas, gaps = {}, []
    for row in store.all_rows("""SELECT lecture_id,position,revision,index_state,ideas FROM final_lectures
            WHERE course_id=? AND active=1 ORDER BY position""",(cid,)):
        if row["lecture_id"]==exclude or (before is not None and row["position"]>=before):
            continue
        entries = json.loads(row.pop("ideas"))
        if row["index_state"]!="ready":
            gaps.append(row)
            continue
        for item in entries:
            locator = item.pop("locator")
            idea = ideas.setdefault(item["id"],dict(item,evidence=[]))
            idea["evidence"].append(dict(row,**locator))
    return dict(course_id=cid,ideas=list(ideas.values()),gaps=gaps,complete=not gaps)
