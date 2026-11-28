"use client";
import { useState } from "react";
import { api, fmt, money, toNum } from "../lib/api";

const HEAD = [
  ["invoice_number", "Invoice number"],
  ["invoice_date", "Invoice date"],
  ["supplier_name", "Supplier"],
  ["customer_name", "Customer"],
  ["currency", "Currency"],
];
const SUMS = [
  ["subtotal", "Subtotal"],
  ["tax", "Tax"],
  ["total", "Total"],
];
const FIELDS = [...HEAD, ...SUMS].map(([f]) => f);
const LIVE_RULES = ["low_confidence", "total_mismatch", "line_items_mismatch"];
const LABEL = Object.fromEntries([...HEAD, ...SUMS]);
const METHOD = {
  openai: "Read by OpenAI",
  anthropic: "Read by Claude",
  regex: "Read by pattern matching (no AI key set)",
  spreadsheet: "Taken directly from spreadsheet columns",
  empty: "No text found",
};

function Entry({ field, value, onChange, onFocus, confidence, issues, changed, className = "" }) {
  const id = `f-${field}`;
  const low = confidence !== undefined && confidence < 0.7 && !changed;
  const hasError = issues.some((i) => i.severity === "error");
  const cls = ["entry", className, changed && "is-changed", low && "is-low", hasError && "has-error"].filter(Boolean).join(" ");
  return (
    <div className={cls}>
      <label htmlFor={id}>{LABEL[field]}</label>
      <input
        id={id}
        value={value}
        type={field === "invoice_date" ? "date" : "text"}
        inputMode={SUMS.some(([f]) => f === field) ? "decimal" : undefined}
        autoComplete="off"
        aria-invalid={hasError || undefined}
        aria-describedby={`${id}-notes`}
        onChange={(e) => onChange(field, e.target.value)}
        onFocus={() => onFocus(value)}
      />
      <div id={`${id}-notes`} className="entry-notes">
        {low && <p className="note note-warn">Low confidence. Compare it with the source.</p>}
        {issues.map((i, n) => (
          <p key={n} className={`note note-${i.severity === "error" ? "err" : "warn"}`}>{i.message}</p>
        ))}
      </div>
    </div>
  );
}

function Checks({ form, items }) {
  const [sub, tax, total] = ["subtotal", "tax", "total"].map((f) => toNum(form[f]));
  const lines = [];
  if (sub !== null && tax !== null && total !== null) {
    const diff = sub + tax - total;
    lines.push(Math.abs(diff) <= 0.01
      ? { ok: true, text: "Subtotal plus tax equals the total." }
      : { ok: false, text: `Subtotal plus tax is ${money(sub + tax)}, which is ${money(Math.abs(diff))} ${diff > 0 ? "more" : "less"} than the total.` });
  }
  const amounts = items.map((li) => toNum(li.amount)).filter((v) => v !== null);
  if (amounts.length && sub !== null) {
    const sum = amounts.reduce((a, b) => a + b, 0);
    lines.push(Math.abs(sum - sub) <= 0.01 * amounts.length
      ? { ok: true, text: "Line items add up to the subtotal." }
      : { ok: false, text: `Line items add up to ${money(sum)}, but the subtotal is ${money(sub)}.` });
  }
  if (!lines.length) return null;
  return (
    <ul className="checks" aria-live="polite">
      {lines.map((l) => <li key={l.text} className={l.ok ? "check-ok" : "check-bad"}>{l.text}</li>)}
    </ul>
  );
}

function CrossCheck({ inv }) {
  const [state, setState] = useState(null);
  async function compare() {
    setState("loading");
    try { setState(await api(`/invoices/${inv.id}/crossverify`)); } catch (e) { setState({ error: e.message }); }
  }
  return (
    <div className="block">
      <h3 className="block-title">Compare with other files</h3>
      {state === null && (
        <>
          <p className="soft">Check this invoice against every other PDF or spreadsheet that contains invoice {fmt(inv.invoice_number)}.</p>
          <button className="btn btn-quiet" style={{ marginTop: 8 }} onClick={compare} disabled={!inv.invoice_number}>Compare</button>
        </>
      )}
      {state === "loading" && <p className="soft">Comparing…</p>}
      {state?.error && <p className="err-text">Couldn&apos;t compare: {state.error}</p>}
      {state?.matches && !state.matches.length && <p className="soft">No other file contains invoice {inv.invoice_number}.</p>}
      {state?.matches?.map((m) => (
        <div key={m.invoice_id} className="mismatch">
          {m.consistent
            ? <p className="ok-text">{m.filename} agrees on every field.</p>
            : (
              <>
                <p className="err-text">{m.filename} disagrees on {m.mismatches.length} {m.mismatches.length === 1 ? "field" : "fields"}:</p>
                <table className="ledger">
                  <thead><tr><th>Field</th><th className="num">This file</th><th className="num">{m.filename}</th></tr></thead>
                  <tbody>
                    {m.mismatches.map((x) => (
                      <tr key={x.field}><td>{LABEL[x.field] ?? x.field}</td><td className="num">{fmt(x.this)}</td><td className="num err-text">{fmt(x.other)}</td></tr>
                    ))}
                  </tbody>
                </table>
              </>
            )}
        </div>
      ))}
    </div>
  );
}

export default function InvoiceEditor({ inv, onSaved, onFocusValue, notify }) {
  const asText = (f, v) => (v == null ? "" : SUMS.some(([s]) => s === f) ? Number(v).toFixed(2) : String(v));
  const initial = Object.fromEntries(FIELDS.map((f) => [f, asText(f, inv[f])]));
  const [form, setForm] = useState(initial);
  const [saving, setSaving] = useState(false);
  const changed = FIELDS.filter((f) => form[f] !== initial[f]);

  // low confidence shows as a field hint, and the arithmetic rules are covered live by <Checks>
  const issuesFor = (f) => inv.issues.filter((i) => i.field === f && !LIVE_RULES.includes(i.rule));
  const itemIssues = inv.issues.filter((i) => i.field === "line_items");
  const otherIssues = inv.issues.filter((i) => !i.field || (!FIELDS.includes(i.field) && i.field !== "line_items"));
  const set = (f, v) => setForm((prev) => ({ ...prev, [f]: v }));

  async function save() {
    setSaving(true);
    try {
      const patch = Object.fromEntries(changed.map((f) => [f, form[f] === "" ? null : form[f]]));
      await api(`/invoices/${inv.id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(patch) });
      notify("Corrections saved. The invoice was checked again.");
      onSaved();
    } catch (e) {
      notify(`Corrections not saved: ${e.message}`, true);
    } finally {
      setSaving(false);
    }
  }

  const entry = (f, className) => (
    <Entry key={f} field={f} value={form[f]} onChange={set} onFocus={onFocusValue} confidence={inv.field_confidence?.[f]}
      issues={issuesFor(f)} changed={changed.includes(f)} className={className} />
  );

  return (
    <section className="sheet" aria-label={`Invoice ${fmt(inv.invoice_number)}`}>
      <div className="inv-head">
        <h2 className="sheet-title" style={{ margin: 0 }}>Invoice {inv.invoice_number ?? "without a number"}</h2>
        <span className="inv-meta">{METHOD[inv.extraction_method] ?? inv.extraction_method}, from {inv.source_ref}</span>
      </div>

      {otherIssues.map((i, n) => (
        <p key={n} className={`notice notice-${i.severity === "error" ? "err" : "warn"}`}>{i.message}</p>
      ))}

      <div className="entries">{HEAD.map(([f]) => entry(f))}</div>

      {inv.line_items.length > 0 && (
        <div className="block">
          <h3 className="block-title">Line items</h3>
          <div className="table-wrap">
            <table className="ledger">
              <thead><tr><th>Description</th><th className="num">Qty</th><th className="num">Unit price</th><th className="num">Amount</th></tr></thead>
              <tbody>
                {inv.line_items.map((li, n) => (
                  <tr key={n}>
                    <td>{fmt(li.description)}</td>
                    <td className="num">{fmt(li.quantity)}</td>
                    <td className="num">{money(li.unit_price)}</td>
                    <td className="num">{money(li.amount)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {itemIssues.map((i, n) => <p key={n} className={`note note-${i.severity === "error" ? "err" : "warn"}`}>{i.message}</p>)}
        </div>
      )}

      <div className="sums">
        {entry("subtotal")}
        {entry("tax")}
        {entry("total", "is-total")}
        <Checks form={form} items={inv.line_items} />
      </div>

      <CrossCheck inv={inv} />

      {inv.corrections.length > 0 && (
        <div className="block">
          <h3 className="block-title">Your corrections</h3>
          <ul style={{ margin: 0, paddingLeft: 18 }}>
            {inv.corrections.map((c, n) => (
              <li key={n}>{LABEL[c.field] ?? c.field} changed from {fmt(c.old_value)} to {fmt(c.new_value)}</li>
            ))}
          </ul>
        </div>
      )}

      {changed.length > 0 && (
        <div className="savebar" role="region" aria-label="Unsaved corrections">
          <span>{changed.length} unsaved {changed.length === 1 ? "correction" : "corrections"}</span>
          <span style={{ display: "flex", gap: 8 }}>
            <button className="btn btn-quiet" onClick={() => setForm(initial)} disabled={saving}>Discard</button>
            <button className="btn" onClick={save} disabled={saving}>{saving ? "Saving…" : "Save corrections"}</button>
          </span>
        </div>
      )}
    </section>
  );
}
