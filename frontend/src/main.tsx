import { Finals } from "./Finals";
import { Usage } from "./Usage";
import React, { useState, useEffect, useRef, useCallback, useContext } from "react";
import { Studio, PageTools, VectorTools, visual } from "./Studio";
import {Desk,useDesk,SettingsPage,ActivityCenter,Workflow,BatchBar,Latest,Meter,audioKind} from "./Production"
import {Activity,SlidersHorizontal,Copy,ZoomIn,ZoomOut,ChevronRight,ChevronLeft} from "lucide-react"
import { createRoot } from "react-dom/client";
import {
  BookOpen, Library, GripVertical,
  Files,
  PenLine,
  Layers,
  FileOutput,
  Plus,
  ArrowLeft,
  Download,
  Upload,
  Trash2,
  ChevronDown,
  ChevronUp,
  Check,
  Clock,
  AlertCircle,
  Settings,
  History,
  Save,
  Leaf,
  ExternalLink,
  RefreshCw,
  X,
  Search,
  PanelLeftClose,
  Eye,
  Undo2,
  Redo2,
} from "lucide-react";
import {BlockReview, Regenerate, ImportChanges} from "./BlockReview";
import { AuthorPreferences, preferencesError } from "./AuthorPreferences";
import {BlockReader,MathText} from "./Reading";
import {StudyLibrary,StudyPosition,Zoom} from "./StudyLibrary";
import {BlockTools} from "./BlockTools";
import "katex/dist/katex.min.css";
import "./style.css";
import "./workspace.css";
import "./study.css";
import { api, apiRaw, apiURL, download, ApiError, ValidationIssue } from "./api";
import { ControlDiagramEditor, initialControl } from "./ControlDiagramEditor";
import { AccountRoot } from "./Accounts";
import { WorkspaceStorage } from "./workspaceStorage";
import {FileDrop} from "./FileDrop";
import {Transfers} from "./Transfers";
import {
  Block,
  Course,
  Lecture,
  LectureDoc,
  Source,
  Section,
  Job,
  Export,
  id,
  labels,
  Design,
  LectureTheme,
  ThemeName,
  newBlock,
  Page,
  FigureSpec,
  LayoutOptions,
} from "./types";

function Field({
  label,
  value,
  onChange,
  area = false,
  dir = "auto",
  placeholder,
}: {
  label: string;
  value: string;
  onChange: (s: string) => void;
  area?: boolean;
  dir?: string;
  placeholder?: string;
}) {
  return (
    <label className="field">
      <span>{label}</span>
      {area ? (
        <textarea
          aria-label={label}
          dir={dir}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={placeholder}
        />
      ) : (
        <input
          aria-label={label}
          dir={dir}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          placeholder={placeholder}
        />
      )}
    </label>
  );
}
function Empty({
  title,
  description,
  children,
}: {
  title: string;
  description: string;
  children?: React.ReactNode;
}) {
  return (
    <div className="empty">
      <div className="empty-icon">
        <BookOpen size={28} />
      </div>
      <h2>{title}</h2>
      <p>{description}</p>
      {children}
    </div>
  );
}
function themeStyle(theme?: LectureTheme): React.CSSProperties {
  return theme
    ? ({
        "--accent": theme.dark,
        "--medium": theme.medium,
        "--tint": theme.light,
      } as React.CSSProperties)
    : {};
}

function ThemePicker({
  themes,
  value,
  onChange,
  disabled = false,
}: {
  themes: LectureTheme[];
  value: ThemeName;
  onChange: (value: ThemeName) => void;
  disabled?: boolean;
}) {
  return (
    <fieldset className="theme-picker" disabled={disabled}>
      <legend>لون المحاضرة — Lecture Theme</legend>
      <div
        className="theme-options"
        role="radiogroup"
        aria-label="لون المحاضرة"
      >
        {themes.map((theme) => (
          <label
            key={theme.id}
            className={"theme-option " + (value === theme.id ? "selected" : "")}
            style={themeStyle(theme)}
          >
            <input
              type="radio"
              name="lecture-theme"
              value={theme.id}
              aria-label={theme.name}
              checked={value === theme.id}
              onChange={() => onChange(theme.id)}
            />
            <span className="theme-option-label">
              <span>
                <b dir="ltr">{theme.name}</b>
                <small>{theme.label}</small>
              </span>
              <i className="theme-swatch" />
              {value === theme.id && <Check size={15} />}
            </span>
            <span className="theme-sample" aria-hidden="true">
              <span className="theme-sample-box">
                تعريف <span>محتوى المحاضرة</span>
              </span>
              <span className="theme-sample-footer">
                <b>2</b>
                <span>Ctrl+Tea</span>
              </span>
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function App({local=false}:{local?:boolean}) {
  const [position,setPosition]=useState<StudyPosition>();
  const [scope,setScope]=useState<StudyPosition>();
  const storage = useContext(WorkspaceStorage);
  const [transferOpen,setTransferOpen]=useState(false);
  useEffect(()=>{
    const preventFileNavigation=(event:DragEvent)=>{if(event.dataTransfer?.types.includes("Files"))event.preventDefault();};
    window.addEventListener("dragover",preventFileNavigation);
    window.addEventListener("drop",preventFileNavigation);
    return ()=>{window.removeEventListener("dragover",preventFileNavigation);window.removeEventListener("drop",preventFileNavigation);};
  },[]);
  const [design, setDesign] = useState<Design | null>(null),
    [themeId, setThemeId] = useState<ThemeName>("cinnamon"),
    [newTheme, setNewTheme] = useState<ThemeName>("cinnamon"),
    [themeSaving, setThemeSaving] = useState(false);
  const lectureTheme = design?.themes.find((t) => t.id === themeId);
  const [courses, setCourses] = useState<Course[]>([]),
    [cid, setCid] = useState(storage.getItem("ct-course") || ""),
    [lectures, setLectures] = useState<Lecture[]>([]),
    [lid, setLid] = useState(storage.getItem("ct-lecture") || "");
  const [doc, setDoc] = useState<LectureDoc | null>(null),
    [tab, setTab] = useState(storage.getItem("ct-tab") || "courses"),
    [sources, setSources] = useState<Source[]>([]),
    [jobs, setJobs] = useState<Job[]>([]),
    [exports, setExports] = useState<Export[]>([]);
  const [message, setMessage] = useState(""),
    [error, setError] = useState(""),
    [dirty, setDirty] = useState(false),
    [loading, setLoading] = useState(false),
    [saving, setSaving] = useState(false),
    [modal, setModal] = useState(""),
    [courseName, setCourseName] = useState(""),
    [doctor, setDoctor] = useState(""),
    [lectureTitle, setLectureTitle] = useState(""),
    [lectureNumber, setLectureNumber] = useState("01"),
    [query, setQuery] = useState(""),
    [refresh, setRefresh] = useState(0),
    [stashed, setStashed] = useState<any>(null);
  const undoStack = useRef<LectureDoc[]>([]),
    redoStack = useRef<LectureDoc[]>([]);
  const docRef = useRef<LectureDoc | null>(null),
    revision = useRef(0),
    dirtyRef = useRef(false),
    savePromise = useRef<Promise<boolean> | null>(null),
    lidRef = useRef(lid),
    lastJob = useRef("");
  const noticeTimer = useRef<number | undefined>(undefined);
  useEffect(() => () => clearTimeout(noticeTimer.current), []);
  const notify = (m: string) => {
    clearTimeout(noticeTimer.current);
    setMessage(m);
    noticeTimer.current = window.setTimeout(() => setMessage(""), 6000);
  };
  const act = async (fn: () => Promise<any>) => {
    try {
      return await fn();
    } catch (e) {
      setError((e as Error).message);
      return null;
    }
  };
  const flushSource = useRef<(() => Promise<void>) | null>(null);
  const navigate = (next: string) => act(async () => {
    await flushSource.current?.();
    if (next === "library" && !(await saveNow())) return;
    if(next!=="library" || tab!=="library")setScope(undefined);
    setPosition(undefined);
    setTab(next);window.scrollTo(0,0);
  });
  const loadCourses = async () => setCourses(await api("/courses"));
  const loadLecture = async (target: string) => {
    if (!target) {
      setDoc(null);
      docRef.current = null;
      return;
    }
    const row = await api<Lecture>("/lectures/" + target).catch(e=>{
       if(e.status===404){missingLecture(target);return null} throw e
    });
    if(!row)return;
    if (target !== lidRef.current) return;
    setThemeId(row.theme);
    revision.current = row.revision;
    undoStack.current = [];
    redoStack.current = [];
    let incoming = row.document;
    let restored = false;
    try {
      const draft = JSON.parse(
        storage.getItem("ct-draft-" + target) || "null",
      );
      if (draft) {
        if (draft.revision === row.revision) {
          incoming = draft.document;
          restored = true;
          notify("استُعيدت تعديلاتك المحلية غير المحفوظة.");
        } else setStashed(draft);
      }
    } catch {}
    docRef.current = incoming;
    setDoc(incoming);
    setDirty(restored);
    dirtyRef.current = restored;
  };
  function missingLecture(target:string){
    if(target!==lidRef.current)return
    lidRef.current="";setLid("");storage.removeItem("ct-lecture");setTab("courses");setRefresh(v=>v+1)
    notify("لم تعد المحاضرة المختارة متاحة. اختر محاضرة من المقررات. تبقى المسودة المحلية محفوظة.")
  }
  const reload = async () => {
    if (!lidRef.current) return;
    const target = lidRef.current;
    const data = await Promise.all([
      api<Source[]>("/lectures/" + target + "/sources"),
      api<Job[]>("/lectures/" + target + "/jobs"),
      api<Export[]>("/lectures/" + target + "/exports"),
    ]).catch(async e=>{
       if(e.status===404){
         try{await api("/lectures/"+target)}catch(check:any){if(check.status===404){missingLecture(target);return null}}
       }
       throw e
    });
    if(!data||target!==lidRef.current)return
    const [s,j,e]=data;
    setSources(s);
    setJobs(j);
    setExports(e);
  };
  useEffect(() => {
    act(loadCourses);
    act(async () => setDesign(await api<Design>("/design")));
  }, []);
  useEffect(() => {
    storage.setItem("ct-course", cid);
    let active = true;
    if (cid) act(async () => {
      const rows = await api<Lecture[]>("/courses/" + cid + "/lectures").catch(e=>{if(e.status===404){if(active)setCid("");return []}throw e});
      if (active) setLectures(rows);
    });
    else setLectures([]);
    return () => {active = false;};
  }, [cid, refresh]);
  useEffect(() => {
    lidRef.current = lid;
    storage.setItem("ct-lecture", lid);
    setStashed(null);
    setSources([]);
    setJobs([]);
    setExports([]);
    docRef.current = null;
    setDoc(null);
    dirtyRef.current = false;
    setDirty(false);
    setLoading(!!lid);
    act(async()=>{await loadLecture(lid);if(lid&&lidRef.current===lid)await reload()}).finally(() => {
      if (lidRef.current === lid) setLoading(false);
    });

  }, [lid]);
  useEffect(() => {
    storage.setItem("ct-tab", tab);
  }, [tab]);
  const jobsActive = jobs.some(j => ["running", "queued"].includes(j.status));
  useEffect(() => {
    if (!lid||local) return;
    let active = true, polling = false;
    const t = setInterval(() => {
      if (polling || document.hidden) return;
      polling = true;
      act(async () => {
        const j = await api<Job[]>("/lectures/" + lid + "/jobs");
        if (!active) return;
        setJobs(j);
        const signature = j.map((x) => x.id + x.status).join();
        if (signature !== lastJob.current) {
          lastJob.current = signature;
          await reload();
          setRefresh((v) => v + 1);
        }
      }).finally(() => {polling = false;});
    }, jobsActive ? 1200 : 12000);
    return () => {active = false; clearInterval(t);};
  }, [lid, jobsActive]);
  const change = (next: LectureDoc | ((d: LectureDoc) => void)) => {
    if (!docRef.current) return;
    undoStack.current.push(docRef.current);
    if (undoStack.current.length > 70) undoStack.current.shift();
    redoStack.current = [];
    const value = typeof next === "function" ? structuredClone(docRef.current) : next;
    if (typeof next === "function") next(value);
    docRef.current = value;
    setDoc(value);
    dirtyRef.current = true;
    setDirty(true);
    storage.setItem(
      "ct-draft-" + lidRef.current,
      JSON.stringify({ revision: revision.current, document: value }),
    );
  };
  const saveNow = useCallback(async (): Promise<boolean> => {
    if (savePromise.current) return savePromise.current;
    if (!dirtyRef.current || !docRef.current || !lidRef.current) return true;
    const target = lidRef.current;
    const work = (async () => {
      setSaving(true);
      try {
        while (dirtyRef.current && target === lidRef.current) {
          const snapshot = docRef.current;
          const row = await api<Lecture>("/lectures/" + target, {
            method: "PUT",
            body: JSON.stringify({
              document: snapshot,
              revision: revision.current,
            }),
          });
          if (target !== lidRef.current) return false;
          revision.current = row.revision;
          if (snapshot === docRef.current) {
            dirtyRef.current = false;
            setDirty(false);
            storage.removeItem("ct-draft-" + target);
          } else
            storage.setItem(
              "ct-draft-" + target,
              JSON.stringify({
                revision: revision.current,
                document: docRef.current,
              }),
            );
        }
        return true;
      } catch (e) {
        setError((e as Error).message);
        return false;
      } finally {
        setSaving(false);
        savePromise.current = null;
      }
    })();
    savePromise.current = work;
    return work;
  }, []);
  useEffect(() => {
    if (!dirty) return;
    const timer = setTimeout(() => {
      saveNow();
    }, 900);
    return () => clearTimeout(timer);
  }, [doc, dirty, saveNow]);
  useEffect(() => {
    const handler = (e: BeforeUnloadEvent) => {
      if (dirtyRef.current) {
        e.preventDefault();
        e.returnValue = "";
      }
    };
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, []);
  const switchLecture = async (target: string) => {
    if (!(await saveNow())) return;
    setLid(target);
    setTab("sources");
  };
  const changeTheme = async (value: ThemeName) => {
    if (themeSaving || value === themeId) return;
    const target = lidRef.current;
    const previous = themeId;
    setThemeSaving(true);
    setThemeId(value);
    try {
      await api("/lectures/" + target + "/theme", {
        method: "PUT",
        body: JSON.stringify({ theme: value }),
      });
      if (target === lidRef.current) {
        setThemeId(value);
        setRefresh((v) => v + 1);
        notify("حُفظ لون المحاضرة. جهّز تصديرًا جديدًا لتحديث المستند.");
      }
    } catch (e) {
      if (target === lidRef.current) setThemeId(previous);
      setError((e as Error).message);
    } finally {
      setThemeSaving(false);
    }
  };
  const travel = (back: boolean) => {
    if (!docRef.current) return;
    const from = back ? undoStack : redoStack;
    const to = back ? redoStack : undoStack;
    const target = from.current.pop();
    if (!target) return;
    to.current.push(docRef.current);
    docRef.current = target;
    setDoc(target);
    dirtyRef.current = true;
    setDirty(true);
    storage.setItem(
      "ct-draft-" + lidRef.current,
      JSON.stringify({ revision: revision.current, document: target }),
    );
  };
  useEffect(()=>{
    function shortcut(e:KeyboardEvent){
      if(modal||transferOpen||!(e.ctrlKey||e.metaKey)||e.altKey||e.isComposing)return;
      if(e.code==="KeyK" && local){
        e.preventDefault();
        if(tab==="library")window.dispatchEvent(new Event("ctrltea-search"));
        else navigate("library");
      }else if(e.code==="KeyS"){
        e.preventDefault();
        if(tab==="library")document.getElementById("save-summary")?.click();
        else act(async()=>{await flushSource.current?.();await saveNow();});
      }else if(tab==="editor" && !(e.target as HTMLElement)?.closest("input,textarea,select,[contenteditable=true]")
        && ["KeyZ","KeyY"].includes(e.code)){
        e.preventDefault();travel(e.code==="KeyZ"&&!e.shiftKey);
      }
    }
    window.addEventListener("keydown",shortcut);
    return ()=>window.removeEventListener("keydown",shortcut);
  });
  const dialog = useRef<HTMLDivElement>(null);
  useEffect(()=>{
    const root=dialog.current;
    if(!modal || !root)return;
    const previous=document.activeElement as HTMLElement;
    const items=()=>Array.from(root.querySelectorAll<HTMLElement>("input,textarea,button,select,a[href],summary,[tabindex='0']"))
      .filter(el=>el.offsetWidth && !el.matches(":disabled"));
    (root.querySelector<HTMLElement>("input:not([type=hidden])")||items()[0])?.focus();
    const trap=(e:KeyboardEvent)=>{
      if(e.key==="Escape")setModal("");
      if(e.key!=="Tab")return;
      const all=items();
      if(document.activeElement===(e.shiftKey?all[0]:all.at(-1))){
        e.preventDefault();(e.shiftKey?all.at(-1):all[0])?.focus();
      }
    };
    root.addEventListener("keydown",trap);
    return ()=>{root.removeEventListener("keydown",trap);previous?.focus();};
  },[modal]);
  const currentCourse = courses.find((c) => c.id === cid);
  const selectedCourse = currentCourse;
  const nav = [
    ["courses", "المقررات", BookOpen],
    ["sources", "المصادر", Files],
    ["authoring", "التأليف", PenLine],
    ["editor", "المحرر", Layers],
    ["export", "المعاينة والتصدير", FileOutput],
    ...(local ? [["library","المكتبة",Library] as const,["providers","إعدادات الخدمات",SlidersHorizontal] as const] : []),
  ] as const;
  const stats = doc
    ? {
        sections: doc.sections.length,
        blocks: doc.sections.reduce((a, s) => a + s.blocks.length, 0),
        complete: doc.sections.filter((s) => s.complete).length,
      }
    : null;
  const desk=useDesk(local,lid,act,async()=>{await reload();setRefresh(v=>v+1)},navigate,async()=>{await flushSource.current?.()},id=>{
    const section=doc?.sections.find(s=>s.id===id||s.blocks.some(b=>b.id===id))
    if(section){setPosition({lid,sid:section.id,bid:section.id===id?undefined:id});setTab('editor')}
  })
  const producing=!["courses","library","providers"].includes(tab)
  return (
    <Desk.Provider value={desk}><div className={"app-shell"+(local?" personal":"")}>
    {local&&<><a className="ct-skip" href="#studio-main">تخطّ إلى المحتوى</a><ActivityCenter/></>}
      <aside className="sidebar">
        <a
          className="brand"
          href="#"
          onClick={(e) => {
            e.preventDefault();
            navigate("courses");
          }}
        >
          <img src="/ct-logo.png" alt="Ctrl+Tea" />
          <div>
            <strong dir="ltr">
              Ctrl+Tea<span>LECTURE STUDIO</span>
            </strong>
            <small>مساحة لصناعة المعرفة</small>
          </div>
        </a>
        <div className="nav-caption">مساحة العمل</div>
        <nav aria-label="مساحة العمل">
          {nav.filter(([key])=>!local||["courses","library","providers"].includes(key)).map(([key, label, Icon], i) => (
            <button
              key={key}
              className={"nav-item " + (tab === key ? "active" : "")}
              aria-label={label}
              aria-current={tab === key ? "page" : undefined}
              title={label}
              disabled={!doc && !["courses","library","providers"].includes(key)}
              onClick={() => navigate(key)}
            >
              <Icon size={19} />
              <span>{label}</span>
              <small>{String(i + 1).padStart(2, "0")}</small>
            </button>
          ))}
          {local&&<button className="nav-item" onClick={()=>desk.open()}><Activity size={18}/><span>النشاط</span>{desk.live&&<i className="ct-live"/>}</button>}
        </nav>
        {local&&doc&&<button className={"ct-return "+(producing?"current":"")} onClick={()=>navigate("sources")}><Files size={18}/>مساحة المحاضرة<ChevronLeft size={16}/></button>}
        <div className="sidebar-project">
          <span className="eyebrow">المقرر الحالي</span>
          <strong>{selectedCourse?.name || "لم يتم اختيار مقرر"}</strong>
          {doc && (
            <>
              <span>{doc.title}</span>
              <button className="text-button" onClick={() => navigate("courses")}>
                تغيير المحاضرة <ArrowLeft size={14} />
              </button>
            </>
          )}
        </div>
        <div className="sidebar-bottom">
          <span className="online-dot" />
          مساحة محلية · على جهازك
        </div>
      </aside>
      <main id="studio-main" tabIndex={-1}>
        <header className="topbar">
          <div className="breadcrumb">
            {producing?doc?.course:"استوديو المحاضرات"} <span>/</span>{" "}
            {nav.find((x) => x[0] === tab)?.[1]}
          </div>
          <div className="top-actions">
            {local&&<button className="ct-activity" onClick={()=>desk.open()}><Activity size={16}/>{desk.live?"جارٍ العمل":"النشاط"}</button>}
            {doc && producing && (
              <>
                <span role="status" className={"save-status " + (dirty ? "pending" : "")}>
                  <span className="online-dot" />
                  {saving
                    ? "جارٍ الحفظ…"
                    : dirty
                      ? "تعديلات غير محفوظة"
                      : "كل التعديلات محفوظة"}
                </span>
                <button
                  className="icon-button"
                  title="تراجع"
                  disabled={!undoStack.current.length}
                  onClick={() => travel(true)}
                >
                  <Undo2 size={17} />
                </button>
                <button
                  className="icon-button"
                  title="إعادة التعديل"
                  disabled={!redoStack.current.length}
                  onClick={() => travel(false)}
                >
                  <Redo2 size={17} />
                </button>
                <button
                  className="icon-button"
                  title="حفظ الآن"
                  onClick={() => saveNow()}
                >
                  <Save size={18} />
                </button>
                <button
                  className="icon-button"
                  title="سجل النسخ"
                  onClick={() => setModal("history")}
                >
                  <History size={18} />
                </button>
                <button
                  className="icon-button"
                  title="إعدادات المحاضرة"
                  onClick={() => setModal("settings")}
                >
                  <Settings size={18} />
                </button>
              </>
            )}
          </div>
        </header>
        {local && <Usage />}
        {message && (
          <div role="status" className="toast success">
            <Check size={17} />
            {message}
            <button aria-label="إغلاق الإشعار" onClick={() => setMessage("")}>
              <X size={15} />
            </button>
          </div>
        )}
        {error && (
          <div role="alert" className="toast error">
            <AlertCircle size={18} />
            <div>{error}</div>
            <button aria-label="إغلاق الخطأ" onClick={() => setError("")}>
              <X size={16} />
            </button>
          </div>
        )}
        {stashed && (
          <div className="banner">
            توجد تعديلات محلية أقدم من النسخة الحالية.
            <button
              onClick={() => {
                if (
                  confirm(
                    "استبدال المحتوى الحالي بالنسخة المحلية؟ ستبقى النسخة الحالية في سجل النسخ.",
                  )
                ) {
                  change(stashed.document);
                  setStashed(null);
                }
              }}
            >
              استعادة التعديلات المحلية
            </button>
            <button onClick={() => setStashed(null)}>تجاهل</button>
          </div>
        )}
        <div className="content">
          {transferOpen && <Transfers courses={courses} currentCourse={cid} saveNow={saveNow} act={act}
            onClose={()=>setTransferOpen(false)} onDone={async result=>{
              await loadCourses();setCid(result.course_id);setRefresh(value=>value+1);
              if(result.mode==="append_sections" && result.lecture_ids[0]===lidRef.current)await loadLecture(lidRef.current);
              else if(result.lecture_ids?.length)setLid(result.lecture_ids[0]);
              notify(result.mode==="append_sections"?"أضيفت الأقسام ومصادرها، مع الاحتفاظ بالمحتوى السابق.":"أضيفت المحاضرات المحددة بمصادرها وسجلها.");
            }}/>}
          {tab==="providers"&&local?<SettingsPage/>:tab === "library" && local ? (
            <StudyLibrary courses={courses} initial={scope} open={async (point,courseId)=>{
              if(!await saveNow())return;
              setPosition(point);
              setCid(courseId);
              setLid(point.lid);
              setTab("editor");
            }}/>
          ) : tab === "courses" ? (
            <>
              <div className="page-heading">
                <div>
                  <span className="eyebrow">مكتبة Ctrl+Tea</span>
                  <h1>المقررات والمحاضرات</h1>
                  <p>اختر مقررًا لمتابعة التحرير أو أنشئ مقررًا جديدًا.</p>
                </div>
                <div className="actions">
                  <button className="button secondary" onClick={()=>setTransferOpen(true)}>
                    <Upload size={16}/>استيراد / تصدير البيانات
                  </button>
                  {courses.length>0&&<button
                    className="button primary"
                    onClick={() => {
                      setCourseName("");
                      setDoctor("");
                      setModal("course");
                    }}
                  >
                    <Plus size={17} />
                    مقرر جديد
                  </button>}
                </div>
              </div>
              {local&&doc&&<section className="ct-resume"><div><small>آخر محاضرة مفتوحة · {doc.course}</small><h2>{doc.title}</h2></div><button className="button secondary" onClick={()=>navigate(stats?.blocks?"editor":"sources")}>متابعة العمل <ArrowLeft size={17}/></button></section>}
              <div className="library-layout">
                <section>
                  <div className="section-label">
                    <h2>المقررات</h2>
                    <span>{courses.length} مقرر</span>
                  </div>
                  <div className="courses-grid">
                    {courses.map((c, i) => (
                      <button
                        key={c.id}
                        className={
                          "course-card " + (cid === c.id ? "selected" : "")
                        }
                        onClick={async () => {
                          if (cid !== c.id && await saveNow()) {
                            setLid(""); setLectures([]); setQuery(""); setCid(c.id);
                          }
                        }}
                        style={
                          {
                            ...themeStyle(design?.themes[i % 3]),
                          } as React.CSSProperties
                        }
                      >
                        <span className="course-symbol">
                          <BookOpen size={22} />
                        </span>
                        <h3>{c.name}</h3>
                        <p>{c.doctor || "بيانات الدكتور غير مضافة"}</p>
                        <footer>
                          <span>{c.lecture_count || 0} محاضرة</span>
                          <ArrowLeft size={17} />
                        </footer>
                      </button>
                    ))}
                  </div>
                  {!courses.length && (
                    <section className="ct-first">
                      <div><span className="eyebrow">مساحة التأليف</span><h2>أنشئ مقرّرك الأول</h2>
                      <p>اجمع محاضرات المادة في مكان واحد. أضف ملفاتك أو تسجيلاتك، ثم حرّر المحاضرة وصدّرها إلى Word وPDF.</p>
                      <button className="button primary" onClick={()=>{setCourseName("");setDoctor("");setModal("course")}}><Plus size={18}/>مقرر جديد</button></div>
                      <div className="ct-pages" aria-hidden="true"><div><BookOpen size={42}/><i/><i/><i/><i/></div></div>
                    </section>
                  )}
                </section>
                {currentCourse && (
                  <section className="lecture-list panel">
                    <div className="section-label">
                      <h2>{currentCourse.name}</h2>
                      <div className="actions">
                        <button
                          className="icon-button"
                          title="تعديل المقرر"
                          onClick={() => {
                            setCourseName(currentCourse.name);
                            setDoctor(currentCourse.doctor);
                            setModal("edit-course");
                          }}
                        >
                          <PenLine size={16} />
                        </button>
                        <button
                          className="icon-button"
                          title="تصدير بيانات المادة كاملة"
                          onClick={() =>
                            act(async () => {
                              if (await saveNow())
                                await download(
                                  "/courses/" + cid + "/bundle",
                                  "CtrlTea_Project.zip",
                                );
                            })
                          }
                        >
                          <Download size={17} />
                        </button>
                        <button
                          className="icon-button danger"
                          title="حذف المقرر"
                          onClick={() =>
                            act(async () => {
                              if (
                                !confirm(
                                  "حذف المقرر ومحاضراته؟ صدّر نسخة مشروع أولًا إذا احتجتها.",
                                )
                              )
                                return;
                              await api("/courses/" + cid, {
                                method: "DELETE",
                              });
                              setCid("");
                              setLid("");
                              await loadCourses();
                            })
                          }
                        >
                          <Trash2 size={16} />
                        </button>
                      </div>
                    </div>
                    <button
                      className="button secondary full"
                      onClick={() => {
                        setLectureTitle("");
                        setNewTheme(design?.default_theme || "cinnamon");
                        setLectureNumber("");
                        setModal("lecture");
                      }}
                    >
                      <Plus size={16} />
                      محاضرة جديدة
                    </button>
                    <Finals key={cid} cid={cid} course={currentCourse.name} lectures={lectures}
                      onChange={() => {setRefresh(v => v + 1); void act(loadCourses);}} />
                    <div className="search">
                      <Search size={16} />
                      <input
                        placeholder="ابحث في المحاضرات"
                        value={query}
                        onChange={(e) => setQuery(e.target.value)}
                      />
                    </div>
                    {lectures
                      .filter((l) => l.title.includes(query))
                      .map((l) => (
                        <div
                          key={l.id}
                          className={
                            "lecture-row " + (l.id === lid ? "current" : "")
                          }
                        >
                          <button
                            className="lecture-open"
                            onClick={() => switchLecture(l.id)}
                          >
                            <BookOpen size={18} />
                            <div>
                              <strong>{l.title}</strong>
                              <small>
                                {new Date(l.updated).toLocaleDateString("ar")}
                              </small>
                            </div>
                            <ArrowLeft size={16} />
                          </button>
                          <button className="icon-button" title="تصدير بيانات هذه المحاضرة" onClick={()=>act(async()=>{
                            if(await saveNow())await download("/lectures/"+l.id+"/bundle","CtrlTea_Lecture_Data.zip");
                          })}><Download size={15}/></button>
                          <button
                            className="icon-button danger"
                            title="حذف المحاضرة"
                            onClick={() =>
                              act(async () => {
                                if (!confirm("حذف المحاضرة؟")) return;
                                await api("/lectures/" + l.id, {
                                  method: "DELETE",
                                });
                                if (l.id === lid) setLid("");
                                setRefresh((v) => v + 1);
                                await loadCourses();
                              })
                            }
                          >
                            <Trash2 size={14} />
                          </button>
                        </div>
                      ))}
                  </section>
                )}
              </div>
              <div className="workflow-note">
                <Leaf size={20} />
                <div>
                  <strong>المعنى أولًا. التنسيق يتكفّل بالباقي.</strong>
                  <p>
                    ابدأ بمصادر موثوقة، راجع المحتوى، ثم صدّر نسخة جاهزة للطلاب.
                  </p>
                </div>
                <div className="palette-dots">
                  {design?.themes.map((c) => (
                    <i key={c.id} style={{ background: c.dark }} />
                  ))}
                </div>
              </div>
            </>
          ) : loading ? (<p role="status">جارٍ تحميل المحاضرة…</p>) : !doc ? (
            <Empty
              title="اختر محاضرة للمتابعة"
              description="يمكنك فتح محاضرة أو إنشاء واحدة من قسم المقررات."
            />
          ) : (
            <>
              <div className="page-heading compact">
                <div>
                  <span className="eyebrow">
                    {doc.course}{" "}
                    <span className="muted">/ المحاضرة {doc.number}</span>
                  </span>
                  <h1>{doc.title}</h1>
                  {lectureTheme && (
                    <button
                      className="lecture-theme-badge"
                      style={themeStyle(lectureTheme)}
                      onClick={() => setModal("settings")}
                    >
                      <i />
                      {lectureTheme.label}
                    </button>
                  )}
                </div>
                <div className="lecture-stats">
                  <span>
                    <b>{stats?.sections}</b> أقسام
                  </span>
                  <span>
                    <b>{sources.length}</b> مصادر
                  </span>
                  <span>
                    <b>{stats?.blocks}</b> عنصر
                  </span>
                </div>
              </div>
              {local&&<Workflow tab={tab} usable={sources.reduce((n,f)=>n+(f.usable||0),0)} count={sources.length} blocks={stats?.blocks||0} exported={exports.some(e=>e.revision===revision.current&&!dirty)}/>}
              {tab === "sources" && (
                <Sources local={local} key={lid}
                  flushSource={flushSource}
                  sources={sources}
                  jobs={jobs}
                  lid={lid}
                  refresh={refresh}
                  act={act}
                  reload={reload}
                  notify={notify}
                />
              )}
              {tab === "authoring" && (
                <Authoring local={local} key={lid} revision={()=>revision.current}
                  doc={doc}
                  lid={lid}
                  saveNow={saveNow}
                  onImported={async () => {
                    storage.removeItem("ct-draft-" + lid);
                    await loadLecture(lid);
                    notify("استُورد المحتوى وأُضيفت نسخة إلى السجل.");
                    setTab("editor");
                  }}
                  act={act}
                />
              )}
              {tab === "editor" && (
                <Editor
                  position={position}
                  local={local}
                  summarize={async sid=>{
                    if(!await saveNow())return;
                    setScope({lid,sid});setTab("library");
                  }}
                  revision={()=>revision.current}
                  saveNow={saveNow}
                  key={lid}
                  theme={lectureTheme}
                  doc={doc}
                  sources={sources}
                  lid={lid}
                  change={change}
                  act={act}
                  notify={notify}
                />
              )}
              {tab === "export" && (
                <Exports local={local}
                  key={lid}
                  theme={lectureTheme}
                  themeSaving={themeSaving}
                  fonts={design?.fonts}
                  doc={doc}
                  lid={lid}
                  jobs={jobs}
                  exports={exports}
                  revision={revision.current}
                  saveNow={saveNow}
                  reload={reload}
                  act={act}
                />
              )}
            </>
          )}
        </div>
      </main>
      {modal && (
        <div className="modal-backdrop" onMouseDown={() => setModal("")}>
          <div ref={dialog} role="dialog" aria-modal="true" aria-label={
              ({settings:"إعدادات المحاضرة",history:"سجل النسخ",lecture:"محاضرة جديدة",course:"مقرر جديد",
              "edit-course":"تعديل المقرر"} as Record<string,string>)[modal]||"إعدادات"}
            className={
              "modal " +
              (["settings", "history", "lecture"].includes(modal) ? "wide" : "")
            }
            onMouseDown={(e) => e.stopPropagation()}
          >
            <button
              className="modal-close icon-button"
              onClick={() => setModal("")}
              aria-label="إغلاق"
            >
              <X size={20} />
            </button>
            {(modal === "course" || modal === "edit-course") && (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  act(async () => {
                    if (!(await saveNow())) return;
                    if (modal === "course") {
                      const c = await api<Course>("/courses", {
                        method: "POST",
                        body: JSON.stringify({ name: courseName, doctor }),
                      });
                      setLid(""); setLectures([]); setQuery(""); setCid(c.id);
                    } else
                      await api("/courses/" + cid, {
                        method: "PUT",
                        body: JSON.stringify({ name: courseName, doctor }),
                      });
                    await loadCourses();
                    setModal("");
                  });
                }}
              >
                <span className="eyebrow">مكتبة المعرفة</span>
                <h2>{modal === "course" ? "مقرر جديد" : "تعديل المقرر"}</h2>
                <Field
                  label="اسم المقرر"
                  value={courseName}
                  onChange={setCourseName}
                />
                <Field
                  label="اسم الدكتور"
                  value={doctor}
                  onChange={setDoctor}
                />
                <button
                  className="button primary full"
                  disabled={!courseName.trim()}
                >
                  حفظ المقرر
                </button>
              </form>
            )}
            {modal === "lecture" && (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  act(async () => {
                    if (!(await saveNow())) return;
                    const l = await api<Lecture>(
                      "/courses/" + cid + "/lectures",
                      {
                        method: "POST",
                        body: JSON.stringify({
                          title: lectureTitle,
                          number: lectureNumber,
                          theme: newTheme,
                        }),
                      },
                    );
                    setLid(l.id);
                    setTab("sources");
                    setRefresh((v) => v + 1);
                    await loadCourses();
                    setModal("");
                  });
                }}
              >
                <span className="eyebrow">خطوة جديدة</span>
                <h2>محاضرة جديدة</h2>
                <Field
                  label="عنوان المحاضرة"
                  value={lectureTitle}
                  onChange={setLectureTitle}
                />
                <Field
                  label="رقم المحاضرة"
                  value={lectureNumber}
                  onChange={setLectureNumber}
                />
                {design && (
                  <ThemePicker
                    themes={design.themes}
                    value={newTheme}
                    onChange={setNewTheme}
                  />
                )}
                <button
                  className="button primary full"
                  disabled={!lectureTitle.trim() || !design}
                >
                  إنشاء المحاضرة
                </button>
              </form>
            )}
            {modal === "settings" && doc && (
              <>
                <span className="eyebrow">تفاصيل وهوية المحاضرة</span>
                <h2>إعدادات المحاضرة</h2>
                {design && (
                  <ThemePicker
                    themes={design.themes}
                    value={themeId}
                    onChange={changeTheme}
                    disabled={themeSaving}
                  />
                )}
                <p className="hint" role="status">
                  {themeSaving
                    ? "جارٍ حفظ لون المحاضرة…"
                    : "اللون محفوظ مستقلًا عن المحتوى. يُطبّق على المستند عند إعادة التصدير."}
                </p>
                <div className="form-grid">
                  <Field
                    label="العنوان"
                    value={doc.title}
                    onChange={(s) =>
                      change((d) => {
                        d.title = s;
                      })
                    }
                  />
                  <Field
                    label="المقرر"
                    value={doc.course}
                    onChange={(s) =>
                      change((d) => {
                        d.course = s;
                      })
                    }
                  />
                  <Field
                    label="اسم الدكتور"
                    value={doc.doctor}
                    onChange={(s) =>
                      change((d) => {
                        d.doctor = s;
                      })
                    }
                  />
                  <Field
                    label="رقم المحاضرة"
                    value={doc.number}
                    onChange={(s) =>
                      change((d) => {
                        d.number = s;
                      })
                    }
                  />
                  <label className="field">
                    <span>حجم الخط: {doc.settings.font_size} pt</span>
                    <input
                      type="range"
                      min="11"
                      max="20"
                      step="0.5"
                      value={doc.settings.font_size}
                      onChange={(e) =>
                        change((d) => {
                          d.settings.font_size = +e.target.value;
                        })
                      }
                    />
                  </label>
                  <label className="field">
                    <span>تباعد الأسطر: {doc.settings.line_spacing}</span>
                    <input
                      type="range"
                      min="1"
                      max="2"
                      step="0.05"
                      value={doc.settings.line_spacing}
                      onChange={(e) =>
                        change((d) => {
                          d.settings.line_spacing = +e.target.value;
                        })
                      }
                    />
                  </label>
                  <label className="field">
                    <span>الهوامش بالميليمتر</span>
                    <input
                      type="number"
                      min="12"
                      max="28"
                      value={doc.settings.margin_mm}
                      onChange={(e) =>
                        change((d) => {
                          d.settings.margin_mm = +e.target.value;
                        })
                      }
                    />
                  </label>
                  <label className="field"><span>طريقة تصدير المعادلات</span>
                    <select value={doc.settings.math_mode || "native"} onChange={e=>change(d=>{d.settings.math_mode=e.target.value as "native"|"portable";})}>
                      <option value="portable">عرض ثابت كصور عالية الدقة</option>
                      <option value="native">معادلات Word أصلية قابلة للتحرير</option>
                    </select><small>الصور تبقى قابلة للتعديل بصيغة LaTeX من الداشبورد. لتعديل المعادلات داخل Word اختر المعادلات الأصلية.</small>
                  </label>
                  <label className="checkbox"><input type="checkbox" checked={doc.settings.embed_fonts !== false}
                    onChange={e=>change(d=>{d.settings.embed_fonts=e.target.checked;})}/>تضمين الخطوط داخل ملف Word</label>
                  <label className="checkbox">
                    <input
                      type="checkbox"
                      checked={doc.settings.end_marker}
                      onChange={(e) =>
                        change((d) => {
                          d.settings.end_marker = e.target.checked;
                        })
                      }
                    />
                    إظهار «انتهت المحاضرة»
                  </label>
                </div>
                <p className="hint">
                  ثيم واحد لجميع الأقسام والفوتر والرسومات المنشأة. يحتفظ الغلاف
                  بشريط ألوانه الأصلي.
                </p>
                <button
                  className="button primary"
                  disabled={themeSaving}
                  onClick={async () => {
                    if (await saveNow()) setModal("");
                  }}
                >
                  حفظ الإعدادات
                </button>
              </>
            )}
            {modal === "history" && doc && (
              <HistoryPanel
                lid={lid}
                revision={() => revision.current}
                saveNow={saveNow}
                act={act}
                restored={async () => {
                  await loadLecture(lid);
                  setModal("");
                  notify("تمت استعادة النسخة.");
                }}
              />
            )}
          </div>
        </div>
      )}
    </div></Desk.Provider>
  );
}

type Act = (fn: () => Promise<any>) => Promise<any>;
function Sources({
  local,
  flushSource,
  sources,
  jobs,
  lid,
  refresh,
  act,
  reload,
  notify,
}: {
  local:boolean;
  flushSource: React.RefObject<(() => Promise<void>) | null>;
  sources: Source[];
  jobs: Job[];
  lid: string;
  refresh: number;
  act: Act;
  reload: () => Promise<any>;
  notify: (s: string) => void;
}) {
  const storage = useContext(WorkspaceStorage);
  const [sid, setSid] = useState(""),
    [pages, setPages] = useState<Page[]>([]),
    [number, setNumber] = useState(1),
    [content, setContent] = useState(""),
    [excluded, setExcluded] = useState(false),
    [pending, setPending] = useState(false),
    [role, setRole] = useState("primary"),
    [linked, setLinked] = useState(""),
    [busy, setBusy] = useState(false),
    [showRaw, setShowRaw] = useState(false);
  const desk=useContext(Desk)
  const [zoom,setZoom]=useState(100),[search,setSearch]=useState(""),[upload,setUpload]=useState(0),[uploadCount,setUploadCount]=useState(0)
  const area = useRef<HTMLTextAreaElement>(null);
  const source = sources.find((s) => s.id === sid);
  const active = pages.find((p) => p.source_id === sid && p.number === number);
  const requestId = useRef(0);
  const savingPage = useRef<Promise<void> | null>(null);
  const [writing, setWriting] = useState(false);
  const fetchPages = async () => {
    if (!sid) return;
    const token = ++requestId.current;
    const rows = await api<Page[]>("/sources/" + sid + "/pages");
    if (token === requestId.current) setPages(rows);
  };
  useEffect(() => {
    if (!sid && sources.length) setSid(sources[0].id);
  }, [sources]);
  useEffect(() => {
    setNumber(1);
    setContent("");
    setExcluded(false);
    setPending(false);
    act(fetchPages);
  }, [sid]);
  useEffect(() => {
    if (!pending) act(fetchPages);
  }, [refresh]);
  useEffect(() => {
    if (active) {
      const saved = storage.getItem("ct-source-" + sid + "-" + number);
      if (saved) {
        try {
          const d = JSON.parse(saved);
          setContent(d.content);
          setExcluded(d.excluded);
          setPending(true);
          return;
        } catch {}
      }
      setContent(active.corrected ?? active.raw);
      setExcluded(!!active.excluded);
      setPending(false);
    }
  }, [active?.source_id, active?.raw, active?.corrected, active?.excluded, number, sid]);
  const persist = async () => {
    if (savingPage.current) return savingPage.current;
    if (!pending || !sid || !active) return;
    setWriting(true);
    savingPage.current = (async () => {
      await api("/sources/" + sid + "/pages/" + number, {
        method: "PUT",
        body: JSON.stringify({ corrected: content, excluded }),
      });
      ++requestId.current;
      setPages(rows => rows.map(p => p.source_id === sid && p.number === number
        ? {...p, corrected:content, excluded:Number(excluded)} : p));
      storage.removeItem("ct-source-" + sid + "-" + number);
      setPending(false);
    })();
    try {
      await savingPage.current;
    } finally {
      savingPage.current = null;
      setWriting(false);
    }
  };
  React.useLayoutEffect(() => {
    flushSource.current = pending ? persist : null;
    return () => { flushSource.current = null; };
  });
  useEffect(() => {
    if (!pending || !sid) return;
    storage.setItem(
      "ct-source-" + sid + "-" + number,
      JSON.stringify({ content, excluded }),
    );
    const timer = setTimeout(() => {
      act(persist);
    }, 1200);
    return () => clearTimeout(timer);
  }, [content, excluded, pending, sid, number]);
  const move = async (newSid: string, newPage = 1) => {
    if (pending) await persist();
    setSid(newSid);
    setNumber(newPage);
  };
  return (
    <>
      {!local&&<div className="step-intro">
        <div>
          <h2>المصادر التي نبني عليها</h2>
          <p>
            حدّد المصدر الأساسي، وصحّح التفريغ مع الرجوع إلى الصفحة الأصلية.
          </p>
        </div>
        <span className="pill">
          <Files size={14} />
          {sources.length} مصادر
        </span>
      </div>}
      {busy&&<Meter label="رفع المصادر" done={upload} total={uploadCount}/>}
      <div className={"source-layout"+(!source?" ct-upload-first":"")}>
        <aside className="panel source-list">
          <FileDrop accept={local?".pdf,.txt,.md,.docx,.png,.jpg,.jpeg,.webp,.mp3,.mpeg,.mpga,.wav,.aac,.m4a,.ogg,.flac,.webm":".pdf,.txt,.md,.docx"} multiple disabled={busy}
            title={busy?"جارٍ رفع المصادر…":!source?"اختر ملفات المحاضرة أو اسحبها هنا":"إضافة مصادر"}
            hint={local?"PDF · نص · DOCX · صور · صوت · حتى 120 MB":"PDF · TXT · Markdown · DOCX"}
            onFiles={files=>act(async()=>{
              setBusy(true);
              try {
                if (pending) await persist();
                setUpload(0);setUploadCount(files.length)
                for(const file of files){
                  const data=new FormData();data.append("file",file);data.append("role",role);
                  data.append("priority",role==="primary"?"0":"1");data.append("linked_id",linked);
                  if(local)data.append("defer","true");
                  const result=await api("/lectures/"+lid+"/sources",{method:"POST",body:data});setSid(result.source.id);setUpload(x=>x+1);
                }
                notify(local?"رُفعت الملفات. اختر طريقة المعالجة ثم ابدأ.":"رُفعت الملفات.");
              }finally{try{await reload();}finally{setBusy(false);}}
            })}/>

          <details className="ct-options"><summary>خيارات الرفع والربط</summary><label className="field">
            <span>نوع الملف المرفوع</span>
            <select value={role} onChange={(e) => setRole(e.target.value)}>
              <option value="primary">مصدر أساسي</option>
              <option value="transcript">تفريغ خارجي</option>
              <option value="support">كتاب داعم</option>
              <option value="previous">محاضرة سابقة</option>
            </select>
          </label>
          <label className="field">
            <span>ربط التفريغ بالأصل</span>
            <select value={linked} onChange={(e) => setLinked(e.target.value)}>
              <option value="">بدون ربط</option>
              {sources
                .filter((s) => s.kind === "pdf")
                .map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
            </select>
          </label>
          </details><div className="source-items">
            {sources.map((s) => (
              <button
                key={s.id}
                className={"source-item " + (sid === s.id ? "active" : "")}
                onClick={() => act(() => move(s.id))}
              >
                <span className="file-type">{s.kind.toUpperCase()}</span>
                <div>
                  <strong>{s.name}</strong>
                  <small>
                    {s.usable||0} / {s.page_count} صفحة بنص ·{" "}
                    {s.role === "primary"
                      ? "أساسي"
                      : s.role === "transcript"
                        ? "تفريغ"
                        : "داعم"}
                  </small>
                </div>
              </button>
            ))}
          </div>
        </aside>
        {!source ? (
          <p className="ct-private">تبقى الملفات على جهازك. بعد الرفع، اختر طريقة استخراج المحتوى قبل إرسال أي صفحة لخدمة خارجية.</p>
        ) : (
          <section className="panel source-workbench">
            {local&&<BatchBar key={sid} source={source} files={sources} page={number}/>}
            <details className="ct-options"><summary>خصائص الملف والأصل · <bdi>{source.name}</bdi></summary>
            <div className="source-toolbar">
              <div>
                <h3>{source.name}</h3>
                <div className="actions">
                  <label className="small-label">
                    الأولوية{" "}
                    <input
                      aria-label="أولوية المصدر"
                      type="number"
                      min="0"
                      max="999"
                      value={source.priority}
                      onChange={(e) =>
                        act(async () => {
                          await api("/sources/" + sid, {
                            method: "PUT",
                            body: JSON.stringify({
                              priority: +e.target.value,
                              role: source.role,
                              linked_id: source.linked_id,
                            }),
                          });
                          await reload();
                        })
                      }
                    />
                  </label>
                  <select
                    aria-label="دور المصدر"
                    value={source.role}
                    onChange={(e) =>
                      act(async () => {
                        await api("/sources/" + sid, {
                          method: "PUT",
                          body: JSON.stringify({
                            priority: source.priority,
                            role: e.target.value,
                            linked_id: source.linked_id,
                          }),
                        });
                        await reload();
                      })
                    }
                  >
                    <option value="primary">أساسي</option>
                    <option value="support">داعم</option>
                    <option value="transcript">تفريغ</option>
                    <option value="previous">محاضرة سابقة</option>
                  </select>
                </div>
              </div>
              <div className="actions">
                <a
                  className="icon-button"
                  href={apiURL("/api/sources/" + sid + "/file")}
                  target="_blank"
                  title="فتح الأصل"
                >
                  <ExternalLink size={17} />
                </a>
                {!local&&<button
                  title="استكمال الاستخراج"
                  className="icon-button"
                  onClick={() =>
                    act(async () => {
                      await api("/sources/" + sid + "/extract", {
                        method: "POST",
                      });
                      await reload();
                    })
                  }
                >
                  <RefreshCw size={17} />
                </button>}
                <button
                  title="حذف المصدر"
                  className="icon-button danger"
                  onClick={() =>
                    act(async () => {
                      if (!confirm("حذف المصدر؟")) return;
                      await api("/sources/" + sid, { method: "DELETE" });
                      setSid("");
                      setPages([]);
                      await reload();
                    })
                  }
                >
                  <Trash2 size={17} />
                </button>
              </div>
            </div>
            {source.kind !== "pdf" && (
              <label className="field source-link">
                <span>ملف PDF الأصلي المرتبط</span>
                <select
                  value={source.linked_id || ""}
                  onChange={(e) =>
                    act(async () => {
                      await api("/sources/" + sid, {
                        method: "PUT",
                        body: JSON.stringify({
                          priority: source.priority,
                          role: source.role,
                          linked_id: e.target.value || null,
                        }),
                      });
                      await reload();
                    })
                  }
                >
                  <option value="">بدون ربط</option>
                  {sources
                    .filter((s) => s.kind === "pdf")
                    .map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name}
                      </option>
                    ))}
                </select>
              </label>
            )}
            </details>
            <div className="page-controls">
              <button className="icon-button" disabled={number<=1} title="الصفحة السابقة" onClick={()=>act(()=>move(sid,number-1))}><ChevronRight size={17}/></button>
              {source.kind !== "pdf" && (
                <button
                  className="text-button"
                  onClick={() =>
                    act(async () => {
                      const n = prompt("رقم الصفحة المطابقة في PDF الأصلي");
                      if (!n) return;
                      if (pending) await persist();
                      await api("/sources/" + sid + "/pages", {
                        method: "POST",
                        body: JSON.stringify({ number: +n, corrected: "" }),
                      });
                      await fetchPages();
                      setNumber(+n);
                      await reload();
                    })
                  }
                >
                  <Plus size={13} />
                  ربط صفحة تفريغ
                </button>
              )}
              <label>
                الصفحة{" "}
                <select
                  aria-label="صفحة المصدر"
                  value={number}
                  onChange={(e) => act(() => move(sid, +e.target.value))}
                >
                  {pages.map((p) => (
                    <option key={p.number} value={p.number}>
                      {p.number}
                      {p.corrected !== null ? " · مصححة" : ""}
                      {p.excluded ? " · مستبعدة" : ""}
                    </option>
                  ))}
                </select>
              </label>
              <button className="icon-button" disabled={number>=pages.length} title="الصفحة التالية" onClick={()=>act(()=>move(sid,number+1))}><ChevronLeft size={17}/></button>
              <input aria-label="بحث في نص الملف" className="ct-search" type="search" value={search} placeholder="بحث في النص" onChange={e=>setSearch(e.target.value)}/>
              <label className="checkbox">
                <input
                  type="checkbox"
                  disabled={writing || !active}
                  checked={excluded}
                  onChange={(e) => {
                    setExcluded(e.target.checked);
                    setPending(true);
                  }}
                />
                استبعاد هذه الصفحة من التأليف
              </label>
              <span className="muted">
                {!active?"":active.corrected !== null
                  ? "نص مصحح"
                  : !active.raw?"بانتظار النص":["tesseract","ocr","printed","handwritten","gemini_ocr"].includes(active?.method || "")
                    ? "OCR يحتاج مراجعة"
                    : "نص مستخرج يحتاج مراجعة"}
              </span>
            </div>
            {search.trim()&&<div className="actions ct-results">{pages.filter(p=>(p.corrected??p.raw).toLowerCase().includes(search.trim().toLowerCase())).map(p=><button key={p.number} className="button secondary small" onClick={()=>act(async()=>{await move(sid,p.number);setTimeout(()=>{let a=area.current;if(a){let i=a.value.toLowerCase().indexOf(search.trim().toLowerCase());a.focus();a.setSelectionRange(i,i+search.trim().length)}},100)})}>صفحة {p.number}</button>)}{!pages.some(p=>(p.corrected??p.raw).toLowerCase().includes(search.trim().toLowerCase()))&&"لا توجد نتائج"}</div>}
            <div
              className={
                "source-compare " +
                (visual(source.kind) || source.linked_id ? "" : "text-only")
              }
            >
              {(visual(source.kind) || source.linked_id) && (
                <div className="original-page">
                  <div className="ct-flex"><b>الأصل · {number}</b><div className="actions"><button title="تصغير الأصل" className="icon-button" onClick={()=>setZoom(Math.max(60,zoom-20))}><ZoomOut size={15}/></button>{zoom}%<button title="تكبير الأصل" className="icon-button" onClick={()=>setZoom(Math.min(300,zoom+20))}><ZoomIn size={15}/></button></div></div>
                  {visual(source.kind) ? (
                    <img
                      src={apiURL(
                        "/api/sources/" + sid + "/pages/" + number + "/image"
                      )}
                      style={{width:zoom+"%",maxWidth:"none"}} alt={"الصفحة الأصلية " + number}
                    />
                  ) : (
                    <iframe
                      title="المصدر الأصلي المرتبط"
                      src={apiURL(
                        "/api/sources/" +
                        source.linked_id +
                        "/file#page=" +
                        number
                      )}
                    />
                  )}
                </div>
              )}
              <div className="transcript">
                <div className="section-label">
                  <strong>النص المصحّح</strong><button title="نسخ النص" className="icon-button" onClick={()=>act(async()=>{await navigator.clipboard.writeText(content);notify("نُسخ النص")})}><Copy size={15}/></button>
                  <span className="hint">
                    {writing ? "جارٍ الحفظ…" : pending ? "تعديلات غير محفوظة" : "محفوظ"}
                  </span>
                  <button
                    className="text-button"
                    onClick={() => setShowRaw(!showRaw)}
                  >
                    {showRaw ? "إخفاء الاستخراج" : "عرض الاستخراج الأصلي"}
                  </button>
                </div>
                {audioKind(source.kind)&&<audio controls preload="metadata" style={{width:"100%"}} src={apiURL("/api/sources/"+sid+"/file")}/>}
                {local&&active&&<details className="ct-options"><summary>أدوات الصفحة فقط</summary><PageTools key={sid+":"+number} source={source} number={number} text={content} apply={value=>{setContent(value);setPending(true)}} persist={persist} act={act}/></details>}
                {showRaw && (
                  <pre className="raw-text">
                    {active?.raw || "لم يكتمل الاستخراج بعد."}
                  </pre>
                )}
                <textarea
                  ref={area}
                  dir="auto" disabled={writing || !active}
                  aria-label="النص المصحح"
                  value={content}
                  onChange={(e) => {
                    setContent(e.target.value);
                    setPending(true);
                  }}
                  placeholder="صحّح النص هنا، أو الصق التفريغ الخارجي…"
                />
                <div className="actions">
                  <button
                    className="button primary"
                    disabled={!pending || writing}
                    onClick={() => act(persist)}
                  >
                    <Save size={16} />
                    حفظ التصحيح
                  </button>
                  <button
                    className="button secondary"
                    onClick={() => {
                      if (writing) return;
                      const a = area.current;
                      if (!a || a.selectionStart === a.selectionEnd) return;
                      setContent(
                        content.slice(0, a.selectionStart) +
                          content.slice(a.selectionEnd),
                      );
                      setPending(true);
                    }}
                  >
                    استبعاد النص المحدد
                  </button>
                </div>
                <p className="hint">
                  يمكن استبعاد الكلام غير التعليمي من النص المصحح؛ يظل الأصل
                  محفوظًا للمقارنة.
                </p>
              </div>
            </div>
          </section>
        )}
      </div>
      {!local&&<JobList jobs={jobs.filter((j) => j.kind === "extract")} act={act} />}
    </>
  );
}
function JobList({ jobs, act }: { jobs: Job[]; act: Act }) {
  const items = jobs.filter((j) => j.status !== "done");
  if (!items.length) return null;
  return (
    <div className="job-list">
      {items.map((j) => {
        const error = j.error ? JSON.parse(j.error) : null;
        return (
          <div key={j.id} className={"job panel " + j.status}>
            <div className="actions">
              {j.status === "failed" ? (
                <AlertCircle size={18} />
              ) : (
                <Clock size={18} />
              )}
              <strong>
                {j.kind === "extract" ? "استخراج المصدر" : "تجهيز Word وPDF"}
              </strong>
              <span>
                {j.status === "failed"
                  ? "تعذرت المهمة"
                  : j.status === "queued"
                    ? "بانتظار التنفيذ"
                    : `${j.progress}%`}
              </span>
            </div>
            {j.status === "running" && (
              <progress max="100" value={j.progress} />
            )}
            {error && (
              <>
                <p>{error.message}</p>
                <div className="actions">
                  <button
                    className="button secondary small"
                    onClick={() =>
                      act(() =>
                        api("/jobs/" + j.id + "/retry", { method: "POST" }),
                      )
                    }
                  >
                    إعادة المحاولة
                  </button>
                </div>
              </>
            )}
          </div>
        );
      })}
    </div>
  );
}
function Authoring({
  local,revision,
  doc,
  lid,
  saveNow,
  onImported,
  act,
}: {
  doc: LectureDoc;
  lid: string;
  saveNow: () => Promise<boolean>;
  onImported: () => Promise<any>;
  local:boolean;revision:()=>number;
  act: Act;
}) {
  const [preferences,setPreferences]=useState("");
  const preferenceError = preferencesError(preferences);
  const [result, setResult] = useState<any>(null),
    [preview, setPreview] = useState<any>(null),
    [runs, setRuns] = useState<any[]>([]),
    [selected, setSelected] = useState<string[]>([]),
    [busy, setBusy] = useState(false),
    [overwrite, setOverwrite] = useState(false),
    [validationErrors, setValidationErrors] = useState<ValidationIssue[]>([]);
  useEffect(() => {
    act(async () => setRuns(await api("/lectures/" + lid + "/authoring/runs")));
  }, [lid]);
  const inspect = async (payload: any) => {
    setPreview(null);
    setResult(null);
    setValidationErrors([]);
    if (!(await saveNow())) return;
    try {
      const p = await api("/lectures/" + lid + "/authoring/preview", {
        method: "POST",
        body: JSON.stringify({ result: payload }),
      });
      setResult(payload);
      setPreview(p);
      setOverwrite(false);
    } catch (error) {
      if (error instanceof ApiError && error.errors.length)
        setValidationErrors(error.errors);
      else throw error;
    }
  };
  return (
    <>
      {!local&&<div className="step-intro">
        <div>
          <h2>تأليف أكاديمي، بخطوات قابلة للاستكمال</h2>
          <p>
            اختر نطاق العمل، ثم راجع التغييرات قبل اعتمادها. يمكنك أيضاً تنزيل حزمة للعمل خارج التطبيق.
          </p>
        </div>
      </div>}
      {local&&<Studio setSelected={setSelected} lid={lid} doc={doc} selected={selected} preferences={preferences} setPreferences={setPreferences} revision={revision} act={act} saveNow={saveNow} inspect={inspect} reload={onImported}/>}
      <details className="ct-manual" open={!local}><summary>تأليف خارجي · تنزيل الحزمة أو استيراد نتيجة</summary><div className="author-grid">
        <section className="panel author-card">
          <span className="step-number">01</span>
          <h2>جهّز حزمة التأليف</h2>
          <p>
            عند استبعاد صفحات، يُحجب الملف المتأثر وتُرفق النصوص المتاحة وصور صفحات PDF المسموحة فقط. قد تتضمن الحزمة أصول الملفات الأخرى كاملة. راجع محتواها قبل مشاركتها.
          </p>
          {doc.sections.length > 0 && (
            <div className="task-sections">
              {doc.sections.map((s) => (
                <label key={s.id} className="checkbox">
                  <input
                    type="checkbox"
                    checked={selected.includes(s.id)}
                    onChange={(e) =>
                      setSelected((x) =>
                        e.target.checked
                          ? [...x, s.id]
                          : x.filter((v) => v !== s.id),
                      )
                    }
                  />
                  {s.title}
                  <span className={"pill " + (s.complete ? "green" : "")}>
                    {s.complete ? "مكتمل" : "بانتظار التأليف"}
                  </span>
                </label>
              ))}
            </div>
          )}
          {local ? (
            <p className="hint" role={preferenceError ? "alert" : undefined}>
              {preferenceError || "تتضمن الحزمة التوجيهات الإضافية التي تكتبها أعلى هذه الصفحة."}
            </p>
          ) : (
            <AuthorPreferences value={preferences} onChange={setPreferences} />
          )}
          <button
            className="button primary"
            disabled={busy || !!preferenceError}
            onClick={() =>
              act(async () => {
                if (!(await saveNow())) return;
                setBusy(true);
                try {
                  await download(
                    "/lectures/" + lid + "/authoring/packet",
                    "CtrlTea_Authoring.zip",
                    selected.length ? { section_ids: selected, preferences } : {preferences},
                  );
                  setRuns(await api("/lectures/" + lid + "/authoring/runs"));
                } finally {
                  setBusy(false);
                }
              })
            }
          >
            <Download size={17} />
            {busy ? "جارٍ التجهيز…" : "تنزيل حزمة التأليف"}
          </button>
          <p className="hint">
            دون تحديد: تُجهّز الأقسام غير المكتملة فقط. يمكنك استيراد كل قسم عند
            انتهائه.
          </p>
        </section>
        <section className="panel author-card">
          <span className="step-number">02</span>
          <h2>شغّل المؤلف الذي تختاره</h2>
          <p>
            افتح الحزمة في أداة التأليف التي تختارها واطلب منها اتباع
            {" "}<bdi>START-HERE.txt</bdi>.
          </p>
          <div className="instruction">
            استورد <bdi>result.json</bdi> وحده وراجع تقرير الجودة المنفصل خارج التطبيق.
          </div>
          <a
            href={apiURL("/api/authoring/schema")}
            target="_blank"
            className="text-button"
          >
            عرض Schema التأليف <ExternalLink size={14} />
          </a>
        </section>
        <section className="panel author-card">
          <span className="step-number">03</span>
          <h2>استورد وراجع</h2>
          <p>افحص النتيجة، ومراجعها، وأثر استبدالها على التعديلات الحالية.</p>
          <FileDrop accept=".json" title="أسقط ملف نتيجة التأليف هنا" hint="result.json — أو انقر لاختياره"
            onFiles={files=>act(async()=>{
              let payload;
              try {payload=JSON.parse(await files[0].text());}
              catch {setPreview(null);setResult(null);setValidationErrors([{location:"الملف",message:"تعذر قراءة JSON. تحقق من الأقواس والفواصل وإزالة Markdown من الملف."}]);return;}
              await inspect(payload);
            })}/>

        </section>
      </div>
      </details>{validationErrors.length > 0 && (
        <section
          className="panel validation-errors"
          role="alert"
          aria-label="أخطاء نتيجة التأليف"
        >
          <h3>صحّح نتيجة التأليف قبل الاستيراد</h3>
          <p>
            لم يُغيَّر محتوى المحاضرة. أعد هذه الملاحظات إلى المؤلف ثم افحص
            الملف مجددًا.
          </p>
          <ul>
            {validationErrors.map((e, i) => (
              <li key={i}>
                <strong>{e.location}</strong>
                <span>{e.message}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {preview && (
        <section className="panel import-preview">
          <div className="section-label">
            <h2>مراجعة المسوّدة</h2>
            <span className="pill">{preview.section_count} أقسام</span>
          </div>
          {preview.conflicts.length > 0 && (
            <div className="banner warning">
              <AlertCircle size={18} />
              <div>
                النتيجة ستستبدل محتوى موجودًا أو عُدّل بعد تجهيز الحزمة.
                <label className="checkbox">
                  <input
                    type="checkbox"
                    checked={overwrite}
                    onChange={(e) => setOverwrite(e.target.checked)}
                  />
                  راجعت التغييرات وأوافق على الاستبدال مع الاحتفاظ بالنسخة
                  السابقة.
                </label>
              </div>
            </div>
          )}
          <ImportChanges before={doc.sections} after={preview.document.sections} />
          {preview.checks.issues.length > 0 && (
            <details open>
              <summary>{preview.checks.issues.length} ملاحظات للمراجعة</summary>
              <ul>
                {preview.checks.issues.map((x: any, i: number) => (
                  <li key={i}>{x.message}</li>
                ))}
              </ul>
            </details>
          )}
          <div className="actions">
            <button
              className="button primary"
              disabled={preview.conflicts.length > 0 && !overwrite}
              onClick={() =>
                act(async () => {
                  if (!(await saveNow())) return;
                  await api("/lectures/" + lid + "/authoring/import", {
                    method: "POST",
                    body: JSON.stringify({
                      result,
                      revision: preview.revision,
                      allow_conflicts: overwrite,
                    }),
                  });
                  await onImported();
                })
              }
            >
              <Check size={17} />
              اعتماد الاستيراد في المحرر
            </button>
            <button
              className="button secondary"
              onClick={() => setPreview(null)}
            >
              إلغاء
            </button>
          </div>
        </section>
      )}
      {runs.length > 0 && (
        <section className="panel run-history">
          <h3>سجل التأليف</h3>
          {runs.map((r) => (
            <div className="run-row" key={r.id}>
              <span>{new Date(r.created).toLocaleString("ar")}</span>
              <span>
                {r.tasks.filter((t: any) => t.status === "imported").length} /{" "}
                {r.tasks.length} مهام مستوردة
              </span>
              <span className="pill">
                {r.status === "complete"
                  ? "مكتمل"
                  : r.status === "partial"
                    ? "مستكمل جزئيًا"
                    : "بانتظار النتيجة"}
              </span>
            </div>
          ))}
        </section>
      )}
    </>
  );
}
function HistoryPanel({
  lid,
  revision,
  saveNow,
  act,
  restored,
}: {
  lid: string;
  revision: () => number;
  saveNow: () => Promise<boolean>;
  act: Act;
  restored: () => Promise<any>;
}) {
  const [rows, setRows] = useState<any[]>([]);
  useEffect(() => {
    act(async () => setRows(await api("/lectures/" + lid + "/revisions")));
  }, [lid]);
  return (
    <>
      <h2>نسخ محفوظة، يمكنك الرجوع إليها</h2>
      <p className="muted">استعادة نسخة تحفظ الحالة الحالية في السجل أولًا.</p>
      {rows.map((r) => (
        <div className="revision-row" key={r.id}>
          <div>
            <strong>{r.reason}</strong>
            <small>{new Date(r.created).toLocaleString("ar")}</small>
          </div>
          <button
            className="button secondary small"
            onClick={() =>
              act(async () => {
                if (!confirm("استعادة هذه النسخة؟") || !(await saveNow()))
                  return;
                await api(
                  "/lectures/" + lid + "/revisions/" + r.id + "/restore",
                  {
                    method: "POST",
                    body: JSON.stringify({ revision: revision() }),
                  },
                );
                await restored();
              })
            }
          >
            استعادة
          </button>
        </div>
      ))}
      {!rows.length && <p>سيظهر سجل النسخ بعد أول تعديل محفوظ.</p>}
    </>
  );
}

function LayoutControls({ value = {}, onChange }: {
  value?: LayoutOptions; onChange: (value: LayoutOptions) => void;
}) {
  return <details className="layout-controls">
    <summary>اتجاه العنصر وتوزيعه على الصفحات</summary>
    <div className="layout-options">
      <label className="checkbox"><input type="checkbox" checked={!!value.page_before}
        onChange={e => onChange({...value, page_before:e.target.checked})}/>بدء صفحة جديدة قبله</label>
      <label className="checkbox"><input type="checkbox" checked={!!value.keep_with_next}
        onChange={e => onChange({...value, keep_with_next:e.target.checked})}/>إبقاؤه مع العنصر التالي</label>
      <label className="field"><span>تقسيم العنصر</span><select value={value.keep_together || "auto"}
        onChange={e => onChange({...value, keep_together:e.target.value as LayoutOptions["keep_together"]})}>
        <option value="auto">تلقائي بحسب الحجم</option><option value="keep">إبقاؤه كاملًا إذا اتسع بصفحة</option>
        <option value="split">السماح بامتداده إلى الصفحة التالية</option></select></label>
      <label className="field"><span>اتجاه النص</span><select value={value.direction || "auto"}
        onChange={e => onChange({...value, direction:e.target.value as LayoutOptions["direction"]})}>
        <option value="auto">تلقائي</option><option value="rtl">عربي RTL</option><option value="ltr">إنجليزي LTR</option>
      </select></label>
    </div>
    <p className="hint">تظهر النتيجة النهائية بعد إعادة تجهيز PDF. العنصر الأطول من صفحة يحتاج إلى التقسيم.</p>
  </details>;
}

function WordImport({lid, act, onImport}: {lid:string; act:Act; onImport:(sections:Section[])=>void}) {
  const [pending,setPending] = useState<{sections:Section[]; warnings:string[]}|null>(null);
  const [loading,setLoading] = useState(false);
  return <div className="word-import">
    <FileDrop accept=".docx" disabled={loading} title={loading?"جارٍ قراءة Word…":"أسقط ملف Word لتحرير محتواه"}
      hint="DOCX — أو انقر لاختيار الملف" onFiles={files=>act(async()=>{
        setLoading(true);try{const data=new FormData();data.append("file",files[0]);
          setPending(await api("/lectures/"+lid+"/word/preview",{method:"POST",body:data}));
        }finally{setLoading(false);}
      })}/>

    {pending && <div className="panel import-preview">
      <h3>مراجعة محتوى Word قبل الإضافة</h3>
      <p>ستضاف {pending.sections.length} أقسام، تضم {pending.sections.reduce((n,s)=>n+s.blocks.length,0)} عناصر. يحتفظ التطبيق بالملف الأصلي ضمن المصادر، وتطبّق العناصر تصميم المحاضرة.</p>
      <p className="hint">استيراد النصوص والقوائم والجداول ومعادلات Word الأصلية. الصور والتخطيطات الخاصة تحتاج مراجعة؛ لا يعيد الاستيراد تصميم Word حرفيًا.</p>
      {pending.warnings.map((warning,i)=><p className="inline-error" key={i}>{warning}</p>)}
      <details><summary>المحتوى المستورد</summary>{pending.sections.map(section=><div key={section.id}><strong>{section.title}</strong>
        {section.blocks.map(block=><p key={block.id}>{labels[block.kind]}: {(block.text||block.latex||block.items?.join(" · ")||block.headers.join(" · ")).slice(0,260)}</p>)}</div>)}</details>
      <div className="actions"><button className="button primary small" onClick={()=>{onImport(pending.sections);setPending(null);}}>إضافة إلى المحاضرة</button>
      <button className="button secondary small" onClick={()=>setPending(null)}>إغلاق المعاينة</button></div>
    </div>}
  </div>;
}

function Editor({
  local,position,summarize,revision,
  saveNow,
  doc,
  theme,
  sources,
  lid,
  change,
  act,
  notify,
}: {
  position?: StudyPosition;
  local:boolean;
  summarize:(sid:string)=>void;
  revision:()=>number;
  doc: LectureDoc;
  theme?: LectureTheme;
  sources: Source[];
  lid: string;
  saveNow: () => Promise<boolean>;
  change: (x: LectureDoc | ((d: LectureDoc) => void)) => void;
  act: Act;
  notify: (s: string) => void;
}) {
  const drag = useRef("");
  const [find,setFind]=useState(""),[focus,setFocus]=useState(false),[activeBlock,setActiveBlock]=useState("")

  const [zoom,setZoom]=useState(100);
  useEffect(()=>{
    if(!position||position.lid!==lid)return;
    if(position.sid)setSelected(position.sid)
    if(!position.bid)return;
    setActiveBlock(position.bid)
    const target=document.getElementById("block-"+position.bid);
    target?.focus();
    target?.scrollIntoView({block:"center"});
  },[position,lid]);
  const [selected, setSelected] = useState(position?.sid || doc.sections[0]?.id || ""),
    [sourceOpen, setSourceOpen] = useState(false),
    [sourceId, setSourceId] = useState(sources[0]?.id || ""),
    [sourcePage, setSourcePage] = useState(1),
    [preview, setPreview] = useState(false),
    [kind, setKind] = useState("explanation");
  useEffect(() => {
    if (!doc.sections.some((s) => s.id === selected))
      setSelected(doc.sections[0]?.id || "");
  }, [doc.sections, selected]);
  const section = doc.sections.find((s) => s.id === selected);
  const sectionIndex=section ? doc.sections.indexOf(section) : -1;
  const questionNumbers = new Map<string, number>();
  for (const current of doc.sections) {
    for (const block of current.blocks)
      if (block.kind === "exercise") questionNumbers.set(block.id, questionNumbers.size + 1);
    if (current === section) break;
  }
  const sectionHeading=useRef<HTMLHeadingElement>(null);
  const readSection=(id:string)=>{
    setSelected(id);
    if(preview)requestAnimationFrame(()=>{
      sectionHeading.current?.focus();
      sectionHeading.current?.scrollIntoView({block:"start"});
    });
  };
  const patch = (fn: (s: Section) => void) =>
    change((d) => {
      const s = d.sections.find((s) => s.id === selected);
      if (s) fn(s);
    });
  const addSection = () => {
    const sid = id();
    change((d) => {
      d.sections.push({
        id: sid,
        title: "قسم جديد",
        palette: "cinnamon", // legacy scientific schema field; rendering uses lecture metadata
        complete: false,
        blocks: [],
      });
    });
    setSelected(sid);
  };
  return (
    <>
      <details className="word-panel"><summary>استيراد من Word</summary>
      <WordImport lid={lid} act={act} onImport={sections=>{
        change(d=>{d.sections.push(...sections);});setSelected(sections[0]?.id||selected);
        notify("أضيف محتوى Word؛ راجع العناصر قبل اعتبار الأقسام مكتملة.");
      }}/></details>
      <div className="editor-toolbar">
        <div className="segmented">
          <button
            className={!preview ? "active" : ""}
            onClick={() => setPreview(false)}
          >
            <PenLine size={16} />
            تحرير المحتوى
          </button>
          <button
            className={preview ? "active" : ""}
            onClick={async () => {if (await saveNow()) setPreview(true);}}
          >
            <Eye size={16} />
            قراءة سريعة
          </button>
        </div>
        <div className="actions">
          <Zoom value={zoom} change={setZoom}/>
          {!preview&&<button className="text-button" aria-pressed={focus} onClick={()=>setFocus(!focus)}>{focus?"عرض الأقسام":"وضع التركيز"}</button>}
          {local && section && <button className="text-button" disabled={!section.blocks.length}
            onClick={()=>summarize(section.id)}>تلخيص القسم</button>}
          <button
            className="button secondary small"
            onClick={() => setSourceOpen(!sourceOpen)}
          >
            <PanelLeftClose size={16} />
            {sourceOpen ? "إخفاء المصدر" : "عرض المصدر"}
          </button>
        </div>
      </div>
      <div
        className={
          "editor-layout " +(focus&&!preview?"ct-focus ":"")+
          (sourceOpen ? "with-source " : "") +
          (preview ? "reading-mode" : "")
        }
        style={{...themeStyle(theme),"--reading-size":doc.settings.font_size*zoom/100+"pt",
            "--reading-line":doc.settings.line_spacing+0.35} as React.CSSProperties}
      >
        <aside className="outline panel">
          <div className="section-label">
            <h3>محتوى المحاضرة</h3>
            <button
              title="إضافة قسم"
              className="icon-button"
              onClick={addSection}
            >
              <Plus size={18} />
            </button>
          </div>
          {doc.sections.length>0&&<input className="ct-find" type="search" value={find} onChange={e=>setFind(e.target.value)} aria-label="بحث في الأقسام" placeholder="بحث في الأقسام"/>}
          {doc.sections.map((s, i) => (
            <button hidden={!!find&&!s.title.toLowerCase().includes(find.toLowerCase())}
              aria-current={s.id === selected ? "true" : undefined}
              key={s.id}
              className={"outline-item " + (s.id === selected ? "active" : "")}
              onClick={() => readSection(s.id)}
            >
              <span style={{ color: theme?.dark }}>
                {String(i + 1).padStart(2, "0")}
              </span>
              <div>
                {s.title}
                <small>{s.blocks.length} عناصر
                  {s.blocks.some(b => b.issue && !b.issue_resolved) && " · تحتاج مراجعة"}
                </small>
              </div>
              {s.complete && <Check size={14} />}
            </button>
          ))}
          <button className="text-button" onClick={addSection}>
            <Plus size={15} />
            إضافة قسم
          </button>
        </aside>
        <section className={"editor-canvas"+(section&&!preview?" ct-sheet":"")}>
          {!section ? (
            <Empty
              title="ابدأ بتقسيم المحاضرة"
              description="أضف قسمًا أو استورد نتيجة المؤلف الخارجي."
            >
              <button className="button primary" onClick={addSection}>
                <Plus size={16} />
                قسم جديد
              </button>
            </Empty>
          ) : (
            <>
              {preview ? <h2 dir="auto" tabIndex={-1} ref={sectionHeading}>{section.title}</h2> : <div className="section-editor-heading" style={themeStyle(theme)}>
                <input
                  dir="auto" aria-label="عنوان القسم"
                  value={section.title}
                  onChange={(e) =>
                    patch((s) => {
                      s.title = e.target.value;
                    })
                  }
                />
                <div className="section-controls">
                  <span className="small-label">
                    {section.blocks.length} عناصر
                  </span>
                  <label className="checkbox">
                    <input
                      type="checkbox"
                      checked={section.complete}
                      onChange={(e) =>
                        patch((s) => {
                          s.complete = e.target.checked;
                        })
                      }
                    />
                    اكتمل المحتوى
                  </label>
                  <label className="checkbox"><input type="checkbox"
                    checked={!!doc.settings.layout?.[section.id]?.page_before}
                    onChange={e=>change(d=>{d.settings.layout ||= {};d.settings.layout[section.id]={...d.settings.layout[section.id],page_before:e.target.checked};})}/>
                    بدء القسم بصفحة جديدة</label>
                  <div className="actions">
                    <button
                      title="تقديم القسم"
                      className="icon-button"
                      disabled={doc.sections[0].id === selected}
                      onClick={() =>
                        change((d) => {
                          const i = d.sections.findIndex(
                            (s) => s.id === selected,
                          );
                          [d.sections[i - 1], d.sections[i]] = [
                            d.sections[i],
                            d.sections[i - 1],
                          ];
                        })
                      }
                    >
                      <ChevronUp size={16} />
                    </button>
                    <button
                      title="تأخير القسم"
                      className="icon-button"
                      disabled={doc.sections.at(-1)?.id === selected}
                      onClick={() =>
                        change((d) => {
                          const i = d.sections.findIndex(
                            (s) => s.id === selected,
                          );
                          [d.sections[i + 1], d.sections[i]] = [
                            d.sections[i],
                            d.sections[i + 1],
                          ];
                        })
                      }
                    >
                      <ChevronDown size={16} />
                    </button>
                    <button
                      title="حذف القسم"
                      className="icon-button danger"
                      onClick={() => {
                        if (confirm("حذف القسم وعناصره؟"))
                          change((d) => {
                            d.sections = d.sections.filter(
                              (s) => s.id !== selected,
                            );
                          });
                      }}
                    >
                      <Trash2 size={16} />
                    </button>
                  </div>
                </div>
              </div>}
              {!preview&&<div className="ct-insert actions"><span>إدراج</span>{["explanation","equation","table","code","figure"].map(k=><button key={k} className="text-button" disabled={k==="figure"&&!sources.length} onClick={()=>{
                const block=newBlock(k,sources[0]);patch(s=>{const i=s.blocks.findIndex(b=>b.id===activeBlock);s.blocks.splice(i<0?s.blocks.length:i+1,0,block)});setActiveBlock(block.id);
                setTimeout(()=>document.getElementById("block-"+block.id)?.scrollIntoView({block:"center"}),60)
              }}><Plus size={14}/>{labels[k]}</button>)}</div>}
              <div className="blocks" style={!preview?{fontSize:zoom+"%"}:{}}>
                {section.blocks.map((b, i) => (
                  <div
                    key={b.id}
                    id={"block-"+b.id} tabIndex={-1}
                    onDragOver={e=>{if(drag.current){e.preventDefault();e.dataTransfer.dropEffect="move";}}}
                    onDrop={e=>{
                      const from=section.blocks.findIndex(item=>item.id===drag.current);
                      if (!drag.current || from<0 || from===i)return;
                      e.preventDefault();drag.current="";
                      patch(s=>s.blocks.splice(i,0,...s.blocks.splice(from,1)));
                      notify("نُقل العنصر إلى الموضع "+(i+1));
                    }}
                    onFocus={()=>setActiveBlock(b.id)}
                    className={"block " + b.kind+(activeBlock===b.id?" ct-editing":"")}
                    style={themeStyle(theme)}
                  >
                    <div className="block-toolbar">
                      {!preview && <span className="grip" draggable title="اسحب لتغيير الترتيب أو استخدم أسهم النقل"
                        onDragStart={e=>{
                          drag.current=b.id;e.dataTransfer.setData("application/x-ctrltea",b.id);
                          e.dataTransfer.effectAllowed="move";
                        }} onDragEnd={()=>{drag.current="";}}><GripVertical size={18}/></span>}
                      <span className="block-type">{labels[b.kind]}{b.kind === "exercise" && ` ${questionNumbers.get(b.id)}`}</span>
                      {b.kind !== "exercise" && <span className="block-order">
                        {String(i + 1).padStart(2, "0")}
                      </span>}
                      {!preview && <div className="actions">
                        <Regenerate run={(preferences) => act(async () => {
                          if (!(await saveNow())) return;
                          await download("/lectures/" + lid + "/authoring/packet", "CtrlTea_Block.zip", {block_id: b.id, preferences});
                          notify("نُزّلت حزمة العنصر والمصادر. راجع النتيجة في التأليف قبل اعتمادها.");
                        })}/>
                        <button
                          title="تحريك العنصر للأعلى"
                          className="icon-button"
                          disabled={i === 0}
                          onClick={() =>
                            patch((s) => {
                              [s.blocks[i - 1], s.blocks[i]] = [
                                s.blocks[i],
                                s.blocks[i - 1],
                              ];
                            })
                          }
                        >
                          <ChevronUp size={15} />
                        </button>
                        <button
                          title="تحريك العنصر للأسفل"
                          className="icon-button"
                          disabled={i === section.blocks.length - 1}
                          onClick={() =>
                            patch((s) => {
                              [s.blocks[i + 1], s.blocks[i]] = [
                                s.blocks[i],
                                s.blocks[i + 1],
                              ];
                            })
                          }
                        >
                          <ChevronDown size={15} />
                        </button>
                        <button title="نسخ العنصر" className="text-button" onClick={()=>patch(s=>{
                          const duplicate=structuredClone(b);duplicate.id=id();duplicate.issue_resolved=false;s.blocks.splice(i+1,0,duplicate);
                        })}>نسخ</button>
                        <select aria-label="نقل العنصر إلى قسم" value="" onChange={e=>{
                          const target=e.target.value;if(!target)return;
                          change(d=>{const from=d.sections.find(s=>s.id===selected);const to=d.sections.find(s=>s.id===target);
                            if(from&&to){const [block]=from.blocks.splice(i,1);to.blocks.push(block);}});
                        }}><option value="">نقل إلى قسم…</option>{doc.sections.filter(s=>s.id!==selected).map(s=><option key={s.id} value={s.id}>{s.title}</option>)}</select>
                        <button
                          title="حذف العنصر"
                          className="icon-button danger"
                          onClick={() => {
                            if (confirm("حذف هذا العنصر؟"))
                              patch((s) => {
                                s.blocks.splice(i, 1);
                              });
                          }}
                        >
                          <Trash2 size={15} />
                        </button>
                      </div>}
                    </div>
                    {!preview && <BlockReview block={b} resolve={value => patch(s => {
                      s.blocks[i].issue_resolved = value;
                    })}/>}
                    {!preview && <details className="ct-options"><summary>مساعدة الكتابة وتنسيق الصفحة</summary><BlockTools block={b} lid={lid} local={local} revision={revision}
                      saveNow={saveNow} update={changes=>patch(s=>{
                        const item=s.blocks.find(x=>x.id===b.id);
                        if(item)Object.assign(item,changes,{issue_resolved:false});
                      })}/>
                    <LayoutControls value={doc.settings.layout?.[b.id]} onChange={value=>change(d=>{
                      d.settings.layout ||= {};d.settings.layout[b.id]=value;
                    })}/></details>}
                    {preview ? (
                      <BlockReader
                        direction={doc.settings.layout?.[b.id]?.direction}
                        b={b}
                        lid={lid}
                        theme={theme?.id || "cinnamon"}
                      />
                    ) : (
                      <BlockEditor local={local}
                        b={b}
                        sources={sources}
                        palette={theme?.id || "cinnamon"}
                        onChange={(next) =>
                          patch((s) => {
                            s.blocks[i] = {...next, issue_resolved: false};
                          })
                        }
                        act={act}
                        notify={notify}
                      />
                    )}
                  </div>
                ))}
              </div>
              {preview && doc.sections.length>1 && <div className="section-pager">
                <button className="text-button" disabled={sectionIndex<=0}
                  onClick={()=>readSection(doc.sections[sectionIndex-1].id)}>القسم السابق</button>
                <span>{sectionIndex+1} من {doc.sections.length}</span>
                <button className="text-button" disabled={sectionIndex===doc.sections.length-1}
                  onClick={()=>readSection(doc.sections[sectionIndex+1].id)}>القسم التالي</button>
              </div>}
              {!preview && (
                <div className="add-block">
                  <select
                    aria-label="نوع العنصر الجديد"
                    value={kind}
                    onChange={(e) => setKind(e.target.value)}
                  >
                    {Object.entries(labels).map(([k, v]) => (
                      <option key={k} value={k}>
                        {v}
                      </option>
                    ))}
                  </select>
                  <button
                    className="button secondary"
                    disabled={kind === "figure" && !sources.length}
                    onClick={() =>
                      patch((s) => {
                        s.blocks.push(newBlock(kind, sources[0]));
                      })
                    }
                  >
                    <Plus size={17} />
                    إضافة عنصر
                  </button>
                </div>
              )}
            </>
          )}
        </section>
        {sourceOpen && (
          <aside className="editor-source panel">
            <div className="section-label">
              <h3>مرجعك بجانبك</h3>
              <button
                title="إخفاء المصدر"
                className="icon-button"
                onClick={() => setSourceOpen(false)}
              >
                <X size={17} />
              </button>
            </div>
            <select
              aria-label="مصدر المقارنة"
              value={sourceId}
              onChange={(e) => {
                setSourceId(e.target.value);
                setSourcePage(1);
              }}
            >
              <option value="">اختر مصدرًا</option>
              {sources.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
            <label className="small-label">
              الصفحة{" "}
              <input
                type="number"
                min="1"
                value={sourcePage}
                onChange={(e) => setSourcePage(+e.target.value)}
              />
            </label>
            {sourceId && (
              <SourcePeek
                source={sources.find((s) => s.id === sourceId)!}
                number={sourcePage}
                act={act}
              />
            )}
          </aside>
        )}
      </div>
    </>
  );
}
function SourcePeek({
  source,
  number,
  act,
}: {
  source: Source;
  number: number;
  act: Act;
}) {
  const [txt, setTxt] = useState("");
  useEffect(() => {
    if (source)
      act(async () => {
        const rows = await api<Page[]>("/sources/" + source.id + "/pages");
        const p = rows.find((p) => p.number === number);
        setTxt(p ? (p.corrected ?? p.raw) : "الصفحة غير موجودة");
      });
  }, [source?.id, number]);
  return (
    <>
      {source && visual(source.kind) && (
        <img
          className="source-peek-image"
          src={apiURL("/api/sources/" + source.id + "/pages/" + number + "/image")}
          alt="صفحة المصدر"
        />
      )}
      <div className="source-peek-text">{txt}</div>
    </>
  );
}
function BlockEditor({
  local,
  b,
  sources,
  palette,
  onChange,
  act,
  notify,
}: {
  b: Block;
  sources: Source[];
  palette: string;
  local:boolean;
  onChange: (b: Block) => void;
  act: Act;
  notify: (m: string) => void;
}) {
  const [rendering,setRendering]=useState(false);
  const [figureUrl, setFigureUrl] = useState("");
  const [pastedTable, setPastedTable] = useState("");
  useEffect(() => {
    setFigureUrl("");
  }, [palette,JSON.stringify(b.figure)]);
  useEffect(
    () => () => {
      if (figureUrl) URL.revokeObjectURL(figureUrl);
    },
    [figureUrl],
  );
  const set = (key: keyof Block, value: any) =>
    onChange({ ...b, [key]: value });
  return (
    <div className="block-form">
      <Field
        placeholder="إضافة عنوان…"
        label="عنوان اختياري"
        value={b.title}
        onChange={(s) => set("title", s)}
      />
      {b.kind === "equation" ? (
        <>
          <Field
            label="المعادلة بصيغة LaTeX"
            dir="ltr"
            area
            value={b.latex}
            onChange={(s) => set("latex", s)}
          />
          <MathText value={b.latex} display />
          <button
            className="text-button"
            onClick={() =>
              act(async () => {
                await api("/math/check", {
                  method: "POST",
                  body: JSON.stringify({ latex: b.latex }),
                });
                notify("نجح إنشاء المعادلة الأصلية لـWord.");
              })
            }
          >
            فحص التوافق مع Word
          </button>
          <Field
            label="شرح الرموز والوحدات"
            area
            value={b.text}
            onChange={(s) => set("text", s)}
          />
        </>
      ) : b.kind === "list" ? (
        <>
          <Field
            label="تمهيد اختياري للقائمة"
            area
            value={b.text}
            onChange={(v) => set("text", v)}
          />
          <label className="checkbox">
            <input
              type="checkbox"
              checked={!!b.ordered}
              onChange={(e) => set("ordered", e.target.checked)}
            />
            قائمة مرقّمة
          </label>
          {(b.items || []).map((item, i) => (
            <div className="step-edit" key={i}>
              <span>{i + 1}</span>
              <textarea
                aria-label={"عنصر القائمة " + (i + 1)}
                value={item}
                onChange={(e) =>
                  set(
                    "items",
                    (b.items || []).map((v, j) =>
                      j === i ? e.target.value : v,
                    ),
                  )
                }
              />
              <button
                className="icon-button"
                title="حذف العنصر"
                onClick={() =>
                  set(
                    "items",
                    (b.items || []).filter((_, j) => j !== i),
                  )
                }
              >
                <X size={15} />
              </button>
            </div>
          ))}
          <button
            className="text-button"
            onClick={() => set("items", [...(b.items || []), ""])}
          >
            <Plus size={14} />
            عنصر قائمة
          </button>
        </>
      ) : b.kind === "exercise" ? (
        <>
          <Field
            label="نص المسألة"
            area
            value={b.problem}
            onChange={(s) => set("problem", s)}
          />
          <Field
            label="المعطيات"
            area
            value={b.givens}
            onChange={(s) => set("givens", s)}
          />
          <label className="field">
            <span>خطوات الحل</span>
          </label>
          {b.steps.map((step, i) => (
            <div className="step-edit" key={i}>
              <span>{i + 1}</span>
              <textarea
                aria-label={"خطوة الحل " + (i + 1)}
                value={step}
                onChange={(e) =>
                  set(
                    "steps",
                    b.steps.map((s, j) => (j === i ? e.target.value : s)),
                  )
                }
              />
              <button
                title="حذف الخطوة"
                className="icon-button"
                onClick={() =>
                  set(
                    "steps",
                    b.steps.filter((_, j) => j !== i),
                  )
                }
              >
                <X size={15} />
              </button>
            </div>
          ))}
          <button
            className="text-button"
            onClick={() => set("steps", [...b.steps, ""])}
          >
            <Plus size={14} />
            خطوة حل
          </button>
          <Field
            label="النتيجة"
            value={b.result}
            onChange={(s) => set("result", s)}
          />
          <label className="checkbox">
            <input
              type="checkbox"
              checked={b.verbatim}
              onChange={(e) => set("verbatim", e.target.checked)}
            />
            نص السؤال حرفي من الكتاب؛ يحتاج مقتطفًا مطابقًا في المرجع
          </label>
        </>
      ) : b.kind === "table" ? (
        <>
          <details className="paste-table"><summary>لصق جدول من Word أو Excel</summary>
            <textarea aria-label="بيانات الجدول الملصوق" value={pastedTable} onChange={e=>setPastedTable(e.target.value)} placeholder="انسخ خلايا الجدول والصقها هنا؛ أول صف لعناوين الأعمدة."/>
            <button className="button secondary small" disabled={!pastedTable.trim()} onClick={()=>{
              const rows=pastedTable.trim().split(/\r?\n/).map(line=>line.split("\t"));
              const width=Math.max(...rows.map(row=>row.length));
              const normalized=rows.map(row=>[...row,...Array(width-row.length).fill("")]);
              onChange({...b,headers:normalized[0],rows:normalized.slice(1)});setPastedTable("");
            }}>استخدام البيانات بدل الجدول الحالي</button></details>
          <div className="table-editor">
            <table>
              <thead>
                <tr>
                  {b.headers.map((value, j) => (
                    <th key={j}>
                      <input
                        aria-label={"عنوان العمود " + (j + 1)}
                        value={value}
                        onChange={(e) =>
                          set(
                            "headers",
                            b.headers.map((v, k) =>
                              k === j ? e.target.value : v,
                            ),
                          )
                        }
                      />
                      <button
                        title="حذف العمود"
                        disabled={b.headers.length === 1}
                        onClick={() =>
                          onChange({
                            ...b,
                            headers: b.headers.filter((_, k) => k !== j),
                            rows: b.rows.map((r) =>
                              r.filter((_, k) => k !== j),
                            ),
                          })
                        }
                      >
                        ×
                      </button>
                    </th>
                  ))}
                  <th />
                </tr>
              </thead>
              <tbody>
                {b.rows.map((row, i) => (
                  <tr key={i}>
                    {row.map((value, j) => (
                      <td key={j}>
                        <textarea
                          aria-label={`خلية ${i + 1} ${j + 1}`}
                          value={value}
                          onChange={(e) =>
                            set(
                              "rows",
                              b.rows.map((r, k) =>
                                k === i
                                  ? r.map((v, l) =>
                                      l === j ? e.target.value : v,
                                    )
                                  : r,
                              ),
                            )
                          }
                        />
                      </td>
                    ))}
                    <td>
                      <button
                        title="حذف الصف"
                        className="icon-button"
                        onClick={() =>
                          set(
                            "rows",
                            b.rows.filter((_, k) => k !== i),
                          )
                        }
                      >
                        <X size={14} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="actions">
            <button
              className="text-button"
              onClick={() => set("rows", [...b.rows, b.headers.map(() => "")])}
            >
              <Plus size={14} />
              صف
            </button>
            <button
              className="text-button"
              onClick={() =>
                onChange({
                  ...b,
                  headers: [...b.headers, "عمود جديد"],
                  rows: b.rows.map((r) => [...r, ""]),
                })
              }
            >
              <Plus size={14} />
              عمود
            </button>
          </div>
        </>
      ) : b.kind === "code" ? (
        <label className="field"><span>الشيفرة</span><textarea className="code-input" spellCheck={false} rows={10} value={b.text} onChange={e=>set("text",e.target.value)} dir="ltr"/></label>
      ) : b.kind === "figure" && b.figure ? (
        <>
          {local&&<VectorTools block={b} apply={svg=>set("figure",{...b.figure,control:null,kind:"svg",svg})} act={act}/>}
          <FigureEditor spec={b.figure} onChange={(s) => set("figure", s)} />
          <button
            className="button secondary small"
            onClick={() =>
              act(async () => {
                setRendering(true);try{const r = await apiRaw("/figures/preview", {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ block: b, palette }),
                });
                if (!r.ok) {
                  const e = await r.json();
                  throw new Error(e.message || "تعذر رسم الشكل");
                }
                setFigureUrl(URL.createObjectURL(await r.blob()));}finally{setRendering(false)}
              })
            }
          >
            <Eye size={15} />
            توليد الرسم للمراجعة
          </button>
          {rendering&&<Meter label="توليد الرسم"/>}{figureUrl && (
            <img className="figure-preview" src={figureUrl} alt="معاينة SVG" />
          )}
        </>
      ) : (
        <>
          <Field
            label="المحتوى العلمي"
            area
            value={b.text}
            onChange={(s) => set("text", s)}
            placeholder="اكتب شرحًا مباشرًا. للرياضيات داخل النص استخدم \( ... \)."
          />
          {/[\\$]/.test(b.text)&&<div className="text-preview">
            <MathText value={b.text} />
          </div>}
        </>
      )}
      <details className="block-details">
        <summary>
          المصدر والملاحظات العلمية{" "}
          <span>{b.refs.length ? `${b.refs.length} مراجع` : "بدون مرجع"}</span>
        </summary>
        <label className="field">
          <span>نوع المحتوى</span>
          <select
            value={b.origin}
            onChange={(e) => set("origin", e.target.value)}
          >
            <option value="source">من المصدر</option>
            <option value="instructor_example">مثال الدكتور</option>
            <option value="book_question">سؤال أصلي من الكتاب</option>
            <option value="clarification">توضيح إضافي</option>
            <option value="additional_exercise">تمرين إضافي</option>
          </select>
        </label>
        {b.refs.map((r, i) => (
          <div className="ref-editor" key={i}>
            <div className="form-grid">
              <label className="field">
                <span>المصدر</span>
                <select
                  value={r.source_id}
                  onChange={(e) =>
                    set(
                      "refs",
                      b.refs.map((x, j) =>
                        j === i ? { ...x, source_id: e.target.value } : x,
                      ),
                    )
                  }
                >
                  {sources.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>رقم الصفحة</span>
                <input
                  type="number"
                  min="1"
                  value={r.page}
                  onChange={(e) =>
                    set(
                      "refs",
                      b.refs.map((x, j) =>
                        j === i ? { ...x, page: +e.target.value } : x,
                      ),
                    )
                  }
                />
              </label>
            </div>
            <Field
              label="المقتطف الأصلي"
              area
              value={r.quote}
              onChange={(v) =>
                set(
                  "refs",
                  b.refs.map((x, j) => (j === i ? { ...x, quote: v } : x)),
                )
              }
            />
            <button
              className="text-button danger"
              onClick={() =>
                set(
                  "refs",
                  b.refs.filter((_, j) => j !== i),
                )
              }
            >
              إزالة المرجع
            </button>
          </div>
        ))}
        <button
          className="text-button"
          disabled={!sources.length}
          onClick={() =>
            set("refs", [
              ...b.refs,
              { source_id: sources[0].id, page: 1, quote: "" },
            ])
          }
        >
          <Plus size={14} />
          ربط بمصدر
        </button>
        <Field
          label="مشكلة علمية تحتاج مراجعة"
          area
          value={b.issue}
          onChange={(s) => set("issue", s)}
        />
        <Field
          label="التصحيح المقترح للمراجعة"
          area
          value={b.correction}
          onChange={(s) => set("correction", s)}
        />
      </details>
    </div>
  );
}

function FigureEditor({
  spec,
  onChange,
}: {
  spec: FigureSpec;
  onChange: (s: FigureSpec) => void;
}) {
  const set = (key: keyof FigureSpec, value: any) =>
    onChange({ ...spec, [key]: value });
  const types: Record<string, string> = {
    step: "الخطوة الواحدية",
    ramp: "الخطوة المائلة",
    impulse: "نبضة ديراك الرمزية",
    plot: "منحنى من دالة أو بيانات",
    scatter: "مخطط مبعثر",
    bar: "أعمدة من بيانات",
    histogram: "مدرج تكراري",
    control_diagram: "مخطط تحكم مع جوامع وتفرعات",
    block_diagram: "مخطط كتل أو تدفق أو مفاهيم",
    circuit: "دارة كهربائية",
    ...(spec.kind==="svg"?{svg:"رسم SVG معتمد"}:{}),
    source_crop: "قص من صفحة المصدر",
  };
  return (
    <>
      <details className="ct-options"><summary>بدء رسم من قالب قابل للتحرير</summary>
      <div className="actions">{["تدفق","خريطة مفاهيم","موجة رقمية","دارة منطقية"].map((item,i)=><button key={i} className="button secondary small" onClick={()=>{
        if((spec.svg||spec.nodes.length||spec.series.length||spec.kind!=="step")&&!confirm("استبدال الرسم الحالي بقالب تجريبي؟ يمكنك التراجع من شريط المحاضرة."))return
        const base={...spec,svg:"",crop:null,control:null,series:[],nodes:[],edges:[]}
        if(i===2){onChange({...base,kind:"plot",xlabel:"t",ylabel:"Y",xmin:0,xmax:4,series:[{label:"Y",expression:"",x:[0,1,1,2,2,3,3,4],y:[0,0,1,1,0,0,1,1],style:"solid"}]});return}
        const labels=[["Start","Process","End"],["Concept","A","B"],[],["A","B","AND","Y"]][i]
        const pos=[[[110,140],[360,140],[610,140]],[[340,60],[150,260],[530,260]],[],[[80,60],[80,220],[320,140],[560,140]]][i]
        const pairs=i===3?[[0,2],[1,2],[2,3]]:i===1?[[0,1],[0,2]]:[[0,1],[1,2]]
        onChange({...base,kind:"block_diagram",nodes:labels.map((label,j)=>({id:"n"+j,label,x:pos[j][0],y:pos[j][1]})),edges:pairs.map(([start,end])=>({start:"n"+start,end:"n"+end,kind:"arrow",label:""}))})
      }}>{item}</button>)}</div><small>هذه أمثلة أولية. عدّل التسميات والتوصيلات والقيم وطابقها مع المصدر.</small></details>
      <div className="form-grid">
        <label className="field">
          <span>نوع الرسم</span>
          <select
            value={spec.kind}
            onChange={(e) => onChange({...spec, svg:"",kind:e.target.value, control:e.target.value === "control_diagram" ? spec.control ?? initialControl() : null})}
          >
            {Object.entries(types).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </label>
        <Field
          label="شرح الرسم"
          value={spec.caption}
          onChange={(s) => set("caption", s)}
        />
      </div>
      {spec.kind === "control_diagram" && <ControlDiagramEditor spec={spec.control ?? initialControl()} onChange={control=>set("control",control)}/>}
      {[
        "step",
        "ramp",
        "impulse",
        "plot",
        "scatter",
        "bar",
        "histogram",
      ].includes(spec.kind) && (
        <div className="form-grid">
          <Field
            label="المحور الأفقي"
            dir="ltr"
            value={spec.xlabel}
            onChange={(s) => set("xlabel", s)}
          />
          <Field
            label="المحور العمودي"
            dir="ltr"
            value={spec.ylabel}
            onChange={(s) => set("ylabel", s)}
          />
          {!["bar", "histogram"].includes(spec.kind) && (
            <>
              <label className="field">
                <span>بداية المجال</span>
                <input
                  type="number"
                  value={spec.xmin}
                  onChange={(e) => set("xmin", +e.target.value)}
                />
              </label>
              <label className="field">
                <span>نهاية المجال</span>
                <input
                  type="number"
                  value={spec.xmax}
                  onChange={(e) => set("xmax", +e.target.value)}
                />
              </label>
            </>
          )}
        </div>
      )}
      {["plot", "scatter"].includes(spec.kind) && (
        <>
          {spec.series.map((s, i) => (
            <div className="subpanel" key={i}>
              <div className="form-grid">
                <Field
                  label="اسم المنحنى"
                  value={s.label}
                  onChange={(v) =>
                    set(
                      "series",
                      spec.series.map((x, j) =>
                        j === i ? { ...x, label: v } : x,
                      ),
                    )
                  }
                />
                <label className="field">
                  <span>نمط الخط</span>
                  <select
                    value={s.style}
                    onChange={(e) =>
                      set(
                        "series",
                        spec.series.map((x, j) =>
                          j === i ? { ...x, style: e.target.value } : x,
                        ),
                      )
                    }
                  >
                    {["solid", "dashed", "dotted", "dashdot"].map((v) => (
                      <option key={v}>{v}</option>
                    ))}
                  </select>
                </label>
              </div>
              {spec.kind === "plot" && (
                <Field
                  label="الدالة من المصدر (x أو t)"
                  dir="ltr"
                  value={s.expression}
                  onChange={(v) =>
                    set(
                      "series",
                      spec.series.map((x, j) =>
                        j === i ? { ...x, expression: v } : x,
                      ),
                    )
                  }
                />
              )}
              <div className="form-grid">
                <NumberList
                  label="قيم x عند استخدام بيانات"
                  values={s.x}
                  onChange={(v) =>
                    set(
                      "series",
                      spec.series.map((x, j) => (j === i ? { ...x, x: v } : x)),
                    )
                  }
                />
                <NumberList
                  label="قيم y عند استخدام بيانات"
                  values={s.y}
                  onChange={(v) =>
                    set(
                      "series",
                      spec.series.map((x, j) => (j === i ? { ...x, y: v } : x)),
                    )
                  }
                />
              </div>
              <button
                className="text-button danger"
                onClick={() =>
                  set(
                    "series",
                    spec.series.filter((_, j) => j !== i),
                  )
                }
              >
                إزالة المنحنى
              </button>
            </div>
          ))}
          <button
            className="text-button"
            onClick={() =>
              set("series", [
                ...spec.series,
                {
                  label: "",
                  expression: "",
                  x: [],
                  y: [],
                  style: ["solid", "dashed", "dotted", "dashdot"][
                    spec.series.length % 4
                  ],
                },
              ])
            }
          >
            <Plus size={14} />
            إضافة منحنى من المصدر
          </button>
          <p className="hint" dir="ltr">
            sin · cos · exp · sqrt · log · abs · step · pi. No arbitrary code.
          </p>
        </>
      )}
      {["bar", "histogram"].includes(spec.kind) && (
        <>
          <NumberList
            label="القيم كما وردت في المصدر"
            values={spec.values}
            onChange={(v) => set("values", v)}
          />
          {spec.kind === "bar" ? (
            <StringList
              label="تسميات الفئات — سطر لكل فئة"
              values={spec.labels}
              onChange={(v) => set("labels", v)}
            />
          ) : (
            <label className="field">
              <span>عدد الفئات</span>
              <input
                type="number"
                min="1"
                max="100"
                value={spec.bins}
                onChange={(e) => set("bins", +e.target.value)}
              />
            </label>
          )}
        </>
      )}
      {["block_diagram", "circuit"].includes(spec.kind) && (
        <>
          <p className="hint">
            أدخل العقد والتوصيلات المثبتة في المصدر فقط. الإحداثيات لضبط موضع
            الرسم وليست أبعادًا فيزيائية.
          </p>
          {spec.nodes.map((n, i) => (
            <div className="node-row" key={i}>
              <Field
                label="معرّف العقدة"
                dir="ltr"
                value={n.id}
                onChange={(v) =>
                  set(
                    "nodes",
                    spec.nodes.map((x, j) => (j === i ? { ...x, id: v } : x)),
                  )
                }
              />
              <Field
                label="التسمية"
                value={n.label}
                onChange={(v) =>
                  set(
                    "nodes",
                    spec.nodes.map((x, j) =>
                      j === i ? { ...x, label: v } : x,
                    ),
                  )
                }
              />
              <label className="field">
                <span>x</span>
                <input
                  type="number"
                  min="50"
                  max="1000"
                  value={n.x}
                  onChange={(e) =>
                    set(
                      "nodes",
                      spec.nodes.map((x, j) =>
                        j === i ? { ...x, x: +e.target.value } : x,
                      ),
                    )
                  }
                />
              </label>
              <label className="field">
                <span>y</span>
                <input
                  type="number"
                  min="30"
                  max="1000"
                  value={n.y}
                  onChange={(e) =>
                    set(
                      "nodes",
                      spec.nodes.map((x, j) =>
                        j === i ? { ...x, y: +e.target.value } : x,
                      ),
                    )
                  }
                />
              </label>
              <button
                className="icon-button danger"
                title="حذف العقدة"
                onClick={() =>
                  set(
                    "nodes",
                    spec.nodes.filter((_, j) => j !== i),
                  )
                }
              >
                <X size={15} />
              </button>
            </div>
          ))}
          <button
            className="text-button"
            onClick={() =>
              set("nodes", [
                ...spec.nodes,
                {
                  id: "n" + (spec.nodes.length + 1),
                  label: "",
                  x: 80 + spec.nodes.length * 150,
                  y: 80,
                },
              ])
            }
          >
            <Plus size={14} />
            عقدة
          </button>
          {spec.edges.map((e, i) => (
            <div className="edge-row" key={i}>
              <label className="field">
                <span>من</span>
                <select
                  value={e.start}
                  onChange={(ev) =>
                    set(
                      "edges",
                      spec.edges.map((x, j) =>
                        j === i ? { ...x, start: ev.target.value } : x,
                      ),
                    )
                  }
                >
                  {spec.nodes.map((n) => (
                    <option key={n.id} value={n.id}>
                      {n.label || n.id}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>إلى</span>
                <select
                  value={e.end}
                  onChange={(ev) =>
                    set(
                      "edges",
                      spec.edges.map((x, j) =>
                        j === i ? { ...x, end: ev.target.value } : x,
                      ),
                    )
                  }
                >
                  {spec.nodes.map((n) => (
                    <option key={n.id} value={n.id}>
                      {n.label || n.id}
                    </option>
                  ))}
                </select>
              </label>
              <Field
                label="التسمية أو القيمة من المصدر"
                value={e.label}
                onChange={(v) =>
                  set(
                    "edges",
                    spec.edges.map((x, j) =>
                      j === i ? { ...x, label: v } : x,
                    ),
                  )
                }
              />
              {spec.kind === "circuit" && (
                <label className="field">
                  <span>العنصر</span>
                  <select
                    value={e.kind}
                    onChange={(ev) =>
                      set(
                        "edges",
                        spec.edges.map((x, j) =>
                          j === i ? { ...x, kind: ev.target.value } : x,
                        ),
                      )
                    }
                  >
                    {Object.entries({
                      wire: "سلك",
                      resistor: "مقاومة",
                      capacitor: "مكثف",
                      inductor: "ملف",
                      voltage: "مصدر جهد",
                      arrow: "سهم",
                    }).map(([k, v]) => (
                      <option key={k} value={k}>
                        {v}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              <button
                className="icon-button danger"
                title="حذف التوصيل"
                onClick={() =>
                  set(
                    "edges",
                    spec.edges.filter((_, j) => j !== i),
                  )
                }
              >
                <X size={15} />
              </button>
            </div>
          ))}
          <button
            disabled={spec.nodes.length < 2}
            className="text-button"
            onClick={() =>
              set("edges", [
                ...spec.edges,
                {
                  start: spec.nodes[0].id,
                  end: spec.nodes[1].id,
                  label: "",
                  kind: spec.kind === "circuit" ? "wire" : "arrow",
                },
              ])
            }
          >
            <Plus size={14} />
            توصيل
          </button>
        </>
      )}
      {spec.kind === "source_crop" && (
        <>
          <p className="hint">
            يؤخذ القص من أول مرجع في «المصدر والملاحظات». الحدود نسبية: اليسار،
            الأعلى، اليمين، الأسفل.
          </p>
          <div className="form-grid">
            {["اليسار", "الأعلى", "اليمين", "الأسفل"].map((label, i) => (
              <label className="field" key={i}>
                <span>{label}</span>
                <input
                  type="number"
                  min="0"
                  max="1"
                  step=".01"
                  value={(spec.crop || [0, 0, 1, 1])[i]}
                  onChange={(e) => {
                    const c = [...(spec.crop || [0, 0, 1, 1])];
                    c[i] = +e.target.value;
                    set("crop", c);
                  }}
                />
              </label>
            ))}
          </div>
        </>
      )}
    </>
  );
}
function NumberList({
  label,
  values,
  onChange,
}: {
  label: string;
  values: number[];
  onChange: (n: number[]) => void;
}) {
  const [raw, setRaw] = useState(values.join(", "));
  useEffect(() => setRaw(values.join(", ")), [JSON.stringify(values)]);
  return (
    <label className="field">
      <span>{label}</span>
      <textarea
        dir="ltr"
        value={raw}
        onChange={(e) => setRaw(e.target.value)}
        onBlur={() => {
          const list = raw.trim()
            ? raw
                .split(/[,،\s]+/)
                .filter(Boolean)
                .map(Number)
            : [];
          if (list.every(Number.isFinite)) onChange(list);
        }}
      />
    </label>
  );
}
function StringList({
  label,
  values,
  onChange,
}: {
  label: string;
  values: string[];
  onChange: (n: string[]) => void;
}) {
  const [raw, setRaw] = useState(values.join("\n"));
  useEffect(() => setRaw(values.join("\n")), [JSON.stringify(values)]);
  return (
    <label className="field">
      <span>{label}</span>
      <textarea
        value={raw}
        onChange={(e) => setRaw(e.target.value)}
        onBlur={() => onChange(raw.split("\n"))}
      />
    </label>
  );
}
function Exports({
  local,
  doc,
  theme,
  themeSaving,
  fonts,
  lid,
  jobs,
  exports,
  revision,
  saveNow,
  reload,
  act,
}: {
  doc: LectureDoc;
  theme?: LectureTheme;
  themeSaving: boolean;
  fonts?: Record<string, string>;
  lid: string;
  jobs: Job[];
  local:boolean;
  exports: Export[];
  revision: number;
  saveNow: () => Promise<boolean>;
  reload: () => Promise<any>;
  act: Act;
}) {
  const desk=useContext(Desk)
  const [approved,setApproved]=useState("");
  const [checks, setChecks] = useState<any>(null),
    [selected, setSelected] = useState(""),
    [page, setPage] = useState(1),
    [draft, setDraft] = useState(false),
    [requesting, setRequesting] = useState(false),
    [scale, setScale] = useState(100);
  const latest = exports.find((e) => e.export_id === selected) || exports[0];
  const busy = jobs.some(
    (j) => j.kind === "export" && ["queued", "running"].includes(j.status),
  );
  useEffect(() => {
    act(async () => {
      if (await saveNow()) setChecks(await api("/lectures/" + lid + "/checks"));
    });
  }, [lid, revision]);
  return (
    <>
      <div className="export-layout">
        <aside className="export-options panel">
          <span className="eyebrow">النسخة التي تصل إلى الطلاب</span>
          <h2>معاينة وتصدير</h2>
          <p>
            PDF مرجع التنسيق والطباعة. يمكن اختيار معادلات Word الأصلية أو عرضها كصور ثابتة من إعدادات المحاضرة؛ يبقى LaTeX قابلًا للتعديل هنا.
          </p>
          <div className="export-summary">
            <span>
              الخط<b>{fonts?.ar_body || ""}</b>
            </span>
            <span>
              لون المحاضرة<b style={{ color: theme?.dark }}>{theme?.label}</b>
            </span>
            <span>
              حجم النص<b>{doc.settings.font_size} pt</b>
            </span>
            <span>
              تباعد الأسطر<b>{doc.settings.line_spacing}</b>
            </span>
          </div>
          <label className="checkbox">
            <input
              type="checkbox"
              checked={draft}
              onChange={(e) => setDraft(e.target.checked)}
            />
            إظهار علامة مسودة للمراجعة
          </label>
          <button
            className="button primary full"
            disabled={busy || requesting || themeSaving}
            onClick={() =>
              act(async () => {
                if (!(await saveNow())) return;
                setRequesting(true);
                try {
                  await api("/lectures/" + lid + "/exports", {
                    method: "POST",
                    body: JSON.stringify({ draft }),
                  });
                  await reload();
                  if(local)await desk.sync(true);
                  setSelected("");
                  setPage(1);
                } finally {
                  setRequesting(false);
                }
              })
            }
          >
            <FileOutput size={17} />
            {busy || requesting ? "جارٍ تجهيز المستند…" : "تجهيز Word وPDF"}
          </button>
          {local&&<Latest kind="export"/>}{latest && (
            <>
              <div className="download-pair">
                <a
                  className="button secondary"
                  href={apiURL("/api/exports/" + latest.export_id + "/docx")}
                  download
                >
                  <Download size={16} />
                  Word
                </a>
                <a
                  className="button secondary"
                  href={apiURL("/api/exports/" + latest.export_id + "/pdf")}
                  download
                >
                  <Download size={16} />
                  PDF
                </a>
              </div>
              <div className="export-metrics">
                <span>
                  <b>{latest.pages}</b>صفحات
                </span>
                <span>
                  <b>{latest.equations}</b>معادلات
                </span>
                <span>
                  <b>{latest.figures}</b>رسومات
                </span>
              </div>
              {(latest.revision !== revision || latest.theme !== theme?.id) && (
                <p className="inline-error">
                  تغيّر المحتوى أو لون المحاضرة بعد هذا التصدير. جهّز نسخة جديدة
                  لتحديث المعاينة.
                </p>
              )}
              <p className="hint">
                {latest.math_mode === "portable" ? "المعادلات صور ثابتة عالية الدقة؛ تعديلها من الداشبورد." : "المعادلات أصلية وقابلة للتحرير داخل Word."} لم يُختبر فتح هذا الملف في Microsoft Word.
              </p>
              <label className="checkbox">
                <input
                  type="checkbox"
                  checked={latest.visual_review === "user_reviewed"}
                  onChange={(e) => {
                    if (e.target.checked)
                      act(async () => {
                        await api("/exports/" + latest.export_id + "/review", {
                          method: "POST",
                        });
                        await reload();
                      });
                  }}
                />
                راجعت جميع صفحات هذه النسخة بصريًا
              </label>
              {local&&!latest.draft&&<button className="button secondary" disabled={latest.visual_review!=="user_reviewed"||latest.revision!==revision||theme?.id!==latest.theme||approved===latest.export_id}
                onClick={()=>act(async()=>{if(!await saveNow())return;await api("/exports/"+latest.export_id+"/approve",{method:"POST"});setApproved(latest.export_id)})}>
                {approved===latest.export_id?"اعتُمدت في المكتبة":"اعتماد هذه النسخة في المكتبة"}
              </button>}
            </>
          )}
          {checks && (
            <details className="checks" open={checks.issues.length > 0}>
              <summary>
                مراجعة المحتوى <span>{checks.issues.length} ملاحظات</span>
              </summary>
              <p className="hint">
                {checks.covered_pages} / {checks.source_pages} صفحات لها مراجع.
                هذا لا يثبت وحده اكتمال المحتوى العلمي.
              </p>
              {checks.issues.map((x: any, i: number) => (
                <p className={"check-item " + x.severity} key={i}>
                  <AlertCircle size={14} />
                  {x.message}
                </p>
              ))}
            </details>
          )}
          {exports.length > 0 && (
            <label className="field">
              <span>نسخ التصدير السابقة</span>
              <select
                value={latest?.export_id}
                onChange={(e) => {
                  setSelected(e.target.value);
                  setPage(1);
                }}
              >
                {exports.map((e) => (
                  <option value={e.export_id} key={e.export_id}>
                    {new Date(e.created).toLocaleString("ar")}
                    {" · " + (e.theme ? e.theme : "التصميم السابق")}
                    {e.draft ? " · مسودة" : ""}
                  </option>
                ))}
              </select>
            </label>
          )}
        </aside>
        <section className="pdf-stage">
          {!latest ? (
            <Empty
              title="محاضرتك، كما ستُطبع"
              description="جهّز المستند لتظهر هنا معاينة PDF الفعلية، بما فيها المعادلات والرسومات والفهرس."
            />
          ) : (
            <>
              <div className="pdf-toolbar">
                <div className="actions">
                  <button
                    className="icon-button"
                    title="الصفحة السابقة"
                    disabled={page <= 1}
                    onClick={() => setPage((p) => p - 1)}
                  >
                    <ChevronUp size={18} />
                  </button>
                  <label>
                    صفحة{" "}
                    <select
                      aria-label="صفحة المعاينة"
                      value={page}
                      onChange={(e) => setPage(+e.target.value)}
                    >
                      {Array.from({ length: latest.pages }, (_, i) => (
                        <option key={i} value={i + 1}>
                          {i + 1}
                        </option>
                      ))}
                    </select>{" "}
                    من {latest.pages}
                  </label>
                  <button
                    className="icon-button"
                    title="الصفحة التالية"
                    disabled={page >= latest.pages}
                    onClick={() => setPage((p) => p + 1)}
                  >
                    <ChevronDown size={18} />
                  </button>
                </div>
                <select
                  aria-label="تكبير المعاينة"
                  value={scale}
                  onChange={(e) => setScale(+e.target.value)}
                >
                  {[75, 100, 125, 150].map((s) => (
                    <option key={s} value={s}>
                      {s}%
                    </option>
                  ))}
                </select>
                <a
                  href={apiURL("/api/exports/" + latest.export_id + "/pdf")}
                  target="_blank"
                  className="text-button"
                >
                  فتح PDF <ExternalLink size={14} />
                </a>
              </div>
              <div className="pdf-scroll">
                <img
                  style={{ width: scale + "%" }}
                  src={apiURL("/api/exports/" + latest.export_id + "/pages/" + page)}
                  alt={"معاينة الصفحة " + page}
                />
              </div>
            </>
          )}
        </section>
      </div>
      {!local&&<JobList jobs={jobs.filter((j) => j.kind === "export")} act={act} />}
    </>
  );
}

import "./production.css";
createRoot(document.getElementById("root")!).render(<AccountRoot Editor={App} />);
