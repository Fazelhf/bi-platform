/**
 * A goose honk, synthesised with the Web Audio API — no audio file. Two
 * detuned reedy oscillators through a nasal band-pass, with a quick pitch
 * kick and fall: «هانک!». Browsers only allow sound after the person has
 * clicked or typed somewhere, so `unlockHonk` is called from the first
 * pointerdown / keydown; until then the flock flies over silently.
 */
let ctx: AudioContext | null = null;

export function unlockHonk() {
  if (!ctx) {
    const AC = window.AudioContext || (window as any).webkitAudioContext;
    if (!AC) return;
    ctx = new AC();
  }
  if (ctx.state === "suspended") ctx.resume().catch(() => {});
}

export function canHonk() {
  return !!ctx && ctx.state === "running";
}

/** One honk at `delay` seconds from now, panned -1 (left) … 1 (right). */
export function honk(delay = 0, pan = 0, pitch = 1) {
  if (!canHonk() || !ctx) return;
  const t = ctx.currentTime + delay;
  const out = ctx.createGain();
  out.gain.value = 0.32;
  const panner = ctx.createStereoPanner ? ctx.createStereoPanner() : null;
  if (panner) {
    panner.pan.value = Math.max(-1, Math.min(1, pan));
    out.connect(panner).connect(ctx.destination);
  } else {
    out.connect(ctx.destination);
  }

  const nasal = ctx.createBiquadFilter();
  nasal.type = "bandpass";
  nasal.frequency.value = 1100 * pitch;
  nasal.Q.value = 1.6;
  const env = ctx.createGain();
  env.gain.setValueAtTime(0.0001, t);
  env.gain.exponentialRampToValueAtTime(1, t + 0.02);
  env.gain.setValueAtTime(1, t + 0.13);
  env.gain.exponentialRampToValueAtTime(0.0001, t + 0.26);
  nasal.connect(env).connect(out);

  const base = 340 * pitch;
  for (const [type, detune] of [["sawtooth", 0], ["square", 14]] as const) {
    const o = ctx.createOscillator();
    o.type = type;
    o.detune.value = detune;
    o.frequency.setValueAtTime(base * 0.85, t);
    o.frequency.exponentialRampToValueAtTime(base * 1.15, t + 0.04);
    o.frequency.exponentialRampToValueAtTime(base * 0.78, t + 0.25);
    // A little throat wobble.
    const lfo = ctx.createOscillator();
    const depth = ctx.createGain();
    lfo.frequency.value = 28;
    depth.gain.value = 12;
    lfo.connect(depth).connect(o.frequency);
    o.connect(nasal);
    o.start(t);
    lfo.start(t);
    o.stop(t + 0.3);
    lfo.stop(t + 0.3);
  }
}
