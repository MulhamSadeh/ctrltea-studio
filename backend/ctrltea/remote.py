"""Remote media adapters. Connection checks never submit inference jobs."""

from collections import deque
from contextlib import closing
from pathlib import Path
import os
import re
import tempfile
import threading
import time

import httpx
from . import usage

COHERE_MODEL = "cohere-transcribe-2.0"
COHERE_URL = "https://api.cohere.com/v2/audio/transcriptions"
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/models/"
MAX_WAV = 24_900_000  # leave headroom below Cohere's decimal 25 MB cap
PRINTED = "sahuSridhar/paddleocr-vl-1-6-demo"
SECONDARY = "mudderhugger/PaddleOCR-VL-1.6-Demo"
SPACES = {"printed": PRINTED, "svg": "allenai/VFig-Image2SVG-Demo", "handwritten": ""}
# API name, additional arguments, ordered input components, output slot, type
CONTRACTS = {
    PRINTED: ("/parse_document", (2048,), ["Image", "Slider"], 1, "Code"),
    SECONDARY: (
        "/parse_document",
        ("OCR (text)", 1024, 1.1),
        ["Image", "Radio", "Slider", "Slider"],
        1,
        "Textbox",
    ),
    SPACES["svg"]: ("/predict", (), ["Image"], 0, "Code"),
}


def secret(name):
    return os.environ.get(name, "").strip()


def bearer(name):
    return {"Authorization": "Bearer " + secret(name)} if secret(name) else {}


def failure(code):
    if code in (401, 403, 498):
        return "تحقّق من المفتاح وصلاحيات الحساب."
    if code == 429:
        return "نفدت الحصة أو تجاوزت حدّ الطلبات. انتظر أو راجع حسابك."
    if code in (400, 413, 415, 422):
        return "تحقّق من صيغة الملف وحجمه وإعدادات النموذج."
    if code == 404:
        return "لم يُعثر على النموذج أو المساحة المحددة."
    return "الخدمة غير متاحة حالياً. أعد المحاولة لاحقاً."


def service_error(res):
    from .availability import ServiceError

    status = res.status_code
    body = res.content[:20000].lower()
    code = {401: "authentication", 498: "authentication", 403: "permission",
            404: "not_listed", 408: "timeout", 504: "timeout", 429: "rate_limit"}.get(
                status, "temporary" if status >= 500 else "rejected")
    if status == 402 or b"billing" in body:
        code = "billing"
    elif status == 429 and any(x in body for x in (b"quota exhausted", b"insufficient_quota", b"monthly", b"daily")):
        code = "quota"
    message = {"billing": "راجع الفوترة أو تابع يدوياً.", "quota": "نفدت الحصة. راجع موعد التجديد.",
               "rate_limit": "بلغت حد الطلبات. انتظر قبل الإعادة.",
               "timeout": "انتهت المهلة. تحقّق من الاستخدام قبل الإعادة."}.get(code, failure(status))
    return ServiceError(code, f"HTTP {status} · {message}")


def metadata(url, headers, config, method="GET"):
    from .availability import ServiceError
    with usage.call(config["provider"], config["model"], config["task"], "probe") as item:
        try:
            res = httpx.request(method, url, headers=headers, timeout=15, follow_redirects=False)
            item.response(res)
            if not res.is_success:
                raise service_error(res)
            obj = res.json()
            item.tokens(obj)
            if not isinstance(obj, dict):
                raise TypeError
            if config["provider"] == "Cohere" and obj.get("valid") is not True:
                raise ServiceError("authentication", "مفتاح Cohere غير صالح. راجع الإعدادات.")
            return obj
        except ServiceError:
            raise
        except httpx.TimeoutException:
            raise ServiceError("timeout", "انتهت مهلة الفحص. راجع الاتصال.") from None
        except httpx.HTTPError:
            raise ServiceError("network", "تعذر الاتصال. راجع الشبكة أو تابع يدوياً.") from None
        except (TypeError, ValueError):
            raise ServiceError("malformed", "تعذّر قراءة بيانات الخدمة. راجع الإعدادات.") from None


def contract(space):
    return CONTRACTS.get(space, ("/predict", (), ["Image"], 0, "text"))


def inspect_space(config):
    space = config["space"]
    info = metadata("https://huggingface.co/api/spaces/" + space, bearer("HF_TOKEN"), config)
    host = info.get("host", "")
    if (
        info.get("id") != space
        or info.get("sdk") != "gradio"
        or not isinstance(host, str)
        or not re.fullmatch(r"https://[a-z0-9-]+\.hf\.space", host)
    ):
        raise ValueError("العنوان أو نوع المساحة غير متوافق مع Gradio.")
    if (
        not isinstance(info.get("models"), list)
        or config["model"] not in info["models"]
    ):
        raise ValueError("لا تعلن المساحة عن النموذج المطلوب. لم تُرسل الصورة.")
    if (
        not isinstance(info.get("runtime"), dict)
        or info["runtime"].get("stage") != "RUNNING"
    ):
        raise ValueError("المساحة متوقفة أو قيد التشغيل. راجع حالتها ثم أعد الفحص.")
    headers = (
        {"X-HF-Authorization": "Bearer " + secret("HF_TOKEN")}
        if secret("HF_TOKEN")
        else {}
    )
    schema = metadata(host + "/gradio_api/info", headers, config)
    _, _, inputs, index, kind = contract(space)
    try:
        api = schema["named_endpoints"][config["api_name"]]
        components = [p["component"] for p in api["parameters"]]
        outputs = [o["component"] for o in api["returns"]]
        if (
            components != inputs
            or (
                kind == "text"
                and (
                    len(outputs) != 1
                    or outputs[0] not in ("Textbox", "Markdown", "Code")
                )
            )
            or (kind != "text" and outputs[index] != kind)
        ):
            raise TypeError
    except (TypeError, KeyError, IndexError):
        raise ValueError(
            "تغيّرت واجهة المساحة أو لا تطابق إعدادات الإدخال والإخراج. لم تُرسل الصورة."
        ) from None
    return host


def probe(config):
    if config["provider"] == "Gemini":
        info = metadata(
            GEMINI_BASE + config["model"], {"x-goog-api-key": secret("GEMINI_API_KEY")}, config
        )
        if info.get("name") != "models/" + config["model"] or "generateContent" not in (
            info.get("supportedGenerationMethods") or []
        ):
            raise ValueError("النموذج غير متاح للتوليد بهذا الحساب.")
        return "تم التحقق من بيانات النموذج"
    if config["provider"] == "Cohere":
        if (
            metadata(
                "https://api.cohere.com/v1/check-api-key",
                bearer("COHERE_API_KEY"), config,
                "POST",
            ).get("valid")
            is not True
        ):
            raise ValueError("مفتاح Cohere غير صالح.")
        return "قبلت الخدمة المفتاح"
    if config["provider"] == "Hugging Face":
        inspect_space(config)
        return "تطابقت بيانات المساحة وواجهتها"
    raise ValueError("المشغّل محلي.")


def space_result(job, report):
    # Read Gradio's local status updates without issuing another inference.
    from .production import guard
    deadline = time.monotonic() + 240
    previous = ""
    if callable(getattr(job, "status", None)):
        while not job.done():
            guard()
            if time.monotonic() >= deadline:
                raise TimeoutError()
            state = job.status()
            code = state.code.name
            if code == "QUEUE_FULL":
                raise RuntimeError("queue full")
            if code in ("IN_QUEUE", "JOINING_QUEUE"):
                label = "انتظار طابور المساحة"
                if isinstance(state.rank, int) and state.rank >= 0:
                    label += f" · قبلك {state.rank}"
            elif code in ("PROCESSING", "PROGRESS", "ITERATING"):
                label = "المساحة تعالج الصورة"
            else:
                label = "بانتظار ردّ المساحة"
            if label != previous:
                report(label)
                previous = label
            time.sleep(0.65)
    return job.result(timeout=max(0, deadline - time.monotonic()))


def vision(config, data, report=lambda message: None):
    host = inspect_space(config)
    _, args, _, index, _ = contract(config["space"])
    try:
        from gradio_client import Client, handle_file

        class SpaceClient(Client):
            def _get_config(self):
                spec = super()._get_config()
                if spec.get("api_prefix") != "/gradio_api":
                    raise RuntimeError
                return spec

        with tempfile.TemporaryDirectory() as folder, closing(
            SpaceClient(
                host,
                token=secret("HF_TOKEN") or False,
                verbose=False,
                analytics_enabled=False,
                download_files=False,
                httpx_kwargs={"timeout": 180},
            )
        ) as client:
            path = Path(folder) / "page.png"
            path.write_bytes(data)
            from .production import guard

            guard(config)
            with usage.call(config["provider"], config["model"], config["task"]) as item:
                try:
                    job = client.submit(handle_file(str(path)), *args, api_name=config["api_name"])
                    result = space_result(job, report)
                    return vision_result(config, result, index)
                except httpx.HTTPStatusError as exc:
                    item.response(exc.response)
                    raise service_error(exc.response) from None
                except Exception as exc:
                    raise space_error(exc) from None
    except Exception as exc:
        raise space_error(exc) from None


def space_error(exc):
    from .availability import ServiceError
    if isinstance(exc, ServiceError) or type(exc).__name__ == "Stopped":
        return exc
    msg = str(exc).lower()
    if "quota" in msg:
        return ServiceError("quota", "نفدت حصة المساحة. راجع موعد التجديد.")
    if "429" in msg or "rate limit" in msg:
        return ServiceError("rate_limit", "بلغت حد الطلبات. انتظر قبل الإعادة.")
    if "timeout" in msg or isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return ServiceError("timeout", "انتهت مهلة المساحة. راجع الطابور قبل الإعادة.")
    if "queue" in msg:
        return ServiceError("queue", "المساحة مزدحمة. راجع الطابور قبل الإعادة.")
    return ServiceError("temporary", "تعذّر تنفيذ الطلب في المساحة. راجع الصلاحيات أو استخدم الإدخال اليدوي.")


def vision_result(config, result, index):
    from .availability import ServiceError
    try:
        value = result[index] if isinstance(result, (tuple, list)) else result if index == 0 else None
    except IndexError:
        value = None
    if not isinstance(value, str) or not value.strip() or len(value) > 1_000_000:
        raise ServiceError("malformed", "لم تُرجع المساحة نصاً صالحاً.")
    if config["space"] == SECONDARY:
        # This demo prefixes raw OCR with its own status and token counts.
        status, separator, body = value.partition("\n\n")
        if separator and status.startswith("[OCR (text) ·"):
            if "TRUNCATED" in status or not body.strip():
                raise ServiceError("truncated",
                    "بلغت القراءة حدّ المساحة أو لم تُرجع نصاً. جرّب قصّ الصورة."
                )
            value = body
    return {"svg" if config["task"] == "svg" else "text": value.strip()}


_calls = deque()
_lock = threading.Lock()


def throttle(report):
    with _lock:
        while len(_calls) >= 20:
            wait = _calls[0] + 60 - time.monotonic()
            if wait > 0:
                report("انتظار حدّ الطلبات في الدقيقة")
                time.sleep(wait)
            _calls.popleft()
        _calls.append(time.monotonic())


def transcribe_chunk(wav, report):
    if len(wav) > MAX_WAV:
        raise ValueError("المقطع يتجاوز حدّ Cohere.")
    for attempt in range(3):
        from .production import guard

        guard()
        throttle(report)
        guard()
        from .availability import ServiceError
        item = None
        delay = 2**attempt
        try:
            with usage.call("Cohere", COHERE_MODEL, "asr") as item:
                try:
                    obj = send_chunk(wav, item)
                    return obj
                except httpx.TimeoutException:
                    raise ServiceError("timeout", "انتهت مهلة Cohere. راجع الاستخدام قبل الإعادة.") from None
                except httpx.ConnectError:
                    raise ServiceError("network", "تعذّر الاتصال بـ Cohere. راجع الشبكة.") from None
                except httpx.HTTPError:
                    raise ServiceError("interrupted", "انقطع الرد من Cohere. تحقّق من الاستخدام قبل الإعادة.") from None
        except ServiceError as exc:
            if item is None:
                raise
            retry = item.headers.get("retry-after", "")
            if retry.isdecimal() and len(retry) < 8:
                delay = max(delay, int(retry))
            if (exc.code not in ("rate_limit", "temporary", "network")
                    or (exc.code == "rate_limit" and item.status != 429)
                    or attempt == 2 or delay > 60 or (retry and not retry.isdecimal())):
                raise
        report(f"إعادة المحاولة {attempt+1} من 2 بعد {delay} ث")
        time.sleep(delay)


def send_chunk(wav, item):
    from .availability import ServiceError
    response = httpx.post(
        COHERE_URL,
        headers=bearer("COHERE_API_KEY"),
        files={"file": ("chunk.wav", wav, "audio/wav")},
        data={
            "model": COHERE_MODEL,
            "language": "ar",
            "response_format": "verbose_json",
            "timestamp_granularities[]": "word",
        },
        timeout=180,
        follow_redirects=False,
    )
    item.response(response)
    if not response.is_success:
        raise service_error(response)
    try:
        obj = response.json()
        item.tokens(obj)
        if not isinstance(obj["text"], str):
            raise TypeError
        return obj
    except (TypeError, KeyError, ValueError):
        raise ServiceError("malformed", "ردّ التفريغ غير صالح. تابع يدوياً.") from None
