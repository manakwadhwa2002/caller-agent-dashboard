import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";

const BASE = (import.meta.env.VITE_API_URL || "http://localhost:8100").replace(/\/$/, "");
const KEY = "session";

export const session = {
  get: () => sessionStorage.getItem(KEY),
  set: (token: string) => sessionStorage.setItem(KEY, token),
  clear: () => sessionStorage.removeItem(KEY),
};

export class ApiError extends Error {
  constructor(message: string, public status: number) {
    super(message);
  }
}

async function send(path: string, method: string, body?: unknown): Promise<Response> {
  // ngrok's free plan shows browsers a warning page unless this is sent. Other servers ignore it.
  const headers: Record<string, string> = { "ngrok-skip-browser-warning": "1" };
  const token = session.get();
  if (token) headers.Authorization = `Bearer ${token}`;
  const isFile = body instanceof FormData;
  if (body && !isFile) headers["Content-Type"] = "application/json";
  let response: Response;
  try {
    response = await fetch(`${BASE}/api${path}`, {
      method,
      headers,
      body: isFile ? body : body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError("Can't reach the server. Check your internet and try again.", 0);
  }
  if (!response.ok) {
    const detail = await response.json().then((j) => j.detail, () => "");
    if (response.status === 401 && token) {
      session.clear();
      window.dispatchEvent(new Event("signed-out"));
    }
    throw new ApiError(detail || "Something went wrong on our side. Try again.", response.status);
  }
  return response;
}

export async function api<T = unknown>(path: string, method = "GET", body?: unknown): Promise<T> {
  return (await send(path, method, body)).json();
}

export async function download(path: string, name: string) {
  const url = URL.createObjectURL(await (await send(path, "GET")).blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/** Loads a path, and again every `pollMs` while that is set. */
export function useLoad<T>(path: string, poll?: (data: T) => number | undefined) {
  const [state, setState] = useState<{ path: string; data?: T; error?: string }>({ path });
  const latest = useRef(path);
  latest.current = path;
  const load = useCallback(async () => {
    try {
      const data = await api<T>(path);
      if (latest.current === path) setState({ path, data });
    } catch (e) {
      if (latest.current === path) setState((old) => ({ path, data: old.path === path ? old.data : undefined, error: (e as Error).message }));
    }
  }, [path]);
  useEffect(() => void load(), [load]);
  const wait = state.data && poll?.(state.data);
  useEffect(() => {
    if (!wait) return;
    const timer = setTimeout(load, wait);
    return () => clearTimeout(timer);
  }, [wait, load, state]);
  return { data: state.data, error: state.error, stale: state.path !== path, reload: load };
}

/** Runs one action at a time and keeps its error for the screen. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const running = useRef(false);
  async function run(action: () => Promise<unknown>) {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      running.current = false;
      setBusy(false);
    }
  }
  return { busy, error, setError, run };
}

/** Whether Plivo still has money. message is empty when nothing is wrong. */
export type Service = { key: string; name: string; state: "ok" | "low" | "out" | "key" | "unknown" | "off"; left: string; at: string; message: string };
export type Funds = { services: Service[]; checking: boolean; check: () => Promise<Service[]> };
export const FundsContext = createContext<Funds>({ services: [], checking: false, check: async () => [] });

/** Which page of a list this is, and how many rows the whole list has. */
export type Page = { p: number; size: number; total: number };
/** The last login email: not sent by us (""), on its way, sent, or failed. */
export type Mail = "" | "sending" | "sent" | "failed";
export type User = { email: string; admin: boolean; must_change_password: boolean; account: string | null; kind: Kind | null };
/** The words and contact form for an account, or for one agent. */
export type Kind = {
  label: string; person: string; people: string; name_label: string; concerns: string[]; makes_plan: boolean;
  fields: { key: string; label: string; limit: number }[];
};
/** What talks on a phone number. */
export type Agent = Kind & { key: string; about: string; voice: string };
export type Status = "hot" | "warm" | "cold" | "needs_review";
export type Lead = {
  id: number; agent: string; ended_at: string; phone: string; status: Status; score: number; intent: string; concern: string;
  summary: string; name: string; details: Record<string, string>; seconds: number; followed_up: boolean;
  can_call: boolean; agreed: boolean; can_whatsapp: boolean; messaged?: boolean;
  calls?: number; last_call?: string; // in a list, where one row is one person
};
/** What following up needs to know about the account. */
export type FollowUpInfo = { calling: Calling; balance: number; whatsapp: boolean; plans: boolean };
export type GrowthPlan = { school: string; admissions: number; fee: number };
/** One call with a person, to choose from. */
export type PastCall = { id: number; ended_at: string; seconds: number; status: Status; intent: string; summary: string; ended?: string };
export type FullLead = Lead & {
  history: PastCall[];
  ended?: string; // who hung up, in words
  kind: Kind;
  rationale: string; next_step: { title: string; how: string }; channel: string;
  contact_notes: string; whatsapp: string; do_not_contact: boolean; agent_status: Status;
  credits: number; note: string; transcript: { speaker: "agent" | "caller"; text: string }[];
  plan: GrowthPlan | null; messages: { id: number; at: string; kind: "details" | "plan"; status: string; detail: string }[];
};
export type Contact = {
  id: number; name: string; phone: string; details: Record<string, string>; notes: string; agreed: boolean;
  do_not_contact: boolean; call_state: string; last_called_at: string | null;
  talking_since?: string | null; // set once they pick up
};
/** rate is credits a minute. one_at_a_time: credits are low, so no bulk calls. */
export type Calling = { rate: number; one_at_a_time: boolean; on: boolean; off_because: string; numbers: PhoneNumber[]; open_now: boolean; start_hour: number; end_hour: number };
export type Entry = {
  id: number; at: string; kind: "topup" | "adjustment" | "call"; credits: number;
  note: string; by?: string;
};
export type Account = {
  id: number; name: string; type: string; numbers: PhoneNumber[]; contact_name: string; phone: string; active: boolean; can_call: boolean;
  since: string;
};
/** One of our phone numbers. Once linked to an account it has one agent; label and about describe it. */
export type PhoneNumber = { id: number; phone: string; ready: boolean; agent: string; label: string; about: string };
export type Links = {
  numbers: (PhoneNumber & { account: { id: number; name: string } | null })[];
  agents: (Agent & { accounts: string[] })[]; can_refresh: boolean;
};

/** The logged-in account's words and its own contact fields. */
export const KindContext = createContext<Kind | null>(null);
export const useKind = () => useContext(KindContext)!;
