"""Decode to mono PCM once and send complete WAV chunks in playback order."""

from contextlib import contextmanager
import io
import subprocess
import tempfile
import threading
import wave
from . import engines, remote
from .runtime import tool_environment

_active = {}
_guard = threading.Lock()


def progress(sid):
    with _guard:
        return _active.get(sid, {})


@contextmanager
def track(sid):
    with _guard:
        if sid in _active:
            raise ValueError("يوجد طلب تفريغ قيد التنفيذ لهذا التسجيل.")
        _active[sid] = dict(done=0, total=0, message="تحويل التسجيل محلياً")

    def update(done, total, message):
        with _guard:
            _active[sid] = dict(done=done, total=total, message=message)

    try:
        yield update
    finally:
        with _guard:
            _active.pop(sid, None)


def chunk_seconds(provider):
    cap = {"Cohere": remote.MAX_WAV, "Gemini": 10_000_000}.get(provider, 28_800_044)
    try:
        size = min(cap, int(engines.setting("asr", "MAX_BYTES") or 10_000_000))
        seconds = min(
            int(engines.setting("asr", "CHUNK_SECONDS") or 300), (size - 44) // 32000
        )
        if seconds < 1:
            raise ValueError
        return seconds
    except ValueError:
        raise ValueError(
            "راجِع حدود التفريغ. يلزم عدد موجب من الثواني و32044 بايت على الأقل."
        ) from None


def timed_segments(obj, offset, duration):
    pieces = []
    words = obj.get("words") or []
    for seg in words or obj.get("segments") or []:
        start, end = float(seg["start"]), float(seg["end"])
        text = seg["word" if words else "text"]
        if not (0 <= start <= end <= duration + 0.1 and isinstance(text, str)):
            raise ValueError
        pieces.append(dict(start=start + offset, end=end + offset, text=text))
    return pieces


def transcribe(path, record, sid, cached=None, save=None, notify=None):
    config = record["config"]
    seconds = chunk_seconds(config["provider"])
    with track(sid) as update, tempfile.TemporaryFile() as raw:
        try:
            subprocess.run(
                [
                    engines.ffmpeg(),
                    "-v",
                    "error",
                    "-nostdin",
                    "-xerror",
                    "-protocol_whitelist",
                    "file",
                    "-format_whitelist",
                    "wav,mp3,flac,ogg,aac,mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,mpeg",
                    "-i",
                    str(path.resolve()),
                    "-map",
                    "0:a:0",
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-f",
                    "s16le",
                    "-fs",
                    "691232000",
                    "pipe:1",
                ],
                stdin=subprocess.DEVNULL,
                stdout=raw,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=300,
                env=tool_environment(),
            )
        except (OSError, subprocess.SubprocessError):
            raise ValueError(
                "تعذر تحويل الصوت عبر FFmpeg. تحقّق من صيغة التسجيل."
            ) from None
        size = raw.tell()
        if not 0 < size <= 6 * 3600 * 32000:
            raise ValueError("التسجيل فارغ أو أطول من ست ساعات. قسّمه إلى ملفات.")
        raw.seek(0)
        step = seconds * 32000
        total = (size + step - 1) // step
        lines = []
        record["result"] = {"source_id": sid, "chunks": []}
        for index in range(total):
            offset = index * seconds
            chunk = raw.read(step)
            if cached and index in cached:
                saved = cached[index]
                if saved["offset"] != offset:
                    raise ValueError("اختلف موضع المقطع. ابدأ طلباً جديداً.")
                record["result"]["chunks"].append(saved)
                if saved["text"]:
                    lines.append(saved["text"])
                continue
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wav:
                wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                wav.writeframes(chunk)

            def report(message):
                if notify:
                    notify(index, total, f"المقطع {index+1} من {total} · {message}")
                update(index, total, f"المقطع {index+1} من {total} · {message}")

            report("جارٍ التفريغ")
            try:
                response = engines.media(
                    config["task"], buf.getvalue(), "audio/wav", record, report
                )
            except ValueError as exc:
                raise ValueError(
                    f"توقف التفريغ عند المقطع {index+1} من {total} ({offset} ث). {exc} لم يُعتمد نص ناقص."
                ) from None
            try:
                pieces = timed_segments(response, offset, len(chunk) / 32000)
            except (TypeError, KeyError, ValueError, OverflowError):
                raise ValueError(
                    f"توقيت غير صالح في المقطع {index+1}. لم يُعتمد نص ناقص."
                ) from None
            text = response["text"].strip()
            line = f"[{offset}s] " + text if text else ""
            if line:
                lines.append(line)
            record["result"]["chunks"].append(
                dict(offset=offset, text=line, segments=pieces)
            )
            if save:
                save(index, record["result"]["chunks"][-1])
        if not lines:
            raise ValueError("لم يُكتشف كلام. راجع التسجيل أو اكتب التفريغ يدوياً.")
        return "\n".join(lines)
