<script setup lang="ts">
/**
 * «چی تازه است؟» — the robot's announcement after an update, shown once per
 * announcement to each person (remembered in this browser). Mounted in the
 * app shell, so it appears on the first page after the new version loads.
 *
 * A new announcement: give it a new ID and new slides; everyone who saw the
 * last one sees this one once.
 */
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { useAuthStore } from "@/stores/auth";
import { store } from "@/lib/storage";
import { useTour } from "@/composables/useTour";
import { ROBOT_NAME } from "@/lib/tour/tours";
import RobotMascot from "@/components/tour/RobotMascot.vue";

const ID = "2026-11-yara-and-insights";
const SEEN_KEY = "whatsnew.seen";

const auth = useAuthStore();
const router = useRouter();
const { state: tour } = useTour();

/** تحلیل هوشمند is for the CEO, administrators and managers (router guard). */
const canInsights = computed(
  () => auth.isExecutive || ["admin", "manager"].includes(auth.me?.role ?? ""),
);
const firstName = computed(() => auth.me?.display_name_fa?.split(" ")[0] ?? "");

interface Slide {
  mood: "wave" | "talk" | "happy" | "point";
  badge: string;
  title: string;
  lines: string[];
}

const slides = computed<Slide[]>(() => {
  const out: Slide[] = [
    {
      mood: "wave",
      badge: "یه دوست تازه",
      title: `سلام${firstName.value ? " " + firstName.value : ""}! من ${ROBOT_NAME}م 👋`,
      lines: [
        "از امروز دستیار هوشمند تو توی این سامانه‌ام.",
        "هر جا گیج شدی، دکمه‌ی **راهنما** بالای صفحه رو بزن تا بیام و قسمت‌به‌قسمت صفحه رو برات توضیح بدم؛ حتی نمودارها رو یکی‌یکی!",
        "قول می‌دم پرحرفی نکنم… خیلی 😄",
      ],
    },
  ];
  if (canInsights.value) {
    out.push({
      mood: "happy",
      badge: "به‌روزرسانی جدید",
      title: "تحلیل هوشمند حسابی باهوش‌تر شده 🧠✨",
      lines: [
        "📋 **گزارش مدیریتی**: خلاصه، اقدام‌های پیشنهادی و جدول هر بخش، با **چاپ / PDF** برای جلسه.",
        "🔍 حالا **فاکتورهای آرپا**، **CRM**، **بازرگانی** و **تولید** رو هم تحلیل می‌کنه.",
        "💬 «بپرس» زبون خودمونی رو می‌فهمه، حتی با **غلط تایپی**! مثلاً «فروش تهران تو مهر چقد بود؟»",
      ],
    });
  }
  return out;
});

const open = ref(false);
const i = ref(0);
const slide = computed(() => slides.value[i.value]);
const last = computed(() => i.value === slides.value.length - 1);

function seen(): string[] {
  return store.getJSON<string[]>(SEEN_KEY, []);
}

function finish() {
  store.setJSON(SEEN_KEY, [...seen().filter((x) => x !== ID), ID]);
  open.value = false;
  tour.held = false; // the page's own tour may start now
}

function goInsights() {
  finish();
  router.push({ name: "insights" });
}

function onKey(e: KeyboardEvent) {
  if (!open.value) return;
  if (e.key === "Escape") finish();
}

let timer = 0;
onMounted(() => {
  if (!auth.me || seen().includes(ID)) return;
  // Hold the page tour back: this comes first, then the page's own tour.
  tour.held = true;
  timer = window.setTimeout(() => (open.value = true), 600);
  window.addEventListener("keydown", onKey);
});
onBeforeUnmount(() => {
  clearTimeout(timer);
  window.removeEventListener("keydown", onKey);
});

/** `**bold**` → <b>, the rest escaped. */
function rich(s: string): string {
  const esc = s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);
  return esc.replace(/\*\*([^*]+)\*\*/g, '<b class="text-ink font-bold">$1</b>');
}
</script>

<template>
  <Teleport to="body">
    <transition name="wn-fade">
      <div v-if="open && slide" class="wn-root" dir="rtl" role="dialog" aria-modal="true" :aria-label="slide.title">
        <div class="wn-veil" @click="finish"></div>

        <div class="wn-card" :key="i">
          <!-- confetti, just for the fun of it -->
          <span v-for="n in 14" :key="n" class="wn-confetti" :style="{ '--n': n }" aria-hidden="true"></span>

          <div class="wn-robot">
            <RobotMascot :mood="slide.mood" :size="120" />
          </div>

          <span class="inline-block text-[11px] font-semibold rounded-full px-2.5 py-0.5 bg-brand-500/10 text-brand-600">
            {{ slide.badge }}
          </span>
          <h2 class="text-lg font-extrabold text-ink mt-2 leading-8">{{ slide.title }}</h2>
          <ul class="mt-3 space-y-2 text-right">
            <li v-for="(l, k) in slide.lines" :key="k" class="wn-line text-sm text-slate-600 leading-7"
                :style="{ animationDelay: 150 + k * 140 + 'ms' }" v-html="rich(l)"></li>
          </ul>

          <div v-if="slides.length > 1" class="flex justify-center gap-1.5 mt-4" aria-hidden="true">
            <span v-for="(_, k) in slides" :key="k" class="h-1.5 rounded-full transition-all"
                  :class="k === i ? 'w-5 bg-brand-500' : 'w-1.5 bg-slate-200'"></span>
          </div>

          <div class="flex items-center gap-2 mt-5">
            <button class="text-xs text-slate-400 hover:text-slate-600 px-1" @click="finish">بستن</button>
            <div class="mr-auto flex items-center gap-2">
              <button v-if="i > 0" class="text-sm rounded-xl px-3 py-1.5 bg-slate-100 text-slate-600 hover:bg-slate-200 transition" @click="i--">قبلی</button>
              <button v-if="!last" class="text-sm rounded-xl px-4 py-1.5 bg-brand-500 text-white hover:bg-brand-600 transition font-medium" @click="i++">
                خب، دیگه چی؟
              </button>
              <template v-else>
                <button v-if="canInsights" class="text-sm rounded-xl px-4 py-1.5 bg-brand-500 text-white hover:bg-brand-600 transition font-medium" @click="goInsights">
                  بریم ببینیم! 🚀
                </button>
                <button v-else class="text-sm rounded-xl px-4 py-1.5 bg-brand-500 text-white hover:bg-brand-600 transition font-medium" @click="finish">
                  خوشبختم یارا! 🤝
                </button>
              </template>
            </div>
          </div>
        </div>
      </div>
    </transition>
  </Teleport>
</template>

<style scoped>
.wn-root { position: fixed; inset: 0; z-index: 210; display: flex; align-items: center; justify-content: center; padding: 16px; }
.wn-veil {
  position: absolute; inset: 0;
  background: rgba(15, 23, 42, .45);
  backdrop-filter: blur(6px) saturate(.8);
  -webkit-backdrop-filter: blur(6px) saturate(.8);
}
.wn-card {
  position: relative;
  width: 440px; max-width: 100%;
  margin-top: 70px;
  background: rgb(var(--c-surface));
  border-radius: 26px;
  padding: 64px 24px 18px;
  text-align: center;
  box-shadow: 0 24px 70px -14px rgba(0,0,0,.5);
  animation: wn-pop .45s cubic-bezier(.2,.8,.3,1.3);
}
.wn-robot { position: absolute; top: -96px; left: 50%; transform: translateX(-50%); }
@keyframes wn-pop { from { opacity: 0; transform: translateY(16px) scale(.94); } to { opacity: 1; transform: none; } }

.wn-line { opacity: 0; animation: wn-line .4s ease forwards; }
@keyframes wn-line { from { opacity: 0; transform: translateX(-8px); } to { opacity: 1; transform: none; } }

.wn-confetti {
  position: absolute; top: 30px; left: 50%;
  width: 7px; height: 11px; border-radius: 2px;
  background: hsl(calc(var(--n) * 37deg) 85% 60%);
  opacity: 0;
  animation: wn-confetti 1.4s cubic-bezier(.2,.7,.4,1) forwards;
  animation-delay: calc(var(--n) * 25ms);
  pointer-events: none;
}
@keyframes wn-confetti {
  0% { opacity: 1; transform: translate(0, 0) rotate(0); }
  100% {
    opacity: 0;
    transform: translate(calc((var(--n) - 7.5) * 26px), calc(-100px + var(--n) * 5px)) rotate(calc(var(--n) * 70deg));
  }
}

.wn-fade-enter-active, .wn-fade-leave-active { transition: opacity .25s ease; }
.wn-fade-enter-from, .wn-fade-leave-to { opacity: 0; }

@media (prefers-reduced-motion: reduce) {
  .wn-line { animation: none; opacity: 1; }
  .wn-confetti { display: none; }
}
</style>
