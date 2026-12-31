"""Plan bounded author calls, preserving source coordinates and the result contract."""

import copy
import hashlib
import json
import re

from . import editorial, engines, gemini
from .author_validation import AuthoringValidationError, error_item, result_schema
from .providers import author_request, validate_candidate


# UTF-8 bytes, not token guarantees. Bound the work even on image requests.
CONTENT_LIMIT = 96_000
OUTPUT_LIMIT = 112_000
CONTEXT_RESERVE = 12_000
MAX_IMAGES = 8
PLANNER_VERSION = 2
CONTINUITY = (
    "السياق السابق للربط فقط. لا تكرر الأقسام أو الخطوات. حافظ على الرموز والمعطيات "
    "وتابع المسائل المفتوحة من آخر خطوة. لا تستبق نتيجة فرع لم تكتمل خطواته. "
    "اربط كل إضافة بما سبقها من مقدمات واحتفظ بمراجع الصفحات الأصلية."
)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


def settings(cfg):
    return dict(provider=cfg["provider"], model=cfg["model"], endpoint=cfg["endpoint"],
                runner=digest(engines.runner("author")), version=PLANNER_VERSION,
                prompt=digest([editorial.author_rules(), CONTINUITY]),
                schema=digest(result_schema("RUN")), limits=[CONTENT_LIMIT, OUTPUT_LIMIT,
                CONTEXT_RESERVE, MAX_IMAGES, gemini.author_limit(False), gemini.author_limit(True)])


def measure(request, cfg):
    if cfg["provider"] == "runner":
        return len(engines.runner_bytes("author", vars(request), cfg["model"]))
    return len(gemini.serialize(request, "author"))


def continuation(results):
    """Forward complete unfinished exercises, never a clipped statement or solution."""
    sections = [s for result in results for s in result["sections"]]
    blocks = [b for section in sections for b in section["blocks"]]
    opened = [b for b in blocks if b["kind"] == "exercise" and not b.get("result", "").strip()]
    tail = [b for b in blocks[-2:] if b not in opened]
    # Preserve the last section's definitions and equations even when the
    # preceding two blocks are commentary rather than the governing relation.
    relations = [b for b in sections[-1]["blocks"] if b["kind"] in ("definition", "equation", "rule")
                 and b not in tail] if sections else []
    return dict(prior_sections=[s["title"] for s in sections], relations=relations,
                unfinished_exercises=opened, previous_blocks=tail)


def paragraphs(text):
    # Keep separators inside the range so the slices reconstruct the exact page.
    start = 0
    last = len(text.rstrip())
    for boundary in re.finditer(r"(?:\r?\n[ \t]*){2,}", text):
        if text[start:boundary.end()].strip() and boundary.end() < last:
            yield start, boundary.end()
            start = boundary.end()
    yield start, len(text)


def too_large():
    return ValueError("تعذّر تقسيم النطاق بأمان. قلّل حجم القسم أو الصور أو افصل الفقرات دون قطع المسألة. لم يُرسل الجزء.")


class Plan:
    def __init__(self, manifest, context, target, cfg, options, image_loader=None):
        self.manifest, self.context, self.target = manifest, context, target
        self.run = manifest["run_id"]
        self.cfg = cfg
        self.fresh = manifest["tasks"][0]["section_id"] == "new"
        self.rules = editorial.author_rules()
        self.images = {}
        pages = []
        ordered = []
        page_keys = {}
        for src in manifest["sources"]:
            sid = src["source_id"]
            for page in src["pages"]:
                n = str(page["page"])
                text = context["pages"].get(sid, {}).get(n, "")
                if image_loader:
                    images = image_loader({sid: {n: text}})
                    if images:
                        self.images[sid, n] = images[0]
                if not text.strip() and (sid, n) not in self.images:
                    continue
                pages.append([sid, n, 0, len(text)])
                ordered.append([sid, n, digest(text), digest(context["raw"].get(sid, {}).get(n)),
                                digest(self.images.get((sid, n)))])
                page_keys[sid, n] = digest(ordered[-1])
        if not pages:
            raise ValueError("لا توجد نصوص أو صفحات مرئية متاحة للتأليف.")
        self.options = options
        self.identity = settings(cfg)
        self.parts = []
        tasks = manifest["tasks"]
        historical = {src["source_id"] for src in manifest["sources"] if src.get("role") == "previous"}
        current = [span for span in pages if span[0] not in historical]
        if not current:
            raise ValueError("لا يمكن التأليف من مراجع سابقة وحدها. أضف مصدرًا للمحاضرة الحالية.")
        if self.fresh:
            self._pack(current, lambda units: (tasks, units))
            self._attach_history([span for span in pages if span[0] in historical])
        else:
            # Existing targets need the full evidence set. Never partition it
            # arbitrarily among unrelated sections or duplicate a requested ID.
            self._pack(tasks, lambda units: (units, pages))
        self.keys = []
        self.sizes = []
        for index in range(len(self.parts)):
            request, amounts = self.request(index, [], planning=True)
            ctx = request.context
            base = dict(ctx, manifest=dict(ctx["manifest"], run_id="RUN"))
            inputs = [page_keys[sid, n] for sid, n, _, _ in self.parts[index][1]]
            self.keys.append(digest([self.identity, options, index, inputs, base]))
            self.sizes.append(amounts)
        self.metadata = dict(settings=self.identity, options=digest(options), pages=ordered,
                             parts=[dict(tasks=[t["section_id"] for t in tasks], spans=spans,
                                         key=key, **amounts)
                                    for (tasks, spans), key, amounts in zip(self.parts, self.keys, self.sizes)])
        self.signature = digest(self.metadata)

    def _attach_history(self, history):
        """Keep all reference pages in order, never as independent writing tasks."""
        if not history:
            return
        # Reserve enough current page groups for the references. If a batch
        # fills up, move a whole current page to anchor the next batch.
        groups = [spans for _, spans in self.parts]
        tasks = self.manifest["tasks"]
        while True:
            mixed = [list(group) for group in groups]
            index = 0
            for ref in history:
                while index < len(mixed) and not self._fits((tasks, mixed[index] + [ref]), index):
                    index += 1
                if index == len(mixed):
                    break
                mixed[index].append(ref)
            else:
                self.parts = [(tasks, spans) for spans in mixed]
                return

            for i in reversed(range(len(groups))):
                if len(groups[i]) > 1:
                    groups.insert(i + 1, [groups[i].pop()])
                    break
            else:
                # A reference-only call would have no current evidence.
                raise too_large()

    def _pack(self, units, make):
        group = []
        for unit in units:
            if self._fits(make(group + [unit])):
                group.append(unit)
                continue
            if group:
                self.parts.append(make(group))
                group = []
            if self._fits(make([unit])):
                group = [unit]
                continue
            if not self.fresh:
                raise too_large()
            sid, n, _, _ = unit
            text = self.context["pages"].get(sid, {}).get(n, "")
            if not text.strip():
                raise too_large()
            # Search for a maximal whole-paragraph range. Avoid serializing a
            # growing page once per paragraph on long transcriptions.
            ends = [end for _, end in paragraphs(text)]
            first = start = 0
            while first < len(ends):
                low, high = first, len(ends)
                while low < high:
                    mid = (low + high) // 2
                    if self._fits(make([[sid, n, start, ends[mid]]])):
                        low = mid + 1
                    else:
                        high = mid
                if low == first:
                    raise too_large()
                end = ends[low - 1]
                group = [[sid, n, start, end]]
                if low < len(ends):
                    self.parts.append(make(group))
                    group = []
                first, start = low, end
        if group:
            self.parts.append(make(group))

    def _fits(self, spec, index=None):
        try:
            self._build(spec, len(self.parts) if index is None else index, 999999, {}, planning=True)
            return True
        except BudgetExceeded:
            return False

    def request(self, index, previous, planning=False):
        carry = continuation(previous) if previous else {}
        try:
            return self._build(self.parts[index], index, len(self.parts), carry, planning)
        except BudgetExceeded:
            raise too_large() from None

    def _build(self, spec, index, total, carry, planning):
        tasks, spans = spec
        pages, raw, images, ranges = {}, {}, [], {}
        for sid, n, a, b in spans:
            pages.setdefault(sid, {})[n] = self.context["pages"].get(sid, {}).get(n, "")[a:b]
            ranges[sid, n] = (a, b)
            if n in self.context["raw"].get(sid, {}):
                # Corrected page offsets cannot be applied to different raw text.
                raw.setdefault(sid, {})[n] = self.context["raw"][sid][n]
            if (sid, n) in self.images:
                images.append(self.images[sid, n])
        if len(images) > MAX_IMAGES:
            raise BudgetExceeded
        sources = []
        for src in self.manifest["sources"]:
            sid = src["source_id"]
            if sid in pages:
                scoped = []
                for p in src["pages"]:
                    n = str(p["page"])
                    if n in pages[sid]:
                        start, end = ranges[sid, n]
                        scoped.append(dict(p, start=start, end=end))
                sources.append(dict(src, pages=scoped))
        manifest = dict(self.manifest, tasks=tasks, sources=sources)
        frame = dict(self.context, pages=pages, raw=raw)
        if not self.fresh:
            ids = {t["section_id"] for t in tasks}
            current = self.context["current"]
            frame["current"] = dict(current, sections=[s for s in current["sections"] if s["id"] in ids])
            if "selected_blocks" in frame:
                frame["selected_blocks"] = {k: v for k, v in frame["selected_blocks"].items() if k in ids}
        if total > 1:
            frame["part"] = dict(index=index + 1, total=total, **carry)
        if images:
            frame["_images"] = images
        rules = self.rules + ("\n" + CONTINUITY if total > 1 else "")
        req = author_request(manifest, frame, self.target, rules)
        # Leave room for preceding results during planning. Recompute the exact
        # body with actual carry-over before dispatch. Never trim to make it fit.
        reserve = CONTEXT_RESERVE if planning and index else 0
        current_bytes = size(frame["current"])
        content = size([pages, raw, carry, frame["preferences"], frame["style"], frame.get("approved_references", {})]) + current_bytes
        estimate = 4096 + 2 * size(pages) + current_bytes + 2048 * len(images)
        if content + reserve > CONTENT_LIMIT or estimate > OUTPUT_LIMIT:
            raise BudgetExceeded
        wire = measure(req, self.cfg)
        if wire + 2 * reserve > gemini.author_limit(images):
            raise BudgetExceeded
        return req, dict(request_bytes=wire, content_bytes=content, estimated_output=estimate)

    def validate(self, request, raw):
        ctx = request.context
        result = validate_candidate(raw, ctx["manifest"], ctx["pages"], self.target)
        if not self.fresh and not self.target:
            expected = [t["section_id"] for t in ctx["manifest"]["tasks"]]
            actual = [s["id"] for s in result["sections"]]
            if actual != expected:
                raise scope_error("أعد جميع الأقسام المطلوبة حسب ترتيبها.")
            previous = {s["id"]: s for s in ctx["current"]["sections"]}
            for section in result["sections"]:
                sid = section["id"]
                old = [b["id"] for b in previous[sid]["blocks"]]
                ids = [b["id"] for b in section["blocks"]]
                if "selected_blocks" in ctx:
                    if ids != ctx["selected_blocks"][sid]:
                        raise scope_error("أعد العناصر المحددة بالترتيب نفسه.")
                    kinds = {b["id"]: b["kind"] for b in previous[sid]["blocks"]}
                    if any(kinds[b["id"]] != b["kind"] for b in section["blocks"]):
                        raise scope_error("تغيّر نوع العنصر المطلوب.")
                elif [bid for bid in ids if bid in old] != old:
                    raise scope_error("تغيّر ترتيب العناصر أو حُذف عنصر موجود.")
        return result

    def merge(self, results):
        if len(results) != len(self.parts):
            raise scope_error("التأليف غير مكتمل.")
        sections = []
        for i, result in enumerate(results, 1):
            for j, section in enumerate(copy.deepcopy(result["sections"]), 1):
                if self.fresh and len(results) > 1:
                    section["id"] = f"s{self.run[:10]}_{i}_{j}"
                    for k, block in enumerate(section["blocks"], 1):
                        block["id"] = f"b{self.run[:10]}_{i}_{j}_{k}"
                sections.append(section)
        # Recheck exact quotes against effective full pages, with the original
        # 1-based page numbers, after checking every part against its own slices.
        merged = dict(run_id=self.run, sections=sections)
        return validate_candidate(json.dumps(merged), self.manifest, self.context["pages"], self.target)


class BudgetExceeded(Exception):
    pass


def scope_error(message):
    return AuthoringValidationError([error_item(["sections"], message, "author.scope")])
