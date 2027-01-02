import { useContext, useState, type FormEvent, type ReactNode } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, FundsContext, useAction, type Service, useLoad, type Agent, type Calling, type Entry, type Kind, type Links, type Mail, type Page, type PhoneNumber, type Account, type Status } from "./api";
import { CallFrom, CallState, callHours, Confirm, day, Empty, Heat, hour, length, Loading, Notice, num, Pager, plural, WalletRows, when } from "./ui";
import { SearchBox, useFilters } from "./Client";

/** The words for each type of account. */
const TYPES = [
  { key: "school", label: "School", name: "School name", example: "Green Valley Public School", contact: "Principal or contact person", phone: "School phone" },
  { key: "office", label: "Office", name: "Office name", example: "Sharma & Co., Sector 17", contact: "Manager or contact person", phone: "Office phone" },
  { key: "general", label: "Other", name: "Business or person's name", example: "City Fitness Club", contact: "Contact person", phone: "Phone" },
];

type Row = Account & { balance: number; used: number; calls: number; hot: number; last: string | null; mail: Mail };
type Over = {
  accounts: Row[]; page: Page; types: Record<string, number>; mail_failed: number;
  added: number; used: number; held: number; live: number; waiting: number; calls_on: boolean;
};
const STATES: Record<string, string> = {
  calling: "Can make calls", low: "Below 10 credits", no_number: "No phone number", email: "Login email failed", disabled: "Disabled",
};

export function Overview() {
  const f = useFilters();
  const { data, error, reload, stale } = useLoad<Over>(`/admin/overview?${f.query}`, (d) => (d.accounts.some((a) => a.mail === "sending") ? 3_000 : 30_000));
  if (!data) return <Loading error={error} retry={reload} />;
  const all = Object.values(data.types).reduce((a, b) => a + b, 0);
  const filtered = !!(f.get("type") || f.get("state") || f.get("q"));
  const stats: [string, string][] = [
    ["Credits added this month", num(data.added)], ["Credits used this month", num(data.used)],
    ["Credits in all wallets", num(data.held)], ["Calls now", data.waiting ? `${num(data.live)}, ${num(data.waiting)} in line` : num(data.live)],
  ];
  return (
    <>
      <div className="title"><h1>Accounts</h1><Link className="button primary" to="/accounts/new">Add account</Link></div>
      {!data.calls_on && <Notice>Outgoing calls are switched off on the server, so nobody can call yet.</Notice>}
      {data.mail_failed > 0 && f.get("state") !== "email" && <Notice bad>{plural(data.mail_failed, "login email")} couldn't be sent. <Link to="/?state=email">Show {data.mail_failed === 1 ? "the account" : "these accounts"}</Link></Notice>}
      <dl className="stats">{stats.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
      {!all ? <Empty title="No accounts yet"><p>Add a school or office to give it a login, a phone number and credits.</p></Empty> : <>
        <div className="filters">
          <div className="tabs" role="group" aria-label="Type of account">
            <button aria-pressed={!f.get("type")} onClick={() => f.set({ type: "" })}>All ({num(all)})</button>
            {TYPES.map((t) => <button key={t.key} aria-pressed={f.get("type") === t.key} onClick={() => f.set({ type: t.key })}>{t.label} ({num(data.types[t.key] ?? 0)})</button>)}
          </div>
          <select aria-label="Show only" value={f.get("state")} onChange={(e) => f.set({ state: e.target.value })}>
            <option value="">Any status</option>{Object.entries(STATES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
          <SearchBox label="Search name, email or phone" value={f.get("q")} onSearch={(q) => f.set({ q })} />
        </div>
        {!data.accounts.length ? <Empty title="No accounts match"><p>Try another word, type or status.</p>{filtered && <button onClick={() => f.set({ type: "", state: "", q: "" })}>Clear filters</button>}</Empty> : (
        <table className={stale ? "stale" : ""}>
          <thead><tr><th>Account</th><th>Type</th><th>Phone numbers and agents</th><th className="n">Credits left</th><th className="n">Used this month</th><th className="n">Calls</th><th className="n">Hot leads</th><th>Last call</th><th>Calling</th></tr></thead>
          <tbody>{data.accounts.map((s) => (
            <tr key={s.id}>
              <td data-label="Account"><Link className="strong stretch" to={`/accounts/${s.id}`}>{s.name}</Link><small>{s.contact_name}</small>
                {s.mail === "failed" && <small className="low">Login email failed</small>}{s.mail === "sending" && <small>Sending login email…</small>}</td>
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
        </table>)}
        <Pager page={data.page} go={(p) => f.set({ p: String(p) })} />
      </>}
    </>
  );
}

type Breakdown = {
  types: { key: string; label: string; accounts: number; calling: number; disabled: number; held: number; used: number; calls: number }[];
  needs: Record<string, number>;
};

/** How many accounts of each type there are, and which ones need something. */
export function Explore() {
  const { data, error, reload } = useLoad<Breakdown>("/admin/explore", () => 30_000);
  if (!data) return <Loading error={error} retry={reload} />;
  const all = data.types.reduce((sum, t) => sum + t.accounts, 0);
  return (
    <>
      <div className="title"><h1>Explore</h1></div>
      <p className="lede">{plural(all, "account")} by type. Open a type to see its accounts.</p>
      <ul className="explore">{data.types.map((t) => {
        const share = all ? Math.round((100 * t.accounts) / all) : 0;
        return (
          <li key={t.key} className="panel">
            <h2><Link className="stretch" to={`/?type=${t.key}`}>{t.label}</Link></h2>
            <p><b>{num(t.accounts)}</b> {t.accounts === 1 ? "account" : "accounts"}, {share}% of all</p>
            <div className="share" aria-hidden="true"><i style={{ width: `${share}%` }} /></div>
            <dl>
              <div><dt>Can make calls</dt><dd>{num(t.calling)}</dd></div><div><dt>Disabled</dt><dd>{num(t.disabled)}</dd></div>
              <div><dt>Calls so far</dt><dd>{num(t.calls)}</dd></div><div><dt>Credits used this month</dt><dd>{num(t.used)}</dd></div>
              <div><dt>Credits left</dt><dd>{num(t.held)}</dd></div>
            </dl>
          </li>
        );
      })}</ul>
      <h2>Accounts to look at</h2>
      <ul className="tiles">{["email", "low", "no_number", "disabled"].map((key) => (
        <li key={key} className={key === "email" && data.needs[key] ? "hot" : ""}><Link to={`/?state=${key}`}><span>{STATES[key]}</span><b>{num(data.needs[key])}</b></Link></li>
      ))}</ul>
    </>
  );
}

/** How the last login email went, with a way to send it again. */
function LoginEmail({ id, email, mail, resent, here = false }: { here?: boolean; id: number; email: string; mail: { state: Mail; at: string | null }; resent: () => Promise<unknown> }) {
  const { busy, error, run } = useAction();
  if (mail.state === "sending") return <Notice>Sending the login email to {email}…</Notice>;
  if (mail.state !== "failed") return null;
  return (
    <div className="mail-failed">
      <Notice bad>The login email to {email} couldn't be sent. Send it again, or {here ? "press Temporary password below" : "open the account and press Temporary password"}, and share it yourself.</Notice>
      <button disabled={busy} onClick={() => run(async () => { await api(`/admin/accounts/${id}/password-link`, "POST"); await resent(); })}>{busy ? "Sending…" : "Send again"}</button>
      <Notice bad>{error}</Notice>
    </div>
  );
}

/** Follows a new account's login email until it is sent. */
function FirstEmail({ id, email }: { id: number; email: string }) {
  const { data, reload } = useLoad<Detail>(`/admin/accounts/${id}`, (d) => (d.mail.state === "sending" ? 1_500 : undefined));
  if (data?.mail.state === "sent") return <Notice>Login email sent to {email}. It has a link to choose a password, which works for 3 days.</Notice>;
  return <LoginEmail id={id} email={email} mail={data?.mail ?? { state: "sending", at: null }} resent={reload} />;
}

type Login = { id: number; name?: string; email: string; password: string };

function NewLogin({ login }: { login: Login }) {
  const [copied, setCopied] = useState(false);
  const text = `Log in: ${location.href.split("#")[0]}\nEmail: ${login.email}\nPassword: ${login.password}`;
  return (
    <div className="narrow">
      <h1>{login.name ? `${login.name} is added` : "New password ready"}</h1>
      {!login.password ? <FirstEmail id={login.id} email={login.email} /> : <>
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

type Job = { id: number; name: string; phone: string; status: string; detail: string; at: string; seconds: number; talking_since: string | null; ended?: string };
type Detail = Account & {
  email: string; balance: number; counts: Record<Status, number>; contacts: number; fresh: number;
  calling: Calling & { server_on: boolean }; used: number; entries: { rows: Entry[]; page: Page }; mail: { state: Mail; at: string | null }; jobs: Job[];
  kind: Kind; free: PhoneNumber[]; agents: Agent[];
  rates: { phone: number | null; browser: number | null; standard_phone: number; standard_browser: number };
  hours: { own: boolean; usual: [number, number] };
  talk?: { own: boolean; agents: string[] };
};

/** What a minute costs this account. An empty box means the standard rate. */
function RatesCard({ account: s, done }: { account: Detail; done: () => Promise<unknown> }) {
  const show = (rate: number | null) => (rate === null ? "" : String(rate));
  const [phone, setPhone] = useState(show(s.rates.phone));
  const [browser, setBrowser] = useState(show(s.rates.browser));
  const [saved, setSaved] = useState(false);
  const { busy, error, run } = useAction();
  const same = phone === show(s.rates.phone) && browser === show(s.rates.browser);
  const save = () => run(async () => {
    const rate = (typed: string) => (typed.trim() ? Number(typed) : null);
    await api(`/admin/accounts/${s.id}`, "PATCH", { phone_rate: rate(phone), browser_rate: rate(browser) });
    await done(); setSaved(true);
  });
  const box = (label: string, value: string, set: (v: string) => void, standard: number) => (
    <label>{label}<input type="number" inputMode="decimal" min="0.1" max="100" step="0.01" value={value} placeholder={`${standard} (standard)`} disabled={busy} onChange={(e) => { set(e.target.value); setSaved(false); }} /></label>
  );
  return (
    <section className="panel">
      <h2>Rate per minute</h2>
      <p className="dim">What {s.name} pays, in credits (1 credit is ₹1). A started minute counts in full, so 2:01 is charged as 3 minutes. Leave a box empty for the standard rate. A new rate applies to calls that end after you save it.</p>
      <form className="rates" onSubmit={(e) => { e.preventDefault(); void save(); }}>
        {box("Phone call", phone, setPhone, s.rates.standard_phone)}
        {box("Browser call", browser, setBrowser, s.rates.standard_browser)}
        <button className="primary" disabled={busy || same}>Save rates</button>
      </form>
      <Notice bad>{error}</Notice>
      {saved && same && <Notice>Rates saved.</Notice>}
    </section>
  );
}

const TIMES = Array.from({ length: 49 }, (_, i) => i / 2);

/** When this account may call people, in India's time. */
function HoursCard({ account: s, done }: { account: Detail; done: () => Promise<unknown> }) {
  const { own, usual } = s.hours;
  const [chosen, setChosen] = useState(own);
  const [start, setStart] = useState(s.calling.start_hour);
  const [end, setEnd] = useState(s.calling.end_hour);
  const [saved, setSaved] = useState(false);
  const { busy, error, run } = useAction();
  const usually = callHours({ ...s.calling, start_hour: usual[0], end_hour: usual[1] });
  const same = chosen === own && (!chosen || (start === s.calling.start_hour && end === s.calling.end_hour));
  const save = () => run(async () => {
    await api(`/admin/accounts/${s.id}`, "PATCH", { call_hours: chosen ? { start, end } : null });
    await done(); setSaved(true);
  });
  const pick = (label: string, value: number, set: (v: number) => void, times: number[]) => (
    <label>{label}<select value={value} disabled={busy} onChange={(e) => { set(Number(e.target.value)); setSaved(false); }}>
      {times.map((t) => <option key={t} value={t}>{t === 0 ? "midnight" : hour(t)}</option>)}</select></label>
  );
  return (
    <section className="panel">
      <h2>Calling hours</h2>
      <p className="dim">When {s.name} can call people, in India time (IST). Calls lined up outside these hours wait until they open. If calls are waiting now, they start as soon as the new hours allow it.</p>
      <form className="rates" onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <label>Hours<select value={chosen ? "own" : "usual"} disabled={busy} onChange={(e) => { setChosen(e.target.value === "own"); setSaved(false); }}>
          <option value="usual">Usual ({usually})</option><option value="own">Choose hours</option></select></label>
        {chosen && <>
          {pick("Calls start from", start, (v) => { setStart(v); if (end <= v) setEnd(v + 0.5); }, TIMES.slice(0, -1))}
          {pick("No new calls after", end, setEnd, TIMES.filter((t) => t > start))}
        </>}
        <button className="primary" disabled={busy || same}>Save hours</button>
      </form>
      {chosen && (start < 9 || end > 21) && <Notice bad>This allows calls between 9 pm and 9 am. India's telecom rules don't allow promotional calls then.</Notice>}
      <Notice bad>{error}</Notice>
      {saved && same && <Notice>Saved. {s.name} can call {callHours(s.calling)}.</Notice>}
    </section>
  );
}

/** Which agents this account can try on its Talk page. */
function TalkCard({ account: s, talk, done }: { account: Detail; talk: { own: boolean; agents: string[] }; done: () => Promise<unknown> }) {
  const [own, setOwn] = useState(talk.own);
  const [picked, setPicked] = useState(talk.agents);
  const [saved, setSaved] = useState(false);
  const { busy, error, run } = useAction();
  const list = (keys: string[]) => s.agents.filter((a) => keys.includes(a.key)).map((a) => a.label).join(", ");
  const onNumbers = list(s.numbers.map((n) => n.agent));
  const same = own === talk.own && (!own || list(picked) === list(talk.agents));
  const save = () => run(async () => {
    await api(`/admin/accounts/${s.id}`, "PATCH", { talk_agents: own ? picked : null });
    await done(); setSaved(true);
  });
  return (
    <section className="panel">
      <h2>Talk page</h2>
      <p className="dim">The agents {s.name} can talk to from the browser. This doesn't change who answers their phone numbers.</p>
      <form className="talk-access" onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <label>Agents<select value={own ? "own" : "numbers"} disabled={busy} onChange={(e) => { setOwn(e.target.value === "own"); setSaved(false); }}>
          <option value="numbers">Same as their phone numbers ({onNumbers || "none linked yet"})</option><option value="own">Choose agents</option></select></label>
        {own && <fieldset disabled={busy}><legend className="sr">Agents they can talk to</legend>
          {s.agents.map((a) => <label key={a.key} className="check"><input type="checkbox" checked={picked.includes(a.key)} onChange={(e) => { setPicked(e.target.checked ? [...picked, a.key] : picked.filter((k) => k !== a.key)); setSaved(false); }} /><span>{a.label}<small>{a.about}</small></span></label>)}
        </fieldset>}
        {own && !picked.length && <p className="dim">With none ticked, they can't talk to any agent.</p>}
        <button className="primary" disabled={busy || same}>Save agents</button>
      </form>
      <Notice bad>{error}</Notice>
      {saved && same && <Notice>{talk.agents.length ? `Saved. ${s.name} can talk to: ${list(talk.agents)}.` : `Saved. ${s.name} can't talk to any agent now.`}</Notice>}
    </section>
  );
}

export function AccountPage() {
  const { id } = useParams();
  const [params, setParams] = useSearchParams();
  const p = Number(params.get("p")) || 1;
  const { data: s, error, reload } = useLoad<Detail>(`/admin/accounts/${id}?p=${p}`, (d) => (d.mail.state === "sending" ? 1_500 : d.jobs.some((j) => ["queued", "calling"].includes(j.status)) ? 3_000 : undefined));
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
  const calls = Object.values(s.counts).reduce((sum, n) => sum + n, 0);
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
      await api(`/admin/accounts/${s.id}/password-link`, "POST");
      setAsk(null); await reload();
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
      <section className="card">
        <div className="head"><h2>Leads</h2>{calls > 0 && <Link to={`/accounts/${s.id}/leads`}>See all {num(calls)}</Link>}</div>
        {!calls ? <p className="dim pad">No calls yet. Everyone they talk to shows up here.</p> : <ul className="counts">
          {(["hot", "warm", "cold", "needs_review"] as Status[]).map((status) => (
            <li key={status}><Link to={`/accounts/${s.id}/leads?status=${status}`}>
              <Heat status={status} />
              <svg className="meter" viewBox="0 0 100 4" preserveAspectRatio="none" aria-hidden="true"><rect width="100" height="4" className="track" /><rect width={(100 * s.counts[status]) / calls} height="4" className={`bar ${status}`} /></svg>
              <b>{num(s.counts[status])}</b>
            </Link></li>
          ))}
        </ul>}
      </section>
      {!ask && <Notice bad>{failed}</Notice>}
      <Notice>{said}</Notice>
      <LoginEmail here id={s.id} email={s.email} mail={s.mail} resent={reload} />
      <Setup account={s} />
      <NumbersCard account={s} done={reload} />
      {s.talk && <TalkCard key={`talk${s.id}`} account={s} talk={s.talk} done={reload} />}
      <RatesCard key={s.id} account={s} done={reload} />
      <HoursCard key={`hours${s.id}`} account={s} done={reload} />
      <section className="panel account">
          <h2>Account</h2>
          <dl><div><dt>Type</dt><dd>{s.type}</dd></div>
            <div><dt>Login</dt><dd>{s.email}{s.mail.state === "sent" && <small>Email with a password link sent {when(s.mail.at)}</small>}</dd></div>
            <div><dt>{words.contact}</dt><dd>{s.contact_name || "–"}</dd></div>
            <div><dt>{words.phone}</dt><dd>{s.phone || "–"}</dd></div>
            <div><dt>Since</dt><dd>{day(s.since)}</dd></div>
          </dl>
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
              <td data-label="Result"><CallState state={j.status} since={j.talking_since} />{(j.detail || j.ended) && <small>{j.detail || j.ended}</small>}</td>
              <td data-label="Time">{when(j.at)}</td><td data-label="Length" className="n">{j.seconds ? length(j.seconds) : "–"}</td></tr>)}</tbody></table>
        )}
      </section>
      <section className="card"><div className="head"><h2>Wallet history</h2></div><WalletRows rows={s.entries.rows} admin /></section>
      <Pager page={s.entries.page} go={(n) => setParams(n > 1 ? { p: String(n) } : {})} />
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

type Change = { id: number; at: string; action: string; account: string; kind: string; credits: number; after: number; note: string; by: string; source: string; entry: number; mail: Mail };
/** What is left at Plivo. Sarvam has no way to ask, so there is a link. */
function FundsLine() {
  const { services, checking, check } = useContext(FundsContext);
  const { error, run } = useAction();
  const say = (s: Service) => ({
    ok: `${s.left} left`, low: `${s.left} left, low`, out: "no money left", key: "refused our login",
    unknown: "couldn't be checked", off: "not set up on the server",
  })[s.state];
  return (
    <div className="funds">
      <p>{services.map((s) => <span key={s.key}><b>{s.name}</b> <span className={["ok", "off"].includes(s.state) ? "" : "low"}>{say(s)}</span></span>)}
        {checking ? <span className="dim">Checking…</span> : services[0] && <span className="dim">Checked {when(services[0].at)}</span>}
        <span><b>Sarvam</b> <a href="https://indus.sarvam.ai/billing" target="_blank" rel="noopener noreferrer">see its credits on its website</a></span></p>
      <button disabled={checking} onClick={() => run(check)}>Check now</button>
      <Notice bad>{error}</Notice>
    </div>
  );
}

type OddLines = {
  rows: { id: number; said: string; better: string; fixed: boolean; at: string; agent: string; account: string; account_id: number | null }[];
  page: Page; open: number; fixed: number; agents: { key: string; label: string }[];
};

/** Lines the agents said that sounded unnatural, to help tune how they talk. */
export function OddLinesPage() {
  const f = useFilters();
  const { data, error, reload, stale } = useLoad<OddLines>(`/admin/odd-lines?${f.query}`, () => 30_000);
  const { busy, error: failed, run } = useAction();
  const [copied, setCopied] = useState("");
  if (!data) return <Loading error={error} retry={reload} />;
  const fixed = f.get("fixed") === "true";
  const filtered = !!(f.get("agent") || f.get("q"));
  const mark = (id: number) => run(async () => { setCopied(""); await api(`/admin/odd-lines/${id}`, "PATCH", { fixed: !fixed }); await reload(); });
  const copy = () => run(async () => {
    await navigator.clipboard.writeText(data.rows.map((l) => `${l.agent}: ${l.said} → ${l.better}`).join("\n"));
    setCopied(`${plural(data.rows.length, "line")} copied.`);
  });
  return (
    <>
      <div className="title"><h1>Speech</h1>{data.rows.length > 0 && <button disabled={busy} onClick={copy}>Copy this page</button>}</div>
      <p className="lede">After each call, the AI picks out lines the agent said that sound unnatural and suggests a better one. It can be wrong. Marking a line as fixed only moves it to Fixed. It doesn't change how the agent talks.</p>
      <Notice bad>{failed}</Notice><Notice>{copied}</Notice>
      <div className="filters">
        <div className="tabs" role="group" aria-label="Show">
          <button aria-pressed={!fixed} onClick={() => f.set({ fixed: "" })}>To fix ({num(data.open)})</button>
          <button aria-pressed={fixed} onClick={() => f.set({ fixed: "true" })}>Fixed ({num(data.fixed)})</button>
        </div>
        <select aria-label="Agent" value={f.get("agent")} onChange={(e) => f.set({ agent: e.target.value })}>
          <option value="">All agents</option>{data.agents.map((a) => <option key={a.key} value={a.key}>{a.label}</option>)}
        </select>
        <SearchBox label="Search lines or account" value={f.get("q")} onSearch={(q) => f.set({ q })} />
      </div>
      {!data.rows.length ? (
        filtered ? <Empty title="No lines match"><p>Try another word or agent.</p><button onClick={() => f.set({ agent: "", q: "" })}>Clear filters</button></Empty>
          : fixed ? <Empty title="Nothing marked as fixed yet" />
          : <Empty title="No odd lines"><p>Lines from new calls show up here about a minute after the call ends.</p></Empty>
      ) : (
        <table className={stale ? "stale" : ""}><thead><tr><th>The agent said</th><th>Sounds better</th><th>Agent</th><th>Call</th><th><span className="sr">Mark</span></th></tr></thead>
          <tbody>{data.rows.map((l) => <tr key={l.id}>
            <td data-label="The agent said" className="strong" lang="hi">{l.said}</td><td data-label="Sounds better" lang="hi">{l.better}</td>
            <td data-label="Agent">{l.agent || "–"}</td>
            <td data-label="Call">{l.account_id ? <Link to={`/accounts/${l.account_id}`}>{l.account}</Link> : "Admin test"}<small>{when(l.at)}</small></td>
            <td><button disabled={busy} onClick={() => mark(l.id)}>{fixed ? "Move back" : "Mark as fixed"}</button></td></tr>)}</tbody></table>
      )}
      <Pager page={data.page} go={(p) => f.set({ p: String(p) })} />
    </>
  );
}

type RechargeData = { accounts: { id: number; name: string; balance: number }[]; rows: Change[]; page: Page };
const WHAT: Record<string, string> = { topup: "Recharge", adjustment: "Correction", call: "Call", closed: "Account deleted" };
const blank = () => ({ form_id: crypto.randomUUID(), credits: "", note: "" });

/** Add credits to any account, and see every change ever made to a wallet. */
export function Recharge() {
  const f = useFilters();
  const { data, error, reload, stale } = useLoad<RechargeData>(`/admin/recharge?${f.query}`, (d) => (d.rows.some((c) => c.mail === "sending") ? 2_000 : 30_000));
  const [account, setAccount] = useState(f.get("account"));
  const [form, setForm] = useState(blank);
  const [said, setSaid] = useState("");
  const { check } = useContext(FundsContext);
  const { busy, error: failed, setError, run } = useAction();
  const { busy: mailing, error: mailError, run: runMail } = useAction();
  if (!data) return <Loading error={error} retry={reload} />;
  const chosen = data.accounts.find((a) => String(a.id) === account);
  const set = (part: Partial<typeof form>) => { setSaid(""); setForm({ ...form, ...part }); };
  const save = (action: "add" | "remove") => {
    setSaid("");
    if (action === "remove" && !form.note.trim()) return setError("Write a note saying why you're taking credits back.");
    void run(async () => {
      const { balance, mail } = await api<{ balance: number; mail: Mail | "off" }>(`/admin/accounts/${chosen!.id}/wallet`, "POST", { ...form, action, credits: Number(form.credits) });
      setForm(blank());
      const told = mail === "off" ? " They weren't emailed, because email isn't set up on the server." : mail ? " We're emailing them the amount and new balance." : "";
      const done = `${chosen!.name} now has ${plural(balance, "credit")}.${told}`;
      setSaid(done);
      // The credits are saved either way. Calls also need money at Plivo.
      if (action === "add") void check().then((found) => {
        const empty = found.filter((s) => s.state === "out" || s.state === "key").map((s) => s.name);
        if (empty.length) setSaid(`${done} But calls won't work until ${empty.join(" and ")} ${empty.length > 1 ? "are" : "is"} fixed. See the top of this page.`);
      }, () => {});
      if (f.p > 1) f.set({ p: "" }); else await reload(); // the new line is on the first page
    });
  };
  const sendAgain = (entry: number) => runMail(async () => { await api(`/admin/recharge/${entry}/email`, "POST"); await reload(); });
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
      <FundsLine />
      <section className="card"><div className="head"><h2>Every change</h2></div><Notice bad>{mailError}</Notice>
        <div className="filters pad">
          <select aria-label="Kind of change" value={f.get("what")} onChange={(e) => f.set({ what: e.target.value })}>
            <option value="">All changes</option><option value="topup">Recharges</option><option value="call">Calls</option><option value="adjustment">Corrections</option><option value="closed">Deleted accounts</option>
          </select>
          <SearchBox label="Search account, details or who did it" value={f.get("q")} onSearch={(q) => f.set({ q })} />
        </div>
        {!data.rows.length ? <p className="dim pad">{f.get("q") || f.get("what") ? "No changes match." : "Recharges and call deductions are listed here."}</p> : (
          <table className={stale ? "stale" : ""}><thead><tr><th>Date</th><th>Account</th><th>What</th><th>Details</th><th>By</th><th className="n">Credits</th><th className="n">Balance after</th></tr></thead>
            <tbody>{data.rows.map((c) => <tr key={c.id}>
              <td data-label="Date">{when(c.at)}</td><td data-label="Account" className="strong">{c.account}</td>
              <td data-label="What">{WHAT[c.kind] ?? c.kind}{(c.action === "UPDATE" || c.action === "DELETE") && <small>{c.action === "DELETE" ? "Entry deleted" : "Entry edited"}</small>}</td>
              <td data-label="Details">{c.kind === "closed" ? "–" : c.note || "–"}
                {c.mail === "sent" && <small>Email sent</small>}{c.mail === "sending" && <small>Sending email…</small>}
                {c.mail === "failed" && <small className="low">Email not sent. <button className="link" disabled={mailing} onClick={() => sendAgain(c.entry)}>Send again</button></small>}</td>
              <td data-label="By">{c.by === "call agent" ? "Automatic" : c.by || "–"}{c.source !== "dashboard" && <small>{c.source === "before the audit" ? "" : `Through ${c.source || "the database"}`}</small>}</td>
              <td data-label="Credits" className="n strong">{c.credits > 0 ? "+" : c.credits < 0 ? "−" : ""}{num(Math.abs(c.credits))}</td>
              <td data-label="Balance after" className="n">{num(c.after)}</td></tr>)}</tbody></table>
        )}
      </section>
      <Pager page={data.page} go={(p) => f.set({ p: String(p) })} />
    </>
  );
}
