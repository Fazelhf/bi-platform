<script setup lang="ts">
/**
 * The seasonal overlay the CEO picks in تنظیمات سایت (ui.seasonal):
 *   xmas — the whole Christmas / New Year dress: snow, stars, garland,
 *          bells, Santa's sleigh, a greeting and music. The velvet itself
 *          is CSS (xmas.css), keyed off the `xmas` class on <html>;
 *   snow — just the snowfall;
 *   rain — just rain.
 * Everything is pointer-events:none except the greeting and the buttons,
 * and it sits under dialogs and toasts (z 30). While the CEO has it off
 * nothing renders here at all — not even the personal on/off button.
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { MANAGER_ONLY, useUiStore } from "@/stores/ui";
import { useAuthStore } from "@/stores/auth";
import { store } from "@/lib/storage";
import { hasMusic, playSeasonal, stopSeasonal } from "./music";
import YaldaLayer from "./YaldaLayer.vue";
import GeeseLayer from "./GeeseLayer.vue";

const ui = useUiStore();
const auth = useAuthStore();
// A managers-only theme is, for everyone else, as if the CEO had it off:
// no layer, no music, no on/off button.
const hidden = computed(() => MANAGER_ONLY.includes(ui.seasonal) && !auth.seesManagerFun);
const effect = computed(() => (hidden.value ? "off" : ui.effect));
const canvas = ref<HTMLCanvasElement | null>(null);
const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;

const now = new Date();
const isXmas = computed(() => ui.effect === "xmas");
const toggleIcon = computed(() => ({ rain: "🌧", yalda: "🍉", geese: "🪿" } as Record<string, string>)[ui.seasonal] ?? "❄");
// Yalda brings its own layer; this one's canvas only snows or rains.
const hasCanvas = computed(() => ["xmas", "snow", "rain"].includes(ui.effect));
const toggleLabel = computed(() => {
  const what = { xmas: "تم کریسمس", snow: "بارش برف", rain: "بارش باران", yalda: "تم یلدا", geese: "غازها", off: "" }[ui.seasonal];
  return ui.seasonalOff ? `روشن کردن ${what}` : `خاموش کردن ${what}`;
});
// The year being welcomed: in December it's next year.
const newYear = now.getMonth() === 11 ? now.getFullYear() + 1 : now.getFullYear();
const faYear = computed(() => newYear.toLocaleString("fa-IR", { useGrouping: false }));

const GREET_KEY = `xmasGreet${newYear}`;
const greet = ref(store.get(GREET_KEY) !== "1");
function closeGreet() {
  greet.value = false;
  store.set(GREET_KEY, "1");
}

// Music: the theme's upload, or Jingle Bells for Christmas. Only ever
// started by a click (browsers block sound before one).
const music = ref(false);
const musicInfo = computed(() => ui.seasonalMusic[effect.value]);
const canPlay = computed(() => effect.value !== "off" && hasMusic(effect.value, musicInfo.value));
async function toggleMusic() {
  if (music.value) {
    music.value = false;
    stopSeasonal();
    return;
  }
  music.value = true;
  try {
    await playSeasonal(effect.value, musicInfo.value);
  } catch {
    music.value = false;
  }
}

// Fixed stars, scattered over the top of the screen.
const stars = Array.from({ length: 22 }, (_, i) => ({
  left: `${(i * 37 + 11) % 100}%`,
  top: `${((i * 53) % 26) + 1}%`,
  size: 6 + ((i * 7) % 10),
  delay: `${(i * 0.37) % 3}s`,
  dur: `${2 + ((i * 0.61) % 2.5)}s`,
}));

// Garland: six swags of pine across the top, lights strung along them.
const SWAGS = 6;
const swagY = (x: number) => 6 + 18 * Math.sin(Math.PI * ((x * SWAGS) % 1));
const BULB_COLORS = ["#ff3b4e", "#ffd75e", "#3ddc84", "#4fc3ff", "#ff8a3d"];
const bulbs = Array.from({ length: 36 }, (_, i) => {
  const x = (i + 0.5) / 36;
  return {
    left: `${x * 100}%`,
    top: `${swagY(x) + 4}px`,
    color: BULB_COLORS[i % BULB_COLORS.length],
    delay: `${(i % 5) * 0.3}s`,
  };
});
// Pine rope: the same swags as an SVG path in a 0–600 × 0–40 box.
const ropePath = Array.from({ length: SWAGS }, (_, i) => {
  const x0 = i * 100;
  return `${i ? "" : "M0 6 "}Q${x0 + 50} 42 ${x0 + 100} 6`;
}).join(" ");

// ---- Snow / rain -----------------------------------------------------------
// One canvas, one loop. Rain is drawn as a single batched path per frame.
type Drop = { x: number; y: number; r: number; vy: number; vx: number; phase: number; o: number };
let drops: Drop[] = [];
let kind: "snow" | "rain" = "snow";
let raf = 0;
let w = 0;
let h = 0;

function resize() {
  const c = canvas.value;
  if (!c) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  w = window.innerWidth;
  h = window.innerHeight;
  c.width = w * dpr;
  c.height = h * dpr;
  c.style.width = `${w}px`;
  c.style.height = `${h}px`;
  c.getContext("2d")?.setTransform(dpr, 0, 0, dpr, 0, 0);
  const per = kind === "rain" ? 7000 : 9000;
  const count = Math.round(Math.min(kind === "rain" ? 220 : 180, (w * h) / per) * (reduced ? 0.3 : 1));
  drops = Array.from({ length: count }, () => makeDrop(true));
}

function makeDrop(anywhere = false): Drop {
  if (kind === "rain") {
    const r = Math.random() * 12 + 10; // streak length
    return {
      x: Math.random() * (w + 200) - 100,
      y: anywhere ? Math.random() * h : -r - Math.random() * 100,
      r,
      vy: r * 0.6 + 6,
      vx: -1.6,
      phase: 0,
      o: Math.random() * 0.3 + 0.25,
    };
  }
  const r = Math.random() * 2.6 + 0.8;
  return {
    x: Math.random() * w,
    y: anywhere ? Math.random() * h : -10,
    r,
    vy: r * 0.35 + Math.random() * 0.5,
    vx: Math.random() * 0.4 - 0.2,
    phase: Math.random() * Math.PI * 2,
    o: Math.random() * 0.5 + 0.5,
  };
}

function tick(t: number) {
  const ctx = canvas.value?.getContext("2d");
  if (!ctx) return;
  ctx.clearRect(0, 0, w, h);
  if (kind === "rain") {
    ctx.lineCap = "round";
    // Two passes by opacity keep it to two strokes a frame.
    for (const [lo, hi, a] of [[0, 0.4, 0.35], [0.4, 1, 0.6]] as const) {
      ctx.beginPath();
      for (const d of drops) {
        if (d.o < lo || d.o >= hi) continue;
        ctx.moveTo(d.x, d.y);
        ctx.lineTo(d.x + d.vx * (d.r / d.vy), d.y + d.r);
      }
      ctx.strokeStyle = document.documentElement.classList.contains("dark") ? `rgba(174,194,224,${a})` : `rgba(80,110,150,${a})`;
      ctx.lineWidth = 1.2;
      ctx.stroke();
    }
    for (const d of drops) {
      d.y += d.vy;
      d.x += d.vx;
      if (d.y > h + 20) Object.assign(d, makeDrop());
    }
  } else {
    const wind = Math.sin(t / 6000) * 0.4;
    // White flakes vanish on a light page: there they fall in pale blue-grey.
    const onLight = ui.effect === "snow" && !document.documentElement.classList.contains("dark");
    const rgb = onLight ? "160,180,210" : "255,255,255";
    ctx.shadowColor = onLight ? "rgba(120,140,170,0.6)" : "rgba(255,255,255,0.8)";
    for (const f of drops) {
      f.y += f.vy;
      f.x += f.vx + wind + Math.sin(t / 900 + f.phase) * 0.3;
      if (f.y > h + 10 || f.x < -20 || f.x > w + 20) Object.assign(f, makeDrop());
      ctx.beginPath();
      ctx.fillStyle = `rgba(${rgb},${f.o})`;
      ctx.shadowBlur = f.r * 2;
      ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2);
      ctx.fill();
    }
  }
  raf = requestAnimationFrame(tick);
}

function start() {
  stop();
  kind = ui.effect === "rain" ? "rain" : "snow";
  // Wait a frame so the canvas (rendered by the same change) exists.
  requestAnimationFrame(() => {
    resize();
    raf = requestAnimationFrame(tick);
  });
}
function stop() {
  cancelAnimationFrame(raf);
  raf = 0;
}

onMounted(() => {
  window.addEventListener("resize", resize);
  if (hasCanvas.value) start();
});
onBeforeUnmount(() => {
  stop();
  stopSeasonal();
  window.removeEventListener("resize", resize);
});
watch(
  effect,
  (effect) => {
    // A different theme means different music: stop, and let them press again.
    if (music.value) toggleMusic();
    if (["xmas", "snow", "rain"].includes(effect)) start();
    else stop();
  },
);
</script>

<template>
  <YaldaLayer v-if="ui.effect === 'yalda'" />
  <GeeseLayer v-if="effect === 'geese'" />
  <div v-if="hasCanvas" class="xmas-layer" :class="`fx-${ui.effect}`" aria-hidden="true">
    <template v-if="isXmas">
      <!-- Pine garland with blinking lights across the top. -->
      <div class="xmas-garland">
        <svg viewBox="0 0 600 40" preserveAspectRatio="none" width="100%" height="40">
          <path :d="ropePath" stroke="#0f4d24" stroke-width="9" fill="none" stroke-linecap="round" />
          <path :d="ropePath" stroke="#1f7a3a" stroke-width="5" fill="none" stroke-dasharray="2 4" stroke-linecap="round" />
          <path :d="ropePath" stroke="#e9be5c" stroke-width="1" fill="none" stroke-dasharray="6 5" />
        </svg>
        <span
          v-for="(b, i) in bulbs"
          :key="i"
          class="xmas-bulb"
          :style="{ left: b.left, top: b.top, '--bulb': b.color, animationDelay: b.delay }"
        />
        <!-- Gold bells with a red bow, hung where the swags meet. -->
        <div v-for="x in ['16.66%', '83.33%']" :key="x" class="xmas-bell" :style="{ left: x }">
          <svg viewBox="0 0 40 52" width="30" height="40">
            <path d="M12 6 q8 6 16 0 q-2 8 -8 8 q-6 0 -8 -8 z" fill="#d61f2f" />
            <circle cx="20" cy="10" r="3" fill="#a3101f" />
            <path d="M20 13 c-10 0 -12 10 -12 18 c0 6 -4 8 -5 11 h34 c-1 -3 -5 -5 -5 -11 c0 -8 -2 -18 -12 -18 z" fill="url(#xb-gold)" />
            <circle cx="20" cy="46" r="4" fill="#b8892e" />
            <defs>
              <linearGradient id="xb-gold" x1="0" x2="1">
                <stop offset="0" stop-color="#f6d77c" /><stop offset=".5" stop-color="#e3ad3b" /><stop offset="1" stop-color="#a97a1f" />
              </linearGradient>
            </defs>
          </svg>
        </div>
      </div>

      <span
        v-for="(s, i) in stars"
        :key="i"
        class="xmas-star"
        :style="{ left: s.left, top: s.top, width: `${s.size}px`, height: `${s.size}px`, animationDelay: s.delay, animationDuration: s.dur }"
      />

      <!-- Santa's sleigh and three reindeer, flying right to left. -->
      <svg v-if="!reduced" class="xmas-sleigh" viewBox="0 0 360 110" width="300" height="92">
        <defs>
          <linearGradient id="xs-red" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" stop-color="#e11d2e" />
            <stop offset="1" stop-color="#8b0a17" />
          </linearGradient>
        </defs>
        <!-- reins -->
        <path d="M60 52 Q140 40 225 58" stroke="#d4a64a" stroke-width="1.5" fill="none" />
        <!-- reindeer (lead one with the red nose) -->
        <g v-for="(x, i) in [20, 75, 130]" :key="i" :transform="`translate(${x} ${i * 3})`" fill="#7a4a22">
          <g class="xmas-deer" :style="{ animationDelay: `${i * 0.15}s` }">
            <ellipse cx="22" cy="50" rx="18" ry="8" />
            <path d="M8 46 l-8 -10 l3 -3 l9 8 z" />
            <circle cx="0" cy="34" r="6" />
            <path d="M0 28 l-3 -12 M-3 20 l-5 -4 M0 28 l4 -12 M3 20 l5 -4" stroke="#5a3415" stroke-width="2" fill="none" />
            <circle v-if="i === 0" cx="-6" cy="35" r="2.6" fill="#ff2a2a" class="xmas-nose" />
            <circle v-else cx="-6" cy="35" r="1.6" fill="#2b1a0c" />
            <path d="M10 56 l-6 12 M16 57 l-2 13 M30 57 l6 12 M36 55 l4 12" stroke="#5a3415" stroke-width="2.4" stroke-linecap="round" />
          </g>
        </g>
        <!-- sleigh -->
        <g transform="translate(220 30)">
          <path d="M0 22 h80 q14 0 18 -18 l6 2 q-4 34 -30 36 h-62 q-12 0 -12 -10 z" fill="url(#xs-red)" />
          <path d="M-6 52 h92 q14 0 20 -12" stroke="#e8b85a" stroke-width="3" fill="none" stroke-linecap="round" />
          <path d="M8 42 v10 M70 42 v10" stroke="#e8b85a" stroke-width="2.5" />
          <!-- gift sack -->
          <path d="M60 22 q-4 -22 14 -24 q18 2 12 24 z" fill="#3f7d3a" />
          <rect x="70" y="0" width="4" height="22" fill="#e8b85a" />
          <!-- Santa -->
          <circle cx="30" cy="8" r="9" fill="#f6d3b3" />
          <path d="M20 22 q0 -12 10 -12 q10 0 10 12 z" fill="#d61f2f" />
          <path d="M22 9 q8 16 16 0 q-2 10 -8 12 q-6 -2 -8 -12 z" fill="#fff" />
          <path d="M20 4 q10 -16 22 -2 l6 -2 q-4 -4 -2 2" fill="#d61f2f" />
          <circle cx="48" cy="2" r="3.2" fill="#fff" />
          <rect x="20" y="1" width="21" height="4" rx="2" fill="#fff" />
        </g>
        <!-- sparkle trail -->
        <g fill="#ffe08a">
          <circle cx="335" cy="70" r="2" class="xmas-spark" />
          <circle cx="348" cy="60" r="1.4" class="xmas-spark" style="animation-delay: 0.3s" />
          <circle cx="356" cy="76" r="1.2" class="xmas-spark" style="animation-delay: 0.6s" />
        </g>
      </svg>
    </template>

    <canvas ref="canvas" class="xmas-snow" />
  </div>

  <!-- The greeting, once per season. -->
  <transition name="xmas-pop">
    <div v-if="isXmas && greet" class="xmas-greet" dir="rtl" role="status">
        <button class="xmas-greet-x" aria-label="بستن" @click="closeGreet">×</button>
        <div class="text-3xl leading-none mb-1">🎄🎅✨</div>
        <div class="font-bold text-lg">سال نو مبارک!</div>
        <div class="text-sm opacity-90 mt-1">
          کریسمس مبارک و سال {{ faYear }} پر از موفقیت برای همه‌ی همکاران
        </div>
        <div class="text-xs opacity-70 mt-1" dir="ltr">Merry Christmas &amp; Happy New Year {{ newYear }}</div>
      </div>
  </transition>

  <button
    v-if="canPlay"
    class="xmas-toggle xmas-music"
    :class="{ playing: music }"
    :title="music ? 'قطع آهنگ' : 'پخش آهنگ'"
    :aria-label="music ? 'قطع آهنگ' : 'پخش آهنگ'"
    :aria-pressed="music"
    @click="toggleMusic"
  >{{ music ? (isXmas ? "🔔" : "🔊") : "🎵" }}</button>

  <!-- Personal on/off — only while the CEO has an effect switched on. -->
  <button
    v-if="ui.seasonal !== 'off' && !hidden"
    class="xmas-toggle"
    :class="[{ off: ui.seasonalOff }, `fx-btn-${ui.seasonal}`]"
    :title="toggleLabel"
    :aria-label="toggleLabel"
    :aria-pressed="!ui.seasonalOff"
    @click="ui.setSeasonalOff(!ui.seasonalOff)"
  >{{ toggleIcon }}</button>
</template>

<style scoped>
.xmas-layer {
  position: fixed;
  inset: 0;
  z-index: 30;
  pointer-events: none;
  overflow: hidden;
}
.xmas-snow { position: absolute; inset: 0; }

.xmas-garland { position: absolute; top: 0; inset-inline: 0; height: 52px; }
.xmas-garland svg { display: block; filter: drop-shadow(0 3px 3px rgb(0 0 0 / 0.35)); }
.xmas-bulb {
  position: absolute;
  width: 7px;
  height: 11px;
  margin-left: -3.5px;
  border-radius: 50% 50% 50% 50% / 60% 60% 40% 40%;
  background: var(--bulb);
  box-shadow: 0 0 8px 2px var(--bulb);
  animation: xmas-blink 1.6s ease-in-out infinite alternate;
}
.xmas-bulb::before {
  content: "";
  position: absolute;
  top: -3px;
  left: 1.5px;
  width: 4px;
  height: 4px;
  background: #2b3a2f;
  border-radius: 1px;
}
@keyframes xmas-blink {
  from { opacity: 0.35; box-shadow: 0 0 2px 0 var(--bulb); }
  to { opacity: 1; box-shadow: 0 0 10px 3px var(--bulb); }
}
.xmas-bell {
  position: absolute;
  top: 4px;
  margin-left: -15px;
  transform-origin: 50% 0;
  animation: xmas-swing 2.4s ease-in-out infinite alternate;
  filter: drop-shadow(0 3px 4px rgb(0 0 0 / 0.4));
}
@keyframes xmas-swing { from { transform: rotate(-10deg); } to { transform: rotate(10deg); } }
@media (max-width: 640px) {
  .xmas-bulb:nth-child(even) { display: none; }
  .xmas-sleigh { width: 200px; height: 62px; }
}

.xmas-star {
  position: absolute;
  background: #ffe7a0;
  clip-path: polygon(50% 0, 61% 38%, 100% 50%, 61% 62%, 50% 100%, 39% 62%, 0 50%, 39% 38%);
  filter: drop-shadow(0 0 4px #ffd75e);
  opacity: 0.25;
  animation: xmas-twinkle 3s ease-in-out infinite;
}
@media (prefers-reduced-motion: reduce) {
  .xmas-bulb, .xmas-bell, .xmas-deer, .xmas-star { animation: none; opacity: 0.9; }
}
@keyframes xmas-twinkle {
  0%, 100% { opacity: 0.15; transform: scale(0.7) rotate(0deg); }
  50% { opacity: 0.85; transform: scale(1.1) rotate(20deg); }
}

/* Crosses the top of the screen once every 40s, gliding on a gentle wave. */
.xmas-sleigh {
  position: absolute;
  top: 9%;
  left: 0;
  filter: drop-shadow(0 4px 6px rgb(0 0 0 / 0.35));
  animation: xmas-fly 40s linear infinite;
  animation-delay: 3s;
  transform: translateX(110vw);
}
@keyframes xmas-fly {
  0% { transform: translate(110vw, 30px) rotate(4deg); }
  10% { transform: translate(85vw, 0) rotate(-2deg); }
  20% { transform: translate(60vw, 26px) rotate(3deg); }
  30% { transform: translate(35vw, 4px) rotate(-2deg); }
  40% { transform: translate(10vw, 24px) rotate(3deg); }
  50% { transform: translate(-30vw, -10px) rotate(-6deg); }
  100% { transform: translate(-30vw, -10px); }
}
.xmas-deer { animation: xmas-gallop 0.6s ease-in-out infinite alternate; }
@keyframes xmas-gallop { to { transform: translateY(-4px); } }
.xmas-nose { animation: xmas-glow 1s ease-in-out infinite alternate; filter: drop-shadow(0 0 4px #ff2a2a); }
@keyframes xmas-glow { from { opacity: 0.6; } to { opacity: 1; } }
.xmas-spark { animation: xmas-glow 0.5s ease-in-out infinite alternate; }

.xmas-greet {
  position: fixed;
  bottom: calc(1.25rem + env(safe-area-inset-bottom, 0px));
  left: 1.25rem;
  z-index: 90;
  max-width: 19rem;
  padding: 1rem 1.25rem 0.9rem;
  border-radius: 1.25rem;
  color: #fff;
  text-align: center;
  background: radial-gradient(120% 90% at 30% 0%, #e0283f, #7d0a18 70%);
  border: 2px solid rgb(234 190 92 / 0.8);
  box-shadow: 0 18px 40px -12px rgb(0 0 0 / 0.6), inset 0 -10px 0 -4px #fff;
}
.xmas-greet-x {
  position: absolute;
  top: 0.35rem;
  right: 0.6rem;
  font-size: 1.25rem;
  line-height: 1;
  opacity: 0.8;
}
.xmas-greet-x:hover { opacity: 1; }
.xmas-pop-enter-active, .xmas-pop-leave-active { transition: all 0.35s cubic-bezier(0.34, 1.56, 0.64, 1); }
.xmas-pop-enter-from, .xmas-pop-leave-to { opacity: 0; transform: translateY(20px) scale(0.9); }

.xmas-toggle {
  position: fixed;
  left: 0.75rem;
  bottom: calc(0.75rem + env(safe-area-inset-bottom, 0px));
  z-index: 89;
  width: 2.25rem;
  height: 2.25rem;
  border-radius: 999px;
  display: grid;
  place-items: center;
  font-size: 1.1rem;
  color: #fff;
  background: #b3122a;
  border: 2px solid rgb(234 190 92 / 0.9);
  box-shadow: 0 6px 16px -6px rgb(0 0 0 / 0.5);
  transition: transform 0.2s, opacity 0.2s;
}
.xmas-toggle:hover { transform: rotate(60deg) scale(1.08); }
.fx-btn-snow { background: #2563eb; border-color: #bfdbfe; }
.fx-btn-yalda { background: #8e0e26; border-color: rgb(230 191 106 / 0.9); }
.fx-btn-rain { background: #334155; border-color: #94a3b8; }
/* Rain: a faint grey veil, so the page reads as an overcast day. */
.fx-rain { background: linear-gradient(rgb(30 41 59 / 0.12), rgb(30 41 59 / 0.04)); }
.xmas-toggle.off { background: #64748b; border-color: transparent; opacity: 0.55; }
.xmas-music { left: 3.4rem; font-size: 1rem; background: #166534; }
.xmas-music.playing { animation: xmas-ring 0.6s ease-in-out infinite alternate; }
@keyframes xmas-ring { from { transform: rotate(-14deg); } to { transform: rotate(14deg); } }
/* The greeting card sits where the switches are; lift them above it. */
.xmas-greet ~ .xmas-toggle { bottom: calc(10.5rem + env(safe-area-inset-bottom, 0px)); }
</style>
