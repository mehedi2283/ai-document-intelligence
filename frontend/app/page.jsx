"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import Stamp from "../components/Stamp";
import { ago, api, isBusy, seconds } from "../lib/api";

const ACCEPT = ".pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv";
const FILTERS = [
  { key: "all", label: "All", statuses: null },
  { key: "needs_review", label: "Needs review", statuses: ["needs_review"] },
  { key: "failed", label: "Failed", statuses: ["failed"] },
  { key: "busy", label: "In progress", statuses: ["queued", "processing"] },
  { key: "done", label: "Checked", statuses: ["done"] },
];
const EMPTY = {
  all: "No documents yet. Drop invoices into the tray above to start.",
  needs_review: "Nothing needs review right now.",
  failed: "No failed documents.",
  busy: "Nothing is processing.",
  done: "No checked documents yet.",
};

function summary(stats) {
  if (!stats || !stats.total) return "Upload invoices and the system reads, checks and files them. You only look at the ones with problems.";
  const parts = [];
  if (stats.needs_review) parts.push(`${stats.needs_review} ${stats.needs_review === 1 ? "document needs" : "documents need"} your review`);
  if (stats.failed) parts.push(`${stats.failed} failed`);
  const busy = stats.queued + stats.processing;
  if (busy) parts.push(`${busy} still processing`);
  return parts.length ? `${parts.join(", ")}.` : `All ${stats.total} documents are checked.`;
}

export default function InboxPage() {
  const router = useRouter();
  const [docs, setDocs] = useState([]);
  const [stats, setStats] = useState(null);
  const [filter, setFilter] = useState("all");
  const [over, setOver] = useState(false);
  const [uploading, setUploading] = useState(0);
  const [result, setResult] = useState(null);
  const [loadError, setLoadError] = useState("");
  const timer = useRef(null);

  const load = useCallback(async () => {
    clearTimeout(timer.current);
    let busy = false;
    try {
      const [d, s] = await Promise.all([api("/documents?limit=200"), api("/documents/stats")]);
      setDocs(d);
      setStats(s);
      setLoadError("");
      busy = s.queued + s.processing > 0;
    } catch (e) {
      setLoadError(`Can't reach the server (${e.message}). Retrying…`);
    }
    timer.current = setTimeout(load, busy ? 2000 : 8000);
  }, []);

  useEffect(() => {
    load();
    return () => clearTimeout(timer.current);
  }, [load]);

  async function upload(fileList) {
    const files = Array.from(fileList || []);
    if (!files.length) return;
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    setUploading(files.length);
    setResult(null);
    try {
      const res = await api("/documents", { method: "POST", body: fd });
      setResult({ added: res.filter((r) => !r.error).length, rejected: res.filter((r) => r.error) });
      setFilter("all");
      load();
    } catch (e) {
      setResult({ added: 0, rejected: [], error: e.message });
    } finally {
      setUploading(0);
    }
  }

  const active = FILTERS.find((f) => f.key === filter);
  const shown = active.statuses ? docs.filter((d) => active.statuses.includes(d.status)) : docs;
  const count = (f) => (!stats ? 0 : f.statuses ? f.statuses.reduce((n, s) => n + stats[s], 0) : stats.total);

  return (
    <>
      <div className="page-head">
        <div>
          <h1 className="title">Inbox</h1>
          <p className="lede">{summary(stats)}</p>
        </div>
      </div>

      <label
        className={`tray${over ? " is-over" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); upload(e.dataTransfer.files); }}
      >
        <input type="file" multiple accept={ACCEPT} onChange={(e) => { upload(e.target.files); e.target.value = ""; }} />
        <div className="tray-main">
          {uploading ? `Uploading ${uploading} ${uploading === 1 ? "file" : "files"}…` : <>Drop invoices here or <u>choose files</u></>}
        </div>
        <div className="tray-sub">PDFs, scans and photos (JPG, PNG, TIFF), Excel or CSV. Up to 200 MB each, as many as you like.</div>
      </label>

      <div aria-live="polite">
        {result && (
          <ul className="upload-result">
            {result.error && <li className="err-text">Upload failed: {result.error}</li>}
            {result.added > 0 && <li className="ok-text">{result.added} {result.added === 1 ? "file" : "files"} added. Reading starts right away.</li>}
            {result.rejected.map((r) => (
              <li key={r.filename} className="err-text">{r.filename} wasn&apos;t added: {r.error}</li>
            ))}
          </ul>
        )}
        {loadError && <p className="upload-result err-text">{loadError}</p>}
      </div>

      <div className="filters" role="group" aria-label="Filter documents">
        {FILTERS.map((f) => (
          <button key={f.key} className="filter" aria-pressed={filter === f.key} onClick={() => setFilter(f.key)}>
            {f.label}<span className="count">{count(f)}</span>
          </button>
        ))}
      </div>

      <div className="sheet">
        <div className="table-wrap">
          <table className="ledger">
            <thead>
              <tr>
                <th>Document</th>
                <th>Status</th>
                <th className="num hide-sm">Pages</th>
                <th className="num hide-sm">Processing time</th>
                <th className="num">Uploaded</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((d) => (
                <tr key={d.id} className="is-link" onClick={() => router.push(`/documents/${d.id}`)}>
                  <td className="file">
                    <Link href={`/documents/${d.id}`} onClick={(e) => e.stopPropagation()}>{d.filename}</Link>
                    {isBusy(d.status) && (
                      <div className="progress" role="progressbar" aria-valuenow={d.progress} aria-valuemin={0} aria-valuemax={100} aria-label={`${d.filename} progress`}>
                        <span style={{ width: `${Math.max(d.progress, 4)}%` }} />
                      </div>
                    )}
                    {d.error && <div className="row-error">{d.error}</div>}
                  </td>
                  <td><Stamp status={d.status} /></td>
                  <td className="num hide-sm">{d.page_count ?? "—"}</td>
                  <td className="num hide-sm">{seconds(d.processing_ms)}</td>
                  <td className="num soft">{ago(d.created_at)}</td>
                </tr>
              ))}
              {!shown.length && (
                <tr><td colSpan={5} className="empty">{EMPTY[filter]}</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}
