import { Usage } from "./Usage";
import React, {
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import {
  Activity,
  ArrowLeft,
  Check,
  ChevronLeft,
  Clock3,
  Layers3,
  ScanText,
  Settings2,
  X,
  RefreshCw,
  FileCheck2,
  BookOpen,
  AudioLines,
  ChevronDown,
  ShieldCheck,
} from "lucide-react";
import { api } from "./api";
import { Source } from "./types";

export type Service = {
  task: string;
  provider: string;
  model: string;
  enabled: boolean;
  ready: boolean;
  reason: string;
  limit: string;
  fallback: string;
  endpoint: string;
  space: string;
  api_name: string;
  choices: string[];
  key_name: string;
  key_present: boolean;
  configured: boolean;
  connection: string;
  inference: string;
  access: string;
  listed: boolean | null;
  last_success: string;
  last_error: string;
  error_code: string;
};
type Work = {
  id: string;
  lecture_id: string;
  title: string;
  kind: string;
  action: string;
  progress: number;
  status: string;
  error: string;
  plan?: { total: number; saved: number; remaining: number; repaired: number;
    reused: number; max_bytes: number; max_output: number; attempt: string;
    failed?: number; failed_indices?: number[] };
  validation?: { count: number; part: number; parts: number; recoverable: boolean };
  label: string;
  total: number;
  succeeded: number;
  failed: number;
  elapsed: number;
  part: number;
  parts: number;
  proposals: number;
  updated: string;
  destination: string;
};
export const names: Record<string, string> = {
  author: "التأليف الأكاديمي",
  review: "المراجعة العلمية",
  style: "تحليل الأسلوب",
  revise: "تحرير العناصر",
  summary: "التلخيص",
  clean: "تنقيح النص",
  svg: "تحويل الرسوم إلى SVG",
  printed: "قراءة المطبوع",
  handwritten: "قراءة خط اليد",
  asr: "تفريغ الصوت",
  gemini_ocr: "قراءة الصور عبر Gemini",
  gemini_audio: "تفريغ بديل عبر Gemini",
  auto: "استخراج المحتوى",
  native: "استخراج النص الأصلي",
  tesseract: "القراءة المحلية",
  extract: "استخراج المصدر",
  export: "إعداد Word وPDF",
};
const labels: Record<string, string> = {
  done: "اكتملت",
  running: "قيد التنفيذ",
  queued: "في الانتظار",
  cancelled: "أُلغيت محلياً",
  failed: "تحتاج إلى متابعة",
  interrupted: "انقطع التشغيل",
};
export const post = (path: string, data: unknown = {}) =>
  api(path, { method: "POST", body: JSON.stringify(data) });
export const destination = (p: Service) =>
  [p.provider, p.model, p.endpoint].join("|");
export const isLive = (j: Work) => ["queued", "running"].includes(j.status);
export function useDesk(
  local: boolean,
  lid: string,
  act: (fn: () => Promise<any>) => Promise<any>,
  refresh: () => Promise<any>,
  go: (to: string) => void,
  flush: () => Promise<void>,
  jump: (id: string) => void,
) {
  const [all, setAll] = useState<Work[]>([]),
    [panel, setPanel] = useState(false),
    [item, setItem] = useState(""),
    [pick, setPick] = useState(""),
    [version, setVersion] = useState(0);
  const prev = useRef(""),
    serial = useRef(0);
  const jobs = all.filter((x) => x.lecture_id === lid);
  const live = all.some(isLive);
  const sync = async (force = false) => {
    if (!local) return;
    const ticket = ++serial.current,
      rows = await api<Work[]>("/production/activity");
    if (ticket !== serial.current) return;
    setAll(rows);
    const sig =
      lid +
      rows
        .filter((x) => x.lecture_id === lid)
        .map((x) => x.id + x.status + x.proposals)
        .join();
    if (force || sig !== prev.current) {
      if (prev.current || force) {
        await refresh();
        setVersion((x) => x + 1);
      }
      prev.current = sig;
    }
  };
  useEffect(() => {
    setPick("");
    if (local) act(() => sync());
  }, [lid]);
  useEffect(() => {
    if (!local) return;
    let busy = false;
    const poll = () => {
      if (!document.hidden && !busy) {
        busy = true;
        act(() => sync()).finally(() => (busy = false));
      }
    };
    const timer =
      live || panel ? setInterval(poll, live ? 1200 : 8000) : undefined;
    document.addEventListener("visibilitychange", poll);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", poll);
    };
  }, [live, panel, lid, local]);
  const open = (id = "") => {
    setItem(id);
    setPanel(true);
    act(() => sync());
  };
  const result = (id: string) => {
    setPanel(false);
    setPick(id);
    go("authoring");
  };
  return {
    jobs,
    all,
    panel,
    setPanel,
    item,
    setItem,
    pick,
    setPick,
    live,
    version,
    open,
    result,
    sync,
    act,
    go,
    flush,
    jump,
    lid,
  };
}
export const Desk = createContext<ReturnType<typeof useDesk>>(null!);
function duration(n: number) {
  return Math.floor(n / 60) + " د " + Math.floor(n % 60) + " ث";
}
export function Meter({
  label,
  elapsed = 0,
  done,
  total,
  detail = "",
  estimate = true,
  active = true,
}: {
  label: string;
  elapsed?: number;
  done?: number;
  total?: number;
  detail?: string;
  estimate?: boolean;
  active?: boolean;
}) {
  const [since, setSince] = useState(Date.now()),
    [now, setNow] = useState(Date.now());
  useEffect(() => {
    setSince(Date.now());
    if (!active) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [elapsed, active]);
  const seconds = elapsed + (active ? Math.max(0, now - since) / 1000 : 0);
  const measurable = !!total && done != null,
    eta =
      estimate &&
      active &&
      measurable &&
      done >= 2 &&
      done < total &&
      seconds >= 3
        ? (seconds * (total - done)) / done
        : null;
  return (
    <div className="ct-meter">
      <div role="status">
        <strong>{label}</strong>
        {measurable && (
          <bdi>
            {done} / {total} · {Math.floor((done * 100) / total)}%
          </bdi>
        )}
      </div>
      <progress
        aria-label={label}
        max={total || 1}
        value={measurable ? done : undefined}
      />
      <div>
        <span>{detail}</span>
        <small>
          الوقت المنقضي {duration(seconds)}
          {eta != null && " · المتبقي تقريباً " + duration(Math.ceil(eta))}
        </small>
      </div>
    </div>
  );
}
function JobRow({ j, inline = false }: { j: Work; inline?: boolean }) {
  const d = useContext(Desk),
    [busy, setBusy] = useState(false);
  const act = (action: string) =>
    d.act(async () => {
      setBusy(true);
      try {
        const recovery = action === "resume" && j.plan
          ? await api<{attempt: string; remaining: number}>("/production/job/" + j.id + "/resume-plan")
          : undefined;
        if (action === "resume" && j.destination && recovery?.remaining !== 0 &&
          !confirm((recovery ? "الطلبات المتبقية: " + recovery.remaining + ". " : "") +
            "استئناف الإرسال إلى " + j.destination + "؟ قد تُحتسب رسوم وفق حسابك.")) return;
        await post("/production/job/" + j.id + "/" + action, recovery || {});
        await d.sync(true);
      } finally {
        setBusy(false);
      }
    });
  const part = j.parts && j.total === 1,
    done = part
      ? j.part
      : j.kind === "batch"
        ? j.succeeded + j.failed
        : j.kind === "export"
          ? j.progress >= 100 ? 3 : j.progress >= 65 ? 2 : j.progress >= 25 ? 1 : 0
          : undefined,
    total = part ? j.parts : j.kind === "export" ? 3 : j.total;
  const current = d.lid === j.lecture_id;
  return (
    <article className={"ct-job " + j.status}>
      <div className="ct-flex">
        <strong>
          {names[j.action]} · {labels[j.status]}
        </strong>
        {!inline && (
          <small>
            {j.title} · {new Date(j.updated).toLocaleString("ar")}
          </small>
        )}
      </div>
      {j.status === "running" ? (
        <Meter
          label={
            j.label ||
            (j.kind === "export"
              ? j.progress >= 65
                ? "تحويل المستند إلى PDF وفحص الصفحات"
                : j.progress >= 25
                  ? "بناء مستند Word"
                  : "فحص المراجع والمعادلات"
              : "جارٍ تجهيز المدخلات")
          }
          elapsed={j.elapsed}
          done={done}
          total={total}
          estimate={j.kind === "batch"}
          detail={
            j.kind === "batch"
              ? part
                ? "مقاطع صوتية"
                : "نجح " + j.succeeded + " · تعثّر " + j.failed
              : j.kind === "export" ? "مراحل مكتملة" : ""
          }
        />
      ) : (
        j.status !== "queued" && (
          <small>
            {j.total > 0 &&
              "اكتمل " +
                j.succeeded +
                " من " +
                j.total +
                " · تعثّر " +
                j.failed +
                " · "}
            {duration(j.elapsed)}
          </small>
        )
      )}
      {j.plan && (
        <div role="status">
          <strong>الأجزاء المحفوظة {j.plan.saved} من {j.plan.total}</strong>
          <small> · الطلبات المتبقية {j.plan.remaining}
            {!!j.plan.failed && ` · متعثرة (${(j.plan.failed_indices || []).join("، ")})`}
            {j.plan.repaired > 0 && " · تصحيح محلي " + j.plan.repaired}
            {j.plan.reused > 0 && " · أُعيد استخدامها " + j.plan.reused}
          </small>
          {j.status === "interrupted" && <p>لن يُرسل أي طلب قبل موافقتك على الاستئناف.</p>}
        </div>
      )}
      {j.error && (
        <>
          <p role="alert">{j.error}</p>
          {j.validation && j.validation.parts > 1 && <p>
            الجزء {j.validation.part} من {j.validation.parts} · التأليف غير مكتمل.
            صحّح الجزء محلياً بلا إرسال. لن تتاح المعاينة حتى تكتمل الأجزاء وتجتاز الفحص.
          </p>}
          <details>
            <summary>بيانات المهمة</summary>
            <small>
              رقم المتابعة · <bdi>{j.id.slice(0, 10)}</bdi> ·{" "}
              {new Date(j.updated).toLocaleString("ar")}
            </small>
            {j.destination && (
              <small dir="ltr">
                {j.destination.split("|").slice(0, 2).join(" · ")}
              </small>
            )}
          </details>
        </>
      )}
      {j.status === "cancelled" && j.destination && (
        <small>
          تم تجاهل النتائج المتأخرة. قد يواصل المزوّد طلباً أُرسل مسبقاً.
        </small>
      )}
      <div className="actions">
        {(j.status === "queued" ||
          (j.status === "running" &&
            ["batch", "generation"].includes(j.kind))) && (
          <button
            disabled={busy}
            className="text-button"
            onClick={() => act("cancel")}
          >
            إلغاء المهمة
          </button>
        )}
        {j.validation && current && (
          <button className="button secondary small"
            onClick={() => inline ? d.open(j.id) : d.setItem(d.item === j.id ? "" : j.id)}>
            {j.validation.recoverable ? "فحص المسودة وإصلاحها محلياً" : "تفاصيل الأخطاء"}
          </button>
        )}
        {!j.validation?.recoverable && ["interrupted", "failed", "cancelled"].includes(j.status) && (
          <button
            disabled={busy}
            className="button secondary small"
            onClick={() => act("resume")}
          >
            <RefreshCw size={14} />
            {j.plan ? (j.plan.remaining ? "استئناف الأجزاء المتبقية" : "إعادة فحص الدمج محلياً")
              : j.kind === "batch"
              ? j.failed && j.failed + j.succeeded === j.total
                ? "إعادة المتعثر فقط"
                : "استئناف المتبقي"
              : "إعادة المحاولة"}
          </button>
        )}
        {j.kind === "generation" && j.status === "done" && current && (
          <button
            className="button primary small"
            onClick={() => d.result(j.id)}
          >
            مراجعة النتيجة
          </button>
        )}
        {j.kind === "batch" && (
          <button
            className="text-button"
            onClick={() =>
              inline ? d.open(j.id) : d.setItem(d.item === j.id ? "" : j.id)
            }
          >
            {j.proposals
              ? "مراجعة " + j.proposals + " اقتراحات"
              : "تفاصيل الصفحات"}
            <ChevronLeft size={15} />
          </button>
        )}
      </div>
      {!inline && j.id === d.item && (j.validation
        ? current && <CandidateRepair j={j} />
        : j.kind === "batch" && <JobDetail j={j} />)}
    </article>
  );
}
type Diagnostic = {
  evidence?: {page:number;source:string;excerpt:string};
  code: string;
  message: string;
  location: string;
  path: (string | number)[];
  range?: [number, number];
  block_id?: string;
};
type Candidate = {
  extracted?: string;
  original?: string;
  candidate: string;
  version: number;
  validated: boolean;
  expires: string;
  diagnostics: Diagnostic[];
};

function CandidateRepair({ j }: { j: Work }) {
  const d = useContext(Desk);
  const url = "/production/" + j.lecture_id + "/job/" + j.id + "/candidate";
  const [draft, setDraft] = useState<Candidate>();
  const [issues, setIssues] = useState<Diagnostic[]>([]);
  const [selected, select] = useState<Diagnostic>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const input = useRef<HTMLTextAreaElement>(null);
  const available = !!j.validation?.recoverable;
  useEffect(() => {
    let current = true;
    const load = async () => {
      try {
        if (available) {
          const value = await api<Candidate>(url);
          if (!current) return;
          setDraft(value);
          setIssues(value.diagnostics);
          select(value.diagnostics[0]);
        } else {
          const detail = await api("/production/job/" + j.id);
          if (current) setIssues(detail.diagnostics);
        }
      } catch (e) {
        if (current) setError((e as Error).message);
      }
    };
    void load();
    return () => {
      current = false;
    };
  }, [url, available]);

  // Only navigate paths supplied by the validator. Malformed or duplicate-key
  // responses remain plain text until the server has decoded them strictly.
  let root: any;
  if (draft && !issues.some((i) => i.code === "json.invalid")) {
    try {
      root = JSON.parse(draft.candidate);
    } catch {
      /* raw editor */
    }
  }
  const path = selected?.path ?? [];
  const key = path.at(-1);
  const parent = path
    .slice(0, -1)
    .reduce<any>(
      (node, k) => (node && Object.hasOwn(node, k) ? node[k] : undefined),
      root,
    );
  const field =
    key !== undefined &&
    parent &&
    Object.hasOwn(parent, key) &&
    typeof parent[key] === "string" &&
    (selected?.code.startsWith("math.") || selected?.code === "source.quote");
  const value = field ? parent[key!] : (draft?.candidate ?? "");
  const groups = new Map<string, Diagnostic[]>();
  for (const issue of issues) {
    const group = groups.get(issue.message) ?? [];
    group.push(issue);
    groups.set(issue.message, group);
  }
  const open = (issue: Diagnostic) => {
    select(issue);
    requestAnimationFrame(() => {
      const area = input.current;
      if (!area) return;
      area.focus();
      if (issue.range) {
        const offsets = issue.range.map(
          (n) => Array.from(area.value).slice(0, n).join("").length,
        );
        area.setSelectionRange(offsets[0], offsets[1]);
      }
    });
  };
  const submit = async (discard: boolean) => {
    if (!draft || busy) return;
    if (
      discard &&
      !confirm("حذف المسودة المعزولة نهائياً؟ لن تتغيّر المحاضرة.")
    )
      return;
    setBusy(true);
    setError("");
    try {
      if (discard) {
        await api(url + "?version=" + draft.version, { method: "DELETE" });
        d.setItem("");
      } else {
        const reply = await post(url, {
          candidate: draft.candidate,
          version: draft.version,
        });
        if (reply.ready || reply.remaining) {
          d.setItem("");
        } else {
          setDraft({ ...draft, ...reply });
          setIssues(reply.diagnostics);
          select(reply.diagnostics[0]);
        }
      }
      await d.sync();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="ct-detail">
      {error && <p role="alert">{error}</p>}
      {issues.length > 0 && (
        <strong>
          عدد الأخطاء {issues.length} · العناصر المتأثرة{" "}
          {
            new Set(
              issues
                .filter((i) => i.path[2] === "blocks")
                .map((i) => i.path.slice(0, 4).join("/")),
            ).size
          }
        </strong>
      )}
      {Array.from(groups, ([message, group]) => (
        <details open key={message}>
          <summary>
            {message} ({group.length})
          </summary>
          {group.map((issue, index) => {
            const si = issue.path[1];
            const title = typeof si === "number" && root?.sections?.[si]?.title;
            return (
              <div key={index}>
                <button
                  type="button"
                  className="text-button"
                  disabled={!draft || busy}
                  aria-pressed={selected === issue}
                  onClick={() => open(issue)}
                >
                  {typeof title === "string" && <bdi>{title} · </bdi>}
                  {issue.location}
                </button>
              </div>
            );
          })}
        </details>
      ))}
      {!available && <small>لم تعد المسودة المعزولة متاحة.</small>}
      {available && draft && (
        <>
          {selected?.evidence && <div>
            النص المعتمد · صفحة {selected.evidence.page} · <bdi>{selected.evidence.source}</bdi>
            <pre className="ct-evidence" dir="auto">{selected.evidence.excerpt}</pre>
          </div>}
          {draft.original && <details><summary>الرد الأصلي المعزول</summary>
            <pre className="ct-evidence" dir="ltr">{draft.original}</pre></details>}
          {draft.extracted && <button className="text-button" disabled={busy}
            onClick={()=>{select(undefined);setDraft({...draft,candidate:draft.extracted!,extracted:undefined,validated:false})}}>
            استخراج JSON للفحص المحلي
          </button>}
          <label className="field">
            {field ? selected?.location : "نص JSON للمسودة المعزولة"}
            <textarea
              ref={input}
              dir={field ? "auto" : "ltr"}
              rows={field ? 5 : 10}
              disabled={busy}
              spellCheck={false}
              value={value}
              onChange={(event) => {
                const text = event.target.value;
                if (field) parent[key!] = text;
                else select(undefined);
                setDraft({
                  ...draft,
                  validated: false,
                  extracted: undefined,
                  candidate: field ? JSON.stringify(root) : text,
                });
              }}
            />
          </label>
          {field && (
            <button className="text-button" onClick={() => select(undefined)}>
              تحرير JSON كاملاً
            </button>
          )}
          <small>
            الفحص محلي بلا إرسال. يحفظ تعديلات المسودة فقط. تنتهي صلاحيتها في{" "}
            {new Date(draft.expires).toLocaleString("ar")}.
          </small>
          {draft.validated && (
            <p role="status">
              اجتاز الجزء الفحص المحلي. لا يمكن استيراده منفرداً.
            </p>
          )}
          <div className="actions">
            <button
              className="button primary small"
              disabled={busy}
              onClick={() => submit(false)}
            >
              {busy ? "جارٍ التنفيذ…" : "إعادة الفحص محلياً"}
            </button>
            <button
              className="text-button"
              disabled={busy}
              onClick={() => submit(true)}
            >
              حذف المسودة
            </button>
          </div>
        </>
      )}
    </div>
  );
}
function Changes({ before, after }: { before: string; after: string }) {
  const a = before.split(/(\s+)/),
    b = after.split(/(\s+)/);
  let left = 0,
    right = 0;
  while (left < a.length && left < b.length && a[left] === b[left]) left++;
  while (
    right < a.length - left &&
    right < b.length - left &&
    a[a.length - right - 1] === b[b.length - right - 1]
  )
    right++;
  if (left === a.length && left === b.length)
    return <small>النص مطابق للأصل</small>;
  return (
    <pre dir="auto">
      {b.slice(0, left).join("")}
      <del>{a.slice(left, a.length - right).join("")}</del>
      <ins>{b.slice(left, b.length - right).join("")}</ins>
      {b.slice(b.length - right).join("")}
    </pre>
  );
}
function JobDetail({ j }: { j: Work }) {
  const [items, set] = useState<any[]>([]),
    d = useContext(Desk);
  const load = async () => set((await api("/production/job/" + j.id)).items);
  useEffect(() => {
    d.act(load);
  }, [j.id, j.status, j.proposals]);
  const approve = (seq?: number) =>
    d.act(async () => {
      if (
        !confirm(
          "اعتماد " +
            (seq ? "هذا الاقتراح" : "كل الاقتراحات المتبقية") +
            " كنص مصحّح؟ يبقى الاستخراج الأصلي محفوظاً.",
        )
      )
        return;
      await d.flush();
      await post("/production/job/" + j.id + "/approve", {
        items: seq ? [seq] : null,
      });
      await load();
      await d.sync(true);
    });
  return (
    <div className="ct-detail">
      {!!j.proposals && (
        <button className="button primary small" onClick={() => approve()}>
          اعتماد المقترحات دفعة واحدة
        </button>
      )}
      {items.map((i) => (
        <details open={i.state === "failed"} key={i.seq}>
          <summary>
            {i.name} · ص {i.num} ·{" "}
            {
              (
                {
                  failed: "تعثّرت",
                  saved: "محفوظة",
                  pending: "بانتظار المعالجة",
                  approved: "معتمدة",
                  proposal: "اقتراح جديد",
                } as any
              )[i.state]
            }
          </summary>
          {i.error && <p>{i.error}</p>}
          {i.original && (
            <>
              <b>التغييرات المقترحة</b>
              <Changes before={i.original} after={i.output} />
              <details>
                <summary>قبل المعالجة</summary>
                <pre dir="auto">{i.original}</pre>
              </details>
            </>
          )}
          {i.output && (
            <>
              <b>النتيجة</b>
              <pre dir="auto">{i.output}</pre>
            </>
          )}
          {i.state === "proposal" && (
            <button
              className="button secondary small"
              onClick={() => approve(i.seq)}
            >
              اعتماد الصفحة
            </button>
          )}
        </details>
      ))}
    </div>
  );
}
export function ActivityCenter() {
  const d = useContext(Desk),
    ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (d.panel) ref.current?.showModal();
    else ref.current?.close();
  }, [d.panel]);
  useEffect(() => {
    if (d.item)
      ref.current
        ?.querySelector(".ct-detail")
        ?.parentElement?.scrollIntoView({ block: "start" });
  }, [d.item, d.panel]);
  return (
    <dialog
      className="ct-drawer"
      aria-label="نشاط المعالجة"
      ref={ref}
      onClose={() => d.setPanel(false)}
    >
      <div className="ct-flex">
        <h2>النشاط</h2>
        <button
          className="icon-button"
          aria-label="إغلاق النشاط"
          onClick={() => d.setPanel(false)}
        >
          <X />
        </button>
      </div>
      <p>آخر 50 مهمة على الجهاز. افتح المحاضرة المعنيّة لمراجعة مسوداتها.</p>
      {d.all.map((j) => (
        <JobRow key={j.id} j={j} />
      ))}
      {!d.all.length && <p>لا توجد مهام بعد.</p>}
    </dialog>
  );
}
export function Latest({ kind }: { kind: string }) {
  const d = useContext(Desk),
    j = d.jobs.find((j) => j.kind === kind);
  return j ? <JobRow j={j} inline /> : null;
}
export function Workflow({
  tab,
  usable,
  blocks,
  count,
  exported,
}: {
  tab: string;
  usable: number;
  blocks: number;
  count: number;
  exported: boolean;
}) {
  const d = useContext(Desk);
  const stages = [
    ["sources", "المصادر", usable > 0],
    ["authoring", "التأليف والمراجعة", blocks > 0],
    ["editor", "التحرير", blocks > 0],
    ["export", "التصدير", exported],
  ] as const;
  const next =
    tab === "sources"
      ? usable
        ? "authoring"
        : ""
      : tab === "authoring"
        ? "editor"
        : tab === "editor"
          ? "export"
          : "";
  return (
    <div className="ct-guide">
      <nav aria-label="مراحل إعداد المحاضرة">
        {stages.map(([id, text, ok], i) => (
          <button
            key={id}
            aria-label={text}
            onClick={() => d.go(id)}
            aria-current={id === tab ? "step" : undefined}
          >
            <i>
              {ok && tab !== id && id !== "authoring" && id !== "editor" ? (
                <Check size={15} />
              ) : (
                i + 1
              )}
            </i>
            {text}
          </button>
        ))}
      </nav>
      {next ? (
        <button className="button primary small" onClick={() => d.go(next)}>
          {next === "authoring"
            ? "تأليف المحاضرة"
            : next === "editor"
              ? "فتح المحرّر"
              : "معاينة وتصدير"}
          <ArrowLeft size={16} />
        </button>
      ) : tab === "sources" ? (
        <strong>
          {count ? "استخرج المحتوى أو اكتب النص" : "ابدأ بإضافة ملفاتك"}
        </strong>
      ) : null}
    </div>
  );
}

const options: Record<string, string> = {
  auto: "تلقائي · النص أولاً ثم الصور",
  native: "النص المضمّن فقط",
  printed: "مطبوع · PaddleOCR",
  handwritten: "خط اليد · Baseer",
  gemini_ocr: "قراءة الصور · Gemini",
  tesseract: "محلي · Tesseract",
  clean: "تنقيح النص المستخرج",
  manual: "إدخال يدوي أو تفريغ مرفق",
  asr: "تفريغ عربي · Cohere",
  gemini_audio: "تفريغ بديل · Gemini",
};
export const audioKind = (kind: string) =>
  ["mp3", "mpeg", "mpga", "wav", "aac", "m4a", "ogg", "flac", "webm"].includes(
    kind,
  );
export function BatchBar({
  source,
  files,
  page,
}: {
  source: Source;
  files: Source[];
  page: number;
}) {
  const d = useContext(Desk),
    sound = audioKind(source.kind);
  const [method, setMethod] = useState(sound ? "asr" : "auto"),
    [scan, setScan] = useState(localStorage.getItem("ct-scan") || "printed"),
    [scope, setScope] = useState("file"),
    [chosen, setChosen] = useState([source.id]),
    [pages, setPages] = useState(""),
    [paragraphs, setParagraphs] = useState(""),
    [replace, setReplace] = useState(false),
    [busy, setBusy] = useState(false),
    [providers, setProviders] = useState<Service[]>([]);
  useEffect(() => {
    d.act(async () => setProviders(await api("/studio/providers")));
  }, []);
  const [failed, setFailed] = useState<number[]>([]);
  useEffect(() => {
    let mounted = true;
    d.act(async () => {
      const v = await api("/production/source/" + source.id + "/failed");
      if (mounted) setFailed(v);
    });
    return () => {
      mounted = false;
    };
  }, [source.id, d.version]);
  const list = files.filter((f) => audioKind(f.kind) === sound);
  const ids =
    scope === "all"
      ? list.map((f) => f.id)
      : scope === "some"
        ? chosen
        : [source.id];
  const task = method === "auto" ? scan : method;
  const visual = files.some(
    (f) =>
      ids.includes(f.id) &&
      ["pdf", "jpg", "png", "jpeg", "webp"].includes(f.kind),
  );
  const p =
    method === "auto" && !visual
      ? undefined
      : providers.find((v) => v.task === task);
  const running = d.jobs.some((j) => j.kind === "batch" && isLive(j));
  const option = (id: string) => (
    <option
      key={id}
      value={id}
      disabled={
        id === "handwritten" && !providers.find((v) => v.task === id)?.ready
      }
    >
      {options[id]}
      {id === "handwritten" && !providers.find((v) => v.task === id)?.ready
        ? " · غير متاح"
        : ""}
    </option>
  );
  async function start() {
    if (!ids.length) throw Error("اختر ملفاً على الأقل.");
    if (scope === "range" && !pages.trim()) throw Error("أدخل نطاق الصفحات.");
    if (
      p &&
      !confirm(
        (method === "auto"
          ? "سيُستخرج النص محلياً أولاً. قد تُرسل صور الصفحات غير المقروءة فقط."
          : "ستُعالَج مواد النطاق المحدد.") +
          "\n" +
          p.provider +
          " · " +
          p.model +
          "\n" +
          p.endpoint +
          "\n" +
          (p.space ? "مساحة خارجية. تجنّب المحتوى الخاص.\n" : "") +
          p.limit +
          "\nقد تُحتسب رسوم. هل توافق على معالجة الدفعة؟",
      )
    )
      return;
    setBusy(true);
    try {
      await d.flush();
      await post("/production/" + d.lid + "/batch", {
        sources: ids,
        method,
        scan,
        failed_only: scope === "failed",
        replace: replace || scope === "page",
        pages: scope === "range" ? pages : scope === "page" ? String(page) : "",
        paragraphs: method === "clean" ? paragraphs : "",
        consent: !!p,
        destination: p ? destination(p) : "",
      });
      await d.sync(true);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="ct-batch">
      <div className="ct-formline">
        <label className="field">
          النطاق
          <select value={scope} onChange={(e) => setScope(e.target.value)}>
            <option value="file">
              {sound ? "التسجيل كاملاً" : "الملف كاملاً"} · {source.page_count}
            </option>
            {!sound && (
              <>
                <option value="page">الصفحة الحالية · {page}</option>
                <option value="range">نطاق صفحات</option>
                {failed.length > 0 && (
                  <option value="failed">
                    الصفحات المتعثرة فقط · {failed.length}
                  </option>
                )}
              </>
            )}
            {list.length > 1 && (
              <>
                <option value="all">
                  {sound ? "كل التسجيلات" : "كل المستندات"} · {list.length}
                </option>
                <option value="some">ملفات محدّدة</option>
              </>
            )}
          </select>
        </label>
        <label className="field">
          طريقة المعالجة
          <select value={method} onChange={(e) => setMethod(e.target.value)}>
            {(sound
              ? ["asr", "gemini_audio", "clean", "manual"]
              : Object.keys(options).slice(0, 8)
            ).map(option)}
          </select>
        </label>
        {method === "auto" && visual && (
          <label className="field">
            للصفحات المصوّرة
            <select
              value={scan}
              onChange={(e) => {
                setScan(e.target.value);
                localStorage.setItem("ct-scan", e.target.value);
              }}
            >
              {["printed", "handwritten", "gemini_ocr", "tesseract"].map(
                option,
              )}
            </select>
          </label>
        )}
        {method !== "manual" && (
          <button
            className="button primary"
            disabled={!providers.length || busy || running || (!!p && !p.ready)}
            onClick={() => d.act(start)}
          >
            {sound ? <AudioLines size={17} /> : <ScanText size={17} />}
            {running
              ? "المعالجة جارية"
              : method === "clean"
                ? "اقتراح التنقيح"
                : sound
                  ? "تفريغ التسجيل"
                  : scope === "page"
                    ? "إعادة قراءة الصفحة"
                    : "استخراج المحتوى"}
          </button>
        )}
      </div>
      {scope === "some" && (
        <div className="actions">
          {list.map((f) => (
            <label key={f.id}>
              <input
                type="checkbox"
                checked={chosen.includes(f.id)}
                onChange={() =>
                  setChosen(
                    chosen.includes(f.id)
                      ? chosen.filter((x) => x !== f.id)
                      : [...chosen, f.id],
                  )
                }
              />
              {f.name}
            </label>
          ))}
        </div>
      )}
      {scope === "range" && (
        <label className="field">
          أرقام الصفحات
          <input
            dir="ltr"
            placeholder="1-3, 5, 9"
            value={pages}
            onChange={(e) => setPages(e.target.value)}
          />
        </label>
      )}
      {method === "manual" ? (
        <p>
          اكتب في النص المصحح أدناه أو ارفع ملفاً نصياً واختر «تفريغ خارجي» من
          خيارات الرفع.
        </p>
      ) : method === "clean" ? (
        <label className="field">
          فقرات محددة من كل صفحة، يفصل بينها سطر فارغ
          <input
            dir="ltr"
            value={paragraphs}
            onChange={(e) => setParagraphs(e.target.value)}
            placeholder="1-2, 4 · فارغ لكل الفقرات"
          />
        </label>
      ) : scope !== "page" ? (
        <label className="checkbox">
          <input
            type="checkbox"
            checked={replace}
            onChange={(e) => setReplace(e.target.checked)}
          />
          تضمين الصفحات المعالجة كاقتراحات منفصلة
        </label>
      ) : (
        <small>سيبقى نصّك الحالي إلى أن تعتمد البديل.</small>
      )}
      {p && !p.ready && (
        <p>
          {p.reason}{" "}
          <button className="text-button" onClick={() => d.go("providers")}>
            إعداد الخدمات
          </button>
        </p>
      )}
      {failed.length > 0 && (
        <div className="ct-warn">
          تعثّرت الصفحات {failed.slice(0, 20).join("، ")}
          {failed.length > 20 ? "…" : ""}{" "}
          <button className="text-button" onClick={() => setScope("failed")}>
            تحديد المتعثّر
          </button>
        </div>
      )}
      <Latest kind="batch" />
    </div>
  );
}
const choices = ["gemini-3.8-flash", "gemini-3.5-flash-lite"];
export function SettingsPage() {
  const d = useContext(Desk),
    [items, setItems] = useState<Service[]>([]),
    [busy, setBusy] = useState(""),
    [filter, setFilter] = useState("all");
  const load = async () => setItems(await api("/studio/providers"));
  useEffect(() => {
    d.act(load);
  }, []);
  function run(p: Service, action: string, body: any = {}) {
    if (
      action === "sample" &&
      !confirm(
        "اختبار توليد قصير عبر " +
          p.model +
          " بعينة OK فقط. لا تُرسل مواد دراسية. قد يستهلك حصة أو تترتب رسوم. متابعة؟",
      )
    )
      return;
    d.act(async () => {
      setBusy(p.task);
      try {
        await post("/studio/providers/" + p.task + "/" + action, body);
        await load();
        window.dispatchEvent(new Event("ct-usage"));
      } finally {
        setBusy("");
      }
    });
  }
  return (
    <div className="ct-settings">
      <div className="page-heading">
        <div>
          <span className="eyebrow">إعدادات الاستوديو</span>
          <h1>خدمات الذكاء الاصطناعي</h1>
          <p>
            اختر خدمة كل مهمة. تبقى المفاتيح في ملف <bdi>.env</bdi> على جهازك.
            لا يتغيّر المزوّد تلقائياً.
          </p>
        </div>
        <Settings2 size={29} />
      </div>
      <div className="segmented">
        {Object.entries({
          all: "جميع المهام",
          Gemini: "Gemini",
          Cohere: "Cohere",
          "Hugging Face": "Hugging Face",
        }).map(([v, t]) => (
          <button
            key={v}
            className={filter === v ? "active" : ""}
            onClick={() => setFilter(v)}
          >
            {t}
          </button>
        ))}
      </div>
      <p>
        يفحص الاتصال بيانات الخدمة فقط. نتائج الفحص والتوليد تخص جلسة الخادم
        الحالية. راجع الفوترة في حسابك قبل إرسال أي طلب.
      </p>
      <Usage settings />
      <section className="panel">
        {items
          .filter((p) => filter === "all" || p.provider === filter)
          .map((p) => (
            <article key={p.task} className="ct-service">
              <div className="ct-flex">
                <h3>{names[p.task]}</h3>
                <span className="pill">
                  {!p.enabled ? "معطّل" : p.ready ? "مفعّل" : "بحاجة إلى إعداد"}
                </span>
              </div>
              <div className="ct-flex">
                <div>
                  <bdi>{p.provider}</bdi> ·{" "}
                  {p.provider === "Gemini" ? (
                    <select
                      aria-label={"نموذج " + names[p.task]}
                      dir="ltr"
                      disabled={!!busy}
                      value={p.model}
                      onChange={(e) =>
                        run(p, "model", { model: e.target.value })
                      }
                    >
                      {[...new Set([...choices, p.model])].map((m) => (
                        <option key={m}>{m}</option>
                      ))}
                    </select>
                  ) : (
                    <bdi>{p.model}</bdi>
                  )}
                </div>
                <div className="actions">
                  {p.endpoint && (
                    <button
                      className="button secondary small"
                      disabled={!p.ready || !!busy}
                      onClick={() => run(p, "test")}
                    >
                      اختبار الاتصال
                    </button>
                  )}
                  {p.provider === "Gemini" && (
                    <button
                      className="button secondary small"
                      disabled={!p.ready || !!busy}
                      onClick={() => run(p, "sample", { consent: true })}
                    >
                      تجربة التوليد
                    </button>
                  )}
                </div>
              </div>
              {p.reason && <p>{p.reason}</p>}
              {p.provider === "Hugging Face" && p.space && (
                <p>
                  المساحة · <bdi>{p.space}</bdi>
                </p>
              )}
              {busy === p.task ? (
                <Meter label="جارٍ تنفيذ الطلب" />
              ) : (
                <div className="ct-facts">
                  <span>
                    {p.configured ? "الوجهة محددة" : "الوجهة غير محددة"}
                  </span>
                  {p.key_name && (
                    <span>
                      {p.key_present
                        ? "المفتاح موجود"
                        : p.provider === "Hugging Face"
                          ? "دخول زائر"
                          : "المفتاح غائب"}
                    </span>
                  )}
                  <span>{p.connection}</span>
                  {p.listed !== null && (
                    <span>{p.listed ? "النموذج مدرج" : "لم يظهر النموذج"}</span>
                  )}
                  <span>{p.access}</span>
                </div>
              )}
              {p.last_success && (
                <small>
                  آخر نجاح · {new Date(p.last_success).toLocaleString("ar")}
                </small>
              )}
              {p.last_error && (
                <p className="ct-warn" role="alert">
                  {p.last_error}
                </p>
              )}
              <details key={p.endpoint}>
                <summary>الحدود والبدائل والإعداد المتقدم</summary>
                <p>{p.limit}</p>
                <p>البديل · {p.fallback}</p>
                <small dir="ltr">{p.endpoint}</small>
                {p.provider === "Gemini" && (
                  <form
                    className="actions"
                    onSubmit={(e) => {
                      e.preventDefault();
                      run(p, "model", {
                        model: new FormData(e.currentTarget).get("model"),
                      });
                    }}
                  >
                    <input
                      aria-label="معرّف مخصّص"
                      name="model"
                      defaultValue={p.model}
                      dir="ltr"
                    />
                    <button
                      className="button secondary small"
                      disabled={!!busy}
                    >
                      حفظ الاختيار
                    </button>
                    <button
                      type="button"
                      className="text-button"
                      onClick={() => run(p, "model", { model: "" })}
                    >
                      الرجوع لإعداد الخادم
                    </button>
                  </form>
                )}
                {p.provider === "Hugging Face" && (
                  <>
                    <p>
                      اختر مساحة موثوقة تعلن النموذج نفسه. التغيير لهذه الجلسة
                      فقط.
                    </p>
                    {p.choices.map((name) => (
                      <button
                        className="text-button"
                        key={name}
                        onClick={() => run(p, "space", { space: name })}
                      >
                        {name}
                      </button>
                    ))}
                    <form
                      className="ct-formline"
                      onSubmit={(e) => {
                        e.preventDefault();
                        run(
                          p,
                          "space",
                          Object.fromEntries(new FormData(e.currentTarget)),
                        );
                      }}
                    >
                      <label className="field">
                        المساحة
                        <input
                          name="space"
                          dir="ltr"
                          placeholder="owner/space"
                          defaultValue={p.space}
                          required
                        />
                      </label>
                      <label className="field">
                        المسار
                        <input
                          name="api_name"
                          dir="ltr"
                          defaultValue={p.api_name || "/predict"}
                          required
                        />
                      </label>
                      <button
                        className="button secondary small"
                        disabled={!!busy}
                      >
                        تطبيق
                      </button>
                      <button
                        type="button"
                        className="text-button"
                        onClick={() => run(p, "space", { space: "" })}
                      >
                        استعادة
                      </button>
                    </form>
                  </>
                )}
              </details>
            </article>
          ))}
      </section>
    </div>
  );
}
