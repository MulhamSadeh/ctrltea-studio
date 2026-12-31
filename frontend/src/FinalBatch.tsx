import { useRef, useState } from "react";
import { api } from "./api";
import {
  fingerprint,
  gaps,
  review,
  type Item,
  type Preview,
  submitFinal,
  processBatch,
} from "./finalBatch";
import "./finalBatch.css";

export function FinalBatch({
  path,
  course,
  busy,
  refresh,
}: {
  path: string;
  course: string;
  busy: boolean;
  refresh: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [items, setItems] = useState<Item[]>([]);
  const [preview, setPreview] = useState<Preview>({
    files: [],
    existing: [],
    ambiguous: [],
  });
  const [replace, setReplace] = useState(false);
  const [progress, setProgress] = useState("");
  const [finished, setFinished] = useState(false);
  const [error, setError] = useState("");

  const rows = review(items, preview, replace);
  const selected = rows.filter((r) => !r.issue);
  const missing = gaps([
    ...preview.existing.map((r) => r.position),
    ...selected.map((r) => r.n),
  ]);
  const approved = items.filter((i) => i.result && !i.result.skipped);
  const indexed = approved.filter((i) => i.result?.index_state === "ready");
  const locked = !!progress || finished;
  function patch(id: number, changes: Partial<Item>) {
    setItems((list) =>
      list.map((item, i) => (i === id ? { ...item, ...changes } : item)),
    );
  }
  async function prepare(files: File[]) {
    if (!files.length || busy || progress) return;
    setItems([]);
    setError("");
    setFinished(false);
    setReplace(false);
    dialog.current?.showModal();
    setProgress("جارٍ تحليل الأسماء…");
    try {
      const data = await api<Preview>(path + "/preview", {
        method: "POST",
        body: JSON.stringify(files.map((f) => f.name)),
      });
      setPreview(data);
      const list: Item[] = [];
      for (const [i, file] of files.entries()) {
        setProgress("فحص البصمات " + (i + 1) + " / " + files.length);
        const detected = data.files[i];
        const digest = await fingerprint(file).catch(() => "");
        list.push({
          ...detected,
          file,
          digest,
          value: String(detected.position ?? ""),
          included: true,
          corrected: false,
        });
      }
      setItems(list);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setProgress("");
    }
  }
  async function run(batch: typeof rows) {
    setFinished(true);
    setProgress("بدء رفع الدفعة…");
    await processBatch(
      batch,
      (row) => submitFinal(api, path, row.item, row.n, row.old, replace),
      (id, changes, done) => {
        patch(id, changes);
        setProgress(
          "الرفع والاستخراج والفهرسة · اكتمل " + done + " / " + batch.length,
        );
      },
    );
    setProgress("");
    refresh();
  }
  return (
    <>
      <label
        className="final-drop"
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          void prepare(Array.from(e.dataTransfer.files));
        }}
      >
        <strong>رفع جماعي للمحاضرات النهائية</strong>
        <span>اسحب الملفات هنا أو اختر عدة ملفات PDF وDOCX</span>
        <small>مثال · {course} المحاضرة (15).pdf</small>
        <input
          type="file"
          multiple
          accept=".docx,.pdf"
          disabled={busy || !!progress}
          onChange={(e) => {
            void prepare(Array.from(e.target.files ?? []));
            e.target.value = "";
          }}
        />
      </label>
      <dialog
        dir="rtl"
        className="final-batch"
        ref={dialog}
        onCancel={(e) => {
          if (progress) e.preventDefault();
        }}
        onClose={() => setItems([])}
      >
        <div className="section-label">
          <h2>معاينة الدفعة · {course}</h2>
          <button
            className="text-button"
            disabled={!!progress}
            onClick={() => dialog.current?.close()}
          >
            إغلاق
          </button>
        </div>
        {error && <p role="alert">{error}</p>}
        {items.length > 0 && (
          <>
            {!finished && (
              <p>
                سيُنشأ سجل لكل رقم جديد. صحّح الرقم أو استبعد أحد الملفين عند
                التكرار. تُتخطّى الملفات المطابقة تلقائيًا.
              </p>
            )}
            {missing && (
              <p className="batch-warning">
                الأرقام الناقصة قبل نهاية التسلسل ·{" "}
                <bdi dir="ltr">{missing}</bdi>
              </p>
            )}
            <div className="batch-scroll">
              <table>
                <thead>
                  <tr>
                    {[
                      "تضمين",
                      "الملف",
                      "المقرر المكتشف",
                      "الرقم المكتشف",
                      "النوع",
                      "رقم الاعتماد",
                      "الإصدار الحالي",
                      "الحالة",
                    ].map((h) => (
                      <th key={h}>{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => {
                    const { id, item, old, same, issue } = row;
                    const { file, result } = item;
                    return (
                      <tr key={id}>
                        <td>
                          <input
                            aria-label={"تضمين " + file.name}
                            type="checkbox"
                            checked={item.included && !same}
                            disabled={locked || !!same}
                            onChange={(e) =>
                              patch(id, { included: e.target.checked })
                            }
                          />
                        </td>
                        <td>
                          <bdi>{file.name}</bdi>
                        </td>
                        <td>
                          {item.course || "—"}
                          {!item.matches && (
                            <label>
                              <input
                                type="checkbox"
                                disabled={locked}
                                checked={item.corrected}
                                onChange={(e) =>
                                  patch(id, { corrected: e.target.checked })
                                }
                              />{" "}
                              إسناد إلى {course}
                            </label>
                          )}
                        </td>
                        <td>{item.position ?? "—"}</td>
                        <td>{file.name.split(".").pop()?.toUpperCase()}</td>
                        <td>
                          <input
                            inputMode="numeric"
                            aria-label={"رقم " + file.name}
                            disabled={locked || !!same}
                            value={item.value}
                            onChange={(e) =>
                              patch(id, { value: e.target.value })
                            }
                          />
                        </td>
                        <td>{old ? "إصدار " + old.revision : "جديد"}</td>
                        <td
                          className={issue || item.error ? "batch-warning" : ""}
                        >
                          {item.active ? (
                            "جارٍ المعالجة…"
                          ) : item.error ? (
                            <>
                              {result ? "اعتمد الملف وتعذّرت الفهرسة · " : ""}
                              {item.error}
                              <button
                                className="text-button"
                                disabled={!!progress}
                                onClick={() => run([row])}
                              >
                                إعادة المحاولة
                              </button>
                            </>
                          ) : result?.skipped ? (
                            "مطابق للمحاضرة " + result.position
                          ) : result ? (
                            "مفهرس · إصدار " + result.revision
                          ) : (
                            issue ||
                            (finished
                              ? "بانتظار الرفع"
                              : old
                                ? "استبدال"
                                : "صالح")
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            {!finished && (
              <>
                {rows.some((r) => r.old && !r.same) && (
                  <label>
                    <input
                      type="checkbox"
                      checked={replace}
                      onChange={(e) => setReplace(e.target.checked)}
                    />{" "}
                    أوافق على استبدال النسخ الحالية المحددة وحفظ إصداراتها
                    السابقة
                  </label>
                )}
                <button
                  className="button full"
                  disabled={!selected.length}
                  onClick={() => run(selected)}
                >
                  رفع واعتماد المحدد الصالح ({selected.length}) · استبدال{" "}
                  {selected.filter((r) => r.old).length}
                </button>
              </>
            )}
            {finished && !progress && (
              <p role="status">
                اكتملت الدفعة · اعتُمد {approved.length} · فُهرس{" "}
                {indexed.length} · تعذّر {items.filter((i) => i.error).length} ·
                مطابق{" "}
                {rows.filter((r) => r.same || r.item.result?.skipped).length} ·
                مستبعد أو غير صالح{" "}
                {rows.filter((r) => r.issue && !r.same).length}
              </p>
            )}
          </>
        )}
        {progress && (
          <p role="status">
            {progress} · جرى اعتماد {approved.length} وفهرسة {indexed.length}
          </p>
        )}
      </dialog>
    </>
  );
}
