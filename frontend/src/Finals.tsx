import { useEffect, useState } from "react";
import { FinalBatch } from "./FinalBatch";
import { api, download } from "./api";
type Final = {
  lecture_id: string;
  title: string;
  position: number;
  revision: number;
  filename: string;
  extraction: string;
  warning: string;
  index_state: "pending" | "ready" | "failed" | "stale";
};
export function Finals({
  cid,
  course,
  onChange,
  lectures,
}: {
  cid: string;
  course: string;
  onChange: () => void;
  lectures: { id: string; title: string }[];
}) {
  const path = "/courses/" + cid + "/finals";
  const [rows, setRows] = useState<Final[]>([]),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  async function refresh(action?: () => Promise<unknown>) {
    setBusy(true);
    setError("");
    try {
      await action?.();
      setRows(await api(path));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    void refresh();
  }, [path, lectures]);
  return (
    <details className="card">
      <summary>المحاضرات النهائية ({rows.length})</summary>
      <p className="hint">
        ارفع النسخة التي راجعها الفريق في Word بعد التصدير. تُستخدم مرجعاً لهذا
        المقرر حسب رقم المحاضرة.
      </p>
      <FinalBatch path={path} course={course} busy={busy} refresh={onChange} />
      <form
        onSubmit={(e) => {
          e.preventDefault();
          const form = e.currentTarget,
            data = new FormData(form),
            id = data.get("lecture");
          const row = rows.find((r) => r.lecture_id === id);
          if (
            !confirm(
              row
                ? "استبدال النسخة النهائية واعتماد الملف الجديد؟"
                : "اعتماد الملف المرفوع كنسخة نهائية؟",
            )
          )
            return;
          data.set("confirm", "true");
          data.set("expected", String(row?.revision ?? 0));
          void refresh(async () => {
            await api(path + "/" + id, { method: "POST", body: data });
            form.reset();
          });
        }}
      >
        <select required name="lecture" aria-label="المحاضرة">
          <option value="">اختر المحاضرة</option>
          {lectures.map((l) => (
            <option key={l.id} value={l.id}>
              {l.title}
            </option>
          ))}
        </select>
        <input
          style={{ maxWidth: "100%" }}
          type="file"
          name="file"
          accept=".docx,.pdf"
          required
        />
        <button className="button secondary full" disabled={busy}>
          رفع واعتماد
        </button>
      </form>
      {error && <p role="alert">{error}</p>}
      {rows.map((r) => (
        <div key={r.lecture_id}>
          <strong>
            {r.position} · {r.title}
          </strong>
          <p className="hint">
            إصدار {r.revision} ·{" "}
            {r.extraction === "ready" ? "تم الاستخراج" : "فشل الاستخراج"}{" "}
            {r.warning}
          </p>
          <p className="hint">
            فهرس المعرفة ·{" "}
            {
              {
                pending: "قيد الانتظار",
                ready: "جاهز",
                failed: "تعذّر",
                stale: "قديم",
              }[r.index_state]
            }
          </p>
          {r.index_state !== "ready" && (
            <button
              className="text-button"
              disabled={busy}
              onClick={() =>
                refresh(() =>
                  api(
                    path + "/" + r.lecture_id + "/retry?revision=" + r.revision,
                    { method: "POST" },
                  ),
                )
              }
            >
              إعادة الفهرسة
            </button>
          )}
          <button
            className="text-button"
            disabled={busy}
            onClick={() =>
              refresh(() =>
                download(
                  path +
                    "/" +
                    r.lecture_id +
                    "/original?revision=" +
                    r.revision,
                  r.filename,
                ),
              )
            }
          >
            تنزيل الأصل
          </button>
          <button
            className="text-button danger"
            disabled={busy}
            onClick={() =>
              confirm("إزالة المرجع النهائي من الفهرس؟") &&
              refresh(() =>
                api(
                  path +
                    "/" +
                    r.lecture_id +
                    "?revision=" +
                    r.revision +
                    "&confirm=true",
                  { method: "DELETE" },
                ),
              )
            }
          >
            إزالة
          </button>
        </div>
      ))}
    </details>
  );
}
