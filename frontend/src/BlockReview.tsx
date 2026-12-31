import React, { useRef, useState } from "react";
import { Check, RefreshCw } from "lucide-react";
import { Block, Section,labels } from "./types";
import { AuthorPreferences, preferencesError } from "./AuthorPreferences";

export function BlockReview({block, resolve}: {block: Block; resolve: (value: boolean) => void}) {
  const [skipped, setSkipped] = useState(false);
  const panel = useRef<HTMLDivElement>(null);
  if (!block.issue.trim()) return null;

  if (block.issue_resolved || skipped) {
    return <button className="text-button review-reopen" onClick={() => {
      setSkipped(false);
      if (block.issue_resolved) resolve(false);
    }}>
      {block.issue_resolved ? "تمت المراجعة" : "مؤجّل لهذه الجلسة"} · إعادة فتح
    </button>;
  }

  function correct() {
    const form = panel.current?.closest(".block")?.querySelector(".block-form");
    const field = form?.querySelector<HTMLElement>("textarea, input:not([aria-label='عنوان اختياري']), select");
    field?.focus();
    field?.scrollIntoView({block: "center"});
  }

  return <div ref={panel} className="review-note">
    <strong>ملاحظة للمراجعة</strong>
    <p dir="auto">{block.issue}</p>
    {block.correction && <p dir="auto">المقترح · <bdi>{block.correction}</bdi></p>}
    <div className="actions">
      <button className="button primary small" onClick={() => resolve(true)}>
        <Check size={15}/>قبول المراجعة
      </button>
      <button className="button secondary small" onClick={correct}>تصحيح</button>
      <button className="text-button" onClick={() => setSkipped(true)}>تخطّي</button>
      <small>القبول يسجّل إتمام المراجعة فقط. عدّل النص يدويًا قبل القبول.</small>
    </div>
  </div>;
}

export function Regenerate({run}: {run: (preferences: string) => Promise<unknown>}) {
  const [busy, setBusy] = useState(false);
  const [preferences, setPreferences] = useState("");
  const error = preferencesError(preferences);
  return <>
    <details>
      <summary>توجيهات العنصر{error ? " · تجاوز الحد" : preferences ? " · مضافة" : ""}</summary>
      <AuthorPreferences block value={preferences} onChange={setPreferences} />
    </details>
    <button className="text-button" disabled={busy || !!error}
    title="تنزيل حزمة لهذا العنصر فقط مع ملفات المصادر. لا يُرسل شيء تلقائيًا."
    onClick={async () => {
      setBusy(true);
      try { await run(preferences); } finally { setBusy(false); }
    }}>
    <RefreshCw size={14}/>{busy ? "جارٍ التحضير…" : "إعادة التأليف"}
    </button>
  </>;
}

// Show the entire changed payload, including equations, references and table cells.
export function ImportChanges({before, after}: {before: Section[]; after: Section[]}) {
  const old = new Map(before.map(s => [s.id, s]));
  const next = new Map(after.map(s => [s.id, s]));
  return <div className="changes">
    {Array.from(new Set([...old.keys(), ...next.keys()])).map(id => {
      const current = old.get(id), proposed = next.get(id);
      if (JSON.stringify(current) === JSON.stringify(proposed)) return null;
      const left = new Map(current?.blocks.map(b => [b.id, b]));
      const right = new Map(proposed?.blocks.map(b => [b.id, b]));
      return <details key={id} open>
        <summary>{current?.title} ← {proposed?.title ?? "حذف القسم"} · {left.size} ← {right.size} عناصر</summary>
        {current && proposed && current.complete !== proposed.complete &&
          <p>حالة القسم بعد الاستيراد · {proposed.complete ? "مكتمل" : "قيد التحرير"}</p>}
        {Array.from(new Set([...left.keys(), ...right.keys()])).map(key => {
          const a = left.get(key), b = right.get(key);
          const fields = (Object.keys(b ?? a!) as (keyof Block)[]).filter(k =>
            JSON.stringify(a?.[k]) !== JSON.stringify(b?.[k]));
          if (!fields.length) return null;
          return <div key={key} className="ct-comparison">
          <div className="ct-change">
          <strong>{!a?"إضافة":!b?"حذف":"تعديل"} · {labels[(b||a)!.kind]}</strong>
          {b?.title&&<b>{b.title}</b>}
          {a&&<p dir="auto">{a.text||a.latex||a.problem||a.title}</p>}
          {b&&<p dir="auto">{b.text||b.latex||b.problem||b.figure?.caption||b.items?.join(" · ")||b.headers?.join(" | ")}</p>}
          {!!b?.refs?.length&&<small>الصفحات المرجعية · {b.refs.map(r=>r.page).join("، ")}</small>}
          </div><details><summary>الحقول والمراجع بالتفصيل</summary><div className="compare-docs">
            {[a,b].map((item,i) => <div key={i}>
              <strong>{i ? "بعد الاستيراد" : "الحالي"} · <bdi>{key}</bdi></strong>
              {item ? fields.map(k => <div key={k}>
                <small>{k}</small>
                <pre dir="auto">{typeof item[k] === "string" ? String(item[k]) : JSON.stringify(item[k], null, 2)}</pre>
              </div>) : <p>{i ? "حذف" : "عنصر جديد"}</p>}
            </div>)}
          </div></details></div>;
        })}
      </details>;
    })}
  </div>;
}
