import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, useLoad, type Agent } from "./api";
import { length, Notice, num, plural } from "./ui";

const RATE = 16000;
type Call = { hangUp: () => void; mute: (on: boolean) => void; level: () => number };

/** Opens the microphone and the line to the agent. onEnd runs once, however the call ends. */
async function connect(url: string, token: string, mic: MediaStream, sound: AudioContext, onReady: () => void, onEnd: (problem?: string) => void): Promise<Call> {
  await sound.audioWorklet.addModule(`${import.meta.env.BASE_URL}mic.js`);
  const socket = new WebSocket(url);
  socket.binaryType = "arraybuffer";
  const source = sound.createMediaStreamSource(mic);
  const worklet = new AudioWorkletNode(sound, "mic", { numberOfOutputs: 0 });
  const meter = sound.createAnalyser();
  meter.connect(sound.destination);
  const loudness = new Uint8Array(64);
  let playing = new Set<AudioBufferSourceNode>();
  let until = 0;
  let ready = false;
  let ended = false;

  const finish = (problem?: string) => {
    if (ended) return;
    ended = true;
    mic.getTracks().forEach((t) => t.stop());
    socket.close();
    // Let the last words play out before the sound is closed.
    setTimeout(() => void sound.close().catch(() => {}), Math.max(0, until - sound.currentTime) * 1000);
    onEnd(problem);
  };
  worklet.port.onmessage = (e) => { if (ready && socket.readyState === WebSocket.OPEN) socket.send(e.data); };
  source.connect(worklet);
  socket.onopen = () => socket.send(JSON.stringify({ token }));
  socket.onmessage = ({ data }) => {
    if (typeof data === "string") {
      const said = JSON.parse(data) as { ready?: boolean; clear?: boolean; error?: string };
      if (said.error) finish(said.error);
      if (said.ready) { ready = true; onReady(); }
      if (said.clear) { playing.forEach((p) => p.stop()); playing = new Set(); until = 0; }
      return;
    }
    const samples = Float32Array.from(new Int16Array(data), (v) => v / 32768);
    if (!samples.length) return;
    const buffer = sound.createBuffer(1, samples.length, RATE);
    buffer.copyToChannel(samples, 0);
    const piece = sound.createBufferSource();
    piece.buffer = buffer;
    piece.connect(meter);
    piece.onended = () => playing.delete(piece);
    until = Math.max(until, sound.currentTime + 0.08); // a small cushion for uneven internet
    piece.start(until);
    until += buffer.duration;
    playing.add(piece);
  };
  socket.onclose = () => finish(ready ? undefined : "The agent isn't reachable right now. Try again in a minute.");
  return {
    hangUp: () => { until = 0; finish(); },
    mute: (on) => mic.getAudioTracks().forEach((t) => { t.enabled = !on; }),
    level: () => { meter.getByteTimeDomainData(loudness); return Math.max(...loudness.map((v) => Math.abs(v - 128))) / 128; },
  };
}

type Setup = { agents: Agent[]; balance?: number; blocked?: string; rate?: number; minutes?: number };

/** A call from the browser. An admin's call is a test of any agent, and charges nobody. */
export function Talk({ admin = false }: { admin?: boolean }) {
  const path = admin ? "/admin/talk" : "/talk";
  const { data, error, reload } = useLoad<Setup>(path);
  const [choice, setChoice] = useState("");
  const agent = data?.agents.find((a) => a.key === choice) ?? data?.agents[0];
  const [state, setState] = useState<"idle" | "starting" | "live" | "ended">("idle");
  const [problem, setProblem] = useState("");
  const [muted, setMuted] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [level, setLevel] = useState(0);
  const call = useRef<Call | null>(null);
  const here = useRef(true);
  useEffect(() => { here.current = true; return () => { here.current = false; call.current?.hangUp(); }; }, []);
  useEffect(() => {
    if (state !== "live") return;
    const began = Date.now();
    const timer = setInterval(() => { setSeconds(Math.round((Date.now() - began) / 1000)); setLevel(call.current?.level() ?? 0); }, 120);
    return () => clearInterval(timer);
  }, [state]);

  const start = async () => {
    setProblem(""); setSeconds(0); setMuted(false); setState("starting");
    const sound = new AudioContext(); // made on the click, or browsers keep it silent
    let mic: MediaStream | undefined;
    try {
      mic = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
      const { token, url } = await api<{ token: string; url: string }>(path, "POST", { agent: agent!.key });
      const opened = await connect(url, token, mic, sound, () => here.current && setState("live"), (why) => {
        call.current = null;
        if (!here.current) return;
        setProblem(why ?? "");
        setState(why ? "idle" : "ended");
        void reload();
      });
      call.current = opened;
      if (!here.current) opened.hangUp();
    } catch (e) {
      mic?.getTracks().forEach((t) => t.stop());
      void sound.close();
      const name = (e as Error).name;
      setProblem(name === "NotAllowedError" ? "Allow the microphone for this site, then try again." : name === "NotFoundError" ? "We couldn't find a microphone on this device." : (e as Error).message);
      setState("idle");
    }
  };
  const live = state === "live";
  return (
    <>
      <div className="title"><h1>{admin ? "Test an agent" : "Talk to your agent"}</h1></div>
      <section className="card talk">
        <svg viewBox="0 0 210 80" className={live ? "live" : ""} aria-hidden="true">
          {[0.35, 0.6, 0.85, 1, 0.85, 0.6, 0.35].map((share, i) => { const h = 8 + (live ? Math.min(1, level * 2.2) : 0.25) * share * 68; return <rect key={i} x={i * 30 + 8} y={40 - h / 2} width="14" height={h} rx="7" />; })}
        </svg>
        <p className="says" role="status">{state === "starting" ? "Connecting…" : live ? (muted ? "You're muted" : "The agent is listening") : state === "ended" ? "Call ended" : "Speak to the agent from this browser, with no phone call"}</p>
        {live && <p className="clock">{length(seconds)}</p>}
        {state === "ended" && (admin ? <p>If the agent said something odd, it shows up in <Link to="/odd-lines">Speech</Link> in about a minute.</p> : <p>If you spoke, it shows up in <Link to="/leads">Leads</Link> in about a minute.</p>)}
        {!live && state !== "starting" && data && data.agents.length > 1 && <label>Agent<select value={agent!.key} onChange={(e) => setChoice(e.target.value)}>{data.agents.map((a) => <option key={a.key} value={a.key}>{a.label}</option>)}</select></label>}
        {state === "idle" && data && <p>{agent ? "It talks just as it does on a phone call. Use headphones if you hear an echo." : "You don't have an agent to talk to yet. Your account manager can add one."}</p>}
        <Notice bad>{problem}</Notice>
        <div className="row">
          {live ? <>
            <button onClick={() => { call.current?.mute(!muted); setMuted(!muted); }}>{muted ? "Unmute" : "Mute"}</button>
            <button className="primary" onClick={() => call.current?.hangUp()}>End call</button>
          </> : <button className="primary" disabled={state === "starting" || !agent || !data || !!data.blocked} onClick={start}>{state === "ended" ? "Talk again" : "Start talking"}</button>}
        </div>
        {data && <p className="dim">{admin ? `No account is charged and no lead is saved. It uses your Sarvam credits, and stops after ${data.minutes} minutes.` : data.blocked || `Each minute uses ${plural(data.rate!, "credit")}. You have ${num(data.balance!)}.`}</p>}
        {!data && <Notice bad>{error}</Notice>}
      </section>
    </>
  );
}
