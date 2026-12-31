"""Small generateContent adapter for explicitly requested operations only."""

import json
import os
import re
from urllib import error, request

from . import availability, usage as ledger
from .remote import GEMINI_BASE
from .providers import Agent, Request, _generate, _decode, fenced_json


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


transport = request.build_opener(NoRedirect())


TASKS = ("author", "review", "style", "revise", "summary", "clean")
DEFAULTS = {
    k: ("gemini-3.5-flash-lite" if k in ("summary", "clean") else "gemini-3.8-flash")
    for k in TASKS
}


MEDIA = ("gemini_ocr", "gemini_audio")
DEFAULTS.update(gemini_audio=availability.LITE, gemini_ocr=availability.FLASH)


def model(name="summary"):
    return (
        availability.models.get(name)
        or os.getenv(
            "CTRLTEA_" + name.upper() + "_MODEL",
            os.getenv("CTRLTEA_GEMINI_MODEL") or DEFAULTS[name],
        ).strip()
    )


def configured(name="summary"):
    return bool(
        os.getenv("CTRLTEA_" + name.upper() + "_ENABLED", "1") == "1"
        and os.environ.get("GEMINI_API_KEY", "").strip()
        and re.fullmatch(r"[a-zA-Z0-9._-]+", model(name))
    )


def author_limit(images):
    # Leave ten per cent of the provider's transport envelope unused.
    return 14_400_000 if images else 1_350_000


def serialize(task: Request, name: str) -> bytes:
    context = dict(task.context)
    images = context.pop("_images", [])
    body = {
        "systemInstruction": {"parts": [{"text": task.system}]},
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "text": json.dumps(
                            context, ensure_ascii=False, separators=(",", ":")
                        )
                    }
                ],
            }
        ],
        "generationConfig": {
            "responseFormat": {
                "text": {"mimeType": "APPLICATION_JSON", "schema": task.schema}
            }
        },
    }
    # Complex unions in the lecture contract exceed the service schema subset.
    # Supply the exact contract in context, require JSON, then validate locally.
    if name == "author":
        body["generationConfig"]["responseFormat"]["text"].pop("schema")
        body["contents"][0]["parts"].append(
            {"text": json.dumps(task.schema, ensure_ascii=False)}
        )
    for image in images:
        body["contents"][0]["parts"].extend(
            [
                {
                    "text": json.dumps(
                        {"source_id": image["source_id"], "page": image["page"]}
                    )
                },
                {
                    "inlineData": {
                        "mimeType": image.get("mime", "image/png"),
                        "data": image["png"],
                    }
                },
            ]
        )
    return json.dumps(body, ensure_ascii=False).encode()


def generate(task: Request, name="summary", usage=None) -> str:
    if not configured(name):
        raise ValueError(
            "اضبط GEMINI_API_KEY واسم نموذج صالح على الخادم أو اختر التلخيص المحلي."
        )
    raw = serialize(task, name)
    images = task.context.get("_images")
    limit = author_limit(images) if name == "author" else (16_000_000 if images else 1_500_000)
    if len(raw) > limit:
        raise ValueError("النطاق كبير لطلب واحد. حدّد محاضرات أو عناصر أقل.")
    selected_model = model(name)
    req = request.Request(
        f"{GEMINI_BASE}{selected_model}:generateContent",
        data=raw,
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": os.environ["GEMINI_API_KEY"].strip(),
        },
    )
    operation = "sample" if task.context == {"sample": "OK"} else name
    with ledger.call("Gemini", selected_model, operation) as item:
        try:
            with transport.open(req, timeout=180) as response:
                item.response(response)
                payload = response.read(1_000_001)
            if len(payload) > 1_000_000:
                raise availability.ServiceError("truncated", "تجاوز الرد حد القراءة. قلّل نطاق الطلب.")
            if not payload.strip():
                raise availability.ServiceError("empty", "وصل رد فارغ. راجع المدخلات أو تابع يدوياً.")
            result = json.loads(payload)
            item.tokens(result)
            meta = result.get("usageMetadata")
            if usage is not None and isinstance(meta, dict):
                for key, count in meta.items():
                    if key.endswith("TokenCount") and ledger.number(count) is not None:
                        usage[key] = usage.get(key, 0) + count
            if (result.get("promptFeedback") or {}).get("blockReason"):
                raise availability.ServiceError("blocked", "حجب المزوّد الطلب. راجع المحتوى أو تابع يدوياً.")
            if not result.get("candidates"):
                raise availability.ServiceError("empty", "لم يُرجع المزوّد أي نتيجة. تابع يدوياً.")
            candidate = result["candidates"][0]
            reason = candidate.get("finishReason")
            if not isinstance(reason, str) or not re.fullmatch("[A-Z_0-9]{1,64}", reason):
                raise ValueError
            item.reason = reason
            if reason not in ("STOP", "MAX_TOKENS"):
                blocked = reason in ("SAFETY", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "RECITATION")
                raise availability.ServiceError("blocked" if blocked else "interrupted",
                    f"أوقف المزوّد التوليد ({reason}). راجع المحتوى أو تابع يدوياً.")
            parts = (candidate.get("content") or {}).get("parts") or []
            text = "".join(p["text"] for p in parts if not p.get("thought"))
            text.encode()
            if reason == "MAX_TOKENS":
                exc = availability.ServiceError("truncated", "توقف الرد عند حد الرموز. أكمل المسودة محلياً أو قلّل النطاق.")
                if name == "author" and text.strip():
                    exc.partial = text
                raise exc
            if not text.strip():
                raise availability.ServiceError("empty", "وصل نص فارغ. راجع المدخلات أو تابع يدوياً.")
            try:
                obj = _decode(text)
                if operation == "sample" and obj != {"answer": "OK"}:
                    raise ValueError
            except (ValueError, RecursionError):
                item.error = "fenced" if fenced_json(text) is not None else "malformed"
                # Authoring must pass the original bytes through CT-01 quarantine.
                if operation != "author":
                    raise availability.ServiceError(item.error, "رد JSON غير صالح. راجع النتيجة أو تابع يدوياً.") from None
            return text
        except error.HTTPError as exc:
            item.response(exc)
            try:
                data = exc.read(20000)
            except OSError:
                data = b""
            finally:
                exc.close()
            raise availability.google_error(exc.code, data) from None
        except (OSError, error.URLError) as exc:
            if isinstance(getattr(exc, "reason", exc), TimeoutError):
                raise availability.ServiceError("timeout", "انتهت مهلة Gemini. تحقق من الاستخدام قبل الإعادة.") from None
            raise availability.ServiceError("network", "تعذر الاتصال بـ Gemini. تحقق من الشبكة أو تابع يدوياً.") from None
        except availability.ServiceError:
            raise
        except (IndexError, KeyError, TypeError, AttributeError, ValueError, RecursionError):
            raise availability.ServiceError("malformed", "بنية رد Gemini غير صالحة. راجع النموذج أو تابع يدوياً.") from None


def invoke(agent: Agent, task: Request) -> dict:
    try:
        return _generate(agent, task)
    except (json.JSONDecodeError, TypeError):
        raise ValueError(
            "لم يُرجع المزوّد JSON صالحًا. لم تُطبّق أي تغييرات."
        ) from None
