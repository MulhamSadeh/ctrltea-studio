import {Meter} from "./Production";
import { useState } from "react";
import { Block, labels } from "./types";
import { api } from "./api";

const prose = [
  "definition",
  "explanation",
  "example",
  "note",
  "warning",
  "rule",
];
type Props = {
  block: Block;
  lid: string;
  local: boolean;
  revision: () => number;
  saveNow: () => Promise<boolean>;
  update: (value: Partial<Block>) => void;
};

export function BlockTools({
  block,
  lid,
  local,
  revision,
  saveNow,
  update,
}: Props) {
  const [preferences, setPreferences] = useState("");
  const [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [proposal, setProposal] = useState<{ before: string; text: string }>();
  const editable = prose.includes(block.kind);
  const allowAI =
    local && block.kind !== "code" && !block.verbatim && block.text.trim();
  if (!editable && !allowAI) return null;
  async function request(action: string) {
    if (
      busy ||
      !confirm(
        "سيُرسل نص العنصر وتوجيهاتك إلى المزوّد المحدد. قد يترتب على الطلب رسوم من المزوّد. متابعة؟",
      )
    )
      return;
    setError("");
    setBusy(true);
    setProposal(undefined);
    try {
      if (!(await saveNow())) return;
      const { text } = await api<{ text: string }>("/study/revise", {
        method: "POST",
        body: JSON.stringify({
          lecture_id: lid,
          block_id: block.id,
          revision: revision(),
          action,
          preferences,
          consent: true,
        }),
      });
      setProposal({ before: block.text, text });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <details className="block-tools">
      <summary>
        {editable ? "تغيير النوع" : ""}
        {editable && allowAI ? " · " : ""}
        {allowAI ? "مراجعة مع Gemini" : ""}
      </summary>
      {busy&&<Meter label="تحرير العنصر"/>}<div className="actions">
        {editable && (
          <label>
            نوع العنصر{" "}
            <select
              aria-label="نوع العنصر"
              value={block.kind}
              onChange={(e) => update({ kind: e.target.value })}
            >
              {prose.map((k) => (
                <option key={k} value={k}>
                  {labels[k]}
                </option>
              ))}
            </select>
          </label>
        )}
        {allowAI && (
          <>
            <label className="field">
              <span>توجيهات المراجعة</span>
              <input
                value={preferences}
                onChange={(e) => setPreferences(e.target.value)}
                maxLength={2000}
              />
            </label>
            <button
              disabled={busy}
              className="text-button"
              onClick={() => request("correct")}
            >
              اقتراح تصحيح
            </button>
            <button
              disabled={busy}
              className="text-button"
              onClick={() => request("regenerate")}
            >
              إعادة صياغة
            </button>
          </>
        )}
      </div>
      {busy && <p role="status">جارٍ تدقيق النص…</p>}
      {error && <p role="alert">{error}</p>}
      {proposal && (
        <div className="proposal">
          <strong>النص الأصلي</strong>
          <p dir="auto">{proposal.before}</p>
          <strong>الاقتراح · راجع المعنى والشروط قبل التطبيق</strong>
          <textarea
            aria-label="تحرير الاقتراح"
            dir="auto"
            value={proposal.text}
            onChange={(e) => setProposal({ ...proposal, text: e.target.value })}
          />
          {block.text !== proposal.before && (
            <p role="alert">تغيّر النص. اطلب اقتراحًا جديدًا.</p>
          )}
          <button
            disabled={!proposal.text.trim() || proposal.before !== block.text}
            className="button small"
            onClick={() => {
              update({ text: proposal.text });
              setProposal(undefined);
            }}
          >
            تطبيق الاقتراح
          </button>
          <button
            className="text-button"
            onClick={() => setProposal(undefined)}
          >
            تجاهل
          </button>
        </div>
      )}
    </details>
  );
}
