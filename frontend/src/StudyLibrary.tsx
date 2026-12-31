import {Meter} from "./Production";
import { useEffect, useRef, useState } from "react";
import { BookOpen, NotebookText, Search, ArrowUpLeft } from "lucide-react";
import { api } from "./api";
import { Course, Lecture, labels } from "./types";
import { MathText, BlockReader, ReadingTable } from "./Reading";

export type StudyPosition = { lid: string; sid?: string; bid?: string };
type Book = Pick<
  Lecture,
  "id" | "course_id" | "revision" | "updated" | "title"
> & {
  course: string;
  number: string;
  excerpt: string;
  count: number;
  sections: number;
  done: number;
  pending: number;
  unreferenced: number;
  approval?: string;
};
type Catalog = { lectures: Book[]; gemini: boolean; model: string };
type Source = {
  lecture_id: string;
  revision: number;
  section_id?: string;
  block_ids?: string[];
};
type Scope = {
  sources: Source[];
  engine: string;
  purpose: string;
  level: string;
};
type Saved = {
  id: string;
  title: string;
  version: number;
  accepted: boolean;
  updated: string;
};
type Note = Required<StudyPosition> & {
  section: string;
  title: string;
  kind: string;
  text: string;
  latex: string;
  answer: string;
  issue: string;
  original?: string;
  table?: { headers: string[]; rows: string[][] };
};
type Summary = Saved & {
  notes: Note[];
  scope: Scope;
  model?: string;
  reused?: boolean;
  lectures: {
    id: string;
    title: string;
    number: string;
    revision: number;
    stale: boolean;
  }[];
};
type Props = {
  courses: Course[];
  initial?: StudyPosition;
  open: (p: StudyPosition, course: string) => Promise<void>;
};
const summaries = "/study/summaries";
const levels: Record<string, string> = {
  brief: "موجز",
  standard: "متوسط",
  detailed: "مفصّل",
};
const date = (s: string) =>
  new Date(s).toLocaleDateString("ar-SY", {
    day: "numeric",
    month: "short",
    year: "numeric",
  });
const draftKey = (s: Saved) => "ct-study-" + s.id + "-" + s.version;
type Draft = { title: string; texts: string[] };

export function Zoom({
  value,
  change,
}: {
  value: number;
  change: (z: number) => void;
}) {
  return (
    <select
      dir="ltr"
      value={value}
      aria-label="تكبير القراءة"
      onChange={(e) => change(Number(e.target.value))}
    >
      {[85, 100, 110, 125, 150, 175, 200].map((z) => (
        <option key={z} value={z}>
          {z}%
        </option>
      ))}
    </select>
  );
}

export function StudyLibrary({ courses, initial, open }: Props) {
  const [query, setQuery] = useState(""),
    [course, setCourse] = useState(""),
    [sort, setSort] = useState("recent");
  const [catalog, setCatalog] = useState<Catalog>(),
    [searching, setSearching] = useState(true);
  const [selected, setSelected] = useState<Book[]>([]),
    [current, setCurrent] = useState(initial?.lid);
  const [preview, setPreview] = useState<Lecture>(),
    [section, setSection] = useState(initial?.sid || ""),
    [blocks, setBlocks] = useState<string[]>([]);
  const [level, setLevel] = useState("standard"),
    [purpose, setPurpose] = useState("revision"),
    [external, setExternal] = useState(false);
  const [saved, setSaved] = useState<Saved[]>([]),
    [summary, setSummary] = useState<Summary>(),
    [review, setReview] = useState(false);
  const [busy, setBusy] = useState(""),
    [error, setError] = useState(""),
    [message, setMessage] = useState(""),
    [zoom, setZoom] = useState(100);
  const [draft, setDraft] = useState<Draft>();
  const heading = useRef<HTMLHeadingElement>(null);
  const books = (catalog?.lectures || []).filter(
    (b) => !course || course === b.course_id,
  );
  if (sort === "number")
    books.sort(
      (a, b) =>
        a.course.localeCompare(b.course, "ar") ||
        a.number.localeCompare(b.number, "ar", { numeric: true }),
    );
  const book = books.find((b) => b.id === current) || books[0];
  const active = preview?.id === book?.id ? preview : undefined;
  const sections =
    active?.document.sections.filter((s) => !section || s.id === section) || [];
  const stale = summary?.lectures.some((l) => l.stale);
  const target = selected.length ? selected : book ? [book] : [];
  const [searchFocus, setSearchFocus] = useState(0);
  useEffect(() => {
    if (searchFocus) document.getElementById("book-query")?.focus();
  }, [searchFocus]);
  const paneRequest = useRef(0);
  const focusPane = () => {
    paneRequest.current = requestAnimationFrame(() => heading.current?.focus());
  };
  useEffect(() => {
    function focusSearch() {
      cancelAnimationFrame(paneRequest.current);
      setReview(false);
      setMessage("");
      setSearchFocus((x) => x + 1);
    }
    window.addEventListener("ctrltea-search", focusSearch);
    return () => window.removeEventListener("ctrltea-search", focusSearch);
  }, []);
  useEffect(() => {
    const abort = new AbortController();
    setSearching(true);
    const id = setTimeout(
      () =>
        api<Catalog>("/study/library?q=" + encodeURIComponent(query), {
          signal: abort.signal,
        })
          .then((data) => {
            setCatalog(data);
            setSearching(false);
          })
          .catch((e) => {
            if (!abort.signal.aborted) {
              setSearching(false);
              setError(e.message);
            }
          }),
      query ? 210 : 0,
    );
    return () => {
      clearTimeout(id);
      abort.abort();
    };
  }, [query]);
  useEffect(() => {
    if (!book) return;
    const abort = new AbortController();
    api<Lecture>("/lectures/" + book.id, { signal: abort.signal })
      .then((data) => {
        if (abort.signal.aborted) return;
        setPreview(data);
      })
      .catch((e) => {
        if (!abort.signal.aborted) setError(e.message);
      });
    return () => abort.abort();
  }, [book?.id, book?.revision]);
  function clearRange() {
    setSection("");
    setBlocks([]);
  }
  function selectBook(b: Book) {
    if (b.id !== book?.id) clearRange();
    setCurrent(b.id);
    focusPane();
  }
  function display(data: Summary) {
    setSummary(data);
    setReview(true);
    setExternal(false);
    const cached = localStorage.getItem(draftKey(data));
    setDraft(undefined);
    if (cached) {
      try {
        const parsed = JSON.parse(cached);
        if (
          typeof parsed.title !== "string" ||
          !Array.isArray(parsed.texts) ||
          parsed.texts.length !== data.notes.length ||
          parsed.texts.some((t: unknown) => typeof t !== "string")
        )
          throw Error();
        setDraft(parsed);
      } catch {
        setError("تعذر قراءة التعديل المؤقت. فُتحت النسخة المحفوظة.");
      }
    }
    focusPane();
  }
  function edit(value: Draft) {
    setDraft(value);
    try {
      localStorage.setItem(draftKey(summary!), JSON.stringify(value));
    } catch {
      setError("تعذر حفظ المسودة في المتصفح. احفظها قبل مغادرة الصفحة.");
    }
  }
  async function run(status: string, work: () => Promise<void>) {
    if (busy) return;
    setBusy(status);
    setError("");
    setMessage("");
    try {
      await work();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy("");
    }
  }
  const reload = async () => setSaved(await api<Saved[]>(summaries));
  function showSaved() {
    run("فتح الملخصات…", async () => {
      await reload();
      setReview(true);
      setExternal(false);
      if (summary) display(await api<Summary>(summaries + "/" + summary.id));
    });
  }
  function generate(previous?: Scope) {
    const sources = target.map((b) => ({
      lecture_id: b.id,
      revision: b.revision,
      section_id: (!selected.length && section) || undefined,
      block_ids:
        !selected.length && blocks.length ? [...blocks].sort() : undefined,
    }));
    const scope = previous || {
      sources,
      level,
      purpose,
      engine: external ? "gemini" : "local",
    };
    const consent = scope.engine === "gemini";
    if (
      consent &&
      !confirm(
        "قد يرسل هذا الطلب مقاطع من النطاق المحدد إلى المزوّد المحدد وقد تترتب رسوم. متابعة؟",
      )
    )
      return;
    run("جارٍ إعداد الملخص…", async () => {
      const result = await api<Summary>(summaries, {
        method: "POST",
        body: JSON.stringify({ ...scope, consent, regenerate: !!previous }),
      });
      display(result);
      await reload();
      setMessage(
        result.reused
          ? "فُتح الملخص المحفوظ لنفس النطاق دون طلب جديد."
          : "حُفظت مسودة مستقلة في المكتبة.",
      );
    });
  }
  function save(accepted: boolean) {
    if (!summary) return;
    run("جارٍ الحفظ…", async () => {
      const update = {
        version: summary.version,
        accepted,
        title: draft?.title ?? summary.title,
        texts: draft?.texts ?? summary.notes.map((n) => n.text),
      };
      const data = await api<Summary>(summaries + "/" + summary.id, {
        method: "PUT",
        body: JSON.stringify(update),
      });
      localStorage.removeItem(draftKey(summary));
      display(data);
      await reload();
      setMessage(accepted ? "اعتُمد الملخص." : "حُفظت التعديلات كمسودة.");
    });
  }
  function remove() {
    if (!summary || !confirm("حذف هذا الملخص نهائيًا؟ ستبقى المحاضرات محفوظة."))
      return;
    run("جارٍ الحذف…", async () => {
      await api(summaries + "/" + summary.id + "?version=" + summary.version, {
        method: "DELETE",
      });
      localStorage.removeItem(draftKey(summary));
      setSummary(undefined);
      setDraft(undefined);
      await reload();
      setMessage("حُذف الملخص.");
    });
  }
  function jump(note: Note) {
    run("فتح المصدر…", async () => {
      const row = await api<Lecture>("/lectures/" + note.lid);
      const section = row.document.sections.find((s) =>
        s.blocks.some((b) => b.id === note.bid),
      );
      if (!section)
        throw Error("حُذف العنصر من النسخة الحالية. افتح المحاضرة من المكتبة.");
      await open(
        { lid: note.lid, sid: section.id, bid: note.bid },
        row.course_id,
      );
    });
  }
  return (
    <div className="study">
      <header className="page-heading compact">
        <h1>المكتبة</h1>
        <div className="segmented">
          <button
            disabled={!!busy}
            aria-pressed={!review}
            className={!review ? "active" : ""}
            onClick={() => {
              setReview(false);
              setError("");
              setMessage("");
            }}
          >
            <BookOpen size={16} />
            المحاضرات
          </button>
          <button
            disabled={!!busy}
            aria-pressed={review}
            className={review ? "active" : ""}
            onClick={showSaved}
          >
            <NotebookText size={16} />
            الملخصات
          </button>
        </div>
      </header>
      {error && <p role="alert">{error}</p>}
      {busy?<Meter label={busy}/>:message&&<p role="status">{message}</p>}
      <div className="study-grid">
        <aside aria-label={review ? "ملخصاتي" : "المحاضرات المحفوظة"}>
          {review ? (
            <>
              <h2>ملخصاتي · {saved.length}</h2>
              {!saved.length && <p>اختر محاضرة لإنشاء أول ملخص.</p>}
              <div className="book-list">
                {saved.map((s) => (
                  <button
                    key={s.id}
                    disabled={!!busy}
                    className="saved-row"
                    aria-current={summary?.id === s.id}
                    aria-label={"فتح " + s.title}
                    onClick={() =>
                      run("فتح الملخص…", async () =>
                        display(await api(summaries + "/" + s.id)),
                      )
                    }
                  >
                    <strong dir="auto">{s.title}</strong>
                    <small>
                      {localStorage.getItem(draftKey(s))
                        ? "تعديل محلي"
                        : s.accepted
                          ? "معتمد"
                          : "مسودة"}{" "}
                      · {date(s.updated)}
                    </small>
                  </button>
                ))}
              </div>
            </>
          ) : (
            <>
              <label className="book-search">
                <Search size={16} />
                <input
                  autoFocus={!initial}
                  id="book-query"
                  aria-label="بحث في المكتبة"
                  type="search"
                  maxLength={200}
                  placeholder="عنوان، مقرر، أو نص…  Ctrl+K"
                  value={query}
                  onChange={(e) => {
                    setQuery(e.target.value);
                    clearRange();
                  }}
                />
              </label>
              <div className="catalog-controls">
                <select
                  aria-label="تصفية حسب المقرر"
                  value={course}
                  onChange={(e) => {
                    setCourse(e.target.value);
                    clearRange();
                  }}
                >
                  <option value="">كل المقررات</option>
                  {courses.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </select>
                <select
                  aria-label="ترتيب المحاضرات"
                  value={sort}
                  onChange={(e) => {
                    setSort(e.target.value);
                    clearRange();
                  }}
                >
                  <option value="recent">آخر تعديل</option>
                  <option value="number">حسب الرقم</option>
                </select>
              </div>
              <div className="book-list" aria-busy={searching}>
                {books.map((b) => (
                  <div
                    key={b.id}
                    className="book-row"
                    data-current={book.id === b.id}
                  >
                    <input
                      type="checkbox"
                      aria-label={"تحديد " + b.title}
                      checked={selected.some((x) => x.id === b.id)}
                      disabled={!b.count || !!busy}
                      onChange={(e) => {
                        clearRange();
                        setSelected(
                          e.target.checked
                            ? [...selected, b]
                            : selected.filter((x) => x.id !== b.id),
                        );
                      }}
                    />
                    <button
                      aria-label={"معاينة " + b.title}
                      aria-current={b.id === book.id}
                      onClick={() => selectBook(b)}
                    >
                      <small>
                        <bdi>{b.course}</bdi> · {b.number}
                      </small>
                      <strong dir="auto">{b.title}</strong>
                      <span dir="auto">{b.excerpt || "لا محتوى بعد"}</span>
                      <small>
                        {b.done} من {b.sections} أقسام مكتملة ·{" "}
                        {b.pending
                          ? "للمراجعة " + b.pending
                          : "لا ملاحظات معلّقة"}
                      </small>
                      {b.approval&&<small>✓ نسخة معتمدة</small>}
                      <small>آخر تعديل {date(b.updated)}</small>
                    </button>
                  </div>
                ))}
                {searching ? (
                  <p role="status">جارٍ البحث…</p>
                ) : (
                  !books.length && (
                    <p>
                      لا محاضرات مطابقة. راجع البحث أو أضف محاضرة من المقررات.
                    </p>
                  )
                )}
              </div>
            </>
          )}
        </aside>
        <section className="study-paper" aria-busy={!!busy}>
          {!review ? (
            <>
              <div className="study-heading">
                <h2 tabIndex={-1} ref={heading}>
                  {selected.length
                    ? "المحاضرات المحددة · " + selected.length
                    : book?.title || "معاينة المحاضرة"}
                </h2>
                {selected.length ? (
                  <button
                    className="text-button"
                    onClick={() => setSelected([])}
                  >
                    مسح التحديد
                  </button>
                ) : (
                  active && (
                    <button
                      className="text-button"
                      onClick={() =>
                        open({ lid: active.id, sid: section }, active.course_id)
                      }
                    >
                      فتح في المحرر <ArrowUpLeft size={15} />
                    </button>
                  )
                )}
              </div>
              {selected.length > 0 && (
                <p>
                  {selected
                    .map((b) => b.course + " · " + b.number + " " + b.title)
                    .join("، ")}
                </p>
              )}
              {target.length > 0 && (
                <div className="study-options">
                  <div className="study-fields">
                    {!selected.length && active && (
                      <label>
                        نطاق المحاضرة
                        <select
                          aria-label="نطاق المحاضرة"
                          value={section}
                          onChange={(e) => {
                            setSection(e.target.value);
                            setBlocks([]);
                          }}
                        >
                          <option value="">كل الأقسام</option>
                          {active.document.sections.map((s) => (
                            <option key={s.id} value={s.id}>
                              {s.title}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}
                    <label>
                      الغرض
                      <select
                        aria-label="الغرض"
                        value={purpose}
                        onChange={(e) => setPurpose(e.target.value)}
                      >
                        <option value="revision">مراجعة سريعة</option>
                        <option value="exam">استعداد للامتحان</option>
                      </select>
                    </label>
                    <label>
                      مستوى التلخيص
                      <select
                        aria-label="مستوى التلخيص"
                        value={level}
                        onChange={(e) => setLevel(e.target.value)}
                      >
                        {Object.entries(levels).map(([v, name]) => (
                          <option value={v} key={v}>
                            {name}
                          </option>
                        ))}
                      </select>
                    </label>
                  </div>
                  <div className="study-heading">
                    <label>
                      <input
                        type="checkbox"
                        disabled={!catalog?.gemini}
                        checked={external}
                        onChange={(e) => setExternal(e.target.checked)}
                      />{" "}
                      اختيار المقاطع عبر المزوّد
                    </label>
                    <button
                      className="button primary"
                      disabled={
                        !!busy ||
                        searching ||
                        (!selected.length &&
                          (!active || !sections.some((s) => s.blocks.length)))
                      }
                      onClick={() => generate()}
                    >
                      إنشاء ملخص
                    </button>
                  </div>
                  <small>
                    {external ? catalog?.model : "استخراج محلي"}
                    {!catalog?.gemini ? " · المزوّد غير مهيّأ" : ""} · نحفظ
                    القوانين والشروط المرصودة كاملة، وقد لا يقصر النص.
                  </small>
                </div>
              )}
              {active && (
                <>
                  <div className="study-heading">
                    <h3>
                      {selected.length
                        ? "معاينة · " + book.title
                        : blocks.length
                          ? "للتلخيص · " + blocks.length + " عناصر"
                          : "حدّد عناصر لتلخيصها فقط"}
                    </h3>
                    <Zoom value={zoom} change={setZoom} />
                  </div>
                  {!!book.unreferenced && (
                    <small>
                      عناصر بلا إحالات إلى المصادر · {book.unreferenced}
                    </small>
                  )}
                  <div style={{ fontSize: zoom + "%" }}>
                    {sections.map((s) => (
                      <section key={s.id} className="sample-section">
                        <h3>{s.title}</h3>
                        {s.blocks.map((b, i) => (
                          <div className="sample" key={b.id}>
                            {!selected.length && (
                              <input
                                type="checkbox"
                                aria-label={
                                  "تحديد العنصر " +
                                  (i + 1) +
                                  (sections.length > 1 ? " · " + s.title : "")
                                }
                                checked={blocks.includes(b.id)}
                                onChange={(e) =>
                                  setBlocks(
                                    e.target.checked
                                      ? [...blocks, b.id]
                                      : blocks.filter((id) => id !== b.id),
                                  )
                                }
                              />
                            )}
                            <div>
                              <small>{labels[b.kind]}</small>
                              <BlockReader
                                b={b}
                                lid={active.id}
                                direction={
                                  active.document.settings.layout?.[b.id]
                                    ?.direction
                                }
                                theme={active.theme}
                              />
                            </div>
                          </div>
                        ))}
                      </section>
                    ))}
                  </div>
                </>
              )}
            </>
          ) : !summary ? (
            <p>افتح ملخصًا من القائمة أو اختر محاضرات للتلخيص.</p>
          ) : (
            <>
              <div className="study-heading">
                <h2 tabIndex={-1} ref={heading}>
                  {summary.title}
                </h2>
                <Zoom value={zoom} change={setZoom} />
              </div>
              <small>
                {summary.accepted ? "معتمد" : "مسودة"} ·{" "}
                {levels[summary.scope.level]} · {summary.notes.length} ملاحظات ·{" "}
                {summary.model || "استخراج محلي"}
              </small>
              {stale && (
                <p className="review-note">
                  تغيّرت نسخة أحد المصادر أو حُذفت. حُفظ الملخص السابق. اختر
                  النسخة الحالية من المحاضرات لإعادة التلخيص.
                </p>
              )}
              <div className="actions study-actions">
                <button
                  className="button primary small"
                  disabled={!!busy || !!(summary.accepted && !draft)}
                  onClick={() => save(true)}
                >
                  اعتماد الملخص
                </button>
                {draft ? (
                  <>
                    <button
                      id="save-summary"
                      disabled={!!busy}
                      className="button secondary small"
                      onClick={() => save(false)}
                    >
                      حفظ كمسودة
                    </button>
                    <button
                      disabled={!!busy}
                      className="text-button"
                      onClick={() => {
                        localStorage.removeItem(draftKey(summary));
                        setDraft(undefined);
                      }}
                    >
                      إلغاء التعديلات
                    </button>
                  </>
                ) : (
                  <button
                    className="text-button"
                    disabled={!!busy}
                    onClick={() =>
                      edit({
                        title: summary.title,
                        texts: summary.notes.map((n) => n.text),
                      })
                    }
                  >
                    تحرير الملخص
                  </button>
                )}
                <button
                  className="text-button"
                  disabled={!!busy || stale || !!draft}
                  onClick={() => generate(summary.scope)}
                >
                  إعادة التوليد
                </button>
                <button
                  className="text-button danger"
                  disabled={!!busy}
                  onClick={remove}
                >
                  حذف الملخص
                </button>
              </div>
              {draft && (
                <label>
                  عنوان الملخص
                  <input
                    maxLength={500}
                    disabled={!!busy}
                    value={draft.title}
                    onChange={(e) => edit({ ...draft, title: e.target.value })}
                  />
                </label>
              )}
              <NoteList
                summary={summary}
                zoom={zoom}
                draft={draft}
                busy={busy}
                jump={jump}
                edit={edit}
              />
            </>
          )}
        </section>
      </div>
    </div>
  );
}

function NoteList({
  summary,
  zoom,
  draft,
  busy,
  jump,
  edit,
}: {
  summary: Summary;
  zoom: number;
  draft?: Draft;
  busy: string;
  jump: (note: Note) => void;
  edit: (draft: Draft) => void;
}) {
  const sources = new Map(summary.lectures.map((l) => [l.id, l]));
  return (
    <div style={{ fontSize: zoom + "%" }} key={summary.id}>
      {summary.notes.map((n, i) => {
        const src = sources.get(n.lid)!;
        const previous = summary.notes[i - 1];
        const answer = (
          <p dir="auto">
            <MathText value={n.answer} />
          </p>
        );
        return (
          <article className="study-note" key={i}>
            {(previous?.sid !== n.sid || previous?.lid !== n.lid) && (
              <h3>
                <bdi>{src.title}</bdi> / <bdi>{n.section}</bdi>
              </h3>
            )}
            <button className="text-button" onClick={() => jump(n)}>
              {labels[n.kind]} · المصدر {src.number} · نسخة {src.revision}
              <ArrowUpLeft size={14} />
            </button>
            {n.title && <strong dir="auto">{n.title}</strong>}
            {n.issue && <p className="review-note">للمراجعة · {n.issue}</p>}
            {n.table && (
              <div className="block-reader">
                <ReadingTable {...n.table} />
              </div>
            )}
            {n.latex && <MathText value={n.latex} display />}
            {draft ? (
              <textarea
                aria-label={"ملاحظة " + (i + 1)}
                dir="auto"
                disabled={!!busy}
                value={draft.texts[i]}
                onChange={(e) =>
                  edit({
                    ...draft,
                    texts: draft.texts.map((t, j) =>
                      i === j ? e.target.value : t,
                    ),
                  })
                }
              />
            ) : (
              <p dir="auto">
                <MathText value={n.text} />
              </p>
            )}
            {n.original !== undefined && (
              <details>
                <summary>عُدّل يدويًا · عرض المقتطف الأصلي</summary>
                <p dir="auto">{n.original}</p>
              </details>
            )}
            {n.answer &&
              (summary.scope.purpose === "exam" ? (
                <details>
                  <summary>إظهار الحل</summary>
                  {answer}
                </details>
              ) : (
                answer
              ))}
          </article>
        );
      })}
    </div>
  );
}
