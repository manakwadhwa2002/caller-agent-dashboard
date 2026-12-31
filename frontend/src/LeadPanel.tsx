import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, useAction, useLoad, type FollowUpInfo, type FullLead, type Status } from "./api";
import { FollowUp } from "./FollowUp";
import { GrowthPlan } from "./GrowthPlan";
import { CONCERN, Heat, INTENT, length, Loading, Notice, plural, Score, STATUS, when } from "./ui";

const SENT: Record<string, string> = { sent: "sent", failed: "not sent", unclear: "may have been sent", sending: "being sent" };

/** One lead, sliding in over the list. */
export function LeadPanel({ path, open, readOnly, info, onClose, onChanged }: { path: string; open: (call: number) => void; readOnly: boolean; info?: FollowUpInfo; onClose: () => void; onChanged: () => void }) {
  const { data, error, stale, reload } = useLoad<FullLead>(path);
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => { dialog.current?.showModal(); }, []);
  const close = () => dialog.current?.close();
  return (
    <dialog ref={dialog} className="drawer" aria-label="Lead" onClose={onClose} onClick={(e) => e.target === e.currentTarget && close()}>
      <div className={stale ? "drawer-in stale" : "drawer-in"}>{data ? <Lead key={data.id} first={data} open={open} readOnly={readOnly} info={info} close={close} onChanged={onChanged} />
        : <><div className="row end"><button className="icon" aria-label="Close" onClick={close}>✕</button></div><Loading error={error} retry={reload} /></>}</div>
    </dialog>
  );
}

function Lead({ first, open, readOnly, info, close, onChanged }: { first: FullLead; open: (call: number) => void; readOnly: boolean; info?: FollowUpInfo; close: () => void; onChanged: () => void }) {
  const [lead, setLead] = useState(first);
  const { kind } = lead; // the agent that took this call
  const [form, setForm] = useState({ status: lead.status, note: lead.note, followed_up: lead.followed_up, intent: lead.intent, concern: lead.concern });
  const [filter, setFilter] = useState("");
  const [copied, setCopied] = useState(false);
  const [said, setSaid] = useState("");
  const { busy, error, run } = useAction();
  const title = lead.name || lead.phone || "Unknown caller";

  const save = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const { status, note, followed_up } = form;
      setLead(await api<FullLead>(`/leads/${lead.id}`, "PATCH", { status, note, followed_up }));
      onChanged();
    });
  };
  const rescore = () => run(async () => {
    const next = await api<FullLead>(`/leads/${lead.id}/rescore`, "POST", { intent: form.intent, concern: form.concern });
    setLead(next);
    setForm({ ...form, status: next.status });
    onChanged();
  });
  const copy = () => navigator.clipboard.writeText(
    [title, lead.name && lead.phone, `${STATUS[lead.status]} lead, score ${lead.score}`, lead.summary, `Next step: ${lead.next_step.title}`].filter(Boolean).join("\n"),
  ).then(() => { setCopied(true); setTimeout(() => setCopied(false), 2000); }, () => {});

  const fields = ([
    [kind.name_label, lead.name],
    ...kind.fields.map((f) => [f.label, lead.details[f.key]]),
    ["What they want", lead.intent && INTENT[lead.intent]],
    ["Main concern", lead.concern && lead.concern !== "other" && CONCERN[lead.concern]],
    ["WhatsApp", lead.whatsapp && `Agreed: ${lead.whatsapp}`],
    ["Contact note", lead.contact_notes],
    ["Growth plan for", readOnly && lead.plan?.school],
  ] as [string, string | false | undefined][]).filter(([, value]) => value);
  const lines = lead.transcript.filter((l) => l.text.toLowerCase().includes(filter.trim().toLowerCase()));
  const changed = form.status !== lead.status || form.note.trim() !== lead.note || form.followed_up !== lead.followed_up;

  return (
    <>
      <header className="lead-top">
        <Score score={lead.score} status={lead.status} />
        <div className="lead-who">
          <h2>{title}</h2><span className="strong">{lead.channel}</span><Heat status={lead.status} />
          <p>{[lead.name && lead.phone, when(lead.ended_at), lead.seconds && `${length(lead.seconds)} min`, lead.credits && plural(lead.credits, "credit"), lead.ended].filter(Boolean).join(" · ")}</p>
        </div>
        <div className="lead-do">
          <button onClick={copy}>{copied ? "Copied" : "Copy"}</button>
          {readOnly ? null : lead.can_whatsapp
            ? <a className="button wa" target="_blank" rel="noreferrer" title="Opens your own WhatsApp" href={`https://wa.me/${lead.whatsapp.replace(/\D/g, "")}`}>WhatsApp ↗</a>
            : <button disabled title={lead.do_not_contact ? "They asked not to be contacted" : "No WhatsApp number they agreed to"}>WhatsApp</button>}
          {!readOnly && <button disabled={busy} onClick={rescore}>Re-score</button>}
          <button className="icon" aria-label="Close" onClick={close}>✕</button>
        </div>
      </header>
      <Notice bad>{error}</Notice><Notice>{said}</Notice>

      {lead.history.length > 1 && <section>
        <div className="lead-head"><h3>{plural(lead.history.length, "call")} with this person</h3><span>Choose one to see its conversation</span></div>
        <ul className="calls">{lead.history.map((c) => (
          <li key={c.id}><button aria-pressed={c.id === lead.id} onClick={() => c.id !== lead.id && open(c.id)}>
            <b>{when(c.ended_at)}</b><span>{c.seconds ? `${length(c.seconds)} min` : "–"}</span><Heat status={c.status} /><small>{INTENT[c.intent]}</small>
            {c.ended && <em>{c.ended}</em>}
          </button></li>
        ))}</ul>
      </section>}

      <div className="lead-main">
        <section className="tan">
          <h3 className="label">AI summary and score</h3>
          <p className="says">{lead.summary || (lead.intent === "hung_up" ? "They hung up before talking." : "There's no summary for this call. Read the conversation below.")}</p>
          <p>{lead.rationale}</p>
          {lead.status !== lead.agent_status && <p>The agent first marked this {STATUS[lead.agent_status].toLowerCase()}.</p>}
        </section>
        <section className="mint">
          <h3 className="label">Recommended next step</h3>
          <p className="says">{lead.do_not_contact ? "Don't contact them again" : lead.next_step.title}</p>
          <p>{lead.do_not_contact ? "We won't call this number again." : lead.next_step.how}</p>
          {info && <FollowUp leads={[lead]} info={info} onDone={async (text) => { setSaid(text); setLead(await api<FullLead>(`/leads/${lead.id}`)); onChanged(); }} />}
        </section>
      </div>
      {kind.makes_plan && !readOnly && <GrowthPlan lead={lead} canSend={!!info?.plans} onChanged={(next) => { setLead(next); onChanged(); }} />}
      {lead.messages.length > 0 && <ul className="sent">{lead.messages.map((m) => <li key={m.id}><b>{m.kind === "plan" ? "Growth plan" : "WhatsApp message"} {SENT[m.status] ?? m.status}</b><time>{when(m.at)}</time>{m.detail && <small>{m.detail}</small>}</li>)}</ul>}

      <div className="lead-head"><h3>Details from the call</h3><span>{plural(fields.length, "detail")} captured</span></div>
      {fields.length ? <dl className="facts">{fields.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>
        : <p className="dim">They hung up before sharing any details.</p>}

      <div className="lead-head"><h3>Conversation ({plural(lead.transcript.length, "turn")})</h3>
        <input type="search" aria-label="Filter the conversation" placeholder="Filter conversation" value={filter} onChange={(e) => setFilter(e.target.value)} /></div>
      <ol className="chat" tabIndex={0} aria-label="Conversation">
        {lines.map((l, i) => <li key={i} className={l.speaker}><span>{l.speaker === "caller" ? kind.person : "Voice agent"}</span><p>{l.text}</p></li>)}
        {!lines.length && <li className="none">{lead.transcript.length ? `Nothing matches “${filter}”.` : "Nothing was said on this call."}</li>}
        {!filter.trim() && lead.ended && <li className="over">{lead.ended}{lead.seconds > 0 && ` · ${length(lead.seconds)} min`}</li>}
      </ol>

      {readOnly ? <>
        <div className="lead-head"><h3>Their follow-up</h3><span>Only the account can change this</span></div>
        <dl className="facts"><div><dt>Status</dt><dd>{STATUS[lead.status]}</dd></div><div><dt>Followed up</dt><dd>{lead.followed_up ? "Yes" : "Not yet"}</dd></div><div><dt>Their note</dt><dd>{lead.note || "–"}</dd></div></dl>
      </> : <>
      <div className="lead-head"><h3>Your follow-up</h3></div>
      <form className="follow" onSubmit={save}>
        <label>What they want<select value={form.intent} onChange={(e) => setForm({ ...form, intent: e.target.value })}>{Object.entries(INTENT).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        <label>Main concern<select value={form.concern} onChange={(e) => setForm({ ...form, concern: e.target.value })}>{[...new Set([...kind.concerns, form.concern])].map((k) => <option key={k} value={k}>{CONCERN[k]}</option>)}</select></label>
        <p className="dim full">If the agent got these wrong, correct them and press Re-score.</p>
        <label>Status<select value={form.status} onChange={(e) => setForm({ ...form, status: e.target.value as Status })}>{Object.entries(STATUS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        <label className="check"><input type="checkbox" checked={form.followed_up} onChange={(e) => setForm({ ...form, followed_up: e.target.checked })} />Followed up</label>
        <label className="full">Your note<textarea rows={3} maxLength={1000} value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} /></label>
        <div className="full"><button className="primary" disabled={busy || !changed}>{busy ? "Saving…" : changed ? "Save" : "Saved"}</button></div>
      </form></>}
    </>
  );
}
