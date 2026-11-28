export const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
// shortcut: the API key is baked into the browser bundle, which is fine for a demo; put a login + server-side proxy in front for production.
const API_KEY = process.env.NEXT_PUBLIC_API_KEY || "";

function withKey(headers = {}) {
  return API_KEY ? { ...headers, "X-API-Key": API_KEY } : { ...headers };
}

// <img src> can't send the API key header, so images are fetched as blobs.
export async function apiBlob(path) {
  const res = await fetch(API_URL + path, { headers: withKey() });
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return res.blob();
}

export async function api(path, opts = {}) {
  const res = await fetch(API_URL + path, { ...opts, headers: withKey(opts.headers) });
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    const detail = body?.detail;
    throw new Error(typeof detail === "string" ? detail : detail ? JSON.stringify(detail) : `${res.status} ${res.statusText}`);
  }
  return body;
}

export const STATUS = {
  done: { label: "Checked", tone: "ok" },
  needs_review: { label: "Needs review", tone: "warn" },
  failed: { label: "Failed", tone: "err" },
  processing: { label: "Processing", tone: "busy" },
  queued: { label: "Queued", tone: "busy" },
};

export const isBusy = (status) => status === "queued" || status === "processing";

export const fmt = (v) => (v === null || v === undefined || v === "" ? "—" : String(v));

export function toNum(v) {
  if (v === null || v === undefined || v === "") return null;
  const n = Number(String(v).replace(/,/g, ""));
  return Number.isFinite(n) ? n : null;
}

export function money(v, currency) {
  const n = toNum(v);
  if (n === null) return "—";
  const s = n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return currency ? `${s} ${currency}` : s;
}

export function ago(iso) {
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

export const seconds = (ms) => (ms == null ? "—" : `${(ms / 1000).toFixed(1)} s`);
