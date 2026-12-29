import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, download, useAction, useKind, useLoad, type Calling, type Contact } from "./api";
import { SearchBox, useFilters } from "./Client";
import { CALL_STATE, callHours, Confirm, Empty, Loading, Notice, num, Pager, plural, when, CallFrom } from "./ui";

type UploadRow = { id: number; at: string; filename: string; added: number; updated: number; skipped: number };
type Data = {
  rows: Contact[]; more: boolean; states: Record<string, number>; fresh: number; balance: number;
  calling: Calling; uploads: UploadRow[];
};
type UploadResult = { added: number; updated: number; skipped: { row: number; why: string }[] };
type Ask = "picked" | "everyone" | "agreed" | { undo: UploadRow } | { remove: Contact };

/** One contact by hand. `contact` is set when changing an existing one. */
function ContactForm({ contact, onSaved, onClose }: { contact?: Contact; onSaved: (said: string, close: boolean) => Promise<void>; onClose: () => void }) {
  const kind = useKind();
  const empty = { name: "", phone: "", notes: "", agreed: false, details: {} as Record<string, string> };
  const [form, setForm] = useState(contact ? { ...contact, details: { ...contact.details } } : empty);
  const { busy, error, run } = useAction();
  const dialog = useRef<HTMLDialogElement>(null);
  const phone = useRef<HTMLInputElement>(null);
  useEffect(() => { dialog.current?.showModal(); }, []);
  const save = (another: boolean) => run(async () => {
    const { name, notes, agreed, details } = form;
    if (contact) await api(`/contacts/${contact.id}`, "PATCH", { name, notes, agreed, details });
    else await api("/contacts", "POST", { phone: form.phone, name, notes, agreed, details });
    await onSaved(contact ? "Contact saved." : `${name.trim() || form.phone} added.`, !another);
    if (another) { setForm(empty); phone.current?.focus(); }
  });
  const submit = (e: FormEvent) => { e.preventDefault(); void save(false); };
  const title = contact ? "Change contact" : "Add a contact";
  return (
    <dialog ref={dialog} className="wide" onClose={onClose} aria-label={title}>
      <h2>{title}</h2>
      <form onSubmit={submit}>
        <div className="fields">
          <label className="full">Phone number{!contact && " (required)"}
            <input ref={phone} type="tel" autoComplete="off" required maxLength={20} disabled={!!contact} placeholder="98765 43210" value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} />
          </label>
          <label className="full">{kind.name_label}<input autoComplete="off" maxLength={80} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
          {kind.fields.map((f) => (
            <label key={f.key}>{f.label}<input autoComplete="off" maxLength={f.limit} value={form.details[f.key] ?? ""} onChange={(e) => setForm({ ...form, details: { ...form.details, [f.key]: e.target.value } })} /></label>
          ))}
          <label className="full">Notes<input autoComplete="off" maxLength={300} value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} /></label>
        </div>
        <label className="check"><input type="checkbox" checked={form.agreed} onChange={(e) => setForm({ ...form, agreed: e.target.checked })} /><span>They agreed to be called<small>We only call {kind.people} who agreed</small></span></label>
        <Notice bad>{error}</Notice>
        <div className="row end">
          <button type="button" onClick={() => dialog.current?.close()}>{contact ? "Go back" : "Close"}</button>
          {!contact && <button type="button" disabled={busy || !form.phone.trim()} onClick={() => save(true)}>Save and add another</button>}
          <button className="primary" disabled={busy}>{busy ? "Saving…" : "Save"}</button>
        </div>
      </form>
    </dialog>
  );
}

export function Contacts() {
  const kind = useKind();
  const [number, setNumber] = useState(0);
  const f = useFilters();
  const { data, error, reload, stale } = useLoad<Data>(`/contacts?${f.query}`, (d) => (d.states.queued || d.states.calling ? 5_000 : undefined));
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [ask, setAsk] = useState<Ask | null>(null);
  const [form, setForm] = useState<{ contact?: Contact } | null>(null);
  const [result, setResult] = useState<UploadResult | null>(null);
  const [said, setSaid] = useState("");
  const [over, setOver] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const upload = useAction();
  const act = useAction();
  useEffect(() => setPicked(new Set()), [f.query]);

  const sendFile = async (chosen?: File | null) => {
    if (!chosen) return;
    await upload.run(async () => {
      setResult(null);
      setSaid("");
      const body = new FormData();
      body.append("file", chosen);
      setResult(await api<UploadResult>("/contacts/upload", "POST", body));
      await reload();
    });
    if (file.current) file.current.value = "";
  };

  if (!data) return <Loading error={error} retry={reload} />;
  const people = (n: number) => plural(n, kind.person, kind.people);
  const busyCall = (c: Contact) => ["queued", "calling"].includes(c.call_state);
  const pickable = data.rows.filter((c) => !c.do_not_contact && !busyCall(c));
  const chosen = pickable.filter((c) => picked.has(c.id));
  const callable = chosen.filter((c) => c.agreed).length;
  const unsure = chosen.length - callable;
  const waiting = data.states.queued ?? 0;
  const live = data.states.calling ?? 0;
  const numbers = data.calling.numbers;
  const from = numbers.some((n) => n.id === number) ? number : numbers[0]?.id ?? 0;
  const all = Object.values(data.states).reduce((a, b) => a + b, 0);
  const blocked = data.calling.off_because;
  const single = data.calling.one_at_a_time; // credits are low
  const oneOnly = "Below 10 credits you can call one person at a time";
  const inLine = waiting + live > 0;

  const confirmed = () => act.run(async () => {
    if (ask === "picked" || ask === "everyone") {
      const { queued } = await api<{ queued: number }>("/calls/start", "POST", { ...(ask === "everyone" ? { everyone: true } : { contacts: [...picked] }), number: from });
      setSaid(queued ? `${plural(queued, "call")} lined up.` : "Nobody new to call.");
      setPicked(new Set());
    } else if (ask === "agreed") {
      const { changed } = await api<{ changed: number }>("/contacts/agreed", "POST", { contacts: [...picked] });
      setSaid(`${people(changed)} marked as agreed.`);
    } else if (ask && "undo" in ask) {
      const { removed } = await api<{ removed: number }>(`/uploads/${ask.undo.id}/undo`, "POST");
      setSaid(`${plural(removed, "contact")} removed.`);
      setResult(null);
    } else if (ask) {
      await api(`/contacts/${ask.remove.id}`, "DELETE");
      setSaid("Contact deleted.");
    }
    setAsk(null);
    await reload();
  });
  const [title, action] = !ask ? ["", ""]
    : ask === "picked" ? [`Call ${people(callable)}?`, "Start calling"]
    : ask === "everyone" ? [`Call ${people(data.fresh)}?`, "Start calling"]
    : ask === "agreed" ? [`Did ${unsure === 1 ? `this ${kind.person}` : `these ${people(unsure)}`} agree to be called?`, "Yes, they agreed"]
    : "undo" in ask ? ["Undo this upload?", "Undo upload"] : ["Delete this contact?", "Delete"];
  const toggle = (id: number, on: boolean) => {
    const next = new Set(picked);
    if (on) next.add(id); else next.delete(id);
    setPicked(next);
  };

  return (
    <>
      <div className="title"><h1>Contacts</h1><button className="primary" onClick={() => setForm({})}>Add a contact</button></div>
      <div className={`drop ${over ? "over" : ""}`} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); void sendFile(e.dataTransfer.files[0]); }}>
        <div><h2>Have a list? Upload it from Excel</h2><p>Fill in our template and drop it here. Only the phone number is required.</p></div>
        <div className="row">
          <button disabled={act.busy} onClick={() => act.run(() => download("/contacts/template", "contacts-template.xlsx"))}>Download template</button>
          <input ref={file} id="file" className="sr" type="file" accept=".xlsx" onChange={(e) => void sendFile(e.target.files?.[0])} />
          <label htmlFor="file" className="button light">{upload.busy ? "Reading…" : "Choose file"}</label>
        </div>
      </div>
      <Notice bad>{upload.error}</Notice>
      {result && (
        <div className="panel result" role="status">
          <h2>{people(result.added)} added{result.updated > 0 && `, ${num(result.updated)} updated`}{result.skipped.length > 0 && `, ${plural(result.skipped.length, "row")} skipped`}</h2>
          {result.skipped.length > 0 && <>
            <p>Fix these rows in your file and upload it again.</p>
            <ul>{result.skipped.slice(0, 50).map((s) => <li key={s.row}><b>Row {s.row}</b>{s.why}</li>)}</ul>
            {result.skipped.length > 50 && <p>And {num(result.skipped.length - 50)} more.</p>}
          </>}
        </div>
      )}
      <Notice bad>{!ask && act.error}</Notice>
      <Notice>{said}</Notice>
      {all > 0 && <>
        <div className="callbar">
          {waiting + live > 0 ? <>
            <p><b>{live ? `Calling ${num(live)} now` : "Waiting to call"}</b>{waiting > 0 && `, ${num(waiting)} in line`}{!data.calling.open_now && `. Calls run ${callHours(data.calling)}.`}</p>
            {waiting > 0 && <button disabled={act.busy} onClick={() => act.run(async () => { await api("/calls/cancel", "POST"); setSaid("The line is cleared."); await reload(); })}>Clear the line</button>}
          </> : <p>{blocked || <><b>{num(data.fresh)}</b> ready to call. Calls run {callHours(data.calling)}.{single && ` ${oneOnly}.`}</>}</p>}
          <div className="row">
            {unsure > 0 && <button onClick={() => setAsk("agreed")}>Mark as agreed ({unsure})</button>}
            <button title={single ? oneOnly : ""} disabled={!!blocked || !callable || (single && (callable > 1 || inLine))} onClick={() => setAsk("picked")}>Call selected{callable > 0 && ` (${callable})`}</button>
            <button className="light" title={single ? oneOnly : ""} disabled={!!blocked || !data.fresh || (single && (data.fresh > 1 || inLine))} onClick={() => setAsk("everyone")}>Call all new</button>
          </div>
        </div>
        <div className="filters">
          <select aria-label="Call status" value={f.get("state")} onChange={(e) => f.set({ state: e.target.value })}>
            <option value="">Everyone ({num(all)})</option>
            <option value="new">Not called ({num(data.states.new ?? 0)})</option>
            {["queued", "calling", "talked", "no_answer", "failed"].map((s) => <option key={s} value={s}>{CALL_STATE[s]} ({num(data.states[s] ?? 0)})</option>)}
          </select>
          <SearchBox label="Search contacts" value={f.get("q")} onSearch={(q) => f.set({ q })} />
        </div>
      </>}
      {!data.rows.length ? <Empty title={all ? "No contacts match" : "No contacts yet"}><p>{all ? "Try another filter." : "Add one by hand, or upload a list from Excel."}</p></Empty> : (
        <table className={stale ? "stale" : ""}>
          <thead><tr>
            <th className="tick"><input type="checkbox" aria-label="Select everyone on this page" disabled={!pickable.length} checked={pickable.length > 0 && chosen.length === pickable.length} onChange={(e) => setPicked(new Set(e.target.checked ? pickable.map((c) => c.id) : []))} /></th>
            <th>{kind.name_label}</th><th>Phone</th>{kind.fields.map((x) => <th key={x.key}>{x.label}</th>)}<th>Call</th><th><span className="sr">Change or delete</span></th>
          </tr></thead>
          <tbody>
            {data.rows.map((c) => (
              <tr key={c.id}>
                <td className="tick"><input type="checkbox" aria-label={`Select ${c.name || c.phone}`} disabled={!pickable.includes(c)} checked={picked.has(c.id)} onChange={(e) => toggle(c.id, e.target.checked)} /></td>
                <td data-label={kind.name_label} className="strong">{c.name || "–"}{c.notes && <small>{c.notes}</small>}</td>
                <td data-label="Phone" className="mono">{c.phone}</td>
                {kind.fields.map((x) => <td key={x.key} data-label={x.label}>{c.details[x.key] || "–"}</td>)}
                <td data-label="Call">{c.do_not_contact ? "Asked not to be called" : !c.agreed ? "Hasn't agreed yet" : <span className={c.call_state === "calling" ? "live" : ""}>{CALL_STATE[c.call_state]}</span>}{c.last_called_at && <small>{when(c.last_called_at)}</small>}</td>
                <td className="n"><span className="row-actions">
                  <button className="quiet" aria-label={`Change ${c.name || c.phone}`} onClick={() => setForm({ contact: c })}>Change</button>
                  <button className="quiet" disabled={c.do_not_contact || busyCall(c)} aria-label={`Delete ${c.name || c.phone}`} onClick={() => setAsk({ remove: c })}>Delete</button>
                </span></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <Pager p={f.p} more={data.more} go={(p) => f.set({ p: String(p) })} />
      {data.uploads.length > 0 && (
        <section className="uploads"><div className="head"><h2>Recent uploads</h2></div>
          <ul>{data.uploads.map((u) => <li key={u.id}><b>{u.filename}</b><span>{when(u.at)}</span><span>{num(u.added)} added, {num(u.updated)} updated, {num(u.skipped)} skipped</span><button className="quiet" onClick={() => setAsk({ undo: u })}>Undo</button></li>)}</ul>
        </section>
      )}
      {form && <ContactForm key={form.contact?.id ?? "new"} contact={form.contact} onClose={() => setForm(null)}
        onSaved={async (text, close) => { setSaid(text); if (close) setForm(null); await reload(); }} />}
      <Confirm open={!!ask} title={title} action={action} busy={act.busy} error={ask ? act.error : ""} onYes={confirmed} onNo={() => { setAsk(null); act.setError(""); }}>
        {(ask === "picked" || ask === "everyone") && <>
          <CallFrom numbers={numbers} value={from} onChange={setNumber} />
          <p>The agent will phone them one after another{data.calling.open_now ? ", starting now" : `, from ${callHours(data.calling)}`}. Each minute of talking uses {plural(data.calling.rate, "credit")}.</p>
          <p>You have {plural(data.balance, "credit")}. Below 10, calls go one at a time. Below 5, they stop.</p></>}
        {ask === "agreed" && <p>Only say yes if they asked for a call or agreed to one. Calling people who didn't agree can get the phone number blocked.</p>}
        {ask && typeof ask === "object" && "undo" in ask && <p>Contacts first added by {ask.undo.filename} are removed. Anyone already called or in line stays, and updated details aren't changed back.</p>}
        {ask && typeof ask === "object" && "remove" in ask && <p>{ask.remove.name || ask.remove.phone} is removed from your contacts. Past calls stay in Leads.</p>}
      </Confirm>
    </>
  );
}
