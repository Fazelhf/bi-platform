/**
 * Jingle Bells (James Lord Pierpont, 1857 — public domain), played with the
 * Web Audio API: a bell-like melody, a soft bass and sleigh-bell shakers.
 * No audio file, nothing to download. Browsers only allow sound after a
 * click, so this is only ever started from the 🎵 button.
 */
const N: Record<string, number> = {
  C3: 130.81, F3: 174.61, G3: 196.0,
  C5: 523.25, D5: 587.33, E5: 659.25, F5: 698.46, G5: 783.99,
};
type Note = [string, number]; // [pitch, beats]

const A: Note[] = [["E5", 1], ["E5", 1], ["E5", 2], ["E5", 1], ["E5", 1], ["E5", 2],
  ["E5", 1], ["G5", 1], ["C5", 1.5], ["D5", 0.5], ["E5", 4],
  ["F5", 1], ["F5", 1], ["F5", 1.5], ["F5", 0.5], ["F5", 1], ["E5", 1], ["E5", 1], ["E5", 0.5], ["E5", 0.5]];
const MELODY: Note[] = [
  ...A, ["E5", 1], ["D5", 1], ["D5", 1], ["E5", 1], ["D5", 2], ["G5", 2],
  ...A, ["G5", 1], ["G5", 1], ["F5", 1], ["D5", 1], ["C5", 4],
];
// One bass root per bar (16 bars of 4 beats).
const BASS = ["C3", "C3", "C3", "C3", "F3", "C3", "G3", "G3", "C3", "C3", "C3", "C3", "F3", "C3", "G3", "C3"];
const BEAT = 0.3; // seconds
const LOOP = 64 * BEAT;

let ctx: AudioContext | null = null;
let master: GainNode | null = null;
let timer = 0;
let noise: AudioBuffer | null = null;

function bell(t: number, f: number, dur: number, gain: number) {
  if (!ctx || !master) return;
  // A struck bell: the fundamental plus two inharmonic partials, each dying away.
  for (const [mult, g] of [[1, 1], [2.76, 0.35], [5.4, 0.12]] as const) {
    const o = ctx.createOscillator();
    const v = ctx.createGain();
    o.type = "sine";
    o.frequency.value = f * mult;
    v.gain.setValueAtTime(0.0001, t);
    v.gain.exponentialRampToValueAtTime(gain * g, t + 0.008);
    v.gain.exponentialRampToValueAtTime(0.0001, t + Math.max(0.35, dur * 1.6) / mult ** 0.3);
    o.connect(v).connect(master);
    o.start(t);
    o.stop(t + dur * 2 + 0.6);
  }
}

function bass(t: number, f: number) {
  if (!ctx || !master) return;
  const o = ctx.createOscillator();
  const v = ctx.createGain();
  o.type = "triangle";
  o.frequency.value = f;
  v.gain.setValueAtTime(0.0001, t);
  v.gain.exponentialRampToValueAtTime(0.35, t + 0.02);
  v.gain.exponentialRampToValueAtTime(0.0001, t + BEAT * 1.8);
  o.connect(v).connect(master);
  o.start(t);
  o.stop(t + BEAT * 2);
}

function shaker(t: number, accent: boolean) {
  if (!ctx || !master || !noise) return;
  const s = ctx.createBufferSource();
  s.buffer = noise;
  const hp = ctx.createBiquadFilter();
  hp.type = "highpass";
  hp.frequency.value = 7000;
  const v = ctx.createGain();
  v.gain.setValueAtTime(accent ? 0.22 : 0.1, t);
  v.gain.exponentialRampToValueAtTime(0.0001, t + 0.08);
  s.connect(hp).connect(v).connect(master);
  s.start(t);
  s.stop(t + 0.1);
}

function scheduleLoop(t0: number) {
  let t = t0;
  for (const [p, b] of MELODY) {
    bell(t, N[p], b * BEAT, 0.5);
    t += b * BEAT;
  }
  BASS.forEach((p, bar) => {
    bass(t0 + bar * 4 * BEAT, N[p]);
    bass(t0 + (bar * 4 + 2) * BEAT, N[p] * 1.5); // root, then fifth
  });
  for (let i = 0; i < 128; i++) shaker(t0 + i * BEAT * 0.5, i % 2 === 1);
}

export function isPlaying() {
  return !!timer;
}

export function playJingle() {
  if (timer) return;
  ctx ??= new AudioContext();
  void ctx.resume();
  if (!noise) {
    noise = ctx.createBuffer(1, ctx.sampleRate * 0.1, ctx.sampleRate);
    const d = noise.getChannelData(0);
    for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
  }
  master = ctx.createGain();
  master.gain.value = 0.18;
  master.connect(ctx.destination);
  let next = ctx.currentTime + 0.1;
  const loop = () => {
    scheduleLoop(next);
    next += LOOP;
    // Queue the next pass a second before this one ends.
    timer = window.setTimeout(loop, (next - ctx!.currentTime - 1) * 1000);
  };
  loop();
}

export function stopJingle() {
  window.clearTimeout(timer);
  timer = 0;
  if (master && ctx) {
    // Fade out, then cut the bus so every queued note goes silent.
    const m = master;
    m.gain.setTargetAtTime(0, ctx.currentTime, 0.15);
    window.setTimeout(() => m.disconnect(), 600);
  }
  master = null;
}
