"""Private per-attempt measurements. No credentials, payloads or response bodies."""
import json
import re
import time
from contextlib import contextmanager
from datetime import datetime, time as wall_time
from email.utils import parsedate_to_datetime

from . import accounts, persistence, store


def enabled():
    return persistence.backend() == "sqlite" and not accounts.enabled()


def midnight(now):
    return datetime.combine(datetime.fromtimestamp(now).date(), wall_time.min).timestamp()


def retry_at(headers, now):
    value = headers.get("retry-after", "")
    if re.fullmatch(r"[0-9]{1,10}", value):
        return now + int(value)
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo:
            return max(now, date.timestamp())
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    # Some providers explicitly give a Unix reset timestamp.
    reset = headers.get("x-ratelimit-reset", "")
    if re.fullmatch(r"[0-9]{10}", reset) and int(reset) > now:
        return int(reset)
    return None


def number(value):
    return value if type(value) is int and 0 <= value < 2**53 else None


class Measurement:
    def __init__(self):
        self.headers = {}
        self.status = self.reason = self.error = None
        self.input = self.output = self.total = None

    def response(self, response):
        self.status = getattr(response, "status_code", None) or getattr(response, "status", None)
        for key, value in (getattr(response, "headers", None) or {}).items():
            key = key.lower()
            if re.fullmatch(r"retry-after|(?:x-)?rate-?limit(?:-[a-z0-9-]{1,64})?", key):
                self.headers[key] = str(value)[:256]

    def tokens(self, obj):
        if not isinstance(obj, dict):
            return
        data = obj.get("usageMetadata") or obj.get("usage") or {}
        if not isinstance(data, dict):
            return
        data = data.get("tokens", data)
        if isinstance(data, dict):
            self.input = number(data.get("promptTokenCount", data.get("input_tokens")))
            self.output = number(data.get("candidatesTokenCount", data.get("output_tokens")))
            self.total = number(data.get("totalTokenCount", data.get("total_tokens")))


def counts(db, provider, model, now):
    day = midnight(now)
    return dict(db.execute("""
        SELECT count(*) FILTER (WHERE started_at>=:day) AS today,
          count(*) FILTER (WHERE started_at>:minute) AS minute,
          sum(total_tokens) FILTER (WHERE started_at>=:day) AS tokens,
          sum(total_tokens) FILTER (WHERE started_at>:minute) AS minute_tokens,
          count(*) FILTER (WHERE started_at>=:day AND total_tokens IS NULL) AS unknown,
          count(*) FILTER (WHERE started_at>:minute AND total_tokens IS NULL) AS minute_unknown,
          max(retry_until) AS cooldown
        FROM api_calls WHERE provider=:p AND model=:m AND kind='inference'
          AND (started_at>=:start OR retry_until>:now)
        """, dict(p=provider, m=model, day=day, minute=now-60, start=min(day, now-60), now=now)
    ).fetchone())


def limits(db, provider, model):
    row = db.execute("SELECT * FROM api_limits WHERE provider=? AND model=?", (provider, model)).fetchone()
    return dict(row) if row else {}


def reserve(db, provider, model, task, kind):
    from .availability import ServiceError

    now = time.time()
    if kind == "inference":
        cap = limits(db, provider, model)
        used = counts(db, provider, model, now)
        if (used["cooldown"] or 0) > now:
            raise ServiceError("rate_limit", "انتظر انتهاء مهلة المزوّد ثم استأنف يدوياً.")
        for key, amount, label in [
            ("daily_requests", used["today"], "الطلبات اليومية"),
            ("rpm", used["minute"], "الطلبات في الدقيقة"),
            ("daily_tokens", used["tokens"] or 0, "الرموز اليومية"),
        ]:
            if cap.get(key) and amount >= cap[key]:
                raise ServiceError("local_cap", f"بلغت الحد المحلي لعدد {label}. راجع الإعدادات أو تابع يدوياً.")
    return db.execute("""INSERT INTO api_calls(started_at,provider,model,task,kind)
        VALUES(?,?,?,?,?)""", (now, provider, model, task, kind)).lastrowid


@contextmanager
def call(provider, model, task, kind="inference"):
    item = Measurement()
    # Standalone offline adapters may be used without starting Studio.
    if not enabled() or not (store.DATA / "studio.sqlite3").is_file():
        yield item
        return
    with store.transaction() as db:
        key = reserve(db, provider, model, task, kind)
    try:
        yield item
    except Exception as exc:
        from .availability import ServiceError
        item.error = exc.code if isinstance(exc, ServiceError) else "failed"
        raise
    finally:
        now = time.time()
        until = retry_at(item.headers, now) if item.error == "rate_limit" else None
        with store.transaction() as db:
            db.execute("""UPDATE api_calls SET finished_at=?, http_status=?, input_tokens=?,
                output_tokens=?, total_tokens=?, error_code=?, finish_reason=?, limit_headers_json=?,
                retry_until=? WHERE id=?""", (now, item.status, item.input, item.output, item.total,
                item.error, item.reason, json.dumps(item.headers), until, key))


def report(configs):
    now = time.time()
    models = dict.fromkeys((c["provider"], c["model"]) for c in configs
                           if c["provider"] in ("Cohere", "Hugging Face", "Gemini"))
    rows = []
    with store.connect(snapshot=True) as db:
        models.update(dict.fromkeys(tuple(r) for r in db.execute(
            "SELECT provider,model FROM api_limits UNION SELECT provider,model FROM api_calls WHERE started_at>=?",
            (min(midnight(now), now-60),))))
        for provider, model in models:
            args = (provider, model)
            used = counts(db, *args, now)
            last = db.execute("""SELECT error_code,started_at FROM api_calls
                WHERE provider=? AND model=? AND kind='inference' ORDER BY id DESC LIMIT 1""", args).fetchone()
            probes = db.execute("""SELECT count(*) FROM api_calls WHERE provider=? AND model=?
                AND kind='probe' AND started_at>=?""", (*args, midnight(now))).fetchone()[0]
            rows.append(dict(provider=provider, model=model, limits=limits(db, *args),
                             probes=probes, error=last[0] if last else None,
                             last=last[1] if last else 0, **used))
    return dict(now=now, models=rows)
