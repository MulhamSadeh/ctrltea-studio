export type Revision = {
  lecture_id: string;
  revision: number;
  position: number;
  digest: string;
  index_state: string;
  warning: string;
  skipped?: boolean;
};
export type Detection = {
  course: string;
  position: number | null;
  matches: boolean;
};
export type Preview = {
  files: Detection[];
  existing: Revision[];
  ambiguous: number[];
};
export type Item = Detection & {
  file: File;
  digest: string;
  value: string;
  included: boolean;
  corrected: boolean;
  result?: Revision;
  active?: boolean;
  error?: string;
};

export function position(value: string) {
  const digits = value
    .trim()
    .replace(/[٠-٩۰-۹]/g, (c) => String(c.charCodeAt(0) & 15));
  return /^\d+$/.test(digits) && +digits > 0 && +digits <= 2147483647
    ? +digits
    : 0;
}

// Keep the preview in sync with sources.MAX_UPLOAD and finals.extract.
function fileIssue(file: File) {
  if (!/\.(pdf|docx)\s*$/i.test(file.name)) return "نوع غير مدعوم";
  if (!file.size) return "ملف فارغ";
  const maxMB = /\.docx\s*$/i.test(file.name) ? 40 : 120;
  if (file.size > maxMB * 1024 ** 2)
    return "يتجاوز الحجم " + maxMB + " ميغابايت";
  return "";
}

function inputIssue(item: Item) {
  const issue = fileIssue(item.file);
  if (issue) return issue;
  if (!item.corrected && !item.course) return "اسم غير صالح";
  if (!item.corrected && !item.matches) return "مقرر مختلف";
  if (!position(item.value)) return "رقم غير صالح";
  return "";
}

export function review(items: Item[], preview: Preview, replace: boolean) {
  const numbers = new Map<number, number>(),
    hashes = new Map<string, number>();
  const existing = new Map(preview.existing.map((r) => [r.position, r]));
  const known = new Map(preview.existing.map((r) => [r.digest, r]));
  for (const item of items) {
    if (!item.included || known.has(item.digest) || inputIssue(item)) continue;
    const n = position(item.value);
    numbers.set(n, (numbers.get(n) ?? 0) + 1);
    hashes.set(item.digest, (hashes.get(item.digest) ?? 0) + 1);
  }
  return items
    .map((item, id) => {
      const n = position(item.value),
        old = existing.get(n),
        same = known.get(item.digest);
      function validate() {
        const invalid = inputIssue(item);
        if (invalid) return invalid;
        if (same) return "مطابق للمحاضرة " + same.position;
        if (!item.included) return "مستبعد";
        if (preview.ambiguous.includes(n)) return "رقم مكرر في المقرر";
        if ((numbers.get(n) ?? 0) > 1) return "رقم مكرر في الدفعة";
        if (item.digest && (hashes.get(item.digest) ?? 0) > 1)
          return "محتوى مكرر";
        if (old && !replace) return "يتطلب الاستبدال";
        return "";
      }
      const issue = validate();
      return { item, id, n, old, same, issue };
    })
    .sort((a, b) => (a.n || Infinity) - (b.n || Infinity));
}

export function gaps(numbers: number[]) {
  const missing: string[] = [];
  let previous = 0;
  for (const n of [...new Set(numbers)].sort((a, b) => a - b)) {
    if (n > previous + 1)
      missing.push(
        n === previous + 2 ? String(n - 1) : [previous + 1, n - 1].join("–"),
      );
    previous = n;
  }
  return missing.join("، ");
}

export async function fingerprint(file: File) {
  if (fileIssue(file) || !globalThis.crypto?.subtle) return "";
  const bytes = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
  return Array.from(new Uint8Array(bytes), (b) =>
    b.toString(16).padStart(2, "0"),
  ).join("");
}

export async function submitFinal(
  api: <T>(path: string, options: RequestInit) => Promise<T>,
  path: string,
  item: Item,
  n: number,
  old: Revision | undefined,
  replace: boolean,
): Promise<Revision> {
  if (item.result) {
    const { lecture_id, revision } = item.result;
    const updated = await api<Revision[]>(
      path + "/" + lecture_id + "/retry?revision=" + revision,
      { method: "POST" },
    );
    const found = updated.find(
      (r) => r.lecture_id === lecture_id && r.revision === revision,
    );
    if (!found) throw new Error("تغيّر الإصدار. حدّث القائمة");
    return found;
  } else {
    const body = new FormData();
    body.set("file", item.file);
    body.set("position", String(n));
    body.set("confirm", "true");
    body.set(
      "corrected",
      String(item.corrected || (item.matches && !item.position)),
    );
    if (old && replace) {
      body.set("expected", String(old.revision));
      body.set("expected_lid", old.lecture_id);
    }
    return api<Revision>(path, { method: "POST", body });
  }
}

type Row = ReturnType<typeof review>[number];

// Limit simultaneous extraction and upload memory use, even for large batches.
export async function processBatch(
  rows: Row[],
  submit: (row: Row) => Promise<Revision>,
  report: (id: number, updates: Partial<Item>, completed: number) => void,
) {
  let next = 0,
    completed = 0;
  async function worker() {
    while (next < rows.length) {
      const row = rows[next++];
      report(row.id, { active: true, error: undefined }, completed);
      let updates: Partial<Item>;
      try {
        const result = await submit(row);
        updates = {
          result,
          error:
            result.skipped || result.index_state === "ready"
              ? undefined
              : result.warning || "تعذّرت الفهرسة",
        };
      } catch (error) {
        updates = { error: (error as Error).message || "تعذّر الرفع" };
      }
      report(row.id, { ...updates, active: false }, ++completed);
    }
  }
  await Promise.all(Array.from({ length: Math.min(3, rows.length) }, worker));
}
