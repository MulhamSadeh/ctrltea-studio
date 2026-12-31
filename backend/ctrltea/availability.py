"""Public status vocabulary. Never surface transport bodies or credentials."""

import json, re
import httpx
from . import remote

FLASH = "gemini-3.8-flash"
LITE = "gemini-3.5-flash-lite"
models = {}
checks = {}


class ServiceError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def google_error(status, raw=b""):
    # Match the structured Google RPC error only. Don't return any server text.
    body = raw.decode("utf-8", "ignore").lower()
    if "api_key_invalid" in body or status == 401 or "api key expired" in body:
        return ServiceError(
            "authentication",
            "لم تقبل Google المفتاح. راجع صلاحيته وقيوده ثم أعد التشغيل.",
        )
    if "billing" in body or status == 402:
        return ServiceError(
            "billing",
            "يتطلب الطلب فوترة في حسابك أو منطقتك. جرّب نموذجاً مجانياً مؤهلاً أو تابع يدوياً.",
        )
    if status in (408, 504):
        return ServiceError("timeout", "انتهت المهلة. تحقّق من الاستخدام قبل إعادة الطلب.")
    if status == 429:
        if ("free_tier" in body or "freetier" in body or "free tier" in body) and any(
            x in body
            for x in ("perday", "per_day", "limit: 0", "daily", "permonth", "per_month")
        ):
            return ServiceError(
                "free_quota",
                "لا توجد حصة مجانية متاحة لهذا النموذج. راجع أهلية حسابك وموعد تجدد الحصة.",
            )
        if any(x in body for x in ("daily", "per_day", "perday", "permonth", "insufficient_quota", "quota exhausted", "limit: 0")):
            return ServiceError("quota", "نفدت الحصة. راجع موعد التجديد أو تابع يدوياً.")
        return ServiceError(
            "rate_limit",
            "بلغت حد طلبات Gemini. انتظر قبل الإعادة أو تابع يدوياً.",
        )
    if status == 403:
        return ServiceError(
            "permission", "رفضت Google الإذن. راجع قيود المفتاح والصلاحيات والمنطقة."
        )
    if status == 404:
        return ServiceError(
            "not_listed",
            "النموذج أو طريقة التوليد غير متاحين لهذا المفتاح. اختر نموذجاً آخر في الإعدادات.",
        )
    if status >= 500 or status == 408:
        return ServiceError(
            "temporary", "تعذّر الوصول إلى Gemini مؤقتاً. أعد المحاولة لاحقاً."
        )
    return ServiceError(
        "rejected",
        f"لم يقبل Gemini الطلب ({status}). راجع حجم المدخلات ودعم النموذج لهذا النوع.",
    )


def check_model(model):
    from . import usage
    with usage.call("Gemini", model, "connection", "probe") as item:
        return _check_model(model, item)


def _check_model(model, item):
    try:
        res = httpx.get(
            remote.GEMINI_BASE + model,
            headers={"x-goog-api-key": remote.secret("GEMINI_API_KEY")},
            timeout=15,
            follow_redirects=False,
        )
        item.response(res)
        if not res.is_success:
            raise google_error(res.status_code, res.content[:20000])
        obj = res.json()
        item.tokens(obj)
        if obj.get("name") != "models/" + model:
            raise google_error(404)
        if "generateContent" not in (obj.get("supportedGenerationMethods") or []):
            raise ServiceError(
                "unsupported", "النموذج مدرج لكنه لا يدعم التوليد بهذه الطريقة."
            )
    except ServiceError:
        raise
    except httpx.TimeoutException:
        raise ServiceError("timeout", "انتهت مهلة الفحص. راجع الاتصال.") from None
    except (ValueError, TypeError, AttributeError):
        raise ServiceError("malformed", "رد فحص النموذج غير صالح. راجع النموذج.") from None
    except httpx.HTTPError:
        raise ServiceError(
            "network", "لم نتمكن من قراءة بيانات النموذج. راجع الاتصال ثم أعد الفحص."
        ) from None
    return "المفتاح مقبول والنموذج مدرج"


def note(cfg, error=None, *, probe="", generated=False):
    key = (cfg["task"], cfg["endpoint"], cfg["model"])
    state = checks.setdefault(key, {})
    if error:
        code = getattr(error, "code", "failed")
        state.update(
            error_code=code,
            last_error=(
                str(error)[:350]
                if isinstance(error, ServiceError)
                else "لم تكتمل العملية. راجع المدخلات أو أعد الفحص."
            ),
        )
        state["access"] = "تعثّر آخر فحص" if probe else "تعذّر إكمال آخر طلب"
        if probe:
            state["connection"] = "تعذّر الفحص"
        elif code in ("temporary", "network"):
            state["connection"] = "اتصال غير مستقر"
        if code in ("not_listed", "unsupported"):
            state["listed"] = code == "unsupported"
        if code in (
            "permission",
            "billing",
            "free_quota",
            "not_listed",
            "authentication",
            "unsupported",
        ):
            state["access"] = "غير متاح حالياً"
        if code in (
            "billing",
            "free_quota",
            "permission",
            "not_listed",
            "authentication",
            "rate_limit",
            "unsupported",
            "rejected",
        ):
            state["connection"] = "وصل ردّ من الخدمة"
    else:
        state.update(
            error_code="", last_error="", connection=probe or "تم الاتصال أثناء التنفيذ"
        )
        if cfg["provider"] == "Gemini":
            state["listed"] = True
        if probe and state.get("access") != "نجح التوليد":
            state["access"] = "بانتظار تجربة التوليد"
        if generated:
            from .store import now

            state.update(
                access="نجح التوليد", last_success=now(), inference="نجح الاستدلال"
            )


def public(task, endpoint, model):
    return {
        "access": "لم يُتحقّق من التوليد",
        "listed": None,
        "last_success": None,
        "last_error": "",
        "error_code": "",
        **checks.get((task, endpoint, model), {}),
    }


def select(task, model):
    from . import gemini, store

    if task not in gemini.DEFAULTS or (
        model and not re.fullmatch(r"gemini-[a-zA-Z0-9._-]{1,110}", model)
    ):
        raise ValueError("اختر معرّف نموذج Gemini صالحاً.")
    with store.transaction() as db:
        db.execute("INSERT OR REPLACE INTO model_choices VALUES (?,?)", (task, model))
    models[task] = model


def restore():
    from . import store

    models.clear()
    models.update(
        (r["task"], r["model"]) for r in store.all_rows("SELECT * FROM model_choices")
    )
