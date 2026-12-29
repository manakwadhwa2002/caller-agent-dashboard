import { useState } from "react";
import { useNavigate } from "react-router-dom";
import type { Lead } from "./api";
import { Heat, length, when } from "./ui";

/** Each call is one bar of a voice waveform: taller = longer, brighter = hotter. */
export function Wave({ leads }: { leads: Lead[] }) {
  const [at, setAt] = useState<number | null>(null);
  const navigate = useNavigate();
  const calls = [...leads].reverse();
  const longest = Math.max(1, ...calls.map((l) => l.seconds));
  const step = 1000 / Math.max(calls.length, 1);
  const width = Math.min(step * 0.42, 18);
  const seen = at === null ? null : calls[at];
  return (
    <div className="wave" onMouseLeave={() => setAt(null)}>
      <svg viewBox="0 0 1000 180" preserveAspectRatio="none" role="img" aria-label={`Your last ${calls.length} calls. The Leads page lists them all.`}>
        <line x1="0" x2="1000" y1="90" y2="90" className="axis" vectorEffect="non-scaling-stroke" />
        {calls.map((l, i) => {
          const h = Math.max(6, (l.seconds / longest) * 168);
          return (
            <g key={l.id} className={at === i ? "on" : ""} onMouseEnter={() => setAt(i)} onClick={() => navigate(`/leads/${l.id}`)}>
              <rect className="hit" x={i * step} y="0" width={step} height="180" />
              <rect className={`bar ${l.status}`} x={(i + 0.5) * step - width / 2} y={90 - h / 2} width={width} height={h} />
            </g>
          );
        })}
      </svg>
      <div className="wave-foot">
        {seen ? (
          <p className="readout"><Heat status={seen.status} /><b>{seen.name || seen.phone || "Unknown caller"}</b><span>{length(seen.seconds)} min</span><span>{when(seen.ended_at)}</span></p>
        ) : (
          <>
            <p className="legend"><Heat status="hot" /><Heat status="warm" /><Heat status="cold" />{calls.some((l) => l.status === "needs_review") && <Heat status="needs_review" />}</p>
            <p className="dim">Taller means a longer call. Newest on the right.</p>
          </>
        )}
      </div>
    </div>
  );
}
