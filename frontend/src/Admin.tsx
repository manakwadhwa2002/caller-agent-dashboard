import { useState, type FormEvent, type ReactNode } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, useAction, useLoad, type Agent, type Calling, type Entry, type Kind, type Links, type PhoneNumber, type Account, type Status } from "./api";
import { CALL_STATE, CallFrom, callHours, Confirm, day, Empty, Heat, length, Loading, Notice, num, Pager, plural, WalletRows, when } from "./ui";

type Row = Account & { balance: number; used: number; calls: number; hot: number; last: string | null };
type Over = { accounts: Row[]; added: number; used: number; held: number; live: number; waiting: number; calls_on: boolean };

export function Overview() {
  const { data, error, reload } = useLoad<Over>("/admin/overview", () => 30_000);
  const [type, setType] = useState("");
  if (!data) return <Loading error={error} retry={reload} />;
  const shown = data.accounts.filter((a) => !type || a.type === type);
  const stats: [string, string][] = [
    ["Credits added this month", num(data.added)], ["Credits used this month", num(data.used)],
    ["Credits in all wallets", num(data.held)], ["Calls now", data.waiting ? `${num(data.live)}, ${num(data.waiting)} in line` : num(data.live)],
  ];
  return (
    <>
      <div className="title"><h1>Accounts</h1><Link className="button primary" to="/accounts/new">Add account</Link></div>
      {!data.calls_on && <Notice>Outgoing calls are switched off on the server, so nobody can call yet.</Notice>}
      <dl className="stats">{stats.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
      {data.accounts.length > 0 && <div className="tabs" role="group" aria-label="Type of account">
        <button aria-pressed={!type} onClick={() => setType("")}>All ({num(data.accounts.length)})</button>
        {TYPES.map((t) => [t.label, data.accounts.filter((a) => a.type === t.label).length] as const).filter(([, n]) => n > 0)
          .map(([label, n]) => <button key={label} aria-pressed={type === label} onClick={() => setType(label)}>{label} ({num(n)})</button>)}
      </div>}
      {!data.accounts.length ? <Empty title="No accounts yet"><p>Add a school or office to give it a login, a phone number and credits.</p></Empty> : (
        <table>
          <thead><tr><th>Account</th><th>Type</th><th>Phone numbers and agents</th><th className="n">Credits left</th><th className="n">Used this month</th><th className="n">Calls</th><th className="n">Hot leads</th><th>Last call</th><th>Calling</th></tr></thead>
          <tbody>{shown.map((s) => (
            <tr key={s.id}>
              <td data-label="Account"><Link className="strong stretch" to={`/accounts/${s.id}`}>{s.name}</Link><small>{s.contact_name}</small></td>
              <td data-label="Type">{s.type}</td>
              <td data-label="Phone numbers">{s.numbers.length ? s.numbers.map((n) => <div key={n.id} className="linked">{n.phone}<small>{n.label}</small></div>) : <span className="dim">None yet</span>}</td>
              <td data-label="Credits left" className="n strong">{num(s.balance)}{s.balance < 10 && <small className="low">{s.balance < 5 ? "Too low to call" : "Low"}</small>}</td>
              <td data-label="Used this month" className="n">{num(s.used)}</td>
              <td data-label="Calls" className="n">{num(s.calls)}</td>
              <td data-label="Hot leads" className="n">{num(s.hot)}</td>
              <td data-label="Last call">{when(s.last)}</td>
              <td data-label="Calling">{!s.active ? "Disabled" : s.can_call ? "On" : "Off"}</td>
            </tr>
          ))}</tbody>
        </table>
      )}
    </>
  );
}

/** The words for each type of account. */
const TYPES = [
  { key: "school", label: "School", name: "School name", example: "Green Valley Public School", contact: "Principal or contact person", phone: "School phone" },
  { key: "office", label: "Office", name: "Office name", example: "Sharma & Co., Sector 17", contact: "Manager or contact person", phone: "Office phone" },
  { key: "general", label: "Other", name: "Business or person's name", example: "City Fitness Club", contact: "Contact person", phone: "Phone" },
];

type Login = { id: number; name?: string; email: string; password: string };

function NewLogin({ login }: { login: Login }) {
  const [copied, setCopied] = useState(false);
  const text = `Log in: ${location.href.split("#")[0]}\nEmail: ${login.email}\nPassword: ${login.password}`;
  return (
    <div className="narrow">
      <h1>{login.name ? `${login.name} is added` : "New password ready"}</h1>
      {!login.password ? <p className="lede">We emailed {login.email} a link to choose a password. It works for 3 days. If it doesn't arrive, check the spam folder.</p> : <>
        <p className="lede">Share this login. The password is shown only once, and has to be changed at the first login.</p>
        <dl className="panel"><div><dt>Email</dt><dd>{login.email}</dd></div><div><dt>Password</dt><dd className="mono">{login.password}</dd></div></dl>
        <div className="row"><button className={login.name ? "" : "primary"} onClick={() => navigator.clipboard.writeText(text).then(() => setCopied(true), () => setCopied(false))}>{copied ? "Copied" : "Copy login"}</button></div>
      </>}
      {login.name && <h2 className="next">Next, get it ready for calls</h2>}
      <div className="row">
        <Link className={login.name ? "button primary" : "button"} to={`/accounts/${login.id}`}>{login.name ? "Add phone number and agent" : "Open account"}</Link>
        {login.name && <Link className="button" to={`/recharge?account=${login.id}`}>Recharge</Link>}
      </div>
    </div>
  );
}

export function NewAccount() {
  const [form, setForm] = useState({ type: "school", name: "", contact_name: "", phone: "", email: "" });
  const [login, setLogin] = useState<Login | null>(null);
  const { busy, error, run } = useAction();
  if (login) return <NewLogin login={login} />;
  const words = TYPES.find((t) => t.key === form.type)!;
  const field = (key: keyof typeof form, label: string, more: object = {}) => (
    <label>{label}<input value={form[key]} onChange={(e) => setForm({ ...form, [key]: e.target.value })} {...more} /></label>
  );
  return (
    <div className="narrow">
      <p className="crumb"><Link to="/">Accounts</Link></p>
      <h1>Add account</h1>
      <form onSubmit={(e) => { e.preventDefault(); void run(async () => setLogin({ ...await api<Login>("/admin/accounts", "POST", form), name: form.name.trim() })); }}>
        <fieldset className="types"><legend>Who is it for?</legend>
          {TYPES.map((t) => <label key={t.key}><input type="radio" name="type" checked={form.type === t.key} onChange={() => setForm({ ...form, type: t.key })} />{t.label}</label>)}
        </fieldset>
        {field("name", words.name, { required: true, maxLength: 120, placeholder: `For example: ${words.example}` })}
        {field("contact_name", `${words.contact} (optional)`, { maxLength: 80, autoComplete: "off" })}
        {field("phone", `${words.phone} (optional)`, { maxLength: 20, inputMode: "tel", autoComplete: "off" })}
        <label>Login email<input type="email" required maxLength={200} autoComplete="off" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /><small>They log in to the dashboard with this</small></label>
        <Notice bad>{error}</Notice>
        <button className="primary" disabled={busy}>{busy ? "Adding…" : `Add ${words.key === "general" ? "account" : words.label.toLowerCase()}`}</button>
      </form>
    </div>
  );
}

type Job = { id: number; name: string; phone: string; status: string; detail: string; at: string; seconds: number };
type Detail = Account & {
  email: string; balance: number; counts: Record<Status, number>; contacts: number; fresh: number;
  calling: Calling & { server_on: boolean }; used: number; entries: { rows: Entry[]; more: boolean }; jobs: Job[];
  kind: Kind; free: PhoneNumber[]; agents: Agent[];
};

export function AccountPage() {
  const { id } = useParams();
  const [params, setParams] = useSearchParams();
  const p = Number(params.get("p")) || 1;
  const { data: s, error, reload } = useLoad<Detail>(`/admin/accounts/${id}?p=${p}`, (d) => (d.jobs.some((j) => ["queued", "calling"].includes(j.status)) ? 5_000 : undefined));
  const [login, setLogin] = useState<Login | null>(null);
  const [ask, setAsk] = useState<"password" | "link" | "call" | "pause" | "delete" | null>(null);
  const [said, setSaid] = useState("");
  const [number, setNumber] = useState(0);
  const [typed, setTyped] = useState("");
  const go = useNavigate();
  const { busy, error: failed, setError, run } = useAction();
  if (login) return <NewLogin login={login} />;
  if (!s) return <Loading error={error} retry={reload} />;
  const words = TYPES.find((t) => t.label === s.type) ?? TYPES[2];
  const from = s.numbers.some((n) => n.id === number) ? number : s.numbers[0]?.id ?? 0;

  const change = (part: { active?: boolean; can_call?: boolean }) => run(async () => {
    await api(`/admin/accounts/${s.id}`, "PATCH", part);
    setAsk(null); await reload();
  });
  const yes = () => ask === "pause" ? change({ active: false }) : run(async () => {
    if (ask === "delete") {
      if (typed.trim().toLowerCase() !== s.name.toLowerCase()) throw new Error("Type the account's name exactly.");
      await api(`/admin/accounts/${s.id}`, "DELETE", { name: typed });
      go("/", { replace: true });
      return;
    }
    if (ask === "link") {
      const { email } = await api<{ email: string }>(`/admin/accounts/${s.id}/password-link`, "POST");
      setSaid(`Link sent to ${email}.`); setAsk(null);
    } else if (ask === "password") setLogin(await api<Login>(`/admin/accounts/${s.id}/password`, "POST"));
    else {
      const { queued } = await api<{ queued: number }>(`/admin/accounts/${s.id}/calls`, "POST", { number: from });
      setSaid(`${plural(queued, "call")} lined up.`); setAsk(null); await reload();
    }
  });
  const titles = { link: ["Email a password link?", "Send email"], password: ["Give a temporary password?", "Reset password"], call: [`Call ${plural(s.fresh, s.kind.person, s.kind.people)}?`, "Start calling"], pause: ["Disable this account?", "Disable account"], delete: [`Delete ${s.name}?`, "Delete account"] };
  return (
    <>
      <p className="crumb"><Link to="/">Accounts</Link></p>
      <div className="title"><h1>{s.name}</h1><Link className="button primary" to={`/recharge?account=${s.id}`}>Recharge</Link></div>
      <div className="card mint balance"><span>Credits in the wallet</span><b>{num(s.balance)}</b><small>{num(s.used)} used on calls this month. 1 credit is ₹1, and a phone minute uses {num(s.calling.rate)}.</small></div>
      {!ask && <Notice bad>{failed}</Notice>}
      <Notice>{said}</Notice>
      <Setup account={s} />
      <NumbersCard account={s} done={reload} />
      <section className="panel account">
          <h2>Account</h2>
          <dl><div><dt>Type</dt><dd>{s.type}</dd></div>
            <div><dt>Login</dt><dd>{s.email}</dd></div>
            <div><dt>{words.contact}</dt><dd>{s.contact_name || "–"}</dd></div>
            <div><dt>{words.phone}</dt><dd>{s.phone || "–"}</dd></div>
            <div><dt>Since</dt><dd>{day(s.since)}</dd></div>
            <div><dt>Leads</dt><dd className="row"><Heat status="hot" />{num(s.counts.hot)} <Heat status="warm" />{num(s.counts.warm)} <Heat status="cold" />{num(s.counts.cold)}</dd></div></dl>
          <label className="check"><input type="checkbox" checked={s.can_call} disabled={busy || !s.active} onChange={(e) => change({ can_call: e.target.checked })} /><span>Can make calls<small>{`Switch on once their ${s.kind.people} have agreed to calls`}</small></span></label>
          <div className="row">
            <button onClick={() => setAsk("link")}>Email password link</button><button onClick={() => setAsk("password")}>Temporary password</button>
            {s.active ? <button onClick={() => setAsk("pause")}>Disable account</button> : <button className="primary" disabled={busy} onClick={() => change({ active: true })}>Enable account</button>}
            <button className="danger" onClick={() => { setTyped(""); setAsk("delete"); }}>Delete account</button>
          </div>
      </section>
      <section className="card">
        <div className="head"><h2>Calls</h2><button title={s.calling.off_because} disabled={!s.calling.on || !s.active || !s.fresh || (s.calling.one_at_a_time && s.fresh > 1)} onClick={() => setAsk("call")}>Call all new ({num(s.fresh)})</button></div>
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
        {ask === "pause" && <p>They can't log in, their numbers aren't answered, and waiting calls are cancelled. Everything is kept, so you can enable it again any time.</p>}
        {ask === "delete" && <><p>Its login, contacts, leads and {plural(s.balance, "credit")} are deleted for good. Its phone numbers become free. Only the credit history under Recharge is kept.</p>
          <p>To stop it for a while, disable it instead.</p>
          <label>Type {s.name} to confirm<input autoComplete="off" value={typed} onChange={(e) => setTyped(e.target.value)} /></label></>}
        {ask === "call" && <CallFrom numbers={s.numbers} value={from} onChange={setNumber} />}
        {ask === "call" && <p>The agent will phone them one after another{s.calling.open_now ? ", starting now" : `, from ${callHours(s.calling)}`}. This uses {s.name}'s credits.</p>}
      </Confirm>
    </>
  );
}

type Pairing = { number: number; agent: string };

/** The two boxes: a phone number, and the agent that talks on it. */
function LinkBoxes({ value, numbers, agents, busy, onChange }: { value: Pairing; numbers: PhoneNumber[]; agents: Agent[]; busy: boolean; onChange: (next: Pairing) => void }) {
  return (
    <>
      <label>Phone number<select required disabled={busy} value={value.number || ""} onChange={(e) => onChange({ ...value, number: Number(e.target.value) })}>
        <option value="" disabled>Choose a number</option>
        {numbers.map((n) => <option key={n.id} value={n.id} disabled={!n.ready && n.id !== value.number}>{n.phone}{n.ready ? "" : " (not set up in Plivo yet)"}</option>)}
      </select></label>
      <label>Agent<select required disabled={busy} value={value.agent} onChange={(e) => onChange({ ...value, agent: e.target.value })}>
        <option value="" disabled>Choose an agent</option>
        {agents.map((a) => <option key={a.key} value={a.key}>{a.label} ({a.voice})</option>)}
      </select></label>
    </>
  );
}

/** What is still missing before this account can call. Gone once everything is done. */
function Setup({ account: s }: { account: Detail }) {
  const steps: [boolean, string, ReactNode][] = [
    [s.active, "Account enabled", "Press Enable account below"],
    [s.numbers.length > 0, "Phone number and agent", "Add one below"],
    [s.balance >= 5, "At least 5 credits", <Link key="r" to={`/recharge?account=${s.id}`}>Recharge now</Link>],
    [s.can_call, "Outgoing calls allowed", "Tick Can make calls below"],
  ];
  if (steps.every(([done]) => done)) return null;
  return (
    <section className="panel setup"><h2>To start calling</h2>
      <ul>{steps.map(([done, what, how]) => <li key={what} className={done ? "done" : ""}><span aria-hidden="true">{done ? "✓" : ""}</span><b>{what}</b>{done ? <span className="sr">Done</span> : <small>{how}</small>}</li>)}</ul>
    </section>
  );
}

/** One linked number. Changing a box shows Save, so nothing moves by accident. */
function NumberRow({ account: s, number: n, done, onRemove }: { account: Detail; number: PhoneNumber; done: () => Promise<void>; onRemove: () => void }) {
  const saved = { number: n.id, agent: n.agent };
  const [value, setValue] = useState(saved);
  const { busy, error, run } = useAction();
  const changed = value.number !== n.id || value.agent !== n.agent;
  const save = () => run(async () => { await api(`/admin/accounts/${s.id}/numbers/${n.id}`, "PUT", value); await done(); });
  return (
    <li>
      <LinkBoxes value={value} numbers={[n, ...s.free]} agents={s.agents} busy={busy} onChange={setValue} />
      <div className="row">{changed
        ? <><button className="primary" disabled={busy} onClick={save}>Save</button><button disabled={busy} onClick={() => setValue(saved)}>Undo</button></>
        : <button aria-label={`Unlink ${n.phone}`} onClick={onRemove}>Unlink</button>}</div>
      <Notice bad>{error}</Notice>
    </li>
  );
}

/** The account's phone numbers, each with the agent that talks on it. */
function NumbersCard({ account: s, done }: { account: Detail; done: () => Promise<void> }) {
  const [adding, setAdding] = useState<Pairing | null>(null);
  const [remove, setRemove] = useState<PhoneNumber | null>(null);
  const { busy, error, setError, run } = useAction();
  const add = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => { await api(`/admin/accounts/${s.id}/numbers`, "POST", adding); setAdding(null); await done(); });
  };
  const unlink = () => run(async () => { await api(`/admin/accounts/${s.id}/numbers/${remove!.id}`, "DELETE"); setRemove(null); await done(); });
  return (
    <section className="panel numbers-card">
      <div className="title"><h2>Phone numbers and agents</h2>{!adding && <button className="primary" onClick={() => { setError(""); setAdding({ number: 0, agent: "" }); }}>Add phone number</button>}</div>
      {s.numbers.length > 0 ? <ul>{s.numbers.map((n) => <NumberRow key={`${n.id}-${n.agent}`} account={s} number={n} done={done} onRemove={() => { setError(""); setRemove(n); }} />)}</ul>
        : !adding && <p className="dim">No phone number yet. Add one and choose the agent that talks on it.</p>}
      {adding && (s.free.length ? (
        <form onSubmit={add}>
          <LinkBoxes value={adding} numbers={s.free} agents={s.agents} busy={busy} onChange={setAdding} />
          <div className="row"><button className="primary" disabled={busy || !adding.number || !adding.agent}>{busy ? "Adding…" : "Add"}</button><button type="button" onClick={() => setAdding(null)}>Cancel</button></div>
        </form>
      ) : <div className="none"><p>Every phone number is in use. Unlink one from another account, or get new ones from Plivo under <Link to="/links">Agents and numbers</Link>.</p><button onClick={() => setAdding(null)}>Close</button></div>)}
      {!remove && <Notice bad>{error}</Notice>}
      <Confirm open={!!remove} title={`Unlink ${remove?.phone ?? ""}?`} action="Unlink number" busy={busy} error={error} onYes={unlink} onNo={() => { setRemove(null); setError(""); }}>
        <p>It leaves {s.name} and can be given to any account. Until then, calls to it aren't answered.</p>
        <p>Its calls waiting in line are cancelled. Contacts and leads stay.</p>
      </Confirm>
    </section>
  );
}

/** Every phone number and agent, and who has them. */
export function LinksPage() {
  const { data, error, reload } = useLoad<Links>("/admin/links");
  const [said, setSaid] = useState("");
  const { busy, error: failed, run } = useAction();
  if (!data) return <Loading error={error} retry={reload} />;
  const refresh = () => run(async () => { const next = await api<Links>("/admin/numbers/refresh", "POST"); setSaid(`${plural(next.numbers.length, "number")} in the list.`); await reload(); });
  return (
    <>
      <div className="title"><h1>Agents and numbers</h1>{data.can_refresh && <button disabled={busy} onClick={refresh}>Get numbers from Plivo</button>}</div>
      <Notice bad>{failed}</Notice><Notice>{said}</Notice>
      {!data.numbers.length ? <Empty title="No phone numbers yet"><p>Numbers in your Plivo account show up here.</p></Empty> : (
        <table><thead><tr><th>Phone number</th><th>Account</th><th>Agent</th></tr></thead>
          <tbody>{data.numbers.map((n) => <tr key={n.id}>
            <td data-label="Phone number" className="strong">{n.phone}{!n.ready && <small>Not set up in Plivo for our agents yet</small>}</td>
            <td data-label="Account">{n.account ? <Link to={`/accounts/${n.account.id}`}>{n.account.name}</Link> : "Available"}</td>
            <td data-label="Agent">{n.label || "–"}</td></tr>)}</tbody></table>
      )}
      <div className="title"><h2>Agents</h2></div>
      <table><thead><tr><th>Agent</th><th>What it does</th><th>Voice</th><th>Used by</th></tr></thead>
        <tbody>{data.agents.map((a) => <tr key={a.key}>
          <td data-label="Agent" className="strong">{a.label}</td><td data-label="What it does">{a.about}</td>
          <td data-label="Voice">{a.voice}</td><td data-label="Used by">{a.accounts.join(", ") || "–"}</td></tr>)}</tbody></table>
    </>
  );
}

type Change = { id: number; at: string; action: string; account: string; kind: string; credits: number; after: number; note: string; by: string; source: string };
type RechargeData = { accounts: { id: number; name: string; balance: number }[]; rows: Change[]; more: boolean };
const WHAT: Record<string, string> = { topup: "Recharge", adjustment: "Correction", call: "Call", closed: "Account deleted" };
const blank = () => ({ form_id: crypto.randomUUID(), credits: "", note: "" });

/** Add credits to any account, and see every change ever made to a wallet. */
export function Recharge() {
  const [params, setParams] = useSearchParams();
  const p = Number(params.get("p")) || 1;
  const { data, error, reload } = useLoad<RechargeData>(`/admin/recharge?p=${p}`, () => 30_000);
  const [account, setAccount] = useState(params.get("account") ?? "");
  const [form, setForm] = useState(blank);
  const [said, setSaid] = useState("");
  const { busy, error: failed, setError, run } = useAction();
  if (!data) return <Loading error={error} retry={reload} />;
  const chosen = data.accounts.find((a) => String(a.id) === account);
  const set = (part: Partial<typeof form>) => { setSaid(""); setForm({ ...form, ...part }); };
  const save = (action: "add" | "remove") => {
    setSaid("");
    if (action === "remove" && !form.note.trim()) return setError("Write a note saying why you're taking credits back.");
    void run(async () => {
      const { balance } = await api<{ balance: number }>(`/admin/accounts/${chosen!.id}/wallet`, "POST", { ...form, action, credits: Number(form.credits) });
      setForm(blank());
      setSaid(`${chosen!.name} now has ${plural(balance, "credit")}.`);
      await reload();
    });
  };
  const ready = !busy && !!chosen && Number(form.credits) > 0;
  return (
    <>
      <div className="title"><h1>Recharge</h1></div>
      <form className="panel recharge" onSubmit={(e) => { e.preventDefault(); save("add"); }}>
        <label>Account<select required value={chosen ? account : ""} onChange={(e) => { setSaid(""); setAccount(e.target.value); }}>
          <option value="" disabled>Choose an account</option>
          {data.accounts.map((a) => <option key={a.id} value={a.id}>{a.name} (has {num(a.balance)})</option>)}
        </select></label>
        <label>Credits (1 credit = ₹1)<input required inputMode="numeric" maxLength={7} value={form.credits} onChange={(e) => set({ credits: e.target.value.replace(/\D/g, "") })} /></label>
        <label>Note, shown to them (optional)<input maxLength={130} value={form.note} onChange={(e) => set({ note: e.target.value })} /></label>
        <div className="row"><button className="primary" disabled={!ready}>{busy ? "Saving…" : "Add"}</button><button type="button" disabled={!ready} onClick={() => save("remove")}>Take back</button></div>
        <Notice bad>{failed}</Notice><Notice>{said}</Notice>
      </form>
      <section className="card"><div className="head"><h2>Every change</h2></div>
        {!data.rows.length ? <p className="dim pad">Recharges and call deductions are listed here.</p> : (
          <table><thead><tr><th>Date</th><th>Account</th><th>What</th><th>Details</th><th>By</th><th className="n">Credits</th><th className="n">Balance after</th></tr></thead>
            <tbody>{data.rows.map((c) => <tr key={c.id}>
              <td data-label="Date">{when(c.at)}</td><td data-label="Account" className="strong">{c.account}</td>
              <td data-label="What">{WHAT[c.kind] ?? c.kind}{(c.action === "UPDATE" || c.action === "DELETE") && <small>{c.action === "DELETE" ? "Entry deleted" : "Entry edited"}</small>}</td>
              <td data-label="Details">{c.kind === "closed" ? "–" : c.note || "–"}</td>
              <td data-label="By">{c.by === "call agent" ? "Automatic" : c.by || "–"}{c.source !== "dashboard" && <small>{c.source === "before the audit" ? "" : `Through ${c.source || "the database"}`}</small>}</td>
              <td data-label="Credits" className="n strong">{c.credits > 0 ? "+" : c.credits < 0 ? "−" : ""}{num(Math.abs(c.credits))}</td>
              <td data-label="Balance after" className="n">{num(c.after)}</td></tr>)}</tbody></table>
        )}
      </section>
      <Pager p={p} more={data.more} go={(n) => setParams(n > 1 ? { p: String(n) } : {})} />
    </>
  );
}
