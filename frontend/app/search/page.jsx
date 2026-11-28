"use client";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import Stamp from "../../components/Stamp";
import { api, fmt, money } from "../../lib/api";

const BLANK = { q: "", mode: "keyword", supplier: "", date_from: "", date_to: "", min_total: "", max_total: "", needs_review: "" };
const HINT = {
  keyword: "Finds invoices containing your words: an invoice number, a supplier, or any word on the invoice.",
  semantic: "Finds invoices about the same thing, even when the words differ. \"Printer supplies\" also finds \"toner cartridge\".",
};

export default function SearchPage() {
  const [p, setP] = useState(BLANK);
  const [rows, setRows] = useState(null);
  const [searched, setSearched] = useState(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const run = useCallback(async (params) => {
    setBusy(true);
    setErr("");
    const qs = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== ""));
    try {
      setRows(await api(`/search?${qs}`));
      setSearched(params);
    } catch (e) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => { run(BLANK); }, [run]);

  const set = (k) => (e) => setP({ ...p, [k]: e.target.value });
  const filtersOn = Object.entries(p).filter(([k, v]) => !["q", "mode"].includes(k) && v !== "").length;
  const semantic = searched?.mode === "semantic" && searched?.q;

  let heading = "";
  if (rows) {
    if (!searched?.q && !filtersOn) heading = "Most recent invoices";
    else if (searched.mode === "semantic" && searched.q) heading = "Closest matches first";
    else heading = `${rows.length} ${rows.length === 1 ? "invoice" : "invoices"} found`;
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1 className="title">Search</h1>
          <p className="lede">Find any invoice the system has read, by its words or by what it&apos;s about.</p>
        </div>
      </div>

      <form className="sheet" onSubmit={(e) => { e.preventDefault(); run(p); }} role="search">
        <div className="searchbar">
          <input className="input" aria-label="Search invoices" placeholder={p.mode === "semantic" ? "Describe what you're looking for" : "Invoice number, supplier, any word"} value={p.q} onChange={set("q")} />
          <div className="segmented" role="group" aria-label="Search type">
            <button type="button" aria-pressed={p.mode === "keyword"} onClick={() => setP({ ...p, mode: "keyword" })}>Exact words</button>
            <button type="button" aria-pressed={p.mode === "semantic"} onClick={() => setP({ ...p, mode: "semantic" })}>Similar meaning</button>
          </div>
          <button className="btn" type="submit" disabled={busy}>{busy ? "Searching…" : "Search"}</button>
        </div>
        <p className="mode-hint">{HINT[p.mode]}</p>

        <details className="more" open={filtersOn > 0 || undefined}>
          <summary>Filters{filtersOn ? ` (${filtersOn} on)` : ""}</summary>
          <div className="fields">
            <label className="field">Supplier name contains<input className="input" value={p.supplier} onChange={set("supplier")} /></label>
            <label className="field">Dated from<input className="input" type="date" value={p.date_from} onChange={set("date_from")} /></label>
            <label className="field">Dated to<input className="input" type="date" value={p.date_to} onChange={set("date_to")} /></label>
            <label className="field">Total at least<input className="input" inputMode="decimal" value={p.min_total} onChange={set("min_total")} /></label>
            <label className="field">Total at most<input className="input" inputMode="decimal" value={p.max_total} onChange={set("max_total")} /></label>
            <label className="field">Review status
              <select className="input" value={p.needs_review} onChange={set("needs_review")}>
                <option value="">Any</option>
                <option value="true">Needs review</option>
                <option value="false">Checked</option>
              </select>
            </label>
          </div>
          {filtersOn > 0 && (
            <button type="button" className="btn btn-quiet" style={{ marginTop: 12 }} onClick={() => setP({ ...BLANK, q: p.q, mode: p.mode })}>Clear filters</button>
          )}
        </details>
      </form>

      {err && <p className="result-count err-text">Search failed: {err}</p>}
      {rows && (
        <>
          <p className="result-count" aria-live="polite">{heading}</p>
          <div className="sheet">
            <div className="table-wrap">
              <table className="ledger">
                <thead>
                  <tr>
                    <th>Invoice</th>
                    <th>Supplier</th>
                    <th className="hide-sm">Date</th>
                    <th className="num">Total</th>
                    <th>Status</th>
                    <th className="hide-sm">From file</th>
                    {semantic && <th className="hide-sm">Match</th>}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.id}>
                      <td className="file nowrap"><Link href={`/documents/${r.document_id}`}>{r.invoice_number ?? "No number"}</Link></td>
                      <td>{fmt(r.supplier_name)}</td>
                      <td className="hide-sm soft nowrap">{fmt(r.invoice_date)}</td>
                      <td className="num">{money(r.total, r.currency)}</td>
                      <td><Stamp status={r.needs_review ? "needs_review" : "done"} /></td>
                      <td className="hide-sm soft">{r.filename}</td>
                      {semantic && (
                        <td className="hide-sm soft nowrap">
                          <span className="relevance" aria-hidden="true"><span style={{ width: `${Math.max(0, Math.round(r.score * 100))}%` }} /></span>
                          {Math.round(r.score * 100)}%
                        </td>
                      )}
                    </tr>
                  ))}
                  {!rows.length && (
                    <tr>
                      <td colSpan={7} className="empty">
                        No invoices match.{" "}
                        {searched?.mode === "keyword" ? "Try fewer words, or switch to Similar meaning." : "Try describing it differently, or remove some filters."}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </>
  );
}
