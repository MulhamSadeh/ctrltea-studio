import { useId } from "react";

const limit = 3000;

// Count Unicode code points like Python, including characters outside the BMP.
export function preferencesError(value: string) {
  const excess = Array.from(value).length - limit;
  return excess > 0
    ? `تجاوزت حد ${limit} محرف. احذف ${excess} من المحارف للمتابعة.`
    : "";
}

export function AuthorPreferences({ value, onChange, block = false }: {
  value: string;
  onChange: (value: string) => void;
  block?: boolean;
}) {
  const hint = useId();
  const error = preferencesError(value);
  return (
    <label className="field">
      <span>{block ? "توجيهات حزمة هذا العنصر فقط" : "توجيهات إضافية للتأليف والحزمة"} · اختياري</span>
      <textarea
        rows={2}
        dir="auto"
        value={value}
        aria-invalid={!!error}
        aria-describedby={hint}
        placeholder="مثلاً، وضّح سبب الانتقال بين خطوتي الحل"
        onChange={(e) => onChange(e.target.value)}
      />
      <small id={hint} role={error ? "alert" : undefined}>
        {error || <bdi dir="ltr">{Array.from(value).length} / {limit}</bdi>}
      </small>
    </label>
  );
}
