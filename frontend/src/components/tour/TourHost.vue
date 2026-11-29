<script setup lang="ts">
/**
 * Draws the running tour: the page blurred and dimmed everywhere except the
 * part being explained, a glowing ring around that part, and the robot with
 * its speech bubble next to it. Mounted once, in App.vue.
 */
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { useTour } from "@/composables/useTour";
import RobotMascot from "@/components/tour/RobotMascot.vue";
import { ROBOT_NAME } from "@/lib/tour/tours";

const { state, current, next, prev, close, go, choose } = useTour();
const route = useRoute();

const PAD = 8; // breathing room around the spotlit element
const vw = ref(window.innerWidth);
const vh = ref(window.innerHeight);
const hole = ref({ top: 0, left: 0, width: 0, height: 0 });
const bubble = ref<HTMLElement | null>(null);
const bubblePos = ref<{ top: number; left: number }>({ top: 0, left: 0 });
const mobile = computed(() => vw.value < 640);
const centered = computed(() => !current.value?.el);

/* ------------------------------------------------------------ geometry */

function measure() {
  vw.value = window.innerWidth;
  vh.value = window.innerHeight;
  const el = current.value?.el;
  if (!el || !el.isConnected) {
    hole.value = { top: vh.value / 2, left: vw.value / 2, width: 0, height: 0 };
  } else {
    const r = el.getBoundingClientRect();
    // Clamp to the viewport: a tall table must not push the ring off-screen.
    const top = Math.max(r.top - PAD, 6);
    const left = Math.max(r.left - PAD, 6);
    const bottom = Math.min(r.bottom + PAD, vh.value - 6);
    const right = Math.min(r.right + PAD, vw.value - 6);
    hole.value = { top, left, width: Math.max(right - left, 0), height: Math.max(bottom - top, 0) };
  }
  placeBubble();
}

function placeBubble() {
  const b = bubble.value;
  if (!b || mobile.value) return;
  const bw = b.offsetWidth;
  const bh = b.offsetHeight;
  const GAP = 18;
  const ROBOT = 56; // the robot peeks out above the bubble
  const h = hole.value;
  const clampX = (x: number) => Math.min(Math.max(x, 12), vw.value - bw - 12);
  const clampY = (y: number) => Math.min(Math.max(y, 12 + ROBOT), vh.value - bh - 12);

  if (centered.value) {
    bubblePos.value = { top: clampY((vh.value - bh) / 2 + 40), left: (vw.value - bw) / 2 };
    return;
  }
  const want = current.value?.placement ?? "auto";
  const below = vh.value - (h.top + h.height);
  const above = h.top;
  const leftSpace = h.left;
  const rightSpace = vw.value - (h.left + h.width);
  // Centre on the element, but keep the bubble near its right edge (RTL).
  const alignX = clampX(h.left + h.width - bw);

  const fits = {
    bottom: below >= bh + GAP + ROBOT,
    top: above >= bh + GAP + ROBOT,
    left: leftSpace >= bw + GAP,
    right: rightSpace >= bw + GAP,
  };
  const order: ("bottom" | "top" | "left" | "right")[] =
    want !== "auto" ? [want, "bottom", "top", "left", "right"] : ["bottom", "top", "left", "right"];
  const side = order.find((s) => fits[s]);

  if (side === "bottom") bubblePos.value = { top: h.top + h.height + GAP + ROBOT, left: alignX };
  else if (side === "top") bubblePos.value = { top: h.top - GAP - bh, left: alignX };
  else if (side === "left") bubblePos.value = { top: clampY(h.top), left: h.left - GAP - bw };
  else if (side === "right") bubblePos.value = { top: clampY(h.top), left: h.left + h.width + GAP };
  // Bigger than the room around it: sit over its lower corner.
  else bubblePos.value = { top: vh.value - bh - 16, left: clampX(16) };
}

/* Follow the element while the page scrolls, resizes or re-renders. */
let raf = 0;
let last = "";
function loop() {
  const el = current.value?.el;
  const r = el?.getBoundingClientRect();
  const key = r ? `${r.top}|${r.left}|${r.width}|${r.height}|${window.innerWidth}|${window.innerHeight}` : `c|${window.innerWidth}|${window.innerHeight}`;
  if (key !== last) {
    last = key;
    measure();
  }
  raf = requestAnimationFrame(loop);
}

async function focusStep() {
  const el = current.value?.el;
  if (el) {
    const r = el.getBoundingClientRect();
    const out = r.top < 70 || r.bottom > window.innerHeight - 40;
    if (out) el.scrollIntoView({ behavior: "smooth", block: r.height > window.innerHeight * 0.6 ? "start" : "center" });
  }
  await nextTick();
  last = "";
  measure();
}

watch(
  () => [state.open, state.index] as const,
  ([open]) => {
    cancelAnimationFrame(raf);
    if (!open) return;
    focusStep();
    raf = requestAnimationFrame(loop);
  },
);

// Leaving the page ends its tour.
watch(() => route.fullPath, () => state.open && close());

/* ------------------------------------------------------------ the words */

/** `**bold**` and line breaks, split into words so they can appear one by one. */
const words = computed(() => {
  const src = current.value?.body ?? "";
  const out: { t: string; b: boolean; br?: boolean }[] = [];
  src.split(/(\*\*[^*]+\*\*)/g).forEach((chunk) => {
    const bold = chunk.startsWith("**") && chunk.endsWith("**");
    const txt = bold ? chunk.slice(2, -2) : chunk;
    txt.split(/(\n)/).forEach((line) => {
      if (line === "\n") out.push({ t: "", b: false, br: true });
      else line.split(/(\s+)/).forEach((w) => w && out.push({ t: w, b: bold }));
    });
  });
  return out;
});

const talking = ref(false);
let talkTimer = 0;
watch(
  () => [state.open, state.index],
  () => {
    talking.value = true;
    clearTimeout(talkTimer);
    talkTimer = window.setTimeout(() => (talking.value = false), Math.min(words.value.length * 45 + 300, 4000));
  },
);

const mood = computed(() => {
  const m = current.value?.mood ?? "talk";
  if (m === "talk" && !talking.value) return "talk";
  return m;
});

const isLast = computed(() => state.index === state.steps.length - 1);

/* ------------------------------------------------------------ keyboard */

function onKey(e: KeyboardEvent) {
  if (!state.open) return;
  if (e.key === "Escape") close();
  // RTL: «next» is to the left.
  else if (e.key === "ArrowLeft" || e.key === "Enter") current.value?.choice ? choose(true) : next();
  else if (e.key === "ArrowRight") prev();
  else return;
  e.preventDefault();
}
window.addEventListener("keydown", onKey);
onBeforeUnmount(() => {
  window.removeEventListener("keydown", onKey);
  cancelAnimationFrame(raf);
});

const panels = computed(() => {
  const h = hole.value;
  return [
    { top: 0, left: 0, width: vw.value, height: h.top },
    { top: h.top + h.height, left: 0, width: vw.value, height: Math.max(vh.value - h.top - h.height, 0) },
    { top: h.top, left: 0, width: h.left, height: h.height },
    { top: h.top, left: h.left + h.width, width: Math.max(vw.value - h.left - h.width, 0), height: h.height },
  ];
});
</script>

<template>
  <Teleport to="body">
    <transition name="tour-fade">
      <div v-if="state.open && current" class="tour-root" dir="rtl" role="dialog" aria-modal="true" :aria-label="current.title">
        <!-- Blur + dim everywhere but the hole -->
        <div
          v-for="(p, i) in panels"
          :key="i"
          class="tour-veil"
          :style="{ top: p.top + 'px', left: p.left + 'px', width: p.width + 'px', height: p.height + 'px' }"
        ></div>
        <!-- Catches clicks inside the hole too: during a tour nothing on the page fires -->
        <div
          class="tour-block"
          :style="{ top: hole.top + 'px', left: hole.left + 'px', width: hole.width + 'px', height: hole.height + 'px' }"
          @click="current.choice ? undefined : next()"
        ></div>
        <div
          v-if="!centered"
          key="ring"
          class="tour-ring"
          :style="{ top: hole.top + 'px', left: hole.left + 'px', width: hole.width + 'px', height: hole.height + 'px' }"
        ></div>

        <!-- Welcome / goodbye: the robot in the middle, big -->
        <div
          v-if="centered && !mobile"
          key="robot-big"
          class="tour-robot-big"
          :style="{ top: bubblePos.top - 150 + 'px', left: vw / 2 - 66 + 'px' }"
        >
          <RobotMascot :mood="mood" :size="132" :idle="!talking" />
        </div>

        <div
          ref="bubble"
          :key="`bubble-${state.index}`"
          class="tour-bubble"
          :class="{ 'is-mobile': mobile, 'is-centered': centered }"
          :style="mobile ? {} : { top: bubblePos.top + 'px', left: bubblePos.left + 'px' }"
        >
          <div v-if="!centered || mobile" class="tour-robot-small">
            <RobotMascot :mood="mood" :size="64" :idle="!talking" />
          </div>

          <p class="text-[11px] text-brand-600 font-semibold mb-1">
            {{ ROBOT_NAME }}
            <span class="text-slate-400 font-normal">· {{ state.tour?.title }}</span>
          </p>
          <h3 class="font-bold text-ink text-base leading-7">{{ current.title }}</h3>
          <p class="text-sm text-slate-600 leading-7 mt-1.5 tour-words">
            <template v-for="(w, i) in words" :key="i">
              <br v-if="w.br" />
              <span v-else :class="{ 'font-bold text-ink': w.b }" :style="{ animationDelay: i * 22 + 'ms' }">{{ w.t }}</span>
            </template>
          </p>

          <!-- progress -->
          <div class="flex items-center gap-1 mt-4 flex-wrap" aria-hidden="true">
            <button
              v-for="(_, i) in state.steps"
              :key="i"
              class="h-1.5 rounded-full transition-all"
              :class="i === state.index ? 'w-5 bg-brand-500' : i < state.index ? 'w-1.5 bg-brand-500/50' : 'w-1.5 bg-slate-200'"
              @click="go(i)"
            ></button>
            <span class="mr-auto text-[11px] text-slate-400 ltr-nums">{{ (state.index + 1).toLocaleString("fa-IR") }} از {{ state.steps.length.toLocaleString("fa-IR") }}</span>
          </div>

          <div class="flex items-center gap-2 mt-3">
            <button v-if="!isLast" class="text-xs text-slate-400 hover:text-slate-600 px-1" @click="close">
              رد کردن راهنما
            </button>
            <div class="mr-auto flex items-center gap-2">
              <button
                v-if="state.index > 0"
                class="text-sm rounded-xl px-3 py-1.5 bg-slate-100 text-slate-600 hover:bg-slate-200 transition"
                @click="prev"
              >قبلی</button>
              <template v-if="current.choice">
                <button
                  class="text-sm rounded-xl px-3 py-1.5 bg-slate-100 text-slate-600 hover:bg-slate-200 transition"
                  @click="choose(false)"
                >{{ current.choice.no }}</button>
                <button
                  class="text-sm rounded-xl px-4 py-1.5 bg-brand-500 text-white hover:bg-brand-600 transition font-medium"
                  @click="choose(true)"
                >{{ current.choice.yes }}</button>
              </template>
              <button
                v-else
                class="text-sm rounded-xl px-4 py-1.5 bg-brand-500 text-white hover:bg-brand-600 transition font-medium"
                @click="next"
              >{{ isLast ? "متوجه شدم!" : state.index === 0 ? "بزن بریم" : "بعدی" }}</button>
            </div>
          </div>
        </div>
      </div>
    </transition>
  </Teleport>
</template>

<style scoped>
.tour-root { position: fixed; inset: 0; z-index: 200; pointer-events: none; }
.tour-veil,
.tour-block,
.tour-ring {
  position: fixed;
  pointer-events: auto;
  transition: top .35s cubic-bezier(.2,.8,.3,1), left .35s cubic-bezier(.2,.8,.3,1),
              width .35s cubic-bezier(.2,.8,.3,1), height .35s cubic-bezier(.2,.8,.3,1);
}
.tour-veil {
  background: rgba(15, 23, 42, .42);
  backdrop-filter: blur(5px) saturate(.8);
  -webkit-backdrop-filter: blur(5px) saturate(.8);
}
.tour-block { background: transparent; cursor: pointer; }
.tour-ring {
  pointer-events: none;
  border-radius: 18px;
  border: 2px solid rgb(var(--c-brand-500, 59 111 237));
  box-shadow: 0 0 0 4px rgb(var(--c-brand-500, 59 111 237) / .25), 0 0 28px rgb(var(--c-brand-500, 59 111 237) / .45);
  animation: tour-pulse 1.8s ease-in-out infinite;
}
@keyframes tour-pulse {
  0%, 100% { box-shadow: 0 0 0 4px rgb(var(--c-brand-500, 59 111 237) / .25), 0 0 24px rgb(var(--c-brand-500, 59 111 237) / .35); }
  50% { box-shadow: 0 0 0 8px rgb(var(--c-brand-500, 59 111 237) / .12), 0 0 36px rgb(var(--c-brand-500, 59 111 237) / .55); }
}

.tour-bubble {
  position: fixed;
  pointer-events: auto;
  width: 360px;
  max-width: calc(100vw - 24px);
  background: rgb(var(--c-surface));
  border-radius: 22px;
  padding: 18px 20px 14px;
  padding-right: 20px;
  box-shadow: 0 20px 60px -12px rgba(0,0,0,.45);
  animation: tour-pop .32s cubic-bezier(.2,.8,.3,1.2);
  transition: top .35s cubic-bezier(.2,.8,.3,1), left .35s cubic-bezier(.2,.8,.3,1);
}
.tour-bubble.is-centered { width: 420px; text-align: center; }
.tour-bubble.is-centered .tour-words { text-align: center; }
.tour-bubble.is-mobile {
  left: 12px !important;
  right: 12px;
  bottom: calc(12px + env(safe-area-inset-bottom));
  top: auto !important;
  width: auto;
}
@keyframes tour-pop { from { opacity: 0; transform: translateY(10px) scale(.96); } to { opacity: 1; transform: none; } }

.tour-robot-small { position: absolute; top: -58px; right: 10px; }
.tour-robot-big { position: fixed; pointer-events: none; transition: top .35s ease; animation: tour-pop .5s cubic-bezier(.2,.8,.3,1.3); }

.tour-words span { opacity: 0; animation: tour-word .25s ease forwards; }
@keyframes tour-word { from { opacity: 0; filter: blur(3px); } to { opacity: 1; filter: none; } }

.tour-fade-enter-active, .tour-fade-leave-active { transition: opacity .25s ease; }
.tour-fade-enter-from, .tour-fade-leave-to { opacity: 0; }

@media (prefers-reduced-motion: reduce) {
  .tour-words span { animation: none; opacity: 1; }
  .tour-ring { animation: none; }
}
</style>
