import React from "react";
import katex from "katex";
import { apiURL } from "./api";
import { Block, ThemeName, LayoutOptions } from "./types";

// Keep these saved-document rules aligned with mathml.spans.
function formulas(text: string) {
  const close: Record<string, string> = {
    "\\(": "\\)",
    "\\[": "\\]",
    $: "$",
    $$: "$$",
  };
  const result: { value: string; math: boolean; display?: boolean }[] = [];
  let opening = "",
    pos = 0,
    start = 0;
  for (const match of text.matchAll(/\\\\|\\\$|\\[()\[\]]|\$\$?|\n/g)) {
    const mark = match[0],
      index = match.index!,
      end = index + mark.length;
    if (mark === "\\\\" || mark === "\\$") continue;
    if (opening) {
      if (mark === close[opening]) {
        const body = text.slice(pos + opening.length, index);
        if (
          opening !== "$" ||
          (body && !/\s$/u.test(body) && !/\p{Nd}/u.test(text[end] ?? ""))
        ) {
          if (start < pos)
            result.push({ value: text.slice(start, pos), math: false });
          result.push(
            body.trim()
              ? {
                  value: body,
                  math: true,
                  display: opening === "$$" || opening === "\\[",
                }
              : { value: text.slice(pos, end), math: false },
          );
          start = end;
          opening = "";
          continue;
        }
      }
      if (opening !== "$") continue;
      opening = "";
    }
    if (
      close[mark] &&
      !(mark === "$" && (end === text.length || /\s/u.test(text[end])))
    ) {
      opening = mark;
      pos = index;
    }
  }
  if (start < text.length)
    result.push({ value: text.slice(start), math: false });
  return result;
}

export function MathText({
  value,
  display = false,
}: {
  value: string;
  display?: boolean;
}) {
  if (display) {
    try {
      return (
        <div
          className="math"
          dir="ltr"
          dangerouslySetInnerHTML={{
            __html: katex.renderToString(value, {
              throwOnError: true,
              displayMode: true,
            }),
          }}
        />
      );
    } catch {
      return (
        <div className="inline-error">
          صيغة غير مدعومة في المعاينة: <bdi>{value}</bdi>
        </div>
      );
    }
  }
  return (
    <>
      {formulas(value).map(({ value: part, math, display }, i) => {
        if (math) {
          const v = part;
          try {
            return (
              <span
                key={i}
                dir="ltr"
                className="inline-math"
                dangerouslySetInnerHTML={{
                  __html: katex.renderToString(v, {
                    throwOnError: true,
                    displayMode: display,
                  }),
                }}
              />
            );
          } catch {
            return (
              <bdi key={i} className="inline-error">
                {v}
              </bdi>
            );
          }
        }
        return <React.Fragment key={i}>{part}</React.Fragment>;
      })}
    </>
  );
}
function ProseReader({
  value,
  direction,
}: {
  value: string;
  direction: string;
}) {
  const paragraphs: React.ReactNode[] = [];
  for (const [index, chunk] of value.split(/\n\s*\n/).entries()) {
    const lines = chunk.split("\n");
    const first = lines.findIndex((x) => /^\s*[-*•]\s+/.test(x));
    if (
      first >= 0 &&
      lines.length - first >= 2 &&
      lines.slice(first).every((x) => /^\s*[-*•]\s+/.test(x))
    ) {
      if (first)
        paragraphs.push(
          <p dir={direction} key={index + "p"}>
            <MathText value={lines.slice(0, first).join("\n")} />
          </p>,
        );
      paragraphs.push(
        <ul key={index}>
          {lines.slice(first).map((x, i) => (
            <li dir={direction} key={i}>
              <MathText value={x.replace(/^\s*[-*•]\s+/, "")} />
            </li>
          ))}
        </ul>,
      );
    } else if (chunk.trim())
      paragraphs.push(
        <p dir={direction} key={index}>
          <MathText value={chunk} />
        </p>,
      );
  }
  return <>{paragraphs}</>;
}
function visibleBlockTitle(block: Block) {
  if (block.kind === "exercise")
    return block.title.trim().replace(/^(?:(?:مثال(?: محلول)?|مسألة محلولة|تمرين محلول|سؤال)(?=\s|[0-9٠-٩:：—–-]|$)\s*[0-9٠-٩]*\s*[:：—–-]?\s*)+/, "");
  if (!["definition", "rule"].includes(block.kind)) return block.title;
  const title = block.title
    .replace(
      /^(?:(?:التعريف|تعريف|القاعدة|قاعدة|قانون|نظرية)\s*[:：—–-]\s*)+/,
      "",
    )
    .trim();
  return ["التعريف", "تعريف", "القاعدة", "قاعدة", "قانون", "نظرية"].includes(
    title,
  )
    ? ""
    : title;
}
export function BlockReader({
  direction = "auto",
  b,
  lid,
  theme,
}: {
  b: Block;
  lid: string;
  theme: ThemeName;
  direction?: LayoutOptions["direction"];
}) {
  return (
    <div dir={direction} className={"block-reader " + b.kind}>
      {visibleBlockTitle(b) && <h3>{visibleBlockTitle(b)}</h3>}
      {["figure", "table", "exercise"].includes(b.kind) && b.text && (
        <ProseReader value={b.text} direction={direction} />
      )}
      {b.kind === "code" ? (
        <pre dir="ltr">
          <code>{b.text}</code>
        </pre>
      ) : b.kind === "equation" ? (
        <>
          <MathText value={b.latex} display />
          {b.text && <ProseReader value={b.text} direction={direction} />}
        </>
      ) : b.kind === "figure" ? (
        <>
          <img
            loading="lazy"
            src={apiURL(
              "/api/lectures/" + lid + "/figures/" + b.id + "?theme=" + theme,
            )}
            alt={b.figure?.caption || "رسم علمي"}
          />
          <small>{b.figure?.caption}</small>
        </>
      ) : b.kind === "table" ? (
        <ReadingTable headers={b.headers} rows={b.rows} />
      ) : b.kind === "list" ? (
        <>
          {b.text && <ProseReader value={b.text} direction={direction} />}
          {b.ordered ? (
            <ol>
              {(b.items || []).map((v, i) => (
                <li dir={direction} key={i}>
                  <MathText value={v} />
                </li>
              ))}
            </ol>
          ) : (
            <ul>
              {(b.items || []).map((v, i) => (
                <li dir={direction} key={i}>
                  <MathText value={v} />
                </li>
              ))}
            </ul>
          )}
        </>
      ) : b.kind === "exercise" ? (
        <>
          <p dir={direction}>
            <MathText value={b.problem} />
          </p>
          {b.givens && (
            <p>
              <b>المعطيات: </b>
              <bdi>
                <MathText value={b.givens} />
              </bdi>
            </p>
          )}
          {(b.steps.length > 0 || b.result) && <h4>الحل</h4>}
          <ol>
            {b.steps.map((s, i) => (
              <li dir={direction} key={i}>
                <MathText value={s} />
              </li>
            ))}
          </ol>
          <strong dir="auto">
            <MathText value={b.result} />
          </strong>
        </>
      ) : (
        <ProseReader value={b.text} direction={direction} />
      )}
    </div>
  );
}

export function ReadingTable({
  headers,
  rows,
}: {
  headers: string[];
  rows: string[][];
}) {
  return (
    <div className="table-scroll" tabIndex={0}>
      <table dir="rtl">
        <thead>
          <tr>
            {headers.map((x, i) => (
              <th dir="auto" scope="col" key={i}>
                <span
                  className={
                    formulas(x).some((part) => part.math)
                      ? "math-header-inset"
                      : undefined
                  }
                >
                  <MathText value={x} />
                </span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {row.map((v, j) => (
                <td dir="auto" key={j}>
                  <MathText value={v} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
