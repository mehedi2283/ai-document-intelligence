"use client";
import { useEffect, useRef, useState } from "react";
import { api, apiBlob, toNum } from "../lib/api";

function pagesFor(pages, ref) {
  const m = /pages? (\d+)(?:-(\d+))?/.exec(ref || "");
  if (m) {
    const from = Number(m[1]);
    const to = Number(m[2] || m[1]);
    return pages.filter((p) => p.page_no >= from && p.page_no <= to);
  }
  const sheet = /^sheet (.+)$/.exec(ref || "");
  if (sheet) return pages.filter((p) => p.table?.name === sheet[1]);
  return pages;
}

const searchable = (term) => term && term.trim().length >= 2;

function highlight(text, term) {
  if (!searchable(term)) return text;
  const escaped = term.trim().replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return text.split(new RegExp(`(${escaped})`, "gi")).map((p, i) => (i % 2 ? <mark key={i}>{p}</mark> : p));
}

function cellMatches(cell, term) {
  if (!searchable(term)) return false;
  const a = toNum(cell);
  const b = toNum(term);
  if (a !== null && b !== null && /^[\d.,\s-]+$/.test(cell)) return Math.abs(a - b) < 0.005;
  return cell.toLowerCase().includes(term.trim().toLowerCase());
}

/* ---------- PDF / image: the page itself, with the focused value boxed ---------- */

const LOUPE_HEIGHT = 120;

// A full-size strip of the page around the value, because the whole page is too small to read in the pane.
function Loupe({ src, box, natural, innerRef }) {
  const [w, setW] = useState(0);
  const el = useRef(null);
  useEffect(() => {
    const ro = new ResizeObserver(([e]) => setW(e.contentRect.width));
    ro.observe(el.current);
    return () => ro.disconnect();
  }, []);
  const imgW = Math.max(natural.w, w * 2);
  const imgH = imgW * (natural.h / natural.w);
  const cx = ((box[0] + box[2]) / 2) * imgW;
  const cy = ((box[1] + box[3]) / 2) * imgH;
  const left = Math.min(0, Math.max(w - imgW, w / 2 - cx));
  const top = Math.min(0, Math.max(LOUPE_HEIGHT - imgH, LOUPE_HEIGHT / 2 - cy));
  return (
    <div className="loupe" ref={(n) => { el.current = n; innerRef.current = n; }} style={{ height: LOUPE_HEIGHT }} aria-hidden="true">
      {w > 0 && (
        <>
          <img src={src} alt="" style={{ width: imgW, left, top }} />
          <span className="hit" style={{ left: left + box[0] * imgW, top: top + box[1] * imgH, width: (box[2] - box[0]) * imgW, height: (box[3] - box[1]) * imgH }} />
        </>
      )}
    </div>
  );
}

function PageImage({ docId, page, term, onHits }) {
  const [src, setSrc] = useState(null);
  const [natural, setNatural] = useState(null);
  const [failed, setFailed] = useState(false);
  const [boxes, setBoxes] = useState([]);
  const firstHit = useRef(null);

  useEffect(() => {
    let url;
    let live = true;
    apiBlob(`/documents/${docId}/pages/${page.page_no}/image`)
      .then((b) => { if (live) { url = URL.createObjectURL(b); setSrc(url); } })
      .catch(() => live && setFailed(true));
    return () => { live = false; if (url) URL.revokeObjectURL(url); };
  }, [docId, page.page_no]);

  useEffect(() => {
    setBoxes([]);
    if (!searchable(term)) { onHits(page.page_no, null); return undefined; }
    let live = true;
    onHits(page.page_no, undefined); // pending: don't claim "not found" yet
    const t = setTimeout(() => {
      api(`/documents/${docId}/pages/${page.page_no}/find?q=${encodeURIComponent(term.trim())}`)
        .then((r) => { if (live) { setBoxes(r.boxes); onHits(page.page_no, r.boxes.length); } })
        .catch(() => live && onHits(page.page_no, 0));
    }, 150);
    return () => { live = false; clearTimeout(t); };
  }, [docId, page.page_no, term, onHits]);

  useEffect(() => {
    firstHit.current?.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [boxes]);

  if (failed) return <p className="soft">This page can&apos;t be shown. Switch to Read text to see what was extracted.</p>;
  return (
    <>
      {src && natural && boxes.length > 0 && (
        <>
          <p className="loupe-label">
            {boxes.length === 1 ? "Found here, shown at full size:" : `Found in ${boxes.length} places. The first, at full size:`}
          </p>
          <Loupe src={src} box={boxes[0]} natural={natural} innerRef={firstHit} />
        </>
      )}
      <div className="page-img">
        {src
          ? <img src={src} alt={`Page ${page.page_no} of the original document`} onLoad={(e) => setNatural({ w: e.target.naturalWidth, h: e.target.naturalHeight })} />
          : <div className="page-img-loading">Loading page…</div>}
        {boxes.map((b, i) => (
          <span
            key={i}
            className="hit"
            style={{ left: `${b[0] * 100}%`, top: `${b[1] * 100}%`, width: `${(b[2] - b[0]) * 100}%`, height: `${(b[3] - b[1]) * 100}%` }}
          />
        ))}
      </div>
    </>
  );
}

function OcrNote({ page }) {
  if (!page.ocr_used) return null;
  const pct = page.ocr_confidence != null ? Math.round(page.ocr_confidence * 100) : null;
  const low = pct !== null && pct < 85;
  return (
    <span className={low ? "warn-text" : undefined}>
      Scanned{pct !== null ? `, text read with ${pct}% confidence` : ""}{low ? ". Check values carefully." : ""}
    </span>
  );
}

function Pages({ docId, pages, term }) {
  const [view, setView] = useState("page");
  const [hits, setHits] = useState({});
  const box = useRef(null);
  const onHits = useRef((no, n) => setHits((h) => (h[no] === n ? h : { ...h, [no]: n }))).current;

  useEffect(() => {
    if (view === "text") box.current?.querySelector("mark")?.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [term, view]);

  const counts = pages.map((p) => hits[p.page_no]);
  const notFound = view === "page" && searchable(term) && counts.length && counts.every((n) => n === 0);

  return (
    <>
      <div className="source-bar">
        <p className="source-hint">
          {notFound
            ? <>&ldquo;{term}&rdquo; isn&apos;t printed on {pages.length > 1 ? "these pages" : "this page"} exactly like that. Compare by eye.</>
            : "Click a field on the left to see where its value is on the page."}
        </p>
        <div className="segmented segmented-sm" role="group" aria-label="How to show the original">
          <button type="button" aria-pressed={view === "page"} onClick={() => setView("page")}>Page</button>
          <button type="button" aria-pressed={view === "text"} onClick={() => setView("text")}>Read text</button>
        </div>
      </div>
      <div className="scroll" ref={box}>
        {pages.map((p) => (
          <figure className="page" key={p.page_no}>
            <figcaption className="page-label">
              <span>Page {p.page_no}</span>
              <OcrNote page={p} />
            </figcaption>
            {view === "page"
              ? <PageImage docId={docId} page={p} term={term} onHits={onHits} />
              : <pre className="page-text">{p.text.trim() ? highlight(p.text, term) : "No text could be read from this page."}</pre>}
          </figure>
        ))}
      </div>
    </>
  );
}

/* ---------- spreadsheet: a real table, narrowed to this invoice's rows ---------- */

function SheetTable({ table, term, invoiceNumber }) {
  const [showAll, setShowAll] = useState(false);
  const key = invoiceNumber?.trim().toLowerCase();
  const mine = key ? table.rows.filter((r) => r.some((c) => c.trim().toLowerCase() === key)) : [];
  const focused = mine.length > 0 && !showAll;
  const rows = focused ? mine : table.rows;
  const numericCol = table.columns.map((_, j) => rows.length > 0 && rows.every((r) => !r[j] || /^-?[\d.,\s]+$/.test(r[j])));
  // For one invoice: columns with one value across its rows are invoice details; the rest are line items.
  const cols = table.columns.map((c, j) => j);
  const same = cols.filter((j) => rows.every((r) => (r[j] ?? "") === (rows[0][j] ?? "")));
  const varying = cols.filter((j) => !same.includes(j));
  const cls = (j, cell) => [numericCol[j] && "num", cellMatches(cell ?? "", term) && "cell-hit"].filter(Boolean).join(" ") || undefined;

  return (
    <>
      <div className="source-bar">
        <p className="source-hint">
          {mine.length && !showAll
            ? `Rows for invoice ${invoiceNumber} in sheet “${table.name}”.`
            : `All ${table.total_rows} rows of sheet “${table.name}”.`}
          {table.total_rows > table.rows.length && ` Showing the first ${table.rows.length}.`}
        </p>
        {mine.length > 0 && mine.length < table.rows.length && (
          <button type="button" className="btn btn-quiet btn-sm" onClick={() => setShowAll(!showAll)}>
            {showAll ? "Only this invoice" : "Show all rows"}
          </button>
        )}
      </div>
      <div className="scroll">
        {focused ? (
          <>
            <dl className="kv">
              {same.map((j) => (
                <div key={j} className="kv-row">
                  <dt>{table.columns[j]}</dt>
                  <dd className={cls(j, rows[0][j])}>{rows[0][j] || "—"}</dd>
                </div>
              ))}
            </dl>
            {varying.length > 0 && (
              <div className="table-wrap" style={{ marginTop: 14 }}>
                <table className="ledger compact">
                  <thead><tr>{varying.map((j) => <th key={j} className={numericCol[j] ? "num" : undefined}>{table.columns[j]}</th>)}</tr></thead>
                  <tbody>
                    {rows.map((r, i) => <tr key={i}>{varying.map((j) => <td key={j} className={cls(j, r[j])}>{r[j] ?? ""}</td>)}</tr>)}
                  </tbody>
                </table>
              </div>
            )}
          </>
        ) : (
          <div className="table-wrap">
            <table className="ledger compact">
              <thead>
                <tr>{table.columns.map((c, j) => <th key={j} className={numericCol[j] ? "num" : undefined}>{c}</th>)}</tr>
              </thead>
              <tbody>
                {rows.map((r, i) => <tr key={i}>{cols.map((j) => <td key={j} className={cls(j, r[j])}>{r[j] ?? ""}</td>)}</tr>)}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </>
  );
}

export default function SourcePane({ docId, pages, sourceRef, term, invoiceNumber }) {
  const shown = pagesFor(pages, sourceRef);
  const table = shown.find((p) => p.table)?.table;

  return (
    <aside className="sheet source" aria-label="Original document">
      <h2 className="sheet-title">Original document</h2>
      {!shown.length && <p className="soft">The original appears here once the document has been read.</p>}
      {table
        ? <SheetTable table={table} term={term} invoiceNumber={invoiceNumber} />
        : shown.length > 0 && <Pages docId={docId} pages={shown} term={term} />}
    </aside>
  );
}
