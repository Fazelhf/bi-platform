<script setup lang="ts">
/**
 * شب یلدا — the Yalda layer, shown while the CEO has picked it
 * (ui.effect === "yalda"; ChristmasLayer mounts it and owns the on/off and
 * music buttons). Velvet, eslimi and termeh are CSS (yalda.css). Here:
 *   • a pomegranate branch across the top, its fruit swaying;
 *   • pomegranate seeds drifting down on one canvas (one pre-drawn sprite);
 *   • a pomegranate and a watermelon slice resting at the page's edge;
 *   • two candles with a flickering flame;
 *   • a greeting once a year, and the Hafez fal (📜) on demand.
 * Everything is pointer-events:none except the greeting, the fal and its
 * button. prefers-reduced-motion stops the movement and the seeds.
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import { store } from "@/lib/storage";

const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;

// ---- Greeting, once per Yalda ------------------------------------------------
// Persian year of this Yalda (1 Dey): December belongs to the Persian year
// that started the previous March.
const now = new Date();
const faYear = Number(
  new Intl.DateTimeFormat("en-u-ca-persian", { year: "numeric" }).format(now).replace(/\D/g, ""),
);
const GREET_KEY = `yaldaGreet${faYear}`;
const greet = ref(store.get(GREET_KEY) !== "1");
function closeGreet() {
  greet.value = false;
  store.set(GREET_KEY, "1");
}

// ---- Hafez fal -----------------------------------------------------------------
// Well-known couplets from the Divan (public domain), each with a short,
// warm reading written for this page.
const FALS: { beyt: [string, string]; tabir: string }[] = [
  {
    beyt: ["یوسف گم‌گشته بازآید به کنعان غم مخور", "کلبه‌ی احزان شود روزی گلستان غم مخور"],
    tabir: "گره‌ای که این روزها ذهنت را مشغول کرده باز می‌شود. صبور باش؛ خبر خوش در راه است.",
  },
  {
    beyt: ["بیا تا گل برافشانیم و می در ساغر اندازیم", "فلک را سقف بشکافیم و طرحی نو دراندازیم"],
    tabir: "وقت شروعی تازه است. ایده‌ای که در سر داری را جدی بگیر و با همراهانت آغازش کن.",
  },
  {
    beyt: ["سال‌ها دل طلب جام جم از ما می‌کرد", "آن چه خود داشت ز بیگانه تمنا می‌کرد"],
    tabir: "پاسخی که دنبالش هستی نزد خودت است. به توانایی‌های خودت بیشتر اعتماد کن.",
  },
  {
    beyt: ["ستاره‌ای بدرخشید و ماه مجلس شد", "دل رمیده‌ی ما را انیس و مونس شد"],
    tabir: "کسی یا چیزی تازه به زندگی‌ات می‌آید که دلت را گرم و جمعت را روشن می‌کند.",
  },
  {
    beyt: ["مژده ای دل که مسیحا نفسی می‌آید", "که ز انفاس خوشش بوی کسی می‌آید"],
    tabir: "خبری امیدبخش نزدیک است. دلت را از نگرانی خالی کن و منتظر اتفاقی خوب باش.",
  },
  {
    beyt: ["دلا بسوز که سوز تو کارها بکند", "نیاز نیم‌شبی دفع صد بلا بکند"],
    tabir: "تلاش بی‌صدا و دل‌سوزی‌ات دیده می‌شود. همین پشتکار، مشکل‌ها را از سر راه برمی‌دارد.",
  },
  {
    beyt: ["الا یا ایها الساقی ادر کأساً و ناولها", "که عشق آسان نمود اول ولی افتاد مشکل‌ها"],
    tabir: "راهی که انتخاب کرده‌ای سختی‌هایی دارد، اما ارزشش را دارد. از نیمه‌ی راه برنگرد.",
  },
  {
    beyt: ["رواق منظر چشم من آشیانه‌ی توست", "کرم نما و فرود آ که خانه خانه‌ی توست"],
    tabir: "در جمع خانواده و دوستان آرامش پیدا می‌کنی. این شب بلند را کنار عزیزانت بگذران.",
  },
  {
    beyt: ["عیب رندان مکن ای زاهد پاکیزه‌سرشت", "که گناه دگران بر تو نخواهند نوشت"],
    tabir: "قضاوت دیگران را کنار بگذار و به کار خودت برس؛ نتیجه‌ی خوبش را خواهی دید.",
  },
  {
    beyt: ["در ازل پرتو حسنت ز تجلی دم زد", "عشق پیدا شد و آتش به همه عالم زد"],
    tabir: "شور و انگیزه‌ات به دیگران هم سرایت می‌کند. از این انرژی برای کارهای بزرگ استفاده کن.",
  },
];
const falOpen = ref(false);
const falIndex = ref(0);
const fal = computed(() => FALS[falIndex.value]);
const falBtn = ref<HTMLButtonElement | null>(null);
const falClose = ref<HTMLButtonElement | null>(null);
function openFal() {
  let i = Math.floor(Math.random() * FALS.length);
  if (falOpen.value && i === falIndex.value) i = (i + 1) % FALS.length;
  falIndex.value = i;
  falOpen.value = true;
  nextTick(() => falClose.value?.focus());
}
function closeFal() {
  falOpen.value = false;
  nextTick(() => falBtn.value?.focus());
}
function onKey(e: KeyboardEvent) {
  if (e.key === "Escape" && falOpen.value) closeFal();
}

// ---- Branch across the top ---------------------------------------------------
// Kept to the page's top margin, so the fruit never sits over the top bar's
// buttons — at most it brushes the bar's upper edge.
const branchY = (x: number) => 7 + 4 * Math.sin(Math.PI * 2 * x * 1.5);
const leaves = Array.from({ length: 26 }, (_, i) => {
  const x = (i + 0.5) / 26;
  return { left: `${x * 100}%`, top: `${branchY(x) - 5}px`, rot: (i % 2 ? 1 : -1) * (30 + (i * 17) % 40), delay: `${(i % 7) * 0.4}s` };
});
const fruits = [0.1, 0.3, 0.5, 0.7, 0.9].map((x, i) => ({
  left: `${x * 100}%`,
  top: `${branchY(x)}px`,
  drop: 2 + ((i * 3) % 4),
  delay: `${i * 0.5}s`,
  size: i % 2 ? 17 : 20,
}));
const branchPath = (() => {
  const pts: string[] = [];
  for (let i = 0; i <= 60; i++) pts.push(`${(i / 60) * 600} ${branchY(i / 60).toFixed(1)}`);
  return "M" + pts.join(" L");
})();

const stars = Array.from({ length: 16 }, (_, i) => ({
  left: `${(i * 41 + 7) % 100}%`,
  top: `${((i * 29) % 30) + 10}%`,
  size: 5 + ((i * 5) % 8),
  delay: `${(i * 0.43) % 3}s`,
}));

// ---- Seeds --------------------------------------------------------------------
const canvas = ref<HTMLCanvasElement | null>(null);
type Seed = { x: number; y: number; s: number; vy: number; rot: number; vr: number; phase: number };
let seeds: Seed[] = [];
let sprite: HTMLCanvasElement | null = null;
let raf = 0;
let w = 0;
let h = 0;

function makeSprite() {
  const c = document.createElement("canvas");
  c.width = 32;
  c.height = 40;
  const g = c.getContext("2d")!;
  // An aril: a glossy, slightly faceted teardrop.
  const grad = g.createRadialGradient(13, 16, 2, 16, 22, 18);
  grad.addColorStop(0, "#ff7a8e");
  grad.addColorStop(0.45, "#e0243f");
  grad.addColorStop(1, "#8a0a22");
  g.fillStyle = grad;
  g.beginPath();
  g.moveTo(16, 2);
  g.bezierCurveTo(26, 12, 30, 24, 24, 33);
  g.bezierCurveTo(19, 39, 13, 39, 8, 33);
  g.bezierCurveTo(2, 24, 6, 12, 16, 2);
  g.fill();
  g.fillStyle = "rgba(255,255,255,0.65)";
  g.beginPath();
  g.ellipse(12, 17, 3, 6, -0.4, 0, Math.PI * 2);
  g.fill();
  return c;
}

function makeSeed(anywhere = false): Seed {
  return {
    x: Math.random() * w,
    y: anywhere ? Math.random() * h : -20,
    s: Math.random() * 0.25 + 0.25,
    vy: Math.random() * 0.35 + 0.25,
    rot: Math.random() * Math.PI * 2,
    vr: (Math.random() - 0.5) * 0.02,
    phase: Math.random() * Math.PI * 2,
  };
}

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
  seeds = Array.from({ length: Math.round(Math.min(40, (w * h) / 30000)) }, () => makeSeed(true));
}

function tick(t: number) {
  const ctx = canvas.value?.getContext("2d");
  if (!ctx || !sprite) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  for (const s of seeds) {
    s.y += s.vy;
    s.x += Math.sin(t / 1400 + s.phase) * 0.25;
    s.rot += s.vr;
    if (s.y > h + 20) Object.assign(s, makeSeed());
    ctx.setTransform(dpr * s.s * Math.cos(s.rot), dpr * s.s * Math.sin(s.rot), -dpr * s.s * Math.sin(s.rot), dpr * s.s * Math.cos(s.rot), dpr * s.x, dpr * s.y);
    ctx.drawImage(sprite, -16, -20);
  }
  raf = requestAnimationFrame(tick);
}

onMounted(() => {
  window.addEventListener("keydown", onKey);
  if (reduced) return;
  sprite = makeSprite();
  window.addEventListener("resize", resize);
  resize();
  raf = requestAnimationFrame(tick);
});
onBeforeUnmount(() => {
  cancelAnimationFrame(raf);
  window.removeEventListener("resize", resize);
  window.removeEventListener("keydown", onKey);
});
</script>

<template>
  <!-- Shared drawings, used by <use> below. -->
  <svg width="0" height="0" class="absolute" aria-hidden="true">
    <defs>
      <radialGradient id="yl-pom-g" cx="35%" cy="35%" r="70%">
        <stop offset="0" stop-color="#ff5a6e" />
        <stop offset=".45" stop-color="#d21f3c" />
        <stop offset="1" stop-color="#7a0a1f" />
      </radialGradient>
      <radialGradient id="yl-aril" cx="35%" cy="30%" r="70%">
        <stop offset="0" stop-color="#ff8a9b" />
        <stop offset="1" stop-color="#b3122e" />
      </radialGradient>
      <!-- Whole pomegranate, 0 0 60 64 -->
      <symbol id="yl-pom" viewBox="0 0 60 64">
        <path d="M22 14 l2 -10 l4 6 l2 -8 l2 8 l4 -6 l2 10 z" fill="#8e0e26" />
        <path d="M22 14 l2 -10 l4 6 l2 -8 l2 8 l4 -6 l2 10" fill="none" stroke="#5e0816" stroke-width="1" />
        <circle cx="30" cy="38" r="24" fill="url(#yl-pom-g)" />
        <path d="M14 30 q6 -12 18 -14" stroke="#fff" stroke-opacity=".35" stroke-width="4" fill="none" stroke-linecap="round" />
        <path d="M40 52 q8 -6 10 -16" stroke="#5e0816" stroke-opacity=".35" stroke-width="2" fill="none" />
      </symbol>
      <!-- Pomegranate cut open, seeds showing, 0 0 70 60 -->
      <symbol id="yl-pom-half" viewBox="0 0 70 60">
        <ellipse cx="35" cy="32" rx="32" ry="26" fill="#a3122c" />
        <ellipse cx="35" cy="31" rx="27" ry="21" fill="#f6dcc4" />
        <g fill="url(#yl-aril)">
          <ellipse v-for="(p, i) in [[22,22],[30,18],[40,19],[48,25],[18,32],[27,28],[36,27],[45,32],[52,36],[22,40],[31,37],[40,38],[48,43],[28,46],[37,46]]" :key="i" :cx="p[0]" :cy="p[1]" rx="4" ry="3.3" />
        </g>
      </symbol>
      <!-- Watermelon slice, 0 0 90 50 -->
      <symbol id="yl-melon" viewBox="0 0 90 50">
        <path d="M2 4 A43 43 0 0 0 88 4 Z" fill="#1d6b3c" />
        <path d="M7 4 A38 38 0 0 0 83 4 Z" fill="#cfe8b4" />
        <path d="M11 4 A34 34 0 0 0 79 4 Z" fill="#e8344d" />
        <path d="M11 4 h68" stroke="#ff8090" stroke-width="2" />
        <g fill="#2a1414">
          <ellipse cx="30" cy="14" rx="1.6" ry="2.6" transform="rotate(-20 30 14)" />
          <ellipse cx="45" cy="20" rx="1.6" ry="2.6" />
          <ellipse cx="60" cy="14" rx="1.6" ry="2.6" transform="rotate(20 60 14)" />
          <ellipse cx="38" cy="28" rx="1.6" ry="2.6" transform="rotate(-10 38 28)" />
          <ellipse cx="52" cy="28" rx="1.6" ry="2.6" transform="rotate(10 52 28)" />
        </g>
      </symbol>
      <!-- Leaf, 0 0 20 10 -->
      <symbol id="yl-leaf" viewBox="0 0 20 10">
        <path d="M0 5 Q10 -3 20 5 Q10 13 0 5 Z" fill="#2f7a3e" />
        <path d="M1 5 H18" stroke="#1d5a2b" stroke-width=".8" />
      </symbol>
    </defs>
  </svg>

  <div class="yl-layer" aria-hidden="true">
    <!-- Pomegranate branch across the top. -->
    <div class="yl-branch">
      <svg viewBox="0 0 600 30" preserveAspectRatio="none" width="100%" height="30">
        <path :d="branchPath" stroke="#5b3a1e" stroke-width="3" fill="none" stroke-linecap="round" />
        <path :d="branchPath" stroke="#8a5a2e" stroke-width="1.5" fill="none" stroke-dasharray="10 14" />
      </svg>
      <svg
        v-for="(l, i) in leaves"
        :key="`l${i}`"
        class="yl-leaf"
        :style="{ left: l.left, top: l.top, transform: `rotate(${l.rot}deg)`, animationDelay: l.delay }"
        width="16"
        height="8"
      ><use href="#yl-leaf" /></svg>
      <div
        v-for="(f, i) in fruits"
        :key="`f${i}`"
        class="yl-hang"
        :style="{ left: f.left, top: f.top, animationDelay: f.delay }"
      >
        <span class="yl-stem" :style="{ height: `${f.drop}px` }" />
        <svg :width="f.size" :height="f.size * 1.07"><use href="#yl-pom" /></svg>
      </div>
    </div>

    <span
      v-for="(s, i) in stars"
      :key="`s${i}`"
      class="yl-star"
      :style="{ left: s.left, top: s.top, width: `${s.size}px`, height: `${s.size}px`, animationDelay: s.delay }"
    />

    <!-- Fruit resting at the page's left edge, half out of view. -->
    <svg class="yl-float yl-float-pom" width="96" height="102"><use href="#yl-pom" /></svg>
    <svg class="yl-float yl-float-melon" width="130" height="72"><use href="#yl-melon" /></svg>

    <canvas ref="canvas" class="yl-seeds" />

    <!-- Two candles, bottom left, beside the buttons. -->
    <div class="yl-candles">
      <div v-for="c in [{ h: 34 }, { h: 46 }]" :key="c.h" class="yl-candle" :style="{ height: `${c.h}px` }">
        <span class="yl-flame" />
        <span class="yl-glow" />
      </div>
    </div>
  </div>

  <!-- Hafez fal button: always there while Yalda is on. -->
  <button
    ref="falBtn"
    class="yl-btn"
    title="فال حافظ"
    aria-label="فال حافظ"
    @click="openFal"
  >📜</button>

  <!-- The greeting, once a year. -->
  <transition name="yl-pop">
    <div v-if="greet" class="yl-greet" dir="rtl" role="status">
      <button class="yl-x" aria-label="بستن" @click="closeGreet">×</button>
      <div class="yl-greet-art" aria-hidden="true">
        <svg width="70" height="40"><use href="#yl-melon" /></svg>
        <svg width="54" height="46"><use href="#yl-pom-half" /></svg>
        <svg width="34" height="36"><use href="#yl-pom" /></svg>
      </div>
      <div class="font-bold text-lg">شب یلدا مبارک</div>
      <div class="text-sm opacity-90 mt-1 leading-6">
        بلندترین شب سال، کنار عزیزانتان گرم و روشن؛ و فردایش، آغاز روزهای بلندتر.
      </div>
      <button class="yl-cta" @click="openFal">📜 یک فال حافظ بگیرید</button>
    </div>
  </transition>

  <!-- The fal. -->
  <transition name="yl-pop">
    <div v-if="falOpen" class="yl-fal-back" @click.self="closeFal">
      <div class="yl-fal" dir="rtl" role="dialog" aria-modal="true" aria-labelledby="yl-fal-title">
        <button ref="falClose" class="yl-x" aria-label="بستن" @click="closeFal">×</button>
        <div class="yl-book" aria-hidden="true">
          <span>دیوان حافظ</span>
        </div>
        <div id="yl-fal-title" class="text-xs tracking-wide opacity-70 mb-2">فال حافظ · شب یلدا</div>
        <div class="yl-beyt">
          <p>{{ fal.beyt[0] }}</p>
          <p>{{ fal.beyt[1] }}</p>
        </div>
        <div class="yl-sep" aria-hidden="true">❖</div>
        <p class="text-sm leading-7 opacity-95">{{ fal.tabir }}</p>
        <button class="yl-cta" @click="openFal">فال دیگر</button>
      </div>
    </div>
  </transition>
</template>

<style scoped>
.yl-layer {
  position: fixed;
  inset: 0;
  z-index: 30;
  pointer-events: none;
  overflow: hidden;
}
.yl-seeds { position: absolute; inset: 0; }

.yl-branch { position: absolute; top: 0; inset-inline: 0; height: 40px; }
.yl-branch > svg:first-child { display: block; filter: drop-shadow(0 2px 2px rgb(0 0 0 / 0.35)); }
.yl-leaf {
  position: absolute;
  margin-left: -8px;
  transform-origin: 0 50%;
  animation: yl-rustle 3.2s ease-in-out infinite alternate;
}
@keyframes yl-rustle { to { translate: 0 2px; } }
.yl-hang {
  position: absolute;
  display: flex;
  flex-direction: column;
  align-items: center;
  translate: -50% 0;
  transform-origin: 50% 0;
  animation: yl-sway 3.6s ease-in-out infinite alternate;
  filter: drop-shadow(0 6px 6px rgb(0 0 0 / 0.35));
}
.yl-stem { width: 1.5px; background: #5b3a1e; }
@keyframes yl-sway { from { transform: rotate(-6deg); } to { transform: rotate(6deg); } }

.yl-star {
  position: absolute;
  background: #f3cf7a;
  clip-path: polygon(50% 0, 61% 38%, 100% 50%, 61% 62%, 50% 100%, 39% 62%, 0 50%, 39% 38%);
  filter: drop-shadow(0 0 4px #f0c060);
  animation: yl-twinkle 3s ease-in-out infinite;
}
@keyframes yl-twinkle {
  0%, 100% { opacity: 0.15; transform: scale(0.7); }
  50% { opacity: 0.85; transform: scale(1.1); }
}

.yl-float {
  position: absolute;
  left: -34px;
  filter: drop-shadow(0 10px 12px rgb(0 0 0 / 0.45));
  animation: yl-bob 6s ease-in-out infinite alternate;
}
.yl-float-pom { top: 38%; rotate: 18deg; }
.yl-float-melon { top: 64%; left: -48px; rotate: -70deg; animation-delay: 1.5s; }
@keyframes yl-bob { from { translate: 0 -6px; } to { translate: 6px 8px; } }

.yl-candles {
  position: absolute;
  left: 8.9rem;
  bottom: calc(0.7rem + env(safe-area-inset-bottom, 0px));
  display: flex;
  align-items: flex-end;
  gap: 8px;
}
.yl-candle {
  position: relative;
  width: 14px;
  border-radius: 3px 3px 2px 2px;
  background: linear-gradient(90deg, #e9d6b0, #fff7e6 45%, #d8c194);
  box-shadow: 0 4px 8px -2px rgb(0 0 0 / 0.5);
}
.yl-flame {
  position: absolute;
  left: 50%;
  top: -16px;
  width: 9px;
  height: 15px;
  margin-left: -4.5px;
  border-radius: 50% 50% 45% 45% / 65% 65% 35% 35%;
  background: radial-gradient(circle at 50% 75%, #fff 0 18%, #ffd36b 40%, #ff8a1f 75%, transparent 76%);
  transform-origin: 50% 100%;
  animation: yl-flicker 0.18s ease-in-out infinite alternate;
}
.yl-glow {
  position: absolute;
  left: 50%;
  top: -30px;
  width: 70px;
  height: 70px;
  margin-left: -35px;
  border-radius: 50%;
  background: radial-gradient(circle, rgb(255 190 90 / 0.45), transparent 65%);
  animation: yl-breathe 2.4s ease-in-out infinite alternate;
}
@keyframes yl-flicker {
  from { transform: scaleY(1) skewX(-2deg); }
  to { transform: scaleY(1.12) skewX(3deg); }
}
@keyframes yl-breathe { from { opacity: 0.7; } to { opacity: 1; } }

.yl-btn {
  position: fixed;
  left: 6.05rem;
  bottom: calc(0.75rem + env(safe-area-inset-bottom, 0px));
  z-index: 89;
  width: 2.25rem;
  height: 2.25rem;
  border-radius: 999px;
  display: grid;
  place-items: center;
  font-size: 1rem;
  background: #1a5c38;
  border: 2px solid rgb(230 191 106 / 0.9);
  box-shadow: 0 6px 16px -6px rgb(0 0 0 / 0.5);
  transition: transform 0.2s, box-shadow 0.2s;
}
.yl-btn:hover { transform: rotate(-8deg) scale(1.08); box-shadow: 0 0 0 4px rgb(230 191 106 / 0.3); }

.yl-greet {
  position: fixed;
  bottom: calc(3.75rem + env(safe-area-inset-bottom, 0px));
  left: 1rem;
  z-index: 90;
  max-width: 19rem;
  padding: 1rem 1.25rem 1rem;
  border-radius: 1.25rem;
  color: #fbeedd;
  text-align: center;
  background:
    radial-gradient(120% 90% at 30% 0%, rgb(200 30 58 / 0.9), transparent 70%),
    #5a0c1e;
  border: 2px solid rgb(230 191 106 / 0.85);
  box-shadow: 0 18px 40px -12px rgb(0 0 0 / 0.6), inset 0 0 0 4px rgb(90 12 30), inset 0 0 0 5px rgb(230 191 106 / 0.5);
}
.yl-greet-art {
  display: flex;
  justify-content: center;
  align-items: flex-end;
  gap: 4px;
  margin-bottom: 0.4rem;
  filter: drop-shadow(0 4px 4px rgb(0 0 0 / 0.35));
}
.yl-x {
  position: absolute;
  top: 0.35rem;
  right: 0.65rem;
  font-size: 1.25rem;
  line-height: 1;
  color: inherit;
  opacity: 0.8;
}
.yl-x:hover, .yl-x:focus-visible { opacity: 1; }
.yl-cta {
  margin-top: 0.75rem;
  padding: 0.45rem 1rem;
  border-radius: 999px;
  font-size: 0.85rem;
  font-weight: 600;
  color: #5a0c1e;
  background: linear-gradient(#f6dc96, #e0b456);
  box-shadow: 0 4px 12px -4px rgb(0 0 0 / 0.5);
  transition: transform 0.2s, box-shadow 0.2s;
}
.yl-cta:hover { transform: translateY(-1px); box-shadow: 0 0 0 3px rgb(230 191 106 / 0.35), 0 6px 14px -4px rgb(0 0 0 / 0.5); }

.yl-fal-back {
  position: fixed;
  inset: 0;
  z-index: 105;
  display: grid;
  place-items: center;
  padding: 1rem;
  background: rgb(20 2 8 / 0.6);
  backdrop-filter: blur(3px);
}
.yl-fal {
  position: relative;
  width: min(26rem, 100%);
  padding: 1.5rem 1.5rem 1.25rem;
  border-radius: 1.25rem;
  color: #3b1a0f;
  text-align: center;
  background:
    radial-gradient(120% 70% at 50% 0%, #fffaf0, #f3e4c4 70%);
  border: 2px solid #c99a3e;
  box-shadow: 0 24px 60px -16px rgb(0 0 0 / 0.7), inset 0 0 0 6px #f3e4c4, inset 0 0 0 7px rgb(160 110 40 / 0.5);
}
.yl-book {
  width: 64px;
  height: 80px;
  margin: -3.25rem auto 0.75rem;
  border-radius: 4px 8px 8px 4px;
  display: grid;
  place-items: center;
  background:
    linear-gradient(90deg, rgb(0 0 0 / 0.25) 0 6px, transparent 6px),
    radial-gradient(circle at 50% 50%, transparent 0 16px, rgb(230 191 106 / 0.9) 17px 18px, transparent 19px),
    #1d4f33;
  border: 2px solid #c99a3e;
  box-shadow: 0 10px 18px -6px rgb(0 0 0 / 0.5);
}
.yl-book span { color: #f3d68a; font-size: 9px; font-weight: 700; line-height: 1.3; padding: 0 6px; }
.yl-beyt p { font-size: 1.05rem; font-weight: 700; line-height: 2.1; color: #6e0e20; }
.yl-sep { color: #c99a3e; margin: 0.25rem 0 0.5rem; }

.yl-pop-enter-active, .yl-pop-leave-active { transition: all 0.35s cubic-bezier(0.34, 1.56, 0.64, 1); }
.yl-pop-enter-from, .yl-pop-leave-to { opacity: 0; transform: translateY(16px) scale(0.94); }

@media (max-width: 640px) {
  .yl-hang:nth-of-type(even), .yl-leaf:nth-of-type(3n) { display: none; }
  .yl-float { display: none; }
}
@media (prefers-reduced-motion: reduce) {
  .yl-leaf, .yl-hang, .yl-star, .yl-float, .yl-flame, .yl-glow { animation: none; }
  .yl-star { opacity: 0.6; }
}
</style>
