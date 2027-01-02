import { useEffect, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { download, useAction, useLoad, type Entry, type Lead, type Page, type FollowUpInfo, type Kind, type Status, useKind } from "./api";
import { CONCERN, Empty, Heat, INTENT, Loading, Notice, num, Pager, plural, STATUS, WalletRows, when, Score } from "./ui";
import { FollowUp } from "./FollowUp";
import { LeadPanel } from "./LeadPanel";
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
  useEffect(() => { if (!value) setText(""); }, [value]); // the filters were cleared
  useEffect(() => {
    if (text === value) return;
    const timer = setTimeout(() => onSearch(text), 350);
    return () => clearTimeout(timer);
  });
  return <input type="search" aria-label={label} placeholder={label} maxLength={80} value={text} onChange={(e) => setText(e.target.value)} />;
}

type Dash = { balance: number; counts: Record<Status, number>; recent: Lead[]; waiting: Lead[]; contacts: number; to_call: number; today?: Today };
/** Calls since midnight in India. total is the ones someone talked on, missed the ones nobody took. */
type Today = { total: number; missed: number; counts: Record<Status, number> };

export function Dashboard() {
  const { data, error, reload } = useLoad<Dash>("/dashboard", () => 30_000);
  if (!data) return <Loading error={error} retry={reload} />;
  const total = ORDER.reduce((sum, s) => sum + data.counts[s], 0);
  return (
    <>
      <div className="title"><h1>Overview</h1><div className="row"><Link className="button" to="/talk">Talk to your agent</Link><Link className="button primary" to="/contacts">Add contacts</Link></div></div>
      <ul className={data.today ? "tiles five" : "tiles"}>
        {data.today && <li className="today"><Link to="/leads">
          <span>Calls today</span><b>{num(data.today.total)}</b>
          <small>{data.today.missed ? `${num(data.today.missed)} more not picked up` : "Since midnight"}</small>
          <dl>{ORDER.filter((s) => s !== "needs_review" || data.today!.counts[s]).map((s) => <div key={s}><dt><Heat status={s} /></dt><dd>{num(data.today!.counts[s])}</dd></div>)}</dl>
        </Link></li>}
        <li className="hot"><Link to="/leads?status=hot"><span>Hot leads</span><b>{num(data.counts.hot)}</b><small>{data.waiting.length ? `${num(data.waiting.length)}${data.waiting.length === 6 ? " or more" : ""} to follow up` : "All followed up"}</small></Link></li>
        <li><Link to="/leads"><span>All leads</span><b>{num(total)}</b><small>{num(data.counts.warm)} warm, {num(data.counts.cold)} cold</small></Link></li>
        <li><Link to="/contacts?state=new"><span>Ready to call</span><b>{num(data.to_call)}</b><small>of {plural(data.contacts, "contact")}</small></Link></li>
        <li className="mint"><Link to="/wallet"><span>Credits left</span><b>{num(data.balance)}</b><small>{data.balance < 5 ? "Top up to call" : data.balance < 10 ? "Running low: one call at a time" : "1 credit is ₹1"}</small></Link></li>
      </ul>
      {total ? <section className="card"><div className="head"><h2>Recent calls</h2></div><Wave leads={data.recent} /></section> : (
        <Empty title="No calls yet">
          <p>{data.contacts ? `${plural(data.contacts, "contact")} added. Calls will show up here.` : "Start by adding the people you want to call."}</p>
          <Link className="button primary" to="/contacts">{data.contacts ? "Go to contacts" : "Add contacts"}</Link>
        </Empty>
      )}
      <div className="split">
        <section className="card">
          <div className="head"><h2>Follow up first</h2><Link to="/leads?status=hot">All hot leads</Link></div>
          {data.waiting.length ? (
            <ul className="people">
              {data.waiting.map((l) => (
                <li key={l.id}><Link to={`/leads/${l.id}`}>
                  <Score small score={l.score} status={l.status} /><b>{l.name || l.phone || "Unknown caller"}</b><time>{when(l.ended_at)}</time>
                  <p>{l.summary || INTENT[l.intent]}</p>
                </Link></li>
              ))}
            </ul>
          ) : <p className="dim pad">{total ? "Every hot lead has been followed up." : "Hot leads will be listed here."}</p>}
        </section>
        <section className="card">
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
        </section>
      </div>
    </>
  );
}

/** An account's own leads. An admin sees the same list and lead for any account, but can't change them. */
export function Leads({ admin = false }: { admin?: boolean }) {
  const mine = useKind();
  const { id, account } = useParams();
  const base = admin ? `/accounts/${account}/leads` : "/leads";
  const from = admin ? `/admin${base}` : base;
  const navigate = useNavigate();
  const f = useFilters();
  const { data, error, reload, stale } = useLoad<{ rows: Lead[]; page: Page; follow_up?: FollowUpInfo; account?: string; kind?: Kind }>(`${from}?${f.query}`);
  const kind = data?.kind ?? mine;
  const { busy, error: failed, run } = useAction();
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [said, setSaid] = useState("");
  useEffect(() => setPicked(new Set()), [f.query]);
  const chosen = data?.rows.filter((l) => picked.has(l.id)) ?? [];
  const toggle = (id: number, on: boolean) => {
    const next = new Set(picked);
    if (on) next.add(id); else next.delete(id);
    setPicked(next);
  };
  const filters = new URLSearchParams(f.query);
  filters.delete("p");
  const filtered = !!filters.toString();
  return (
    <>
      {admin && <p className="crumb"><Link to="/">Accounts</Link> / <Link to={`/accounts/${account}`}>{data?.account ?? "Account"}</Link></p>}
      <div className="title"><h1>Leads</h1>
        {!admin && <button className="primary" disabled={busy || !data?.rows.length} onClick={() => run(() => download(`/leads/download?${filters}`, `leads-${new Date().toLocaleDateString("en-CA")}.xlsx`))}>{busy ? "Preparing…" : "Download Excel"}</button>}
      </div>
      <Notice bad>{failed}</Notice><Notice>{said}</Notice>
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
        <Empty title={filtered ? "No leads match" : "No leads yet"}><p>{filtered ? "Try another status or period." : "Everyone we talk to shows up here, with all their calls."}</p></Empty>
      ) : (
        <>
        {!admin && chosen.length < data.rows.length && <button className="phone-only" onClick={() => setPicked(new Set(data.rows.map((l) => l.id)))}>Select all on this page</button>}
        {chosen.length > 0 && data.follow_up && <div className="callbar picked"><p><b>{plural(chosen.length, "lead")} selected</b></p>
          <FollowUp leads={chosen} info={data.follow_up} onDone={async (text) => { setSaid(text); setPicked(new Set()); await reload(); }} /></div>}
        <table className={stale ? "stale" : ""}>
          <thead><tr>{!admin && <th className="tick"><input type="checkbox" aria-label="Select every lead on this page" checked={chosen.length === data.rows.length} onChange={(e) => setPicked(new Set(e.target.checked ? data.rows.map((l) => l.id) : []))} /></th>}<th>Score</th><th>Status</th><th>{kind.name_label}</th><th>What they want</th><th>What they said</th><th>Last call</th><th className="n">Calls</th></tr></thead>
          <tbody>
            {data.rows.map((l) => (
              <tr key={l.id}>
                {!admin && <td className="tick"><input type="checkbox" aria-label={`Select ${l.name || l.phone || "unknown caller"}`} checked={picked.has(l.id)} onChange={(e) => toggle(l.id, e.target.checked)} /></td>}
                <td data-label="Score"><Score small score={l.score} status={l.status} /></td>
                <td data-label="Status"><Heat status={l.status} />{l.followed_up && <small className="done">Followed up</small>}{l.messaged && <small className="done">WhatsApp sent</small>}</td>
                <td data-label={kind.name_label}><Link className="strong stretch" to={`${base}/${l.id}?${f.query}`}>{l.name || l.phone || "Unknown caller"}</Link>{kind.fields[0] && l.details[kind.fields[0].key] && <small>{l.details[kind.fields[0].key]}</small>}</td>
                <td data-label="What they want">{INTENT[l.intent] ?? "Not clear"}<small>{CONCERN[l.concern]}</small></td>
                <td data-label="What they said" className="wide">{l.summary || (l.intent === "hung_up" ? "They hung up before talking" : "–")}</td>
                <td data-label="Last call">{when(l.last_call ?? l.ended_at)}</td>
                <td data-label="Calls" className="n">{num(l.calls ?? 1)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        </>
      )}
      {data && <Pager page={data.page} go={(p) => f.set({ p: String(p) })} />}
      {id && <LeadPanel path={`${from}/${id}`} open={(call) => navigate(`${base}/${call}?${f.query}`, { replace: true })} readOnly={admin} info={data?.follow_up} onClose={() => navigate(`${base}?${f.query}`)} onChanged={reload} />}
    </>
  );
}

export function Wallet() {
  const f = useFilters();
  const { data, error, reload } = useLoad<{ rows: Entry[]; page: Page; balance: number; used: number; rate: number; browser_rate: number }>(`/wallet?${f.query}`);
  if (!data) return <Loading error={error} retry={reload} />;
  return (
    <>
      <div className="title"><h1>Wallet</h1></div>
      <div className="card mint balance"><span>Credits left</span><b>{num(data.balance)}</b><small>1 credit is ₹1. Phone calls use {num(data.rate)} a minute and browser calls {num(data.browser_rate)}, and a started minute counts in full. {num(data.used)} used this month.</small></div>
      <section className="card"><div className="head"><h2>History</h2></div><WalletRows rows={data.rows} /></section>
      <Pager page={data.page} go={(p) => f.set({ p: String(p) })} />
    </>
  );
}

