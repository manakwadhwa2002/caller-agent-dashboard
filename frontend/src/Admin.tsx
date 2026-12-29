import { useState, type FormEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, useAction, useLoad, type Calling, type Entry, type Kind, type Plan, type Account, type Status } from "./api";
import { CALL_STATE, callHours, Confirm, day, Empty, Heat, length, Loading, Notice, num, Pager, plural, rupees, WalletRows, when } from "./ui";

type Row = Account & { balance: number; calls: number; hot: number; last: string | null };
type Over = { accounts: Row[]; received: number; used: number; held: number; live: number; waiting: number; calls_on: boolean };

export function Overview() {
  const { data, error, reload } = useLoad<Over>("/admin/overview", () => 30_000);
  if (!data) return <Loading error={error} retry={reload} />;
  const stats: [string, string][] = [
    ["Received this month", rupees(data.received)], ["Credits used this month", num(data.used)],
    ["Credits in all wallets", num(data.held)], ["Calls now", data.waiting ? `${num(data.live)}, ${num(data.waiting)} in line` : num(data.live)],
  ];
  return (
    <>
      <div className="title"><h1>Accounts</h1><Link className="button primary" to="/accounts/new">Add account</Link></div>
      {!data.calls_on && <Notice>Outgoing calls are switched off on the server, so nobody can call yet.</Notice>}
      <dl className="stats">{stats.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
      {!data.accounts.length ? <Empty title="No accounts yet"><p>Add one to give a customer a login and a wallet.</p></Empty> : (
        <table>
          <thead><tr><th>Account</th><th>Type</th><th className="n">Credits</th><th className="n">Calls</th><th className="n">Hot leads</th><th>Last call</th><th>Calling</th></tr></thead>
          <tbody>{data.accounts.map((s) => (
            <tr key={s.id}>
              <td data-label="Account"><Link className="strong stretch" to={`/accounts/${s.id}`}>{s.name}</Link><small>{s.contact_name}</small></td>
              <td data-label="Type">{s.kind.label}</td>
              <td data-label="Credits" className="n strong">{num(s.balance)}</td>
              <td data-label="Calls" className="n">{num(s.calls)}</td>
              <td data-label="Hot leads" className="n">{num(s.hot)}</td>
              <td data-label="Last call">{when(s.last)}</td>
              <td data-label="Calling">{!s.active ? "Paused" : s.can_call ? "On" : "Off"}</td>
            </tr>
          ))}</tbody>
        </table>
      )}
    </>
  );
}

type Login = { id: number; email: string; password: string };

function NewLogin({ login }: { login: Login }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="narrow">
      <h1>Login ready</h1>
      {!login.password ? <><p className="lede">We emailed {login.email} a link to choose their password. It works for 3 days.</p>
        <p className="dim">If it doesn't arrive, ask them to check spam, or send it again from their account.</p>
        <div className="row"><Link className="button primary" to={`/accounts/${login.id}`}>Open account</Link></div></> : <>
      <p className="lede">Send these to them. The password is shown only once, and they choose their own when they first log in.</p>
      <dl className="panel"><div><dt>Email</dt><dd>{login.email}</dd></div><div><dt>Temporary password</dt><dd className="mono">{login.password}</dd></div></dl>
      <div className="row">
        <button className="primary" onClick={() => navigator.clipboard.writeText(`Email: ${login.email}\nPassword: ${login.password}`).then(() => setCopied(true), () => setCopied(false))}>{copied ? "Copied" : "Copy both"}</button>
        <Link className="button" to={`/accounts/${login.id}`}>Open account</Link>
      </div></>}
    </div>
  );
}

export function NewAccount() {
  const [form, setForm] = useState({ kind: "school", name: "", contact_name: "", phone: "", email: "" });
  const [login, setLogin] = useState<Login | null>(null);
  const { busy, error, run } = useAction();
  const { data: kinds, error: unloaded } = useLoad<Kind[]>("/admin/kinds");
  const kind = kinds?.find((k) => k.key === form.kind);
  if (login) return <NewLogin login={login} />;
  const field = (key: keyof typeof form, label: string, more: object = {}) => (
    <label>{label}<input value={form[key]} onChange={(e) => setForm({ ...form, [key]: e.target.value })} {...more} /></label>
  );
  return (
    <div className="narrow">
      <p className="crumb"><Link to="/">Accounts</Link></p>
      <h1>Add account</h1>
      <form onSubmit={(e) => { e.preventDefault(); void run(async () => setLogin(await api<Login>("/admin/accounts", "POST", form))); }}>
        <label>Type<select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
          {(kinds ?? []).map((k) => <option key={k.key} value={k.key}>{k.label}</option>)}
        </select><small>{kind && `Contact form: ${[kind.name_label, "Phone", ...kind.fields.map((f) => f.label)].join(", ")}.${kind.has_script ? "" : " Calls for this type are coming soon."}`}</small></label>
        <Notice bad>{unloaded}</Notice>
        {field("name", "School or business name", { required: true, maxLength: 120 })}
        {field("contact_name", "Contact person (optional)", { maxLength: 80 })}
        {field("phone", "Their phone (optional)", { maxLength: 20, inputMode: "tel" })}
        {field("email", "Login email", { required: true, type: "email", maxLength: 200 })}
        <Notice bad>{error}</Notice>
        <button className="primary" disabled={busy}>{busy ? "Creating…" : "Create login"}</button>
      </form>
    </div>
  );
}

type Job = { id: number; name: string; phone: string; status: string; detail: string; at: string; seconds: number };
type Detail = Account & {
  email: string; balance: number; counts: Record<Status, number>; contacts: number; fresh: number;
  calling: Calling & { server_on: boolean }; plans: Plan[]; entries: { rows: Entry[]; more: boolean }; jobs: Job[];
};

export function AccountPage() {
  const { id } = useParams();
  const [params, setParams] = useSearchParams();
  const p = Number(params.get("p")) || 1;
  const { data: s, error, reload } = useLoad<Detail>(`/admin/accounts/${id}?p=${p}`, (d) => (d.jobs.some((j) => ["queued", "calling"].includes(j.status)) ? 5_000 : undefined));
  const [login, setLogin] = useState<Login | null>(null);
  const [ask, setAsk] = useState<"password" | "link" | "call" | "pause" | null>(null);
  const [said, setSaid] = useState("");
  const { busy, error: failed, setError, run } = useAction();
  if (login) return <NewLogin login={login} />;
  if (!s) return <Loading error={error} retry={reload} />;

  const change = (part: Partial<Account>) => run(async () => {
    const { active, can_call, takes_incoming } = { ...s, ...part };
    await api(`/admin/accounts/${s.id}`, "PATCH", { active, can_call, takes_incoming });
    setAsk(null); await reload();
  });
  const yes = () => ask === "pause" ? change({ active: false }) : run(async () => {
    if (ask === "link") {
      const { email } = await api<{ email: string }>(`/admin/accounts/${s.id}/password-link`, "POST");
      setSaid(`Link sent to ${email}.`); setAsk(null);
    } else if (ask === "password") setLogin(await api<Login>(`/admin/accounts/${s.id}/password`, "POST"));
    else {
      const { queued } = await api<{ queued: number }>(`/admin/accounts/${s.id}/calls`, "POST");
      setSaid(`${plural(queued, "call")} lined up.`); setAsk(null); await reload();
    }
  });
  const titles = { link: ["Email a password link?", "Send email"], password: ["Give a temporary password?", "Reset password"], call: [`Call ${plural(s.fresh, s.kind.person, s.kind.people)}?`, "Start calling"], pause: ["Pause this account?", "Pause account"] };
  return (
    <>
      <p className="crumb"><Link to="/">Accounts</Link></p>
      <div className="title"><h1>{s.name}</h1></div>
      <div className="card mint balance"><span>Credits in the wallet</span><b>{num(s.balance)}</b></div>
      {!ask && <Notice bad>{failed}</Notice>}
      <Notice>{said}</Notice>
      <div className="split">
        <TopUp account={s} done={reload} />
        <section className="panel">
          <h2>Account</h2>
          <dl><div><dt>Type</dt><dd>{s.kind.label}</dd></div>
            <div><dt>Login</dt><dd>{s.email}</dd></div>
            <div><dt>Contact</dt><dd>{[s.contact_name, s.phone].filter(Boolean).join(", ") || "–"}</dd></div>
            <div><dt>Since</dt><dd>{day(s.since)}</dd></div>
            <div><dt>Leads</dt><dd className="row"><Heat status="hot" />{num(s.counts.hot)} <Heat status="warm" />{num(s.counts.warm)} <Heat status="cold" />{num(s.counts.cold)}</dd></div></dl>
          <label className="check"><input type="checkbox" checked={s.can_call} disabled={busy || !s.active || !s.kind.has_script} onChange={(e) => change({ can_call: e.target.checked })} /><span>Can make calls<small>{s.kind.has_script ? `Switch on once their ${s.kind.people} have agreed to calls` : "Coming soon for this type. The voice agent has no script for it yet."}</small></span></label>
          <label className="check"><input type="checkbox" checked={s.takes_incoming} disabled={busy || !s.kind.has_script} onChange={(e) => change({ takes_incoming: e.target.checked })} /><span>Phone number linked here<small>All incoming calls go to this account. Only one can have it.</small></span></label>
          <div className="row">
            <button onClick={() => setAsk("link")}>Email password link</button><button onClick={() => setAsk("password")}>Temporary password</button>
            {s.active ? <button onClick={() => setAsk("pause")}>Pause account</button> : <button className="primary" disabled={busy} onClick={() => change({ active: true })}>Restart account</button>}
          </div>
        </section>
      </div>
      <section className="card">
        <div className="head"><h2>Calls</h2><button disabled={!s.calling.on || !s.active || !s.fresh || s.balance <= 0} onClick={() => setAsk("call")}>Call all new ({num(s.fresh)})</button></div>
        {!s.jobs.length ? <p className="dim pad">{plural(s.contacts, "contact")} uploaded. {s.calling.server_on ? "No calls placed yet." : "Outgoing calls are switched off on the server."}</p> : (
          <table><thead><tr><th>Name</th><th>Result</th><th>Time</th><th className="n">Length</th></tr></thead>
            <tbody>{s.jobs.map((j) => <tr key={j.id}>
              <td data-label="Name" className="strong">{j.name || j.phone}</td>
              <td data-label="Result"><span className={j.status === "calling" ? "live" : ""}>{CALL_STATE[j.status]}</span>{j.detail && <small>{j.detail}</small>}</td>
              <td data-label="Time">{when(j.at)}</td><td data-label="Length" className="n">{j.seconds ? length(j.seconds) : "–"}</td></tr>)}</tbody></table>
        )}
      </section>
      <section className="card"><div className="head"><h2>Wallet history</h2></div><WalletRows rows={s.entries.rows} admin /></section>
      <Pager p={p} more={s.entries.more} go={(n) => setParams(n > 1 ? { p: String(n) } : {})} />
      <Confirm open={!!ask} title={ask ? titles[ask][0] : ""} action={ask ? titles[ask][1] : ""} busy={busy} error={failed} onYes={yes} onNo={() => { setAsk(null); setError(""); }}>
        {ask === "link" && <p>{s.email} gets a link to choose a new password. Their current one works until they use it.</p>}
        {ask === "password" && <p>{s.email} is logged out everywhere and gets a new temporary password.</p>}
        {ask === "pause" && <p>They can't log in and their waiting calls are cancelled. Their data and credits stay.</p>}
        {ask === "call" && <p>The agent will phone them one after another{s.calling.open_now ? ", starting now" : `, from ${callHours(s.calling)}`}. This uses {s.name}'s credits.</p>}
      </Confirm>
    </>
  );
}

const newForm = () => ({ form_id: crypto.randomUUID(), credits: "", rupees: "", reference: "", note: "" });
const digits = (text: string) => text.replace(/\D/g, "");

function TopUp({ account, done }: { account: Detail; done: () => Promise<void> }) {
  const [choice, setChoice] = useState(account.plans.length ? String(account.plans[0].id) : "add");
  const [form, setForm] = useState(newForm);
  const [said, setSaid] = useState("");
  const { busy, error, run } = useAction();
  const custom = choice === "add" || choice === "remove";
  const set = (part: Partial<typeof form>) => { setSaid(""); setForm({ ...form, ...part }); };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const { balance } = await api<{ balance: number }>(`/admin/accounts/${account.id}/wallet`, "POST", {
        ...form, action: custom ? choice : "plan", plan: custom ? 0 : Number(choice), credits: Number(form.credits), rupees: Number(form.rupees),
      });
      setForm(newForm());
      setSaid(`Done. The wallet now has ${plural(balance, "credit")}.`);
      await done();
    });
  };
  return (
    <form className="panel" onSubmit={submit}>
      <h2>Top up wallet</h2>
      <label>What to add
        <select value={choice} onChange={(e) => { setSaid(""); setChoice(e.target.value); }}>
          {account.plans.map((p) => <option key={p.id} value={p.id}>{p.name}: {plural(p.credits, "credit")} for {rupees(p.rupees)}</option>)}
          <option value="add">Another amount</option><option value="remove">Remove credits</option>
        </select>
      </label>
      {custom && <div className="pair">
        <label>Credits<input required inputMode="numeric" maxLength={7} value={form.credits} onChange={(e) => set({ credits: digits(e.target.value) })} /></label>
        {choice === "add" && <label>Received (₹)<input inputMode="numeric" maxLength={9} value={form.rupees} onChange={(e) => set({ rupees: digits(e.target.value) })} /></label>}
      </div>}
      {choice !== "remove" && <label>Payment reference (optional)<input maxLength={80} value={form.reference} onChange={(e) => set({ reference: e.target.value })} /></label>}
      <label>{choice === "remove" ? "Reason, shown to them" : "Note, shown to them (optional)"}<input required={choice === "remove"} maxLength={130} value={form.note} onChange={(e) => set({ note: e.target.value })} /></label>
      <Notice bad>{error}</Notice><Notice>{said}</Notice>
      <button className="primary" disabled={busy}>{busy ? "Saving…" : choice === "remove" ? "Remove credits" : "Add credits"}</button>
    </form>
  );
}

export function Plans() {
  const { data, error, reload } = useLoad<Plan[]>("/admin/plans");
  const [form, setForm] = useState({ name: "", rupees: "", credits: "" });
  const { busy, error: failed, run } = useAction();
  if (!data) return <Loading error={error} retry={reload} />;
  const add = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => { await api("/admin/plans", "POST", { name: form.name, rupees: Number(form.rupees), credits: Number(form.credits) }); setForm({ name: "", rupees: "", credits: "" }); await reload(); });
  };
  return (
    <>
      <div className="title"><h1>Plans</h1></div>
      <form className="panel inline" onSubmit={add}>
        <label>Name<input required maxLength={60} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
        <label>Price (₹)<input required inputMode="numeric" maxLength={9} value={form.rupees} onChange={(e) => setForm({ ...form, rupees: digits(e.target.value) })} /></label>
        <label>Credits<input required inputMode="numeric" maxLength={7} value={form.credits} onChange={(e) => setForm({ ...form, credits: digits(e.target.value) })} /></label>
        <button className="primary" disabled={busy}>Add plan</button>
      </form>
      <Notice bad>{failed}</Notice>
      {!data.length ? <Empty title="No plans yet"><p>1 credit is 1 minute of talking. Customers see active plans in their wallet.</p></Empty> : (
        <table><thead><tr><th>Plan</th><th className="n">Price</th><th className="n">Credits</th><th className="n">Per minute</th><th /></tr></thead>
          <tbody>{data.map((p) => <tr key={p.id}>
            <td data-label="Plan" className="strong">{p.name}</td><td data-label="Price" className="n">{rupees(p.rupees)}</td><td data-label="Credits" className="n">{num(p.credits)}</td>
            <td data-label="Per minute" className="n">₹{(p.rupees / p.credits).toFixed(2)}</td>
            <td className="n"><button className="quiet" disabled={busy} onClick={() => run(async () => { await api(`/admin/plans/${p.id}/toggle`, "POST"); await reload(); })}>{p.active ? "Hide" : "Offer again"}</button></td></tr>)}</tbody></table>
      )}
    </>
  );
}

