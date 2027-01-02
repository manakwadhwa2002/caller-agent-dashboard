import { useEffect, useRef, useState, type ReactNode } from "react";
import type { Calling, Entry, Page, PhoneNumber, Status } from "./api";

export const STATUS: Record<Status, string> = { hot: "Hot", warm: "Warm", cold: "Cold", needs_review: "Check" };
export const INTENT: Record<string, string> = {
  booking_requested: "Wants to book", details_requested: "Wants details", callback: "Call back later",
  declined: "Not interested", do_not_contact: "Don't contact again", wrong_number: "Wrong number", hung_up: "Hung up early", "": "Not clear",
};
export const CONCERN: Record<string, string> = {
  stress: "Exam stress", digital: "Phone and screens", revision: "Preparation",
  admissions: "Low admissions", enquiries: "Enquiries not converting", front_office: "Front office",
  shed: "Shed or PEB", mezzanine: "Mezzanine or racks", cutting: "Cutting or welding work", tank: "Storage tank", fabrication: "Steel fabrication",
  memory: "Forgets what they study", skills: "Vedic maths, abacus or coding", other: "Something else", "": "Not clear",
};
export const CALL_STATE: Record<string, string> = {
  "": "Not called", queued: "In line", calling: "Ringing or talking", talked: "Talked", no_answer: "No answer",
  failed: "Didn't go through", cancelled: "Cancelled",
};

/** Where a call has got to. While they talk, a clock runs. */
export function CallState({ state, since }: { state: string; since?: string | null }) {
  const [now, setNow] = useState(Date.now);
  const live = state === "calling";
  useEffect(() => {
    if (!live || !since) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [live, since]);
  if (!live) return <span>{CALL_STATE[state]}</span>;
  return <span className="live">{since ? `Talking ${length(Math.max(0, Math.round((now - Date.parse(since)) / 1000)))}` : "Ringing"}</span>;
}

const IST = { timeZone: "Asia/Kolkata" } as const;
const dateTime = new Intl.DateTimeFormat("en-IN", { ...IST, day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
const dateOnly = new Intl.DateTimeFormat("en-IN", { ...IST, day: "numeric", month: "short", year: "numeric" });
export const when = (iso: string | null) => (iso ? dateTime.format(new Date(iso)) : "Never");
export const day = (iso: string) => dateOnly.format(new Date(iso));
export const num = (n: number) => n.toLocaleString("en-IN");
export const length = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
export const plural = (n: number, one: string, many = `${one}s`) => `${num(n)} ${n === 1 ? one : many}`;
/** 10.5 is 10:30 am, and 24 is midnight at the end of the day. */
export const hour = (h: number) => (h === 24 ? "midnight" : `${Math.floor(h) % 12 || 12}${h % 1 ? ":30" : ""} ${h < 12 ? "am" : "pm"}`);
export const callHours = (c: Calling) => (c.start_hour === 0 && c.end_hour === 24 ? "at any time" : `${hour(c.start_hour)} to ${hour(c.end_hour)}`);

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

/** The page buttons to show: all of up to 7, or the first, the last and those around this one. 0 is a gap. */
function pageButtons(p: number, last: number) {
  if (last <= 7) return Array.from({ length: last }, (_, i) => i + 1);
  const shown = [...new Set([1, p - 1, p, p + 1, last])].filter((n) => n >= 1 && n <= last).sort((a, b) => a - b);
  return shown.flatMap((n, i) => (i && n - shown[i - 1] === 2 ? [n - 1, n] : i && n - shown[i - 1] > 2 ? [0, n] : [n]));
}

export function Pager({ page: { p, size, total }, go }: { page: Page; go: (p: number) => void }) {
  const nav = useRef<HTMLElement>(null);
  if (!total) return null;
  const last = Math.ceil(total / size);
  const open = (n: number) => {
    const list = nav.current?.previousElementSibling;
    if (list && list.getBoundingClientRect().top < 0) list.scrollIntoView();
    go(n);
  };
  return (
    <nav className="pager" aria-label="Pages" ref={nav}>
      <span role="status">Showing {num((p - 1) * size + 1)}–{num(Math.min(p * size, total))} of {num(total)}</span>
      {last > 1 && <div>
        <button disabled={p === 1} onClick={() => open(p - 1)}>Previous</button>
        {pageButtons(p, last).map((n, i) => n ? <button key={n} className="page-number" aria-label={`Page ${n}`} aria-current={n === p ? "page" : undefined} onClick={() => open(n)}>{num(n)}</button> : <i key={`gap${i}`} aria-hidden="true">…</i>)}
        <button disabled={p === last} onClick={() => open(p + 1)}>Next</button>
      </div>}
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
