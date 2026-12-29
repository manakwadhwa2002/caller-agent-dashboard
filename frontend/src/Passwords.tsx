import { useState, type FormEvent, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, useAction } from "./api";
import { Notice, Pulse } from "./ui";

function Page({ title, onSubmit, children }: { title: string; onSubmit?: (e: FormEvent) => void; children: ReactNode }) {
  return <main className="login"><Pulse /><form onSubmit={onSubmit}><p className="brand">Caller Agent</p><h1>{title}</h1>{children}</form></main>;
}

/** Asks for a link by email. */
export function Forgot() {
  const [params] = useSearchParams();
  const [email, setEmail] = useState(params.get("email") ?? "");
  const [sent, setSent] = useState(false);
  const { busy, error, run } = useAction();
  const back = <p className="dim"><Link to={params.get("admin") ? "/admin" : "/login"}>Back to login</Link></p>;
  if (sent) return <Page title="Check your email"><p>If {email} has a login, a link to choose a new password is on its way. It works for 1 hour. Check spam too.</p>{back}</Page>;
  return (
    <Page title="Reset your password" onSubmit={(e) => { e.preventDefault(); void run(async () => { await api("/password/forgot", "POST", { email }); setSent(true); }); }}>
      <p>We'll email you a link to choose a new one.</p>
      <label>Email<input type="email" autoComplete="username" required maxLength={200} value={email} onChange={(e) => setEmail(e.target.value)} /></label>
      <Notice bad>{error}</Notice>
      <button className="primary" disabled={busy}>{busy ? "Sending…" : "Email me a link"}</button>
      {back}
    </Page>
  );
}

/** Opened from the email. */
export function Reset({ onDone }: { onDone: () => void }) {
  const [params] = useSearchParams();
  const [form, setForm] = useState({ new: "", again: "" });
  const [login, setLogin] = useState("");
  const { busy, error, setError, run } = useAction();
  if (login) return <Page title="Password saved"><p>Log in with your new password.</p><Link className="button primary" to={login}>Go to login</Link></Page>;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (form.new !== form.again) return setError("The two passwords don't match.");
    void run(async () => {
      const { admin } = await api<{ admin: boolean }>("/password/reset", "POST", { token: params.get("token") ?? "", new: form.new });
      setLogin(admin ? "/admin" : "/login");
      onDone();
    });
  };
  return (
    <Page title="Choose your password" onSubmit={submit}>
      <label>New password<input type="password" autoComplete="new-password" required minLength={10} maxLength={200} value={form.new} onChange={(e) => setForm({ ...form, new: e.target.value })} /><small>10 characters or more</small></label>
      <label>New password again<input type="password" autoComplete="new-password" required maxLength={200} value={form.again} onChange={(e) => setForm({ ...form, again: e.target.value })} /></label>
      <Notice bad>{error}</Notice>
      <button className="primary" disabled={busy}>{busy ? "Saving…" : "Save password"}</button>
      <p className="dim"><Link to="/forgot">Link not working? Get a new one</Link></p>
    </Page>
  );
}
