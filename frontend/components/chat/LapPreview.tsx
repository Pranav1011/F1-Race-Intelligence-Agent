"use client";

import { useEffect, useRef, useState } from "react";
import { Pause, Play } from "lucide-react";

import circuits from "./circuits.json";

// The paths follow the GP layouts in race order (see public/circuit-license.txt).
// The simulated km/h values are keyed to distance in metres, so braking zones
// move with the corners. They never enter race retrieval or agent evidence.
const tracks = [
  {
    name: "Monza" as const,
    speeds: [
      [0, 287],
      [450, 333],
      [610, 90],
      [650, 84],
      [940, 213],
      [1400, 286],
      [1670, 308],
      [1835, 116],
      [1880, 124],
      [2140, 223],
      [2250, 177],
      [2470, 231],
      [2570, 164],
      [2960, 269],
      [3480, 324],
      [3650, 181],
      [3760, 208],
      [3870, 232],
      [4600, 330],
      [4840, 183],
      [4920, 191],
      [5130, 234],
      [5480, 270],
      [5793, 287],
    ],
  },
  {
    name: "Suzuka" as const,
    speeds: [
      [0, 296],
      [340, 319],
      [500, 237],
      [610, 153],
      [810, 211],
      [885, 185],
      [975, 195],
      [1060, 169],
      [1200, 186],
      [1360, 161],
      [1540, 194],
      [1740, 228],
      [1960, 276],
      [2070, 213],
      [2160, 228],
      [2230, 142],
      [2520, 242],
      [2580, 248],
      [2690, 76],
      [2990, 206],
      [3280, 251],
      [3440, 275],
      [3550, 199],
      [3660, 211],
      [3750, 167],
      [4000, 229],
      [4400, 298],
      [4700, 315],
      [4840, 288],
      [5050, 306],
      [5170, 96],
      [5220, 104],
      [5360, 182],
      [5580, 250],
      [5807, 296],
    ],
  },
];

function speedAt(samples: number[][], progress: number) {
  const distance = progress * samples[samples.length - 1][0];
  const i = samples.findIndex(([m]) => m >= distance);
  if (i === 0) return samples[0][1];
  const [a, start] = samples[i - 1];
  const [b, end] = samples[i];
  return start + ((end - start) * (distance - a)) / (b - a);
}

export function LapPreview() {
  const [index, setIndex] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [visible, setVisible] = useState(false);
  const [position, setPosition] = useState(0.34);
  const panel = useRef<HTMLElement>(null);
  const { speeds, name } = tracks[index];
  const { path, start } = circuits[name];
  const length = speeds[speeds.length - 1][0];
  const y = (v: number) => 52 - v * 0.14;
  const line = speeds
    .map(([m, v]) => (m * 600) / length + "," + y(v))
    .join(" ");
  const speed = speedAt(speeds, position);
  // The finish and start coincide. A dash beginning at exactly 100% is clipped.
  const markerOffset = position === 1 ? 0 : -position;

  useEffect(() => {
    const motion = matchMedia("(prefers-reduced-motion: reduce)");
    const sync = () => setPlaying(!motion.matches);
    sync();
    motion.addEventListener("change", sync);
    const observer = new IntersectionObserver(([entry]) =>
      setVisible(entry.isIntersecting),
    );
    observer.observe(panel.current!);
    return () => {
      motion.removeEventListener("change", sync);
      observer.disconnect();
    };
  }, []);

  useEffect(() => {
    if (!playing || !visible) return;
    let frame: number;
    let last: number | undefined;
    const tick = (now: number) => {
      // Use the frame clock for both timestamps, including after a circuit change.
      const dt = Math.max(0, Math.min(now - (last ?? now), 60));
      last = now;
      // Compress a lap to about 16s, losing speed through corners.
      setPosition((p) => (p + (dt * speedAt(speeds, p)) / 3500000) % 1);
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [playing, visible, speeds]);

  return (
    <section
      className="lap-preview"
      aria-label="Simulated telemetry"
      ref={panel}
    >
      <div className="lap-hero">
        <div className="lap-intro">
          <span className="lap-label">Race archive / 2018–2024</span>
          <h2>
            Read the <i>race.</i>
          </h2>
          <p>
            Ask about lap times, pit stops and strategy across your loaded
            races.
          </p>
        </div>
        <div className="lap-map">
          <svg
            key={name}
            viewBox="0 0 390 224"
            preserveAspectRatio="xMidYMid meet"
            role="img"
            aria-label={name + " Grand Prix circuit map"}
          >
            <defs>
              <path id="preview-lap" d={path} pathLength="1" />
              <pattern
                id="chequer"
                width="6"
                height="6"
                patternUnits="userSpaceOnUse"
              >
                <rect width="6" height="6" fill="#170f1b" />
                <path fill="white" d="M0 0h3v3H0zM3 3h3v3H3z" />
              </pattern>
            </defs>
            <g fill="none" strokeLinejoin="round">
              <use
                href="#preview-lap"
                stroke="#9d8da3"
                strokeOpacity=".45"
                strokeWidth="9"
              />
              <use href="#preview-lap" stroke="#170f1b" strokeWidth="7" />
              <use
                href="#preview-lap"
                stroke="#f4cbdb"
                strokeOpacity=".8"
                strokeWidth="2.2"
              />
              <use
                href="#preview-lap"
                stroke="#ffbb39"
                strokeWidth="3"
                strokeDasharray={position + " 1"}
              />
              {/* The back straight passes over the exit from Degner. Redraw
                  only the upper deck, including the travelled part of it. */}
              {name === "Suzuka" && (
                <g strokeDashoffset="-.795" strokeDasharray=".025 1">
                  <use href="#preview-lap" stroke="#170f1b" strokeWidth="8" />
                  <use href="#preview-lap" stroke="#e2bbc9" strokeWidth="2.2" />
                  <use
                    href="#preview-lap"
                    stroke="#ffbb39"
                    strokeWidth="3"
                    strokeDasharray={
                      Math.min(0.025, Math.max(0, position - 0.795)) + " 1"
                    }
                  />
                </g>
              )}
              <rect
                transform={start}
                x="-3"
                y="-9"
                width="6"
                height="18"
                fill="url(#chequer)"
              />
              <use
                href="#preview-lap"
                stroke="#ffd37d"
                strokeWidth="18"
                opacity=".5"
                strokeLinecap="round"
                strokeDasharray=".0001 1"
                strokeDashoffset={markerOffset}
                style={{ filter: "blur(4px)" }}
              />
              <use
                href="#preview-lap"
                stroke="white"
                strokeWidth="7"
                strokeLinecap="round"
                strokeDasharray=".0001 1"
                strokeDashoffset={markerOffset}
              />
            </g>
          </svg>
          <div role="group" aria-label="Preview circuit">
            {tracks.map((track, i) => (
              <button
                key={track.name}
                aria-pressed={index === i}
                onClick={() => {
                  setIndex(i);
                  setPosition(0);
                }}
              >
                {track.name}
              </button>
            ))}
          </div>
        </div>
      </div>
      <div className="lap-controls">
        <button
          type="button"
          aria-label={playing ? "Pause lap" : "Play lap"}
          onClick={() => setPlaying((v) => !v)}
        >
          {playing ? (
            <Pause size={14} fill="currentColor" />
          ) : (
            <Play size={14} fill="currentColor" />
          )}
        </button>
        <div>
          <span className="lap-label">Simulated lap</span>
          <div className="lap-speed">
            {Math.round(speed)} <small>km/h</small>
          </div>
        </div>
        <div className="lap-plot">
          <svg
            viewBox="0 0 600 54"
            preserveAspectRatio="none"
            aria-hidden="true"
          >
            <polygon points={"0,54 " + line + " 600,54"} fill="#9d8da322" />
            <polyline
              points={line}
              fill="none"
              stroke="#c3abce"
              strokeWidth="1.5"
              vectorEffect="non-scaling-stroke"
            />
            <polyline
              points={line}
              fill="none"
              stroke="#ffc764"
              strokeWidth="2"
              vectorEffect="non-scaling-stroke"
              style={{
                clipPath: "inset(0 " + (100 - position * 100) + "% 0 0)",
              }}
            />
            <path
              d={"M" + position * 600 + " 0v54"}
              stroke="white"
              vectorEffect="non-scaling-stroke"
            />
          </svg>
          <input
            type="range"
            min="0"
            max="1000"
            value={Math.round(position * 1000)}
            aria-label="Lap distance"
            aria-valuetext={
              Math.round(position * 100) +
              " percent, " +
              Math.round(speed) +
              " km/h"
            }
            onChange={(e) => {
              setPlaying(false);
              setPosition(Number(e.target.value) / 1000);
            }}
          />
        </div>
      </div>
    </section>
  );
}
