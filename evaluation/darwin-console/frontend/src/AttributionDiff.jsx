import React, { useState } from "react";

export function readHunks(text) {
  const hunks = [];
  let hunk, oldLine, newLine;
  for (const line of text.split(/\r?\n/)) {
    const header = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/);
    if (header) {
      oldLine = Number(header[1]);
      newLine = Number(header[2]);
      hunk = { header: line, lines: [] };
      hunks.push(hunk);
    } else if (hunk && ["+", "-", " "].includes(line[0])) {
      const mark = line[0];
      hunk.lines.push({
        mark, text: line.slice(1),
        oldLine: mark === "+" ? null : oldLine++,
        newLine: mark === "-" ? null : newLine++,
      });
    } else if (hunk && line.startsWith("\\") && hunk.lines.length) {
      hunk.lines.at(-1).note = line;
    }
  }
  return hunks;
}

function pairedLines(lines) {
  const pairs = [];
  const removed = [], added = [];
  function flush() {
    for (let i = 0; i < Math.max(removed.length, added.length); i++) pairs.push([removed[i], added[i]]);
    removed.length = 0;
    added.length = 0;
  }
  for (const row of lines) {
    if (row.mark === "-") removed.push(row);
    else if (row.mark === "+") added.push(row);
    else {
      flush();
      pairs.push([row, row]);
    }
  }
  flush();
  return pairs;
}

const tone = row => !row ? "empty" : ({ "+": "add", "-": "del", " ": "context" })[row.mark];
function CodeCell({ row }) {
  return <td className={"att-code " + tone(row)}>{row && <>
    <span className="att-mark" aria-hidden="true">{row.mark}</span><code>{row.text}</code>
    {row.note && <small>{row.note}</small>}
  </>}</td>;
}
function SplitSide({ row, side }) {
  return <><td className={"att-num " + tone(row)}>{row?.[side]}</td><CodeCell row={row}/></>;
}

export function AttributionDiff({ text, file }) {
  const [split, setSplit] = useState(false);
  if (!text) return null;
  const hunks = readHunks(text);
  if (!hunks.length) return <pre className="att-raw-diff">{text}</pre>;
  const lines = hunks.flatMap(h => h.lines);
  const additions = lines.filter(r => r.mark === "+").length;
  const removals = lines.filter(r => r.mark === "-").length;
  return <section className="att-diff-view" aria-label={file + " 差异"}>
    <div className="att-diff-bar">
      <strong>{file}</strong><span className="att-added" aria-label={"新增 " + additions + " 行"}>+{additions}</span>
      <span className="att-removed" aria-label={"删除 " + removals + " 行"}>−{removals}</span>
      <div className="att-diff-modes" role="group" aria-label="差异视图">
        <button type="button" aria-pressed={!split} onClick={()=>setSplit(false)}>统一</button>
        <button type="button" aria-pressed={split} onClick={()=>setSplit(true)}>并排</button>
      </div>
    </div>
    <div className="att-diff-scroll" tabIndex={0} aria-label="差异内容">
      <table className={"att-code-table" + (split ? " split" : "")} aria-label={split?"并排差异":"统一差异"}>
        <colgroup><col className="gutter"/>{split && <col/>}<col className="gutter"/><col/></colgroup>
        <thead><tr>{split ? <><th colSpan={2}>原版</th><th colSpan={2}>修订版</th></> :
          <><th scope="col">原行</th><th scope="col">新行</th><th scope="col">内容</th></>}</tr></thead>
        {hunks.map((h,i)=><tbody key={i}>
          <tr className="att-hunk"><td colSpan={split?4:3}>{h.header}</td></tr>
          {split ? pairedLines(h.lines).map(([old,newer],j)=><tr key={j}>
            <SplitSide row={old} side="oldLine"/><SplitSide row={newer} side="newLine"/>
          </tr>) : h.lines.map((row,j)=><tr key={j} className={tone(row)}>
            <td className="att-num">{row.oldLine}</td><td className="att-num">{row.newLine}</td><CodeCell row={row}/>
          </tr>)}
        </tbody>)}
      </table>
    </div>
  </section>;
}
