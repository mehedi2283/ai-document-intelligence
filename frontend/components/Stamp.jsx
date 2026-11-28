import { STATUS } from "../lib/api";

export default function Stamp({ status, large = false }) {
  const s = STATUS[status] ?? { label: status, tone: "busy" };
  return <span className={`stamp stamp-${s.tone}${large ? " stamp-lg" : ""}`}>{s.label}</span>;
}
