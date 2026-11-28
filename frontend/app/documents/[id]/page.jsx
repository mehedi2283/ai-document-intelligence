"use client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import InvoiceEditor from "../../../components/InvoiceEditor";
import SourcePane from "../../../components/SourcePane";
import Stamp from "../../../components/Stamp";
import { api, fmt, isBusy, seconds } from "../../../lib/api";

const STAGE = { extract_text: "Read text", ai_extract: "Extract fields", validate: "Check", embed: "Index for search", pipeline: "Processing" };

function facts(doc) {
  const bits = [doc.file_type.toUpperCase()];
  if (doc.page_count) bits.push(`${doc.page_count} ${doc.page_count === 1 ? "page" : "pages"}`);
  bits.push(`${doc.invoice_count} ${doc.invoice_count === 1 ? "invoice" : "invoices"}`);
  const head = bits.join(", ");
  return doc.processing_ms != null ? `${head}. Processed in ${seconds(doc.processing_ms)}.` : `${head}.`;
}

export default function DocumentPage() {
  const { id } = useParams();
  const [doc, setDoc] = useState(null);
  const [invoices, setInvoices] = useState([]);
  const [pages, setPages] = useState([]);
  const [selected, setSelected] = useState(null);
  const [term, setTerm] = useState("");
  const [toast, setToast] = useState(null);
  const [err, setErr] = useState("");
  const timer = useRef(null);

  const notify = useCallback((text, isError = false) => {
    setToast({ text, isError });
    setTimeout(() => setToast(null), 4000);
  }, []);

  const load = useCallback(async () => {
    clearTimeout(timer.current);
    try {
      const [d, inv] = await Promise.all([api(`/documents/${id}`), api(`/documents/${id}/invoices`)]);
      setDoc(d);
      setInvoices(inv);
      setSelected((cur) => (cur !== null && inv.some((i) => i.id === cur) ? cur : (inv.find((i) => i.needs_review) ?? inv[0])?.id ?? null));
      if (isBusy(d.status)) timer.current = setTimeout(load, 2000);
      else setPages(await api(`/documents/${id}/pages`));
    } catch (e) {
      setErr(e.message);
    }
  }, [id]);

  useEffect(() => {
    load();
    return () => clearTimeout(timer.current);
  }, [load]);

  async function reprocess() {
    const corrected = invoices.some((i) => i.corrections.length);
    if (corrected && !window.confirm("Reading the file again replaces the extracted data, including your corrections. Continue?")) return;
    try {
      await api(`/documents/${id}/reprocess`, { method: "POST" });
      setPages([]);
      notify("Reading the file again.");
      load();
    } catch (e) {
      notify(`Couldn't start: ${e.message}`, true);
    }
  }

  if (err) {
    return (
      <>
        <Link className="back" href="/">Inbox</Link>
        <div className="alert"><strong>This document couldn&apos;t be loaded.</strong>{err}</div>
      </>
    );
  }
  if (!doc) return <p className="soft">Loading…</p>;

  const inv = invoices.find((i) => i.id === selected);
  const busy = isBusy(doc.status);

  return (
    <>
      <Link className="back" href="/">Inbox</Link>
      <div className="page-head">
        <div>
          <h1 className="title">{doc.filename}</h1>
          <p className="doc-facts">{facts(doc)}</p>
        </div>
        <div className="head-actions">
          <Stamp status={doc.status} large key={doc.status} />
          <button className="btn btn-quiet" onClick={reprocess} disabled={busy}>Read again</button>
        </div>
      </div>

      {busy && (
        <div className="sheet" style={{ marginBottom: 20 }} aria-live="polite">
          <p>{doc.status === "queued" ? "Waiting for a free worker…" : `Reading the document, ${doc.progress}% done.`}</p>
          <div className="progress" style={{ maxWidth: "none" }}><span style={{ width: `${Math.max(doc.progress, 4)}%` }} /></div>
        </div>
      )}

      {doc.status === "failed" && (
        <div className="alert" role="alert">
          <strong>This file couldn&apos;t be processed.</strong>
          {doc.error}. If the file is damaged, upload a fixed copy. If the error was temporary, choose Read again.
        </div>
      )}
      {doc.status !== "failed" && doc.error && !busy && (
        <div className="alert" role="alert"><strong>Nothing to review.</strong>{doc.error}.</div>
      )}

      {invoices.length > 1 && (
        <div className="tabs" role="tablist" aria-label="Invoices in this document">
          {invoices.map((i, n) => (
            <button key={i.id} role="tab" className="tab" aria-selected={i.id === selected} onClick={() => { setSelected(i.id); setTerm(""); }}>
              <span className={`dot ${i.needs_review ? "dot-warn" : "dot-ok"}`} aria-hidden="true" />
              {i.invoice_number ?? `Invoice ${n + 1}`}
              <span className="sr-only">{i.needs_review ? ", needs review" : ", checked"}</span>
            </button>
          ))}
        </div>
      )}

      {inv && (
        <div className="review">
          <InvoiceEditor key={`${inv.id}-${inv.corrections.length}`} inv={inv} onSaved={load} onFocusValue={setTerm} notify={notify} />
          <SourcePane docId={id} pages={pages} sourceRef={inv.source_ref} term={term} invoiceNumber={inv.invoice_number} />
        </div>
      )}

      {doc.events.length > 0 && (
        <details className="history block">
          <summary>Processing steps ({doc.events.length})</summary>
          <div className="sheet">
            <div className="table-wrap">
              <table className="ledger">
                <thead><tr><th>Step</th><th>Result</th><th className="num">Time</th><th>Detail</th></tr></thead>
                <tbody>
                  {doc.events.map((e, n) => (
                    <tr key={n}>
                      <td>{STAGE[e.stage] ?? e.stage}</td>
                      <td className={e.status === "failed" ? "err-text" : "ok-text"}>{e.status === "failed" ? "Failed" : "Done"}</td>
                      <td className="num">{e.duration_ms != null ? `${e.duration_ms} ms` : "—"}</td>
                      <td className="soft">{fmt(e.message)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </details>
      )}

      {toast && <div className={`toast${toast.isError ? " toast-err" : ""}`} role="status">{toast.text}</div>}
    </>
  );
}
