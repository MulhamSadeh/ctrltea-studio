import React, { useEffect, useState } from "react";
import { api } from "./api";

const labels = {
  daily_requests: "طلبات يومياً",
  rpm: "طلبات في الدقيقة",
  daily_tokens: "رموز يومياً",
};
type Limit = keyof typeof labels;
type Row = {
  provider: string;
  model: string;
  limits: Partial<Record<Limit, number | null>>;
  today: number;
  minute: number;
  tokens: number | null;
  minute_tokens: number | null;
  unknown: number;
  minute_unknown: number;
  probes: number;
  error: string | null;
  last: number;
  cooldown: number | null;
};
type Report = { now: number; models: Row[] };
const key = (r: Row) => r.provider + " · " + r.model;
const fields = Object.keys(labels) as Limit[];

function measured(n: number | null, missing: number) {
  if (!missing) return String(n ?? 0);
  return n === null ? "غير متاحة" : n + " (جزئي)";
}

function Status({ row, now }: { row: Row; now: number }) {
  const wait = Math.ceil((row.cooldown ?? 0) - now);
  const remaining = fields.flatMap((k) => {
    const cap = row.limits[k];
    if (!cap) return [];
    if (k === "daily_tokens" && row.unknown) return ["رصيد الرموز غير معروف"];
    const used =
      k === "rpm"
        ? row.minute
        : k === "daily_tokens"
          ? (row.tokens ?? 0)
          : row.today;
    return [Math.max(0, cap - used) + " " + labels[k]];
  });
  return (
    <>
      <span>
        اليوم {row.today} طلب · الرموز {measured(row.tokens, row.unknown)}
      </span>
      <span>
        آخر دقيقة {row.minute} طلب · الرموز{" "}
        {measured(row.minute_tokens, row.minute_unknown)}
      </span>
      {wait > 0 ? (
        <strong>
          مهلة المزوّد ·{" "}
          <bdi>
            {Math.floor(wait / 60)}:{String(wait % 60).padStart(2, "0")}
          </bdi>
        </strong>
      ) : row.error === "rate_limit" ? (
        <strong>
          {row.cooldown
            ? "انتهت المهلة · استأنف يدوياً"
            : "آخر طلب تجاوز الحد · مهلة غير معلنة"}
        </strong>
      ) : row.error === "quota" || row.error === "free_quota" ? (
        <strong>نفدت الحصة · راجع حسابك</strong>
      ) : row.error === "billing" ? (
        <strong>راجع الفوترة</strong>
      ) : null}
      {remaining.length ? (
        <span>المتبقي المحلي التقديري · {remaining.join("، ")}</span>
      ) : (
        <span>الحصة المتبقية الرسمية غير متاحة من المزوّد</span>
      )}
    </>
  );
}

function Limits({ row }: { row: Row }) {
  const [notice, setNotice] = useState("");
  const [saving, setSaving] = useState(false);
  return (
    <form
      className="ct-caps"
      onChange={() => setNotice("")}
      onSubmit={async (e) => {
        e.preventDefault();
        const data = new FormData(e.currentTarget);
        const caps = Object.fromEntries(
          fields.map((k) => [k, data.get(k) ? Number(data.get(k)) : null]),
        );
        setSaving(true);
        try {
          await api("/studio/usage/limits", {
            method: "PUT",
            body: JSON.stringify({
              provider: row.provider,
              model: row.model,
              ...caps,
            }),
          });
          window.dispatchEvent(new Event("ct-usage"));
          setNotice("حُفظت الحدود المحلية");
        } catch (error) {
          setNotice((error as Error).message);
        } finally {
          setSaving(false);
        }
      }}
    >
      {fields.map((k) => (
        <label key={k}>
          {labels[k]}
          <input
            name={k}
            type="number"
            dir="ltr"
            min="1"
            step="1"
            max="1000000000000"
            defaultValue={row.limits[k] ?? ""}
            placeholder="بلا حد"
          />
        </label>
      ))}
      <button className="button small" disabled={saving}>
        حفظ الحدود
      </button>
      <span role="status">{notice}</span>
    </form>
  );
}

export function Usage({ settings = false }: { settings?: boolean }) {
  const [report, setReport] = useState<Report>();
  const [choice, choose] = useState("");
  const [now, tick] = useState(0);
  const [failed, fail] = useState(false);
  useEffect(() => {
    let sequence = 0;
    let offset = 0;
    const load = async () => {
      const id = ++sequence;
      try {
        const data = await api<Report>("/studio/usage");
        if (sequence !== id) return;
        offset = data.now - Date.now() / 1000;
        tick(data.now);
        setReport(data);
        fail(false);
      } catch {
        if (sequence === id) fail(true);
      }
    };
    void load();
    const clock = setInterval(() => tick(Date.now() / 1000 + offset), 1000);
    const refresh = setInterval(load, 10000);
    window.addEventListener("ct-usage", load);
    return () => {
      sequence++;
      clearInterval(clock);
      clearInterval(refresh);
      window.removeEventListener("ct-usage", load);
    };
  }, []);
  const rows = report?.models ?? [];
  const row =
    rows.find((r) => key(r) === choice) ??
    rows.reduce<Row | undefined>(
      (best, r) => (!best || r.last > best.last ? r : best),
      undefined,
    );
  if (failed)
    return <div className="ct-usage">تعذّر تحديث قياسات الاستخدام</div>;
  if (!row) return null;
  return (
    <section
      className={settings ? "ct-usage-settings panel" : "ct-usage"}
      aria-label={settings ? "حدود الاستخدام المحلية" : "الاستخدام والحدود"}
    >
      {settings && <h3>حدود الاستخدام المحلية لكل نموذج</h3>}
      <div className="ct-usage-line">
        <select
          dir="ltr"
          aria-label={settings ? "نموذج الحدود" : "نموذج الاستخدام"}
          value={key(row)}
          onChange={(e) => choose(e.target.value)}
        >
          {rows.map((r) => (
            <option key={key(r)}>{key(r)}</option>
          ))}
        </select>
        <Status row={row} now={now} />
      </div>
      {settings && (
        <>
          <p>
            اترك الحقل فارغاً لإلغاء الحد. يبدأ اليوم عند منتصف الليل محلياً.
            فحوص الاتصال اليوم ({row.probes}) مستثناة من جميع الحدود. تجربة
            التوليد تُحسب طلباً.
          </p>
          <p>
            يُمنع الطلب التالي عند بلوغ الحد المقاس. قد يتجاوزه الرد الأخير أو
            يغيب عدد الرموز عن بعض الردود. الحدود محلية ولا تمثّل حصة الحساب
            الرسمية.
          </p>
          <Limits key={key(row)} row={row} />
        </>
      )}
    </section>
  );
}
