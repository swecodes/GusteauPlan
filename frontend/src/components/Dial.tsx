import { useState } from "react";
import "./Dial.css";

export const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
export const SLOTS = ["breakfast", "lunch", "dinner"];

/** A meal on the dial. Key is `${day}-${slot}`, day 0 = Monday, slot 0 = breakfast. */
export type Cells = Record<string, string>;

export type TrackStatus = "waiting" | "active" | "done" | "failed" | "needs-you";
export interface TrackStep {
  key: string;
  label: string;
  status: TrackStatus;
}

const RINGS: [number, number][] = [
  [48, 88],
  [88, 128],
  [128, 172],
];
const TRACK: [number, number] = [181, 191];

const point = (r: number, deg: number) => {
  const a = (deg * Math.PI) / 180;
  return `${(r * Math.sin(a)).toFixed(2)} ${(-r * Math.cos(a)).toFixed(2)}`;
};

/** Ring segment between two radii and two angles (0 = top, clockwise). */
function sector(r1: number, r2: number, a1: number, a2: number) {
  const large = a2 - a1 > 180 ? 1 : 0;
  return `M${point(r2, a1)} A${r2} ${r2} 0 ${large} 1 ${point(r2, a2)} L${point(r1, a2)} A${r1} ${r1} 0 ${large} 0 ${point(r1, a1)}Z`;
}

const WEDGE = 360 / 7;

export default function Dial({
  cells,
  track = [],
  center,
  caption,
  animate = false,
}: {
  cells: Cells;
  track?: TrackStep[];
  center: [string, string?];
  caption: string;
  animate?: boolean;
}) {
  const [focus, setFocus] = useState<string | null>(null);
  const filled = Object.keys(cells);
  const seg = track.length ? 360 / track.length : 0;
  const shown = focus ? `${DAYS[+focus.split("-")[0]]} ${SLOTS[+focus.split("-")[1]]}: ${cells[focus]}` : caption;

  return (
    <figure className="dial">
      <svg viewBox="-222 -222 444 444" role="img" aria-labelledby="dial-desc">
        <desc id="dial-desc">
          A week as a plate: seven wedges for the days, rings for breakfast, lunch and dinner from the centre out.
          {filled.length > 0 && ` Planned: ${filled.map((k) => `${DAYS[+k[0]]} ${SLOTS[+k[2]]}, ${cells[k]}`).join("; ")}.`}
        </desc>
        <circle r="176" className="dial-plate" />
        {DAYS.map((day, d) =>
          RINGS.map(([r1, r2], s) => {
            const key = `${d}-${s}`;
            const meal = cells[key];
            const order = filled.indexOf(key);
            return (
              <path
                key={key}
                d={sector(r1, r2, d * WEDGE, (d + 1) * WEDGE)}
                className={`dial-cell${meal ? " is-filled" : ""}${meal && animate ? " fill-in" : ""}`}
                style={meal && animate ? { animationDelay: `${300 + order * 110}ms` } : undefined}
                tabIndex={meal ? 0 : undefined}
                aria-label={meal ? `${day} ${SLOTS[s]}: ${meal}` : undefined}
                onMouseEnter={() => meal && setFocus(key)}
                onMouseLeave={() => setFocus(null)}
                onFocus={() => meal && setFocus(key)}
                onBlur={() => setFocus(null)}
              />
            );
          }),
        )}
        <circle r="44" className="dial-hub" />
        <text y={center[1] ? -4 : 6} className="dial-hub-top">
          {center[0]}
        </text>
        {center[1] && (
          <text y="16" className="dial-hub-bottom">
            {center[1]}
          </text>
        )}
        {DAYS.map((day, d) => (
          <text key={day} transform={`translate(${point(207, (d + 0.5) * WEDGE)})`} className="dial-day">
            {day}
          </text>
        ))}
        {track.length === 0 && <circle r={(TRACK[0] + TRACK[1]) / 2} className="dial-rim" />}
        {track.map((t, i) => (
          <path key={t.key} d={sector(TRACK[0], TRACK[1], i * seg + 1.2, (i + 1) * seg - 1.2)} className={`dial-step is-${t.status}`}>
            <title>{`${t.label}: ${t.status.replace("-", " ")}`}</title>
          </path>
        ))}
      </svg>
      <figcaption aria-live="polite">{shown}</figcaption>
    </figure>
  );
}
