import { useEffect, useState, type FormEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, download, useAction, useLoad, type Entry, type FullLead, type Lead, type Plan, type Status, useKind } from "./api";
import { CONCERN, Empty, Heat, INTENT, length, Loading, Notice, num, Pager, plural, rupees, STATUS, WalletRows, when } from "./ui";
import { Wave } from "./Wave";

const ORDER: Status[] = ["hot", "warm", "cold", "needs_review"];

/** Filters live in the address, so Back and refresh keep them. */
export function useFilters() {
  const [params, setParams] = useSearchParams();
  const set = (changes: Record<string, string>) => {
    const next = new URLSearchParams(params);
    if (!("p" in changes)) next.delete("p");
    for (const [key, value] of Object.entries(changes)) value ? next.set(key, value) : next.delete(key);
    setParams(next, { replace: true });
  };
  return { get: (key: string) => params.get(key) ?? "", p: Number(params.get("p")) || 1, query: params.toString(), set };
}

export function SearchBox({ value, onSearch, label }: { value: string; onSearch: (q: string) => void; label: string }) {
  const [text, setText] = useState(value);
  useEffect(() => {
    if (text === value) return;
    const timer = setTimeout(() => onSearch(text), 350);
    return () => clearTimeout(timer);
  });
  return <input type="search" aria-label={label} placeholder={label} maxLength={80} value={text} onChange={(e) => setText(e.target.value)} />;
}

type Dash = { balance: number; counts: Record<Status, number>; recent: Lead[]; waiting: Lead[]; contacts: number; to_call: number };

export function Dashboard() {
  const { data, error, reload } = useLoad<Dash>("/dashboard", () => 30_000);
  if (!data) return <Loading error={error} retry={reload} />;
  const total = ORDER.reduce((sum, s) => sum + data.counts[s], 0);
  return (
    <>
      <header className="hero">
        <div>
          <p className="big">{num(data.counts.hot)}</p>
          <h1>{data.counts.hot === 1 ? "hot lead" : "hot leads"}<small>from {plural(total, "call")}</small></h1>
        </div>
        <Link to="/wallet" className="credit">
          <span>Credits left</span>
          <b className={data.balance <= 0 ? "low" : ""}>{num(data.balance)}</b>
          <span>{data.balance <= 0 ? "Top up to keep calling" : `About ${plural(Math.floor(data.balance), "minute")} of calls`}</span>
        </Link>
      </header>
      {total ? <Wave leads={data.recent} /> : (
        <Empty title="No calls yet">
          <p>{data.contacts ? `${plural(data.contacts, "contact")} added. Calls will show up here.` : "Start by adding the people you want to call."}</p>
          <Link className="button primary" to="/contacts">{data.contacts ? "Go to contacts" : "Add contacts"}</Link>
        </Empty>
      )}
      <div className="split">
        <section>
          <div className="head"><h2>Follow up first</h2><Link to="/leads?status=hot">All hot leads</Link></div>
          {data.waiting.length ? (
            <ul className="people">
              {data.waiting.map((l) => (
                <li key={l.id}><Link to={`/leads/${l.id}`}>
                  <b>{l.name || l.phone || "Unknown caller"}</b><time>{when(l.ended_at)}</time>
                  <p>{l.summary || INTENT[l.intent]}</p>
                </Link></li>
              ))}
            </ul>
          ) : <p className="dim pad">{total ? "Every hot lead has been followed up." : "Hot leads will be listed here."}</p>}
        </section>
        <section>
          <div className="head"><h2>All leads</h2><Link to="/leads">Open</Link></div>
          <ul className="counts">
            {ORDER.filter((s) => s !== "needs_review" || data.counts[s]).map((s) => (
              <li key={s}><Link to={`/leads?status=${s}`}>
                <Heat status={s} />
                <svg className="meter" viewBox="0 0 100 4" preserveAspectRatio="none" aria-hidden="true"><rect width="100" height="4" className="track" /><rect width={total ? (100 * data.counts[s]) / total : 0} height="4" className={`bar ${s}`} /></svg>
                <b>{num(data.counts[s])}</b>
              </Link></li>
            ))}
          </ul>
          <Link to="/contacts?state=new" className="next"><b>{num(data.to_call)}</b> ready to call</Link>
        </section>
      </div>
    </>
  );
}

export function Leads() {
  const kind = useKind();
  const f = useFilters();
  const { data, error, reload, stale } = useLoad<{ rows: Lead[]; more: boolean }>(`/leads?${f.query}`);
  const { busy, error: failed, run } = useAction();
  const filters = new URLSearchParams(f.query);
  filters.delete("p");
  const filtered = !!filters.toString();
  return (
    <>
      <div className="title"><h1>Leads</h1>
        <button className="primary" disabled={busy || !data?.rows.length} onClick={() => run(() => download(`/leads/download?${filters}`, `leads-${new Date().toLocaleDateString("en-CA")}.xlsx`))}>{busy ? "Preparing…" : "Download Excel"}</button>
      </div>
      <Notice bad>{failed}</Notice>
      <div className="filters">
        <div className="tabs" role="group" aria-label="Status">
          <button aria-pressed={!f.get("status")} onClick={() => f.set({ status: "" })}>All</button>
          {ORDER.map((s) => <button key={s} aria-pressed={f.get("status") === s} onClick={() => f.set({ status: s })}>{STATUS[s]}</button>)}
        </div>
        <select aria-label="Period" value={f.get("days")} onChange={(e) => f.set({ days: e.target.value })}>
          <option value="">Any time</option><option value="7">Last 7 days</option><option value="30">Last 30 days</option><option value="90">Last 90 days</option>
        </select>
        <SearchBox label="Search name, number or summary" value={f.get("q")} onSearch={(q) => f.set({ q })} />
      </div>
      {!data ? <Loading error={error} retry={reload} /> : !data.rows.length ? (
        <Empty title={filtered ? "No leads match" : "No leads yet"}><p>{filtered ? "Try another status or period." : "Each finished call becomes a lead here."}</p></Empty>
      ) : (
        <table className={stale ? "stale" : ""}>
          <thead><tr><th>Status</th><th>{kind.name_label}</th><th>What they want</th><th>What they said</th><th>Called</th><th className="n">Length</th></tr></thead>
          <tbody>
            {data.rows.map((l) => (
              <tr key={l.id}>
                <td data-label="Status"><Heat status={l.status} />{l.followed_up && <small className="done">Followed up</small>}</td>
                <td data-label={kind.name_label}><Link className="strong stretch" to={`/leads/${l.id}`}>{l.name || l.phone || "Unknown caller"}</Link>{kind.fields[0] && l.details[kind.fields[0].key] && <small>{l.details[kind.fields[0].key]}</small>}</td>
                <td data-label="What they want">{INTENT[l.intent] ?? "Not clear"}<small>{CONCERN[l.concern]}</small></td>
                <td data-label="What they said" className="wide">{l.summary || "–"}</td>
                <td data-label="Called">{when(l.ended_at)}</td>
                <td data-label="Length" className="n">{l.seconds ? length(l.seconds) : "–"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {data && <Pager p={f.p} more={data.more} go={(p) => f.set({ p: String(p) })} />}
    </>
  );
}

export function LeadPage() {
  const { id } = useParams();
  const { data, error, reload } = useLoad<FullLead>(`/leads/${id}`);
  if (!data) return <Loading error={error} retry={reload} />;
  return <LeadView key={data.id} first={data} />;
}

function LeadView({ first }: { first: FullLead }) {
  const kind = useKind();
  const [lead, setLead] = useState(first);
  const [form, setForm] = useState({ status: lead.status, note: lead.note, followed_up: lead.followed_up });
  const { busy, error, run } = useAction();
  const changed = form.status !== lead.status || form.note.trim() !== lead.note || form.followed_up !== lead.followed_up;
  const save = (e: FormEvent) => { e.preventDefault(); void run(async () => setLead(await api<FullLead>(`/leads/${lead.id}`, "PATCH", form))); };
  const facts: [string, string][] = [
    ...kind.fields.map((f): [string, string] => [f.label, lead.details[f.key] || "Not known"]),
    ["Main concern", CONCERN[lead.concern] ?? "Not clear"],
    ["WhatsApp", lead.whatsapp ? `Agreed: ${lead.whatsapp}` : "Didn't agree to messages"],
    ["Call", `${when(lead.ended_at)}${lead.seconds ? `, ${length(lead.seconds)} min` : ""}, ${plural(lead.credits, "credit")}`],
    ["Agent's score", `${lead.score} of 100 (${STATUS[lead.agent_status]})`],
  ];
  if (lead.contact_notes) facts.push(["Your contact note", lead.contact_notes]);
  return (
    <>
      <p className="crumb"><Link to="/leads">Leads</Link></p>
      <div className="title"><h1>{lead.name || lead.phone || "Unknown caller"}</h1>
        {lead.do_not_contact ? <span className="tag">Asked not to be called</span> : lead.phone && <a className="button primary" href={`tel:${lead.phone}`}>Call {lead.phone}</a>}
      </div>
      <p className="lede"><Heat status={lead.status} /><span>{INTENT[lead.intent] ?? "Not clear"}</span></p>
      {lead.summary && <p className="summary">{lead.summary}</p>}
      <div className="split wide-left">
        <section>
          <div className="head"><h2>Conversation</h2></div>
          <ol className="talk">
            {lead.transcript.map((line, i) => <li key={i} className={line.speaker}><span>{line.speaker === "caller" ? kind.person : "Agent"}</span><p>{line.text}</p></li>)}
          </ol>
        </section>
        <aside>
          <form onSubmit={save} className="panel">
            <fieldset><legend>Status</legend><div className="tabs">
              {ORDER.map((s) => <button type="button" key={s} aria-pressed={form.status === s} onClick={() => setForm({ ...form, status: s })}>{STATUS[s]}</button>)}
            </div></fieldset>
            <label className="check"><input type="checkbox" checked={form.followed_up} onChange={(e) => setForm({ ...form, followed_up: e.target.checked })} />Followed up</label>
            <label>Your note<textarea rows={4} maxLength={1000} value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} /></label>
            <Notice bad>{error}</Notice>
            <button className="primary" disabled={busy || !changed}>{busy ? "Saving…" : changed ? "Save" : "Saved"}</button>
          </form>
          <dl>{facts.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
        </aside>
      </div>
    </>
  );
}

export function Wallet() {
  const f = useFilters();
  const { data, error, reload } = useLoad<{ rows: Entry[]; more: boolean; balance: number; plans: Plan[] }>(`/wallet?${f.query}`);
  if (!data) return <Loading error={error} retry={reload} />;
  return (
    <>
      <header className="hero"><div><p className="big">{num(data.balance)}</p><h1>credits left<small>1 credit is 1 minute of talking, counted in half minutes</small></h1></div></header>
      {data.plans.length > 0 && <section><div className="head"><h2>Plans</h2><span className="dim">Contact us to top up</span></div>
        <ul className="plans">{data.plans.map((p) => <li key={p.id}><h3>{p.name}</h3><b>{rupees(p.rupees)}</b><span>{plural(p.credits, "credit")}</span></li>)}</ul></section>}
      <section><div className="head"><h2>History</h2></div><WalletRows rows={data.rows} /></section>
      <Pager p={f.p} more={data.more} go={(p) => f.set({ p: String(p) })} />
    </>
  );
}

