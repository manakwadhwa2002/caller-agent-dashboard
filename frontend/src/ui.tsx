import { useEffect, useRef, type ReactNode } from "react";
import type { Calling, Entry, PhoneNumber, Status } from "./api";

export const STATUS: Record<Status, string> = { hot: "Hot", warm: "Warm", cold: "Cold", needs_review: "Check" };
export const INTENT: Record<string, string> = {
  booking_requested: "Wants to book", details_requested: "Wants details", callback: "Call back later",
  declined: "Not interested", do_not_contact: "Don't contact again", wrong_number: "Wrong number", "": "Not clear",
};
export const CONCERN: Record<string, string> = {
  stress: "Exam stress", digital: "Phone and screens", revision: "Preparation",
  admissions: "Low admissions", enquiries: "Enquiries not converting", front_office: "Front office", other: "Something else", "": "Not clear",
};
export const CALL_STATE: Record<string, string> = {
  "": "Not called", queued: "In line", calling: "Calling now", talked: "Talked", no_answer: "No answer",
  failed: "Didn't go through", cancelled: "Cancelled",
};

const IST = { timeZone: "Asia/Kolkata" } as const;
const dateTime = new Intl.DateTimeFormat("en-IN", { ...IST, day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
const dateOnly = new Intl.DateTimeFormat("en-IN", { ...IST, day: "numeric", month: "short", year: "numeric" });
export const when = (iso: string | null) => (iso ? dateTime.format(new Date(iso)) : "Never");
export const day = (iso: string) => dateOnly.format(new Date(iso));
export const num = (n: number) => n.toLocaleString("en-IN");
export const length = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
export const plural = (n: number, one: string, many = `${one}s`) => `${num(n)} ${n === 1 ? one : many}`;
const hour = (h: number) => `${h % 12 || 12} ${h < 12 ? "am" : "pm"}`;
export const callHours = (c: Calling) => `${hour(c.start_hour)} to ${hour(c.end_hour)}`;

export function Heat({ status }: { status: Status }) {
  return <span className={`heat ${status}`}><i aria-hidden="true" />{STATUS[status]}</span>;
}

/** Which of our numbers calls, and so which agent. Shown only when there is a choice. */
export function CallFrom({ numbers, value, onChange }: { numbers: PhoneNumber[]; value: number; onChange: (id: number) => void }) {
  if (numbers.length < 2) return null;
  return <label>Agent that calls<select value={value} onChange={(e) => onChange(Number(e.target.value))}>{numbers.map((n) => <option key={n.id} value={n.id}>{n.label}, from {n.phone}</option>)}</select></label>;
}

const BARS = [14, 30, 52, 26, 70, 96, 44, 82, 60, 100, 38, 74, 50, 88, 34, 62, 24, 46, 18, 32];

/** The sound wave beside the login form. */
export function Pulse() {
  return (
    <svg viewBox="0 0 400 200" preserveAspectRatio="none" aria-hidden="true" className="pulse">
      {BARS.map((h, i) => <rect key={i} className={`b${i % 5} ${h === 100 ? "hot" : ""}`} x={i * 20 + 7} y={100 - h * 0.9} width="6" height={h * 1.8} />)}
    </svg>
  );
}

/** The score as a ring, 0 to 100. */
export function Score({ score, status, small = false }: { score: number; status: Status; small?: boolean }) {
  const round = 2 * Math.PI * 25;
  return (
    <svg className={`score ${status} ${small ? "small" : ""}`} viewBox="0 0 60 60" role="img" aria-label={`Score ${score} of 100`}>
      <circle cx="30" cy="30" r="25" className="rest" />
      {score > 0 && <circle cx="30" cy="30" r="25" className="part" strokeDasharray={`${(round * Math.min(score, 100)) / 100} ${round}`} transform="rotate(-90 30 30)" />}
      <text x="30" y="30" dominantBaseline="central" textAnchor="middle">{score}</text>
    </svg>
  );
}

export function Notice({ children, bad = false }: { children: ReactNode; bad?: boolean }) {
  if (!children) return null;
  return <p className={`notice ${bad ? "bad" : ""}`} role={bad ? "alert" : "status"}>{bad && <b aria-hidden="true">!</b>}<span>{children}</span></p>;
}

export function Loading({ error, retry }: { error?: string; retry: () => void }) {
  if (error) return <div className="empty"><Notice bad>{error}</Notice><button onClick={retry}>Try again</button></div>;
  return <div className="loading" role="status" aria-label="Loading"><i /><i /><i /><i /><i /></div>;
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return <div className="empty"><h3>{title}</h3>{children}</div>;
}

export function Pager({ p, more, go }: { p: number; more: boolean; go: (p: number) => void }) {
  if (p === 1 && !more) return null;
  return (
    <nav className="pager" aria-label="Pages">
      <button disabled={p === 1} onClick={() => go(p - 1)}>Newer</button>
      <span>Page {p}</span>
      <button disabled={!more} onClick={() => go(p + 1)}>Older</button>
    </nav>
  );
}

export function Confirm({ open, title, children, action, busy, error, onYes, onNo }: {
  open: boolean; title: string; children: ReactNode; action: string; busy: boolean; error?: string;
  onYes: () => void; onNo: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (open && !ref.current?.open) ref.current?.showModal();
    if (!open) ref.current?.close();
  }, [open]);
  return (
    <dialog ref={ref} onClose={() => open && onNo()} aria-label={title}>
      <h2>{title}</h2>
      <div className="dialog-body">{children}</div>
      {error && <Notice bad>{error}</Notice>}
      <div className="row end">
        <button onClick={onNo}>Go back</button>
        <button className="primary" disabled={busy} onClick={onYes}>{busy ? "Working…" : action}</button>
      </div>
    </dialog>
  );
}

export function WalletRows({ rows, admin = false }: { rows: Entry[]; admin?: boolean }) {
  if (!rows.length) return <Empty title="No credits yet"><p>Recharges and calls will be listed here.</p></Empty>;
  const kind = { topup: "Recharge", adjustment: "Correction", call: "Call" };
  return (
    <table>
      <thead><tr><th>Date</th><th>Type</th><th>Details</th>{admin && <th>By</th>}<th className="n">Credits</th></tr></thead>
      <tbody>
        {rows.map((e) => (
          <tr key={e.id}>
            <td data-label="Date">{when(e.at)}</td>
            <td data-label="Type">{kind[e.kind]}</td>
            <td data-label="Details">{e.note || "–"}</td>
            {admin && <td data-label="By">{e.by}</td>}
            <td data-label="Credits" className="n strong">{e.credits > 0 ? "+" : "−"}{num(Math.abs(e.credits))}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
