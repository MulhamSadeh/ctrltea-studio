"""Inject local callables or explicitly configured adapters. No remote defaults."""
from __future__ import annotations

import copy
from dataclasses import dataclass
import json
import re
import unicodedata
from pathlib import Path
import runpy
import subprocess
from typing import Callable, Literal

from . import editorial
from .author_validation import AuthoringValidationError, error_item, result_schema, validate_result
from .models import Block
from .runtime import ROOT, find_binary, tool_environment

REVIEWER = ROOT / "tools/academic_quality/vendor/ctrltea-lecture-reviewer"


@dataclass(frozen=True)
class Request:
    system: str
    context: dict
    schema: dict


Agent = Callable[[Request], str]
Renderer = Callable[[Block, str], tuple[Path, Path]]


@dataclass(frozen=True)
class Transcriber:
    recognize: Callable[[bytes], str]
    preprocess: Callable[[bytes], bytes] = bytes
    postprocess: Callable[[str], str] = str

    def __call__(self, data: bytes) -> str:
        return self.postprocess(self.recognize(self.preprocess(data)))


def missing_language(stderr):
    if b"Failed loading language" in stderr or b"Error opening data file" in stderr:
        missing=" و".join(label for key,label in ((b"ara","العربية"),(b"eng","الإنجليزية")) if key in stderr)
        raise ValueError("تعذّر تحميل حزمة "+(missing or "اللغة")+" في Tesseract. ثبّت حزم اللغات على Fedora أو اختر قراءة الصور ثم أعد المتعثر فقط.")

def tesseract(png: bytes) -> str:
    try:
        result = subprocess.run(
            [find_binary("tesseract"), "stdin", "stdout", "-l", "ara+eng", "--psm", "3"],
            input=png, env=tool_environment(), capture_output=True, timeout=180, check=True,
        )
    except subprocess.CalledProcessError as exc:
        missing_language(exc.stderr or b"")
        raise ValueError("تعذر استخراج الصفحة. اختر طريقة أخرى أو ارفع تفريغاً خارجياً.") from None
    except (subprocess.SubprocessError, OSError):
        raise ValueError("تحقّق من تثبيت Tesseract أو اختر طريقة أخرى. بقي الملف الأصلي محفوظاً.") from None
    missing_language(result.stderr)
    return result.stdout.decode("utf-8").replace("\r\n", "\n")


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("مفتاح مكرر في نتيجة JSON")
        result[key] = value
    return result


def _generate(agent: Agent | None, request: Request) -> dict:
    if agent is None:
        raise ValueError("لم يُضبط مزوّد لهذه المهمة")
    return _decode(agent(copy.deepcopy(request)))


def _decode(raw):
    result = json.loads(raw, object_pairs_hook=_unique_pairs)
    if not isinstance(result, dict):
        raise ValueError("النتيجة المطلوبة كائن JSON واحد")
    json.dumps(result, allow_nan=False)
    return result


def fenced_json(raw):
    """Offer explicit extraction only for one complete, unambiguous object."""
    if not isinstance(raw, str) or raw.count("```") != 2:
        return None
    match = re.fullmatch(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n[ \t]*```", raw.strip(), re.I | re.S)
    if match:
        try:
            json.dumps(_decode(match[1]), ensure_ascii=False).encode()
        except (ValueError, RecursionError):
            return None
        return match[1]
    return None


_INVISIBLE = str.maketrans("", "", "\u200b\u200c\u200d\u200e\u200f\ufeff")


def quote_matches(quote, page, verbatim=False):
    if not quote.strip():
        return False
    if verbatim:
        return quote in page
    # A PDF nonbreaking space can represent a word boundary or an
    # extraction artifact inside a word. Never fold ordinary spaces away.
    def normalized(text, nbsp):
        text = text.translate(_INVISIBLE).replace("\u00a0", nbsp)
        return " ".join(unicodedata.normalize("NFC", text).split())

    if not quote.translate(_INVISIBLE).strip():
        return False
    if quote in page:
        return True
    for nbsp in (" ", ""):
        needle = normalized(quote, nbsp)
        if needle and needle in normalized(page, nbsp):
            return True
    return False


def validate_candidate(raw, manifest, pages, target=None):
    """Run the same author-only checks on a provider response or a local edit."""
    try:
        try:
            if isinstance(raw, str) and not raw.strip():
                raise AuthoringValidationError([error_item([], "الرد فارغ. أدخل نتيجة كاملة.", "json.empty")])
            if fenced_json(raw) is not None:
                raise AuthoringValidationError([error_item([], "النتيجة داخل سياج Markdown. استخرج JSON ثم أعد الفحص.", "json.fenced")])
            result = _decode(raw)
            # Reject lone surrogates before returning data to SQLite or the browser.
            json.dumps(result, ensure_ascii=False).encode()
        except AuthoringValidationError:
            raise
        except (ValueError, TypeError, RecursionError):
            raise AuthoringValidationError([error_item(
                [], "يجب أن تكون النتيجة كائن JSON صالحًا دون مفاتيح مكررة.", "json.invalid"
            )]) from None
        sections = validate_result(result, result_schema(manifest["run_id"]), manifest, target=target)
        page_entries = {
            x["source_id"]: {p["page"]: p for p in x["pages"]}
            for x in manifest.get("sources", [])
        }
        errors = []
        for si, section in enumerate(sections):
            for bi, block in enumerate(section.blocks):
                base = ["sections", si, "blocks", bi, "refs"]
                ids = dict(section_id=section.id, block_id=block.id)
                if block.origin != "clarification" and not block.refs:
                    errors.append(error_item(base, "العنصر يحتاج مرجعًا معتمدًا", "source.required", **ids))
                for ri, ref in enumerate(block.refs):
                    entry = page_entries.get(ref.source_id, {}).get(ref.page, {})
                    is_visual_only = (
                        entry.get("status") in ("visual", "extraction_failed")
                        and entry.get("file", True) is None
                    )
                    if is_visual_only and not block.verbatim and not ref.quote.strip():
                        continue
                    page = pages.get(ref.source_id, {}).get(str(ref.page), "")
                    if not quote_matches(ref.quote, page, block.verbatim):
                        errors.append(error_item(base + [ri, "quote"], "المقتطف لا يطابق صفحة المصدر", "source.quote", **ids))
        if errors:
            raise AuthoringValidationError(errors)
        return result
    except AuthoringValidationError as exc:
        exc.candidate = raw
        raise


def author_request(manifest, context, target=None, instructions=None):
    return Request(instructions or editorial.author_rules(), dict(context, manifest=manifest, target=target),
                   result_schema(manifest["run_id"]))


@dataclass(frozen=True)
class Providers:
    ocr: Transcriber = Transcriber(tesseract)
    asr: Transcriber | None = None
    author: Agent | None = None
    final_check: Agent | None = None
    renderer: Renderer | None = None

    def transcribe(self, kind: Literal["ocr", "asr"], data: bytes) -> str:
        engine = {"ocr": self.ocr, "asr": self.asr}.get(kind)
        if engine is None:
            raise ValueError("لم يُضبط مزوّد للتفريغ المطلوب")
        return engine(data)

    def svg(self, block: Block, theme: str) -> tuple[Path, Path]:
        from .figures import render
        return (self.renderer or render)(block, theme)

    def propose(self, manifest: dict, context: dict, *, target=None, instructions=None) -> dict:
        """Return a proposal only. The caller still previews it against the saved run."""
        if self.author is None:
            raise ValueError("لم يُضبط مزوّد لهذه المهمة")
        # A caller's additional directions must not replace the academic rules.
        if instructions:
            instructions = editorial.author_rules() + "\n\nتوجيهات إضافية ضمن القواعد السابقة\n" + instructions
        request = author_request(manifest, context, target, instructions)
        raw = self.author(copy.deepcopy(request))
        return validate_candidate(raw, manifest, context.get("pages", {}), target)

    def review(self, context: dict, snapshot_sha256: str) -> dict:
        """Validate a separate AQ-05 assessment. Only bundled code runs locally."""
        refs = REVIEWER / "references"
        schema = json.loads((refs / "report.schema.json").read_text(encoding="utf-8"))
        system = (refs / "review-prompt.md").read_text(encoding="utf-8")
        # Apply the studio editorial checks without changing the independent
        # reviewer's report format or the vendored scoring procedure.
        system += "\n\n" + editorial.prompt("review").partition("\n\n")[2]
        data = dict(context, snapshot_sha256=snapshot_sha256)
        report = _generate(self.final_check, Request(system, data, schema))
        if report.get("human_events") != []:
            raise ValueError("لا يحق للنموذج تسجيل قرار بشري")
        validator = runpy.run_path(str(REVIEWER / "scripts/review_record.py"))
        if isinstance(report.get("assessment"), dict):
            report["assessment_sha256"] = validator["digest"](report["assessment"])
        validator["validate"](report)
        if not snapshot_sha256 or report["assessment"]["document"]["sha256"] != snapshot_sha256:
            raise ValueError("التقرير لا يخص النسخة المطلوبة")
        return report


# Composition point for production. Applications may pass a different instance
# explicitly to extraction or use an adapter from their own private entry point.
LOCAL = Providers()
