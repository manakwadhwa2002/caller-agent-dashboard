import { useState, type FormEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, useAction, useLoad, type Calling, type Entry, type Kind, type Links, type PhoneNumber, type Plan, type Account, type Status } from "./api";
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
          <thead><tr><th>Account</th><th>Agent</th><th>Phone number</th><th className="n">Credits</th><th className="n">Calls</th><th className="n">Hot leads</th><th>Last call</th><th>Calling</th></tr></thead>
          <tbody>{data.accounts.map((s) => (
            <tr key={s.id}>
              <td data-label="Account"><Link className="strong stretch" to={`/accounts/${s.id}`}>{s.name}</Link><small>{s.contact_name}</small></td>
              <td data-label="Agent">{s.kind.label}</td>
              <td data-label="Phone number">{s.number?.phone ?? "–"}</td>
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

const holder = (n: PhoneNumber) => (n.account ? `, now with ${n.account.name}` : ", free") + (n.ready ? "" : ", not set up in Plivo");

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
  const [form, setForm] = useState({ kind: "school", name: "", contact_name: "", phone: "", email: "", number: "0" });
  const [login, setLogin] = useState<Login | null>(null);
  const { busy, error, run } = useAction();
  const { data: links, error: unloaded } = useLoad<Links>("/admin/links");
  const kind = links?.agents.find((k) => k.key === form.kind);
  if (login) return <NewLogin login={login} />;
  const field = (key: keyof typeof form, label: string, more: object = {}) => (
    <label>{label}<input value={form[key]} onChange={(e) => setForm({ ...form, [key]: e.target.value })} {...more} /></label>
  );
  return (
    <div className="narrow">
      <p className="crumb"><Link to="/">Accounts</Link></p>
      <h1>Add account</h1>
      <form onSubmit={(e) => { e.preventDefault(); void run(async () => setLogin(await api<Login>("/admin/accounts", "POST", { ...form, number: kind?.has_script ? Number(form.number) : 0 }))); }}>
        <label>Agent<select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
          {(links?.agents ?? []).map((k) => <option key={k.key} value={k.key}>{k.label}</option>)}
        </select><small>{kind && `${kind.about} Contact form: ${[kind.name_label, "Phone", ...kind.fields.map((f) => f.label)].join(", ")}.`}</small></label>
        <label>Phone number<select value={kind?.has_script ? form.number : "0"} disabled={!kind?.has_script} onChange={(e) => setForm({ ...form, number: e.target.value })}>
          <option value="0">None for now</option>
          {(links?.numbers ?? []).map((n) => <option key={n.id} value={n.id} disabled={!n.ready}>{n.phone}{holder(n)}</option>)}
        </select><small>You can change the agent and number any time.</small></label>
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
  numbers: PhoneNumber[]; agents: Kind[];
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

  const change = (part: { active?: boolean; can_call?: boolean; agent?: string; number?: number }) => run(async () => {
    await api(`/admin/accounts/${s.id}`, "PATCH", part);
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
      <LinkCard key={`${s.kind.key}-${s.number?.id}`} account={s} done={reload} />
      <div className="split">
        <TopUp account={s} done={reload} />
        <section className="panel">
          <h2>Account</h2>
          <dl><div><dt>Login</dt><dd>{s.email}</dd></div>
            <div><dt>Contact</dt><dd>{[s.contact_name, s.phone].filter(Boolean).join(", ") || "–"}</dd></div>
            <div><dt>Since</dt><dd>{day(s.since)}</dd></div>
            <div><dt>Leads</dt><dd className="row"><Heat status="hot" />{num(s.counts.hot)} <Heat status="warm" />{num(s.counts.warm)} <Heat status="cold" />{num(s.counts.cold)}</dd></div></dl>
          <label className="check"><input type="checkbox" checked={s.can_call} disabled={busy || !s.active || !s.kind.has_script} onChange={(e) => change({ can_call: e.target.checked })} /><span>Can make calls<small>{s.kind.has_script ? `Switch on once their ${s.kind.people} have agreed to calls` : "This agent can't make calls yet."}</small></span></label>
          <div className="row">
            <button onClick={() => setAsk("link")}>Email password link</button><button onClick={() => setAsk("password")}>Temporary password</button>
            {s.active ? <button onClick={() => setAsk("pause")}>Pause account</button> : <button className="primary" disabled={busy} onClick={() => change({ active: true })}>Restart account</button>}
          </div>
        </section>
      </div>
      <section className="card">
        <div className="head"><h2>Calls</h2><button title={s.calling.off_because} disabled={!s.calling.on || !s.active || !s.fresh || s.balance <= 0} onClick={() => setAsk("call")}>Call all new ({num(s.fresh)})</button></div>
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

/** Which agent talks for this account, and on which phone number. */
function LinkCard({ account: s, done }: { account: Detail; done: () => Promise<void> }) {
  const [agent, setAgent] = useState(s.kind.key);
  const [number, setNumber] = useState(String(s.number?.id ?? 0));
  const [ask, setAsk] = useState(false);
  const { busy, error, setError, run } = useAction();
  const kind = s.agents.find((a) => a.key === agent)!;
  const wanted = kind.has_script ? Number(number) : 0;
  const chosen = s.numbers.find((n) => n.id === wanted);
  const from = chosen?.account && chosen.account.id !== s.id ? chosen.account.name : "";
  const changed = agent !== s.kind.key || wanted !== (s.number?.id ?? 0);
  const save = () => run(async () => {
    await api(`/admin/accounts/${s.id}`, "PATCH", { agent, number: wanted });
    setAsk(false); await done();
  });
  return (
    <section className="panel links-card">
      <h2>Agent and phone number</h2>
      <div className="pair">
        <label>Agent<select value={agent} onChange={(e) => setAgent(e.target.value)}>{s.agents.map((a) => <option key={a.key} value={a.key}>{a.label}</option>)}</select>
          <small>{kind.about}{kind.voice && ` Voice: ${kind.voice}.`}</small></label>
        <label>Phone number<select value={String(wanted)} disabled={!kind.has_script} onChange={(e) => setNumber(e.target.value)}>
          <option value="0">None</option>
          {s.numbers.map((n) => <option key={n.id} value={n.id} disabled={!n.ready && n.id !== s.number?.id}>{n.phone}{n.account?.id === s.id ? "" : holder(n)}</option>)}
        </select><small>{chosen ? "Calls to this number reach this account, and its own calls go out from it." : "Without a number, this account can only talk from the browser."}</small></label>
      </div>
      {!ask && <Notice bad>{error}</Notice>}
      <div className="row"><button className="primary" disabled={!changed || busy} onClick={() => setAsk(true)}>Save links</button></div>
      <Confirm open={ask} title="Change these links?" action="Save links" busy={busy} error={error} onYes={save} onNo={() => { setAsk(false); setError(""); }}>
        {agent !== s.kind.key && <p>{kind.label} talks for {s.name} from the next call. Their contact form changes to match, and their contacts and leads stay.</p>}
        {from && <p>{chosen!.phone} moves here from {from}, which is left without a number.</p>}
        {!from && wanted !== (s.number?.id ?? 0) && <p>{chosen ? `${chosen.phone} is linked to ${s.name}.` : `${s.number!.phone} is unlinked. Calls to it won't be answered until you link it again.`}</p>}
        <p>Calls waiting in line are cancelled.</p>
      </Confirm>
    </section>
  );
}

/** Every phone number and agent, and who has them. */
export function LinksPage() {
  const { data, error, reload } = useLoad<Links>("/admin/links");
  const [move, setMove] = useState<{ number: PhoneNumber; to: number } | null>(null);
  const [said, setSaid] = useState("");
  const { busy, error: failed, setError, run } = useAction();
  if (!data) return <Loading error={error} retry={reload} />;
  const talks = (agent: string) => data.agents.find((a) => a.key === agent)!;
  const to = data.accounts.find((a) => a.id === move?.to);
  const loses = move && data.numbers.find((n) => n.account?.id === move.to);
  const save = () => run(async () => {
    await api(`/admin/numbers/${move!.number.id}`, "PATCH", { account: move!.to });
    setMove(null); await reload();
  });
  return (
    <>
      <div className="title"><h1>Agents and numbers</h1>{data.can_refresh && <button disabled={busy} onClick={() => run(async () => { const next = await api<Links>("/admin/numbers/refresh", "POST"); setSaid(`${plural(next.numbers.length, "number")} in the list.`); await reload(); })}>Get numbers from Plivo</button>}</div>
      {!move && <Notice bad>{failed}</Notice>}<Notice>{said}</Notice>
      {!data.numbers.length ? <Empty title="No phone numbers yet"><p>Numbers in your Plivo account show up here.</p></Empty> : (
        <table><thead><tr><th>Phone number</th><th>Linked account</th><th>Agent that talks</th></tr></thead>
          <tbody>{data.numbers.map((n) => <tr key={n.id}>
            <td data-label="Phone number" className="strong">{n.phone}{!n.ready && <small>Not set up in Plivo for our agent yet</small>}</td>
            <td data-label="Linked account"><select aria-label={`Account for ${n.phone}`} disabled={busy || (!n.ready && !n.account)} value={n.account?.id ?? 0} onChange={(e) => { setSaid(""); setMove({ number: n, to: Number(e.target.value) }); }}>
              <option value={0}>Not linked</option>
              {data.accounts.map((a) => <option key={a.id} value={a.id} disabled={!talks(a.agent).has_script}>{a.name}{talks(a.agent).has_script ? "" : " (its agent can't talk yet)"}</option>)}
            </select></td>
            <td data-label="Agent that talks">{n.account ? <>{talks(n.account.agent).label}<small><Link to={`/accounts/${n.account.id}`}>Change agent</Link></small></> : "Nobody answers"}</td></tr>)}</tbody></table>
      )}
      <div className="title"><h2>Agents</h2></div>
      <table><thead><tr><th>Agent</th><th>What it does</th><th>Voice</th><th>Used by</th></tr></thead>
        <tbody>{data.agents.map((a) => <tr key={a.key}>
          <td data-label="Agent" className="strong">{a.label}<small>{a.has_script ? "Ready" : "Can't talk yet"}</small></td><td data-label="What it does">{a.about}</td>
          <td data-label="Voice">{a.voice || "–"}</td><td data-label="Used by">{a.accounts.join(", ") || "–"}</td></tr>)}</tbody></table>
      <Confirm open={!!move} title={to ? `Link ${move!.number.phone} to ${to.name}?` : `Unlink ${move?.number.phone ?? ""}?`} action={to ? "Link number" : "Unlink number"} busy={busy} error={failed} onYes={save} onNo={() => { setMove(null); setError(""); }}>
        {to ? <p>{talks(to.agent).label} answers it from the next call.</p> : <p>Calls to it won't be answered until you link it again.</p>}
        {move?.number.account && <p>{move.number.account.name} is left without a number, and its calls waiting in line are cancelled.</p>}
        {to && loses && <p>{to.name} gives up {loses.phone}, because an account has one number at a time.</p>}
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

