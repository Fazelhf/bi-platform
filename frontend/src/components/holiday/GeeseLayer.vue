<script setup lang="ts">
/**
 * «غازها و فرگوسن» — a managers-only joke theme (ChristmasLayer mounts it
 * only for auth.seesManagerFun, and owns the on/off and music buttons):
 *   • every so often a V of big Canada geese flies across the page, right
 *     to left, honking (Web Audio, honk.ts) — the honks pan with the flock;
 *   • the head the CEO uploaded in تنظیمات سایت pops up from a random edge
 *     of the page for a few seconds, with «Fergie Time!».
 * Sound needs a click first (browsers), so flights before the first click
 * anywhere on the page are silent. The only button is ChristmasLayer's
 * personal on/off (🪿); everything here is pointer-events:none. prefers-reduced-motion: no flights, no head.
 */
import { onBeforeUnmount, onMounted, ref, watch, computed } from "vue";
import api from "@/api/client";
import { useUiStore } from "@/stores/ui";
import { honk, unlockHonk } from "./honk";

const ui = useUiStore();
const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;

// ---- The V ----------------------------------------------------------------
const FLY_S = 13; // seconds across the screen
const STEP_X = 92;
const STEP_Y = 44;
const geese = Array.from({ length: 9 }, (_, i) => {
  const rank = Math.ceil(i / 2);
  const side = i === 0 ? 0 : i % 2 ? -1 : 1;
  return {
    x: rank * STEP_X,
    y: 4 * STEP_Y + side * rank * STEP_Y,
    flap: `${-((i * 0.13) % 0.5)}s`,
    bob: `${-((i * 0.37) % 2)}s`,
  };
});

const flock = ref(0); // key of the flock in the air; 0 = none
let flockTimer = 0;
let flockEnd = 0;

function launch() {
  if (reduced || flock.value) return;
  flock.value = Date.now();
  // Honks along the way, panned from the right edge to the left.
  const n = 7 + Math.floor(Math.random() * 5);
  for (let i = 0; i < n; i++) {
    const at = 0.6 + Math.random() * (FLY_S - 2);
    const pan = 1 - (2 * at) / FLY_S;
    honk(at, pan, 0.85 + Math.random() * 0.35);
    if (Math.random() < 0.35) honk(at + 0.3, pan, 0.9 + Math.random() * 0.3); // «هانک‌هانک»
  }
  flockEnd = window.setTimeout(() => (flock.value = 0), FLY_S * 1000 + 300);
}
function scheduleFlock(first = false) {
  window.clearTimeout(flockTimer);
  flockTimer = window.setTimeout(() => {
    if (!document.hidden) launch();
    scheduleFlock();
  }, first ? 3500 : 30000 + Math.random() * 15000);
}

// ---- The head ---------------------------------------------------------------
const headUrl = ref<string | null>(null);
const headInfo = computed(() => ui.seasonalImage.geese ?? null);
// A transparent cut-out (png/webp/gif) shows as is; a photo gets a round crop.
const headRound = computed(() => /\.jpe?g$/i.test(headInfo.value?.name ?? ""));
async function loadHead() {
  if (headUrl.value) URL.revokeObjectURL(headUrl.value);
  headUrl.value = null;
  if (!headInfo.value) return;
  try {
    const { data } = await api.get("/executive/site-settings/image/geese/", {
      responseType: "blob",
      // A new upload has a new `updated`: never take the old one from the cache.
      params: { v: headInfo.value.updated },
    });
    headUrl.value = URL.createObjectURL(data as Blob);
  } catch {
    /* not uploaded, or not allowed — geese only */
  }
}
watch(() => headInfo.value?.updated, loadHead);

type Edge = "bottom" | "left" | "right";
const head = ref<{ key: number; edge: Edge; pos: string } | null>(null);
let headTimer = 0;
let headEnd = 0;
function popHead() {
  if (reduced || !headUrl.value) return;
  const edges: Edge[] = ["bottom", "bottom", "left", "right"];
  const edge = edges[Math.floor(Math.random() * edges.length)];
  const pos = edge === "bottom" ? `${15 + Math.random() * 60}%` : `${25 + Math.random() * 45}%`;
  head.value = { key: Date.now(), edge, pos };
  window.clearTimeout(headEnd);
  headEnd = window.setTimeout(() => (head.value = null), 6200);
}
function scheduleHead(first = false) {
  window.clearTimeout(headTimer);
  headTimer = window.setTimeout(() => {
    if (!document.hidden) popHead();
    scheduleHead();
  }, first ? 9000 : 20000 + Math.random() * 15000);
}

function onFirstInput() {
  unlockHonk();
}

onMounted(() => {
  window.addEventListener("pointerdown", onFirstInput, { once: true });
  window.addEventListener("keydown", onFirstInput, { once: true });
  loadHead();
  scheduleFlock(true);
  scheduleHead(true);
});
onBeforeUnmount(() => {
  window.removeEventListener("pointerdown", onFirstInput);
  window.removeEventListener("keydown", onFirstInput);
  [flockTimer, flockEnd, headTimer, headEnd].forEach((t) => window.clearTimeout(t));
  if (headUrl.value) URL.revokeObjectURL(headUrl.value);
});
</script>

<template>
  <!-- One Canada goose, facing left, 0 0 130 110. -->
  <svg width="0" height="0" class="absolute" aria-hidden="true">
    <defs>
      <linearGradient id="gs-body" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0" stop-color="#8a7258" />
        <stop offset=".6" stop-color="#6e5a45" />
        <stop offset="1" stop-color="#d9cfc2" />
      </linearGradient>
      <linearGradient id="gs-wing" x1="0" y1="1" x2="1" y2="0">
        <stop offset="0" stop-color="#7a644d" />
        <stop offset=".7" stop-color="#5b4a39" />
        <stop offset="1" stop-color="#2e2620" />
      </linearGradient>
    </defs>
  </svg>

  <div class="gs-layer" aria-hidden="true">
    <div v-if="flock" :key="flock" class="gs-flock" :style="{ animationDuration: `${FLY_S}s` }">
      <div
        v-for="(g, i) in geese"
        :key="i"
        class="gs-bird"
        :style="{ left: `${g.x}px`, top: `${g.y}px`, animationDelay: g.bob }"
      >
        <svg viewBox="0 0 130 110" width="130" height="110">
          <!-- far wing -->
          <path
            class="gs-wing gs-wing-far"
            :style="{ animationDelay: g.flap }"
            d="M66 58 C74 34 92 14 118 4 C104 24 96 42 86 60 Z"
            fill="#4a3d31"
          />
          <!-- tail -->
          <path d="M96 58 l18 -6 l-4 8 l6 4 l-20 2 z" fill="#1f1b18" />
          <path d="M98 64 l14 2 l-14 3 z" fill="#fff" />
          <!-- body -->
          <ellipse cx="74" cy="62" rx="30" ry="13" fill="url(#gs-body)" />
          <!-- neck, head, the white chinstrap, beak -->
          <path d="M50 58 Q34 52 22 44" stroke="#1a1714" stroke-width="9" fill="none" stroke-linecap="round" />
          <ellipse cx="18" cy="42" rx="9" ry="6.5" fill="#1a1714" />
          <path d="M14 45 q6 4 12 0 q-2 -6 -6 -6 z" fill="#fff" />
          <path d="M10 40 l-9 3 l9 2 z" fill="#2a2420" />
          <circle cx="15" cy="40" r="1.3" fill="#fff" />
          <!-- feet tucked -->
          <path d="M80 74 l10 3 M84 73 l10 2" stroke="#1a1714" stroke-width="2.5" stroke-linecap="round" />
          <!-- near wing -->
          <path
            class="gs-wing"
            :style="{ animationDelay: g.flap }"
            d="M60 60 C66 30 86 8 116 -2 C102 22 94 42 84 62 Z"
            fill="url(#gs-wing)"
          />
        </svg>
      </div>
    </div>

    <transition name="gs-head">
      <div
        v-if="head && headUrl"
        :key="head.key"
        class="gs-head"
        :class="`gs-head-${head.edge}`"
        :style="head.edge === 'bottom' ? { left: head.pos } : { top: head.pos }"
      >
        <div class="gs-bubble" dir="ltr">Fergie Time! ⏱</div>
        <img :src="headUrl" alt="" class="gs-face" :class="{ round: headRound }" />
      </div>
    </transition>
  </div>

</template>

<style scoped>
.gs-layer {
  position: fixed;
  inset: 0;
  z-index: 31;
  pointer-events: none;
  overflow: hidden;
}

.gs-flock {
  position: absolute;
  left: 0;
  top: calc(32vh - 235px);
  width: 520px;
  height: 470px;
  animation: gs-fly linear forwards;
}
@keyframes gs-fly {
  from { transform: translateX(calc(100vw + 40px)); }
  to { transform: translateX(-560px); }
}
.gs-bird {
  position: absolute;
  filter: drop-shadow(0 10px 10px rgb(0 0 0 / 0.3));
  animation: gs-bob 2s ease-in-out infinite alternate;
}
@keyframes gs-bob { from { translate: 0 -5px; } to { translate: 0 6px; } }
.gs-wing {
  transform-box: view-box;
  transform-origin: 66px 60px;
  animation: gs-flap 0.55s ease-in-out infinite alternate;
}
.gs-wing-far { animation-name: gs-flap-far; }
@keyframes gs-flap { from { transform: scaleY(1); } to { transform: scaleY(-0.55); } }
@keyframes gs-flap-far { from { transform: scaleY(0.9); } to { transform: scaleY(-0.4); } }

.gs-head {
  position: absolute;
  display: flex;
  flex-direction: column;
  align-items: center;
}
.gs-face {
  width: 170px;
  height: 170px;
  object-fit: contain;
  filter: drop-shadow(0 12px 18px rgb(0 0 0 / 0.45));
  animation: gs-chew 0.35s ease-in-out infinite alternate;
}
.gs-face.round {
  object-fit: cover;
  object-position: 50% 30%; /* a portrait's face sits above the middle */
  border-radius: 50%;
  border: 4px solid #fff;
}
@keyframes gs-chew { from { transform: rotate(-4deg) scaleY(1); } to { transform: rotate(4deg) scaleY(0.97); } }
.gs-bubble {
  margin-bottom: 6px;
  padding: 0.35rem 0.8rem;
  border-radius: 1rem;
  font-weight: 800;
  font-size: 0.9rem;
  color: #a0001c;
  background: #fff;
  box-shadow: 0 6px 16px -6px rgb(0 0 0 / 0.45);
  white-space: nowrap;
}
.gs-head-bottom { bottom: -40px; translate: -50% 0; }
.gs-head-left { left: -30px; translate: 0 -50%; rotate: 25deg; }
.gs-head-right { right: -30px; translate: 0 -50%; rotate: -25deg; }

.gs-head-enter-active { transition: transform 0.55s cubic-bezier(0.34, 1.56, 0.64, 1); }
.gs-head-leave-active { transition: transform 0.4s ease-in; }
.gs-head-bottom.gs-head-enter-from, .gs-head-bottom.gs-head-leave-to { transform: translateY(110%); }
.gs-head-left.gs-head-enter-from, .gs-head-left.gs-head-leave-to { transform: translateX(-110%); }
.gs-head-right.gs-head-enter-from, .gs-head-right.gs-head-leave-to { transform: translateX(110%); }


@media (max-width: 640px) {
  .gs-flock { scale: 0.55; transform-origin: 0 50%; }
  .gs-face { width: 120px; height: 120px; }
}
</style>
