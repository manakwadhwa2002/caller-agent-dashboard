import { useRef, useState } from "react";
import { api, useAction, useKind, type FollowUpInfo, type Lead } from "./api";
import { CallFrom, callHours, Confirm, plural } from "./ui";

type Sent = { sent: number; failed: number; unclear: number; skipped: number; problem: string };

/** Call, message or tick off one lead or many. */
export function FollowUp({ leads, info, onDone }: { leads: Lead[]; info: FollowUpInfo; onDone: (said: string) => Promise<void> }) {
  const kind = useKind();
  const [ask, setAsk] = useState<"call" | "whatsapp" | null>(null);
  const [agreed, setAgreed] = useState(false);
  const [number, setNumber] = useState(0);
  const [details, setDetails] = useState("");
  const form = useRef("");
  const { busy, error, setError, run } = useAction();

  const phones = (list: Lead[]) => new Set(list.map((l) => l.phone)).size;
  const people = (n: number) => plural(n, kind.person, kind.people);
  const callable = leads.filter((l) => l.can_call);
  const unsure = phones(callable.filter((l) => !l.agreed));
  const toCall = agreed ? phones(callable) : phones(callable.filter((l) => l.agreed));
  const reachable = leads.filter((l) => l.can_whatsapp);
  const noCall = !info.calling.on ? info.calling.off_because.replace(/\.$/, "") : info.calling.one_at_a_time && phones(callable) > 1 ? "Below 10 credits you can call one person at a time" : !callable.length ? "No number we may call" : "";
  const noMessage = !info.whatsapp ? "Sending from here needs a message template approved by WhatsApp" : !reachable.length ? "Nobody here agreed to WhatsApp" : "";
  const open = (what: "call" | "whatsapp") => { setAgreed(false); setError("");
    // Start with the agent they spoke to last
    setNumber((info.calling.numbers.find((n) => n.agent === leads[0].agent) ?? info.calling.numbers[0])?.id ?? 0);
    form.current = crypto.randomUUID(); setAsk(what); };
  const ids = (list: Lead[]) => list.map((l) => l.id);

  const yes = () => run(async () => {
    let said: string;
    if (ask === "call") {
      if (!toCall) throw new Error("Tick the box if they agreed to another call.");
      const { queued } = await api<{ queued: number }>("/leads/call", "POST", { leads: ids(callable), agreed, number });
      said = queued ? `${plural(queued, "call")} lined up.` : "They're already in line for a call.";
    } else {
      const r = await api<Sent>("/leads/whatsapp", "POST", { leads: ids(reachable), details, form_id: form.current });
      said = [`${plural(r.sent, "message")} sent.`, r.failed && `${r.failed} not sent.`, r.unclear && `${r.unclear} may have been sent.`, r.problem].filter(Boolean).join(" ");
    }
    setAsk(null);
    await onDone(said);
  });
  const done = () => run(async () => {
    const { changed } = await api<{ changed: number }>("/leads/done", "POST", { leads: ids(leads) });
    await onDone(`${plural(changed, "lead")} marked as followed up.`);
  });

  return (
    <div className="row follow-up">
      <button disabled={!!noCall} title={noCall} onClick={() => open("call")}>Call with agent</button>
      <button className="wa" disabled={!!noMessage} title={noMessage} onClick={() => open("whatsapp")}>Send WhatsApp</button>
      {leads.some((l) => !l.followed_up) && <button disabled={busy} onClick={done}>Mark followed up</button>}
      {(noCall || noMessage) && <small>{[noCall && `Calls: ${noCall}.`, noMessage && `WhatsApp: ${noMessage}.`].filter(Boolean).join(" ")}</small>}
      {!ask && error && <p className="notice bad" role="alert">{error}</p>}
      <Confirm open={ask === "call"} title={`Call ${people(phones(callable))} again?`} action="Start calling" busy={busy} error={error} onYes={yes} onNo={() => setAsk(null)}>
        <p>The agent knows what was said last time and carries on from there{info.calling.open_now ? ". Calls start now" : `. Calls run ${callHours(info.calling)}`}. Each minute uses {plural(info.calling.rate, "credit")}, and you have {info.balance}.</p>
        <CallFrom numbers={info.calling.numbers} value={number} onChange={setNumber} />
        {callable.length < leads.length && <p>{plural(leads.length - callable.length, "lead")} left out: no number, or they asked not to be called.</p>}
        {unsure > 0 && <label className="check"><input type="checkbox" checked={agreed} onChange={(e) => setAgreed(e.target.checked)} /><span>{unsure === 1 ? `1 ${kind.person} isn't` : `${people(unsure)} aren't`} marked as agreed. Tick this if they agreed to another call.</span></label>}
      </Confirm>
      <Confirm open={ask === "whatsapp"} title={`Message ${people(new Set(reachable.map((l) => l.phone || l.id)).size)}?`} action="Send" busy={busy} error={error} onYes={yes} onNo={() => setAsk(null)}>
        <p>They get a greeting with their name, your business name and the details you write here.</p>
        <label>Details<textarea rows={4} maxLength={500} value={details} placeholder="The date, the place, a payment link" onChange={(e) => setDetails(e.target.value)} /></label>
        {reachable.length < leads.length && <p>{plural(leads.length - reachable.length, "lead")} left out: they didn't agree to WhatsApp, or gave no number.</p>}
        {reachable.some((l) => l.messaged) && <p>Some of them already got a message.</p>}
      </Confirm>
    </div>
  );
}
