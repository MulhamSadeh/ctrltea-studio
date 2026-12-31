import {
  Desk,
  Meter,
  Latest,
  destination,
  isLive,
  post as queue,
  Service,
} from "./Production";
import { useEffect, useState, useContext } from "react";
import { api, apiRaw, apiURL } from "./api";
import { Block, LectureDoc, Source, labels } from "./types";
import { FileDrop } from "./FileDrop";
import { AuthorPreferences, preferencesError } from "./AuthorPreferences";
import "./studio.css";

type Act = (fn: () => Promise<any>) => Promise<any>;
type Provider = {
  task: string;
  model: string;
  ready: boolean;
  reason: string;
  provider: string;
  enabled: boolean;
  connection: string;
  inference: string;
  endpoint: string;
  fallback: string;
  limit: string;
  space: string;
  api_name: string;
  choices: string[];
};
type Run = {
  id: string;
  model: string;
  task: string;
  error: string | null;
  ms: number;
  created: string;
  usage: string;
};
type UnseenPage = {
  source_id: string;
  name?: string;
  page: number;
  status: string;
  reason: string;
};
type Status = {
  providers: Provider[];
  profile: string;
  style_source?: "approved" | "default";
  style_version_id?: string | null;
  style_sha256?: string;
  refs: { id: string; name: string }[];
  runs: Run[];
  unseen_pages?: UnseenPage[];
};
type Issue = {
  target: string;
  scope?: "block" | "section" | "inventory";
  category: string;
  severity: string;
  field: string;
  description: string;
  suggestion: string;
  evidence: string;
  before: string;
  replacement: string;
  source_id?: string;
  page?: number | null;
  claim_id?: string;
  coverage_status?: string;
  reconciliation?: {
    outcome: "unresolved" | "contradictory" | "resolved" | "confirmed";
    note: string;
    findings: (Issue & { finding_id: string })[];
    synthesis: Issue[];
    attempts: { source_id: string; page: number; target: string; quote: string }[];
    proof: { source_batch: number; target: string; quote: string } | null;
  };
};
type CoverageClaim = {
  id: string;
  source_id: string;
  page: number;
  requirement: string;
  target: string;
  status: "مكتمل" | "جزئي" | "مفقود" | "تعذّر التحقق";
  note: string;
};
type CoverageReport = {
  page_inventory: {
    text_pages: number;
    referenced_text_pages: number;
    visual_pages: number;
    referenced_visual_pages: number;
    extraction_failed_pages: number;
    cleared_pages: number;
    unseen_pages: number;
    excluded_pages: number;
    notice: string;
  };
  has_claim_inventory: boolean;
  claims: CoverageClaim[];
  claim_counts: {
    total: number;
    مكتمل: number;
    جزئي: number;
    مفقود: number;
    "تعذّر التحقق": number;
    excluded: number;
  } | null;
  open_coverage_issues: number;
  unresolved_findings?: number;
  contradictory_findings?: number;
  verdict: string;
  assessment_notice: string;
};
type Review = {
  id: string;
  coverage: boolean;
  coverage_report?: CoverageReport;
  complete?: boolean;
  style_source?: "approved" | "default";
  style_version_id?: string | null;
  style_sha256?: string;
  batches?: {
    scan_count: number;
    scan_images: number[];
    total_images: number;
    synthesis: boolean;
    completed: number;
    total: number;
    failed: number;
  };
  issue_overflow?: boolean;
  overflow_notice?: string;
  deduplicated_count?: number;
  issues: Issue[];
  decisions?: Record<string, string | null>;
};
const names: Record<string, string> = {
  author: "التأليف",
  review: "الفحص النهائي",
  style: "تحليل الأسلوب",
  clean: "تنقيح النص",
  revise: "إعادة الصياغة",
  summary: "التلخيص",
  printed: "المطبوع",
  handwritten: "خط اليد",
  asr: "تفريغ الصوت",
  gemini_ocr: "قراءة بديلة عبر Gemini",
  gemini_audio: "تفريغ بديل عبر Gemini",
  svg: "تحويل الرسم",
  science: "علمية",
  coverage: "تغطية",
  format: "تنسيق",
  high: "عالية",
  medium: "متوسطة",
  low: "منخفضة",
};
const post = (path: string, data: unknown) =>
  api("/studio/" + path, { method: "POST", body: JSON.stringify(data) });
const confirmSend = (what: string) =>
  confirm(
    "سيعالج المزوّد المحدد " +
      what +
      ". قد تُرسل البيانات خارج الجهاز وتُحتسب رسوم وفق حسابك. هل توافق على هذا الطلب؟",
  );

function confirmMedia(provider: Provider, what: string) {
  if (!provider.ready) throw new Error(provider.reason);
  if (!provider.endpoint) return confirmSend(what);
  return confirm(
    [
      what,
      provider.provider + " · " + provider.model,
      provider.endpoint,
      provider.space
        ? "ستصل الصورة إلى مساحة خارجية يديرها صاحبها. لا ترسل مواد خاصة."
        : "ستغادر البيانات جهازك.",
      provider.limit,
      provider.task === "asr"
        ? "قد تُعاد محاولة المقطع مرتين عند العطل المؤقت."
        : "",
      "قد تُحتسب رسوم وفق حسابك. هل توافق على هذا الطلب؟",
    ]
      .filter(Boolean)
      .join("\n"),
  );
}

type Props = {
  lid: string;
  doc: LectureDoc;
  selected: string[];
  setSelected: (s: string[]) => void;
  preferences: string;
  setPreferences: (s: string) => void;
  act: Act;
  saveNow: () => Promise<boolean>;
  revision: () => number;
  inspect: (value: any) => Promise<void>;
  reload: () => Promise<any>;
};

export function Studio({
  lid,
  doc,
  selected,
  setSelected,
  preferences,
  setPreferences,
  act,
  saveNow,
  revision,
  inspect,
  reload,
}: Props) {
  const desk = useContext(Desk);
  const [state, setState] = useState<Status>(),
    [mode, setMode] = useState(doc.sections.length ? "unfinished" : "all"),
    [bids, setBids] = useState<string[]>([]),
    [styleImages, setStyleImages] = useState(false),
    [busy, setBusy] = useState(""),
    [raw, setRaw] = useState(false),
    [images, setImages] = useState(false),
    [profile, setProfile] = useState(""),
    [review, setReview] = useState<Review>(),
    [choices, setChoices] = useState<Record<number, string | null>>({}),
    [archive, setArchive] = useState("");
  const refresh = async (initial = false) => {
    const s: Status = await api(
      "/studio/status?lid=" + encodeURIComponent(lid),
    );
    setState(s);
    if (initial) setProfile(s.profile);
  };
  useEffect(() => {
    act(() => refresh(true));
  }, [lid]);
  function run(task: string, fn: () => Promise<any>) {
    if (busy) return;
    setBusy(task);
    return act(async () => {
      try {
        await fn();
      } finally {
        setBusy("");
        await refresh();
      }
    });
  }
  const provider = (key: string) =>
    state?.providers.find((x) => x.task === key);
  const receive = (report: Review) => {
    setReview(report);
    setChoices({});
  };
  useEffect(() => {
    if (!desk.pick) return;
    const jid = desk.pick;
    desk.setPick("");
    act(async () => {
      const { result } = await api("/production/job/" + jid);
      if (!result) return;
      if (result.task === "author") await inspect(result.output);
      else if (result.task === "review") receive(result.output);
      else {
        setProfile(result.output.profile);
        const el = document.querySelector<HTMLDetailsElement>(".ct-style");
        if (el) el.open = true;
      }
      setTimeout(
        () =>
          document
            .querySelector(
              result.task === "author"
                ? ".import-preview"
                : result.task === "style"
                  ? ".ct-style"
                  : ".studio-report",
            )
            ?.scrollIntoView({ block: "start" }),
        100,
      );
    });
  }, [desk.pick]);
  const enqueue = async (task: string, data: unknown) => {
    const p = provider(task) as Service;
    const plan =
      task === "author"
        ? await queue("/production/" + lid + "/author-plan", data)
        : task === "review"
          ? await queue("/production/" + lid + "/review-plan", data)
          : null;
    const unseenCount = !images ? (plan?.unseen_pages?.length || 0) : 0;
    if (plan?.parts > 1 && !confirm(
      `خطة ${names[task] || task} عبر ${p.model} تتضمن حتى ${plan.parts} طلبات. أكبر طلب مبدئي ${plan.max_bytes} بايت.` +
        (unseenCount ? ` لن يرى المزوّد ${unseenCount} صفحة دون صور.` : "") +
        ` قد تُحتسب رسوم لكل طلب. هل تبدأ؟`,
    )) return;
    await queue("/production/" + lid + "/generate", {
      task,
      plan_hash: plan?.plan_hash,
      data,
      destination: destination(p),
    });
    await desk.sync(true);
  };
  async function request(task: string) {
    const styleLabel =
      state?.style_source === "approved"
        ? "وملف الأسلوب المعتمد"
        : "وملف الأسلوب الافتراضي";
    if (
      !confirmSend(
        "نصوص المصادر غير المستبعدة والمحاضرة والتوجيهات " +
          styleLabel +
          (task === "review" ? " وأدوار المصادر" : "") +
          (task === "author" && raw ? " والنص الخام" : "") +
          (images ? " وصور الصفحات المتاحة" : "") +
          " عبر " +
          provider(task)?.model +
          (task === "author"
            ? " وقد تُقسّم المحاضرات الطويلة إلى عدة طلبات"
            : ""),
      )
    )
      return;
    if (!(await saveNow())) return;
    await enqueue(task, {
      consent: true,
      revision: revision(),
      preferences,
      mode: mode === "block" ? "unfinished" : mode,
      section_ids: selected,
      block_id: mode === "block" && bids.length === 1 ? bids[0] : null,
      block_ids: mode === "block" && bids.length > 1 ? bids : [],
      include_raw: raw,
      include_images: images,
    });
  }
  const blocks = doc.sections.flatMap((s) =>
    s.blocks.map((b) => ({
      label:
        s.title + " · " + (b.title || b.text.slice(0, 40) || labels[b.kind]),
      id: b.id,
    })),
  );
  const target = (id: string) =>
    !id
      ? "جرد المصادر (بلا عنصر مقابل)"
      : blocks.find((x) => x.id === id)?.label ||
        doc.sections.find((s) => s.id === id)?.title ||
        id;
  return (
    <section className="studio panel">
      <div className="studio-head">
        <h2>من المصادر إلى المسوّدة</h2>
        <span className="pill">معاينة قبل الاعتماد</span>
      </div>
      <div className="studio-fields">
        <label className="field">
          <span>نطاق التأليف</span>
          <select value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="unfinished">متابعة الأقسام غير المكتملة</option>
            <option value="all">المحاضرة كاملة</option>
            <option value="selected">أقسام محددة ({selected.length})</option>
            <option value="append">إضافة أقسام جديدة</option>
            <option value="block">عناصر محددة</option>
          </select>
        </label>
        {mode === "selected" && (
          <fieldset className="studio-pick">
            <legend>الأقسام</legend>
            {doc.sections.map((s) => (
              <label key={s.id}>
                <input
                  type="checkbox"
                  checked={selected.includes(s.id)}
                  onChange={() =>
                    setSelected(
                      selected.includes(s.id)
                        ? selected.filter((x) => x !== s.id)
                        : [...selected, s.id],
                    )
                  }
                />
                {s.title}
              </label>
            ))}
          </fieldset>
        )}
        {mode === "block" && (
          <fieldset className="studio-pick">
            <legend>اختر العناصر</legend>
            {blocks.map((b) => (
              <label key={b.id}>
                <input
                  type="checkbox"
                  checked={bids.includes(b.id)}
                  onChange={(e) =>
                    setBids(
                      e.target.checked
                        ? [...bids, b.id]
                        : bids.filter((id) => id !== b.id),
                    )
                  }
                />
                {b.label}
              </label>
            ))}
          </fieldset>
        )}
        <AuthorPreferences value={preferences} onChange={setPreferences} />
      </div>
      <details>
        <summary>خيارات إرفاق النص والصور</summary>
        <div className="actions">
          <label>
            <input
              type="checkbox"
              checked={raw}
              onChange={(e) => setRaw(e.target.checked)}
            />{" "}
            إرفاق النص الخام مع التصحيح للتأليف
          </label>
          <label>
            <input
              type="checkbox"
              checked={images}
              onChange={(e) => setImages(e.target.checked)}
            />{" "}
            إرفاق صور الصفحات المتاحة بما فيها الصفحات المصوّرة بلا نص (حتى ٨ في الطلب)
          </label>
        </div>
        {!!state?.unseen_pages?.length && (
          <p className="hint">
            {images
              ? "ستُرفق صور الصفحات المرئية المتاحة بعد موافقتك (حتى ٨ في الطلب) مع بقاء الصفحات المفرَّغة قصدًا بلا نص خام."
              : "في الوضع النصي لن يرى المزوّد الصفحات التالية:"}{" "}
            {state.unseen_pages
              .filter((p) => !images || p.status === "cleared")
              .map(
                (p) =>
                  `${p.name || p.source_id} ص${p.page} (${
                    p.status === "visual"
                      ? "مرئية بلا نص معتمد"
                      : p.status === "extraction_failed"
                        ? "تعذّر الاستخراج"
                        : "أفرغ المحرّر نصها قصدًا"
                  })`,
              )
              .join("، ")}
          </p>
        )}
      </details>
      <div className="actions">
        {["author", "review"].map((k) => (
          <button
            key={k}
            className={"button " + (k === "author" ? "primary" : "secondary")}
            disabled={
              !!busy ||
              !!preferencesError(preferences) ||
              !provider(k)?.ready ||
              desk.jobs.some((j) => j.kind === "generation" && isLive(j)) ||
              (k === "review" && !blocks.length) ||
              (k === "author" &&
                ((mode === "block" && !bids.length) ||
                  (mode === "selected" && !selected.length)))
            }
            onClick={() => run(k, () => request(k))}
          >
            {k === "author" ? "إنشاء مسودة" : "فحص المحاضرة كاملة"}
          </button>
        ))}
      </div>
      {state && (!provider("author")?.ready || !provider("review")?.ready) && (
        <p className="hint">
          <button className="text-button" onClick={() => desk.go("providers")}>
            إعداد خدمات الكتابة
          </button>{" "}
          أو تابع يدوياً باستخدام المحرّر أو الحزمة الخارجية.
        </p>
      )}
      {busy && <Meter label={names[busy] || busy} />}
      <Latest kind="generation" />
      {review && (
        <article className="studio-report">
          <h4>مراجعة علمية مقترحة · {review.issues.length} ملاحظات</h4>
          <p>
            {review.coverage
              ? "الفحص محدود بالصفحات المتاحة ولا يضمن صحة المحاضرة."
              : "لا توجد مصادر نصية. تعذّر التحقق من تغطية المحاضرة."}
            {review.style_source &&
              (review.style_source === "approved"
                ? " · الأسلوب: معتمد."
                : " · الأسلوب: افتراضي.")}
            {review.batches && review.batches.scan_count > 1 &&
              ` · ${review.batches.scan_count} دفعات` +
                (review.batches.synthesis ? " + تجميع" : "")}
            {review.deduplicated_count
              ? ` · ملاحظات مكررة جرى دمجها: ${review.deduplicated_count}`
              : ""}
          </p>
          {review.coverage_report ? (
            <div className="coverage-summary">
              <p>
                <strong>حكم التغطية:</strong> {review.coverage_report.verdict}
              </p>
              {review.coverage_report.unresolved_findings !== undefined && (
                <p>
                  ملاحظات التغطية المفتوحة: {review.coverage_report.open_coverage_issues}
                  {" · "}منها غير محسومة: {review.coverage_report.unresolved_findings}
                  {" · "}متعارضة: {review.coverage_report.contradictory_findings}
                </p>
              )}
              <p className="hint">
                جرد الصفحات: {review.coverage_report.page_inventory.referenced_text_pages} /{" "}
                {review.coverage_report.page_inventory.text_pages} صفحة نصية لها مرجع ·{" "}
                {review.coverage_report.page_inventory.referenced_visual_pages} /{" "}
                {review.coverage_report.page_inventory.visual_pages} مرئية
                {review.coverage_report.page_inventory.extraction_failed_pages > 0 &&
                  ` · تعذّر استخراج ${review.coverage_report.page_inventory.extraction_failed_pages}`}
                {review.coverage_report.page_inventory.cleared_pages > 0 &&
                  ` · مفرَّغة قصدًا ${review.coverage_report.page_inventory.cleared_pages}`}
                {review.coverage_report.page_inventory.unseen_pages > 0 &&
                  ` · غير مرئية للمزوّد ${review.coverage_report.page_inventory.unseen_pages}`}
                {review.coverage_report.page_inventory.excluded_pages > 0 &&
                  ` · مستبعدة ${review.coverage_report.page_inventory.excluded_pages}`}
                . {review.coverage_report.page_inventory.notice}
              </p>
              {review.coverage_report.has_claim_inventory &&
              review.coverage_report.claim_counts ? (
                <>
                  <p className="hint">
                    مطابقة المطالب ({review.coverage_report.claim_counts.total}): مكتمل{" "}
                    {review.coverage_report.claim_counts["مكتمل"]} · جزئي{" "}
                    {review.coverage_report.claim_counts["جزئي"]} · مفقود{" "}
                    {review.coverage_report.claim_counts["مفقود"]} · تعذّر التحقق{" "}
                    {review.coverage_report.claim_counts["تعذّر التحقق"]}
                  </p>
                  <table className="coverage-table">
                    <thead>
                      <tr>
                        <th>المصدر</th>
                        <th>المطلب</th>
                        <th>العنصر</th>
                        <th>الحالة</th>
                        <th>الملاحظة</th>
                      </tr>
                    </thead>
                    <tbody>
                      {review.coverage_report.claims.map((c) => (
                        <tr key={c.id}>
                          <td>
                            {c.source_id} ص {c.page}
                          </td>
                          <td>{c.requirement}</td>
                          <td>{c.target || "—"}</td>
                          <td>{c.status}</td>
                          <td>{c.note}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </>
              ) : (
                <p className="hint">
                  لم يتوفّر جرد مطالب صريح؛ التغطية الفكرية غير محسوبة تلقائياً ولا يعني وجود مراجع اكتمال المحاضرة.
                </p>
              )}
              <small className="provider-note">
                {review.coverage_report.assessment_notice}
              </small>
            </div>
          ) : (
            <p className="hint">
              تقرير سابق بلا جرد مطالب؛ وجود المراجع لا يثبت اكتمال الأفكار أو فروع الأسئلة.
            </p>
          )}
          {review.issue_overflow && review.overflow_notice && (
            <p className="hint" role="alert">
              {review.overflow_notice}
            </p>
          )}
          {review.issues.map((v, i) => (
            <div className="studio-issue" key={i}>
              <strong>
                {v.category === "science" &&
                /latex|رياض|معادل/.test(v.field + v.description)
                  ? "رياضية"
                  : v.category === "style"
                    ? "تحسين أسلوبي"
                    : names[v.category]}{" "}
                · {names[v.severity]} · {target(v.target)}
                {v.coverage_status ? ` · ${v.coverage_status}` : ""}
                {v.source_id ? ` · ${v.source_id}${v.page ? ` ص ${v.page}` : ""}` : ""}
              </strong>
              {v.target && (
                <button
                  className="text-button"
                  onClick={() => desk.jump(v.target)}
                >
                  انتقال إلى الموضع
                </button>
              )}
              {v.reconciliation && (
                <>
                  <p>
                    <strong>{v.reconciliation.note}</strong>
                    {v.claim_id && ` · المطلب ${v.claim_id}`}
                  </p>
                  <details>
                    <summary>أحكام الدفعات وأدلتها</summary>
                    {v.reconciliation.findings.map((f) => (
                      <div key={f.finding_id}>
                        دفعة {f.finding_id.split(":")[0]} · {f.coverage_status || "حكم أولي"}
                        <p>{f.description}</p>
                        {f.evidence && <blockquote>{f.evidence}</blockquote>}
                      </div>
                    ))}
                    {v.reconciliation.synthesis.map((s, j) => (
                      <p key={j}>التجميع · {s.coverage_status} · {s.description} · {s.evidence}</p>
                    ))}
                    {!v.reconciliation.proof && v.reconciliation.attempts.map((a, j) => (
                      <p key={j}>
                        دليل لم يُعتمد · {a.source_id} ص {a.page} · {target(a.target)} · {a.quote}
                      </p>
                    ))}
                    {v.reconciliation.proof && (
                      <p>
                        تطابق الدليل في الدفعة {v.reconciliation.proof.source_batch}
                        {" · "}{target(v.reconciliation.proof.target)}
                        {" · "}{v.reconciliation.proof.quote}
                      </p>
                    )}
                  </details>
                </>
              )}
              {v.description !== v.reconciliation?.note && <p>{v.description}</p>}
              {v.evidence && <blockquote>{v.evidence}</blockquote>}
              <p>{v.suggestion}</p>
              {v.field ? (
                <>
                  <details>
                    <summary>النص الحالي</summary>
                    <p dir="auto">{v.before}</p>
                  </details>
                  <label className="field">
                    <span>التعديل المقترح</span>
                    <textarea
                      dir="auto"
                      value={choices[i] ?? v.replacement}
                      onChange={(e) =>
                        setChoices({ ...choices, [i]: e.target.value })
                      }
                    />
                  </label>
                  <label>
                    <input
                      type="radio"
                      name={"decision" + i}
                      checked={typeof choices[i] === "string"}
                      onChange={() =>
                        setChoices({ ...choices, [i]: v.replacement })
                      }
                    />{" "}
                    اعتماد التعديل
                  </label>
                  {review.issues.filter(
                    (other) =>
                      other.target === v.target && other.field === v.field,
                  ).length > 1 && (
                    <small className="provider-note">
                      توجد عدة ملاحظات على الحقل نفسه؛ اعتمد تصحيحًا واحدًا فقط واترك البقية.
                    </small>
                  )}
                </>
              ) : v.coverage_status !== "مكتمل" && (
                <span>يحتاج تعديلاً يدوياً في المحرّر. </span>
              )}
              <label>
                <input
                  type="radio"
                  name={"decision" + i}
                  checked={choices[i] === null}
                  onChange={() => setChoices({ ...choices, [i]: null })}
                />{" "}
                ترك الأصل
              </label>
            </div>
          ))}
          <div className="actions">
            {!!review.issues.length && (
              <button
                className="button primary"
                disabled={
                  !!busy || Object.keys(choices).length !== review.issues.length
                }
                onClick={() =>
                  run("الاعتماد", async () => {
                    if (!(await saveNow())) return;
                    const response = await post(lid + "/review/" + review.id, {
                      choices,
                    });
                    setReview(undefined);
                    if (response.changed) await reload();
                  })
                }
              >
                حفظ القرارات وتطبيق المحدد
              </button>
            )}
            <button
              className="text-button"
              onClick={() => setReview(undefined)}
            >
              إغلاق دون تطبيق
            </button>
          </div>
        </article>
      )}
      <details className="ct-style">
        <summary>
          أسلوب الكتابة · {state?.refs.length || 0} مراجع مستقلة
        </summary>
        <p>
          ارفع نسخاً نهائية معتمدة. تُستعمل نصوصها لتحليل الأسلوب فقط، ولا تُضاف
          إلى مصادر المحاضرة.
        </p>
        <FileDrop
          accept=".pdf,.docx"
          title="إضافة مرجع أسلوب"
          hint="PDF أو DOCX · 30 MB"
          disabled={!!busy}
          multiple
          onFiles={(files) =>
            run("رفع المرجع", async () => {
              for (const f of files) {
                let data = new FormData();
                data.append("file", f);
                await api("/studio/style/references", {
                  method: "POST",
                  body: data,
                });
              }
            })
          }
        />
        {state?.refs.map((r) => (
          <p key={r.id}>
            {r.name}{" "}
            <button
              className="text-button"
              onClick={() => {
                if (confirm("حذف مرجع الأسلوب؟"))
                  run("حذف المرجع", () =>
                    api("/studio/style/references/" + r.id, {
                      method: "DELETE",
                    }),
                  );
              }}
            >
              حذف
            </button>
          </p>
        ))}
        <label>
          <input
            type="checkbox"
            checked={styleImages}
            onChange={(e) => setStyleImages(e.target.checked)}
          />{" "}
          إرفاق عينة مرئية من كل PDF (حتى صفحتين لكل ملف)
        </label>
        <button
          className="button secondary"
          disabled={!!busy || !provider("style")?.ready || !state?.refs.length}
          onClick={() =>
            run("style", async () => {
              if (
                confirmSend(
                  "نصوص المراجع وملف الأسلوب" +
                    (styleImages ? " وصور عيّنات PDF" : ""),
                )
              )
                await enqueue("style", { consent: true, images: styleImages });
            })
          }
        >
          اقتراح ملف أسلوب
        </button>
        <label className="field">
          <span>ملف الأسلوب · يمكنك تعديله يدوياً</span>
          <textarea
            rows={7}
            maxLength={6000}
            value={profile}
            onChange={(e) => setProfile(e.target.value)}
          />
        </label>
        <div className="actions">
          <button
            className="button primary"
            disabled={
              !!busy || profile === state?.profile || profile.trim().length < 10
            }
            onClick={() =>
              run("اعتماد الأسلوب", () =>
                api("/studio/style", {
                  method: "PUT",
                  body: JSON.stringify({ profile }),
                }),
              )
            }
          >
            اعتماد للمحاضرات التالية
          </button>
          <button
            className="text-button"
            onClick={() => setProfile(state?.profile || "")}
          >
            استعادة المعتمد
          </button>
        </div>
      </details>
      <details>
        <summary>سجل الاقتراحات السابقة</summary>
        {state?.runs.map((r) => (
          <div className="studio-run" key={r.id}>
            <bdi>
              {names[r.task]} · {r.model} · {r.ms} ms ·{" "}
              {new Date(r.created).toLocaleString("ar")}
            </bdi>{" "}
            {r.error ? "فشل · " + r.error : ""}{" "}
            {r.usage !== "null" && <small dir="ltr">{r.usage}</small>}
            <button
              className="text-button"
              onClick={() =>
                act(async () => {
                  const v = await api("/studio/runs/" + r.id);
                  setArchive(JSON.stringify(v, null, 2));
                  if (v.error) return;
                  if (r.task === "review" && !v.result.decisions)
                    receive(v.result);
                  if (r.task === "author") await inspect(v.result);
                })
              }
            >
              عرض النتيجة
            </button>
          </div>
        ))}
        {archive && <pre dir="ltr">{archive}</pre>}
      </details>
    </section>
  );
}

export const visual = (kind: string) =>
  ["pdf", "png", "jpg", "jpeg", "webp"].includes(kind);
export const audioKind = (kind: string) =>
  ["mp3", "mpga", "mpeg", "wav", "aac", "m4a", "ogg", "flac", "webm"].includes(
    kind,
  );
export function PageTools({
  source,
  number,
  text,
  apply,
  persist,
  act,
}: {
  source: Source;
  number: number;
  text: string;
  apply: (s: string) => void;
  persist: () => Promise<void>;
  act: Act;
}) {
  const [busy, setBusy] = useState(""),
    [providers, setProviders] = useState<Provider[]>([]),
    [progress, setProgress] = useState<{
      message: string;
      total: number;
      done: number;
    }>(),
    [draft, setDraft] = useState<{ before: string; text: string }>();
  const recording = audioKind(source.kind) && number === 1;
  useEffect(() => {
    act(async () => setProviders(await api("/studio/providers")));
  }, [source.id]);
  useEffect(() => {
    if (!recording || !busy || busy === "clean") return;
    let active = true;
    async function poll() {
      try {
        const data = await api("/studio/pages/" + source.id + "/1/progress");
        if (active && data.message) setProgress(data);
      } catch {
        /* The main request reports any failure. */
      }
    }
    const timer = setInterval(poll, 900);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [busy, source.id, recording]);
  const tasks = [
    ...(visual(source.kind) ? ["printed", "handwritten", "gemini_ocr"] : []),
    ...(recording ? ["asr", "gemini_audio"] : []),
    "clean",
  ];
  const options = tasks
    .map((t) => providers.find((p) => p.task === t))
    .filter((p): p is Provider => !!p);
  return (
    <div className="page-ai">
      {audioKind(source.kind) && (
        <>
          <audio
            controls
            preload="metadata"
            src={apiURL("/api/sources/" + source.id + "/file")}
          />
          <p>يمكنك الاستماع وكتابة التفريغ مباشرة في النص المصحح.</p>
        </>
      )}
      <div className="actions">
        {options.map((p) => (
          <button
            key={p.task}
            className="button secondary small"
            title={p.reason || p.endpoint}
            disabled={
              !!busy || !p.ready || (p.task === "clean" && !text.trim())
            }
            onClick={() =>
              act(async () => {
                if (
                  !confirmMedia(
                    p,
                    p.task === "clean"
                      ? "النص الحالي"
                      : recording
                        ? "التسجيل كاملاً على مقاطع"
                        : "صورة الصفحة",
                  )
                )
                  return;
                setProgress(undefined);
                setBusy(p.task);
                try {
                  await persist();
                  setDraft(
                    await post("pages/" + source.id + "/" + number, {
                      task: p.task,
                      consent: true,
                      destination: p.endpoint,
                    }),
                  );
                } finally {
                  setBusy("");
                  setProgress(undefined);
                }
              })
            }
          >
            {names[p.task]}
            {p.task === "asr" || p.space ? " · " + p.provider : ""}
          </button>
        ))}
      </div>
      {options
        .filter((p) => !p.ready && !p.task.startsWith("gemini_"))
        .map((p) => (
          <small key={p.task} className="provider-note">
            {names[p.task]} · {p.reason}
          </small>
        ))}
      {busy && (
        <Meter
          label={progress?.message || "جارٍ تجهيز الاقتراح"}
          done={progress?.done}
          total={progress?.total}
        />
      )}
      {draft && (
        <div className="field">
          <label>
            اقتراح قابل للتعديل
            <textarea
              dir="auto"
              rows={6}
              value={draft.text}
              onChange={(e) => setDraft({ ...draft, text: e.target.value })}
            />
          </label>
          {draft.before !== text && <p>تغيّر النص. أعد الطلب.</p>}
          <div className="actions">
            <button
              className="button primary"
              disabled={draft.before !== text || !draft.text.trim()}
              onClick={() => {
                apply(draft.text);
                setDraft(undefined);
              }}
            >
              اعتماد كنص مصحّح
            </button>
            <button className="text-button" onClick={() => setDraft(undefined)}>
              رفض
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function gate(kind: string) {
  const and = kind === "AND",
    inv = kind === "NOT",
    xor = kind === "XOR";
  const path = inv
    ? "M80 25L170 75L80 125Z"
    : and
      ? "M80 25H130A50 50 0 0 1 130 125H80Z"
      : "M70 25Q120 75 70 125Q145 125 185 75Q145 25 70 25Z";
  const wire = inv
    ? "M30 75H80M186 75H250"
    : and
      ? "M30 50H80M30 100H80M180 75H250"
      : "M30 50H88.75M30 100H88.75M185 75H250";
  return (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 280 150"><g fill="none" stroke="black" stroke-width="2.5"><path d="' +
    path +
    '"/><path d="' +
    wire +
    '"/>' +
    (xor ? '<path d="M58 25Q108 75 58 125"/>' : "") +
    (inv ? '<circle cx="178" cy="75" r="8"/>' : "") +
    '</g><g font-size="16"><text x="9" y="' +
    (inv ? 80 : 55) +
    '">A</text>' +
    (inv ? "" : '<text x="9" y="105">B</text>') +
    '<text x="255" y="80">Y</text></g></svg>'
  );
}

export function VectorTools({
  block,
  apply,
  act,
}: {
  block: Block;
  apply: (svg: string) => void;
  act: Act;
}) {
  const ref = block.refs[0],
    spec = block.figure!;
  const [draft, setDraft] = useState(spec.svg || ""),
    [preview, setPreview] = useState(""),
    [busy, setBusy] = useState(false);
  useEffect(
    () => () => {
      if (preview) URL.revokeObjectURL(preview);
    },
    [preview],
  );
  useEffect(() => {
    setDraft(spec.svg || "");
    setPreview("");
  }, [spec.svg, ref?.source_id, ref?.page]);
  function edit(s: string) {
    setDraft(s);
    setPreview("");
  }
  const image = ref
    ? apiURL("/api/sources/" + ref.source_id + "/pages/" + ref.page + "/image")
    : "";
  return (
    <details className="vector-tools">
      <summary>رسم SVG قابل للتحرير · بوابات منطقية أو إعادة بناء</summary>
      {busy && <Meter label="تحضير الرسم للمراجعة" />}
      <p>
        اختر مرجع صورة أو PDF من أسفل العنصر. لتحديد جزء من الصفحة اضبط «قص من
        صفحة المصدر» أولاً. راجع الوصلات والإشارات قبل الاعتماد.
      </p>
      <div className="actions">
        {["AND", "OR", "XOR", "NOT"].map((k) => (
          <button
            className="button secondary small"
            disabled={busy}
            key={k}
            onClick={() => edit(gate(k))}
          >
            {k}
          </button>
        ))}
        <button
          className="button secondary small"
          disabled={!ref || busy}
          onClick={() =>
            act(async () => {
              const provider = (
                await api<Provider[]>("/studio/providers")
              ).find((p) => p.task === "svg")!;
              if (!confirmMedia(provider, "صورة الرسم من المرجع الأول")) return;
              setBusy(true);
              try {
                const result = await post(
                  "pages/" + ref.source_id + "/" + ref.page,
                  {
                    task: "svg",
                    consent: true,
                    crop: spec.crop,
                    destination: provider.endpoint,
                  },
                );
                edit(result.svg);
              } finally {
                setBusy(false);
              }
            })
          }
        >
          اقتراح من الصورة
        </button>
      </div>
      <label className="field">
        <span>شيفرة الرسم</span>
        <textarea
          rows={5}
          value={draft}
          dir="ltr"
          disabled={busy}
          onChange={(e) => edit(e.target.value)}
        />
      </label>
      <div className="studio-fields">
        {image && (
          <a href={image} target="_blank" rel="noreferrer">
            الأصل
            <img src={image} alt="صفحة المصدر" loading="lazy" />
          </a>
        )}
        {preview && (
          <a href={preview} download="figure.svg">
            تنزيل الرسم المراجع
            <img src={preview} alt="الرسم المقترح" />
          </a>
        )}
      </div>
      <div className="actions">
        <button
          className="button secondary"
          disabled={!draft || busy}
          onClick={() =>
            act(async () => {
              setBusy(true);
              try {
                const response = await apiRaw("/figures/preview", {
                  method: "POST",
                  body: JSON.stringify({
                    block: {
                      ...block,
                      figure: {
                        ...spec,
                        kind: "svg",
                        control: null,
                        svg: draft,
                      },
                    },
                  }),
                });
                setPreview(URL.createObjectURL(await response.blob()));
              } finally {
                setBusy(false);
              }
            })
          }
        >
          فحص وعرض
        </button>
        <button
          className="button primary"
          disabled={!preview || busy}
          onClick={() => apply(draft)}
        >
          اعتماد الرسم
        </button>
        <button className="text-button" onClick={() => edit(spec.svg || "")}>
          تجاهل
        </button>
      </div>
    </details>
  );
}
