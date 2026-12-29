import { useRef, useState, type FormEvent } from "react";
import { api, download, useAction, type FullLead } from "./api";
import { Confirm, Notice } from "./ui";

/** The school's own growth plan: check the details, then download the PDF or send it. */
export function GrowthPlan({ lead, canSend, onChanged }: { lead: FullLead; canSend: boolean; onChanged: (next: FullLead) => void }) {
  const saved = { school: lead.plan?.school ?? "", admissions: String(lead.plan?.admissions || ""), fee: String(lead.plan?.fee || "") };
  const [form, setForm] = useState(saved);
  const [ask, setAsk] = useState(false);
  const formId = useRef("");
  const { busy, error, setError, run } = useAction();
  const changed = form.school.trim() !== saved.school || form.admissions !== saved.admissions || form.fee !== saved.fee;
  const complete = !!(saved.school && saved.admissions && saved.fee);
  const digits = (key: "admissions" | "fee", max: number) => ({
    required: true, inputMode: "numeric" as const, maxLength: max, value: form[key],
    onChange: (e: { target: { value: string } }) => setForm({ ...form, [key]: e.target.value.replace(/\D/g, "") }),
  });
  const save = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const next = await api<FullLead>(`/leads/${lead.id}/plan`, "POST", { school: form.school, admissions: Number(form.admissions), fee: Number(form.fee) });
      setForm({ school: next.plan!.school, admissions: String(next.plan!.admissions), fee: String(next.plan!.fee) });
      onChanged(next);
    });
  };
  const send = () => run(async () => {
    const next = await api<FullLead>(`/leads/${lead.id}/plan/send`, "POST", { form_id: formId.current });
    setAsk(false);
    onChanged(next);
  });
  const why = !lead.can_whatsapp ? "They haven't agreed to WhatsApp messages" : !canSend ? "Sending from here needs a message template approved by WhatsApp" : "";
  return (
    <>
      <div className="lead-head"><h3>Growth plan</h3><span>Check these before you share it</span></div>
      <form className="follow plan" onSubmit={save}>
        <label className="full">School name<input required maxLength={90} value={form.school} onChange={(e) => setForm({ ...form, school: e.target.value })} /></label>
        <label>Admissions a year<input {...digits("admissions", 5)} /></label>
        <label>Consultation fee (₹)<input {...digits("fee", 7)} /></label>
        {!ask && error && <div className="full"><Notice bad>{error}</Notice></div>}
        <div className="full row">
          {(changed || !complete) && <button className="primary" disabled={busy}>{busy ? "Saving…" : "Save plan"}</button>}
          <button type="button" disabled={busy || changed || !complete} onClick={() => run(() => download(`/leads/${lead.id}/plan.pdf`, `Admission_Growth_Plan_${saved.school.replace(/[^A-Za-z0-9]+/g, "_")}.pdf`))}>Download PDF</button>
          <button type="button" className="wa" title={why} disabled={busy || changed || !complete || !!why} onClick={() => { formId.current = crypto.randomUUID(); setError(""); setAsk(true); }}>Send on WhatsApp</button>
        </div>
      </form>
      <Confirm open={ask} title="Send this plan on WhatsApp?" action="Send plan" busy={busy} error={error} onYes={send} onNo={() => setAsk(false)}>
        <p>{lead.whatsapp} gets the PDF for {saved.school}, with {saved.admissions} admissions a year and a fee of ₹{Number(saved.fee).toLocaleString("en-IN")}.</p>
      </Confirm>
    </>
  );
}
