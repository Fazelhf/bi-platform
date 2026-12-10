<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";

/**
 * A headline figure: the number counts up when it changes, the change against
 * the previous range sits under it in green or red, and a sparkline of the
 * last months runs along the bottom.
 */
const props = withDefaults(defineProps<{
  label: string;
  value: number | null;
  format: (n: number) => string;
  prev?: number | null;
  /** For figures where down is good (مرجوعی، مطالبات). */
  lowerIsBetter?: boolean;
  /** Compare as a difference in points rather than a percent change. */
  points?: boolean;
  spark?: number[];
  accent?: string;
  sub?: string;
  missing?: string;
  /** Clicking opens the detail behind the figure. */
  action?: boolean;
}>(), { action: false, prev: null, lowerIsBetter: false, points: false, spark: () => [], accent: "#3b6fed", sub: "", missing: "" });

const FA = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 1 });
const shown = ref(0);
let raf = 0;

watch(() => props.value, (to) => {
  cancelAnimationFrame(raf);
  if (to == null) return;
  const from = shown.value, t0 = performance.now(), dur = 700;
  const step = (t: number) => {
    const k = Math.min(1, (t - t0) / dur);
    shown.value = from + (to - from) * (1 - Math.pow(1 - k, 3));
    if (k < 1) raf = requestAnimationFrame(step);
  };
  raf = requestAnimationFrame(step);
}, { immediate: true });
onBeforeUnmount(() => cancelAnimationFrame(raf));

/**
 * The figure never gets cut to «۱۲۳…»: if it is wider than the tile it
 * steps its font down until it fits (a billion in rials on a narrow tile).
 */
const num = ref<HTMLElement | null>(null);
function fit() {
  const el = num.value;
  if (!el) return;
  el.style.fontSize = "";
  let px = parseFloat(getComputedStyle(el).fontSize);
  while (el.scrollWidth > el.clientWidth + 1 && px > 12) {
    px -= 1;
    el.style.fontSize = `${px}px`;
  }
}
let ro: ResizeObserver | null = null;
onMounted(() => {
  ro = new ResizeObserver(() => fit());
  if (num.value) ro.observe(num.value);
  fit();
});
onBeforeUnmount(() => ro?.disconnect());
// Fit to the final figure, not to every frame of the count-up.
watch(() => [props.value, props.format], () => nextTick(() => requestAnimationFrame(() => setTimeout(fit, 760))));

const delta = computed(() => {
  const { value: v, prev: p } = props;
  if (v == null || p == null) return null;
  if (props.points) return { d: v - p, text: `${FA.format(Math.abs(v - p))} واحد درصد` };
  if (!p) return null;
  const d = ((v - p) / Math.abs(p)) * 100;
  return { d, text: `${FA.format(Math.abs(Math.round(d * 10) / 10))}٪` };
});
const good = computed(() => delta.value && (props.lowerIsBetter ? delta.value.d < 0 : delta.value.d > 0));

/** The sparkline as an SVG path, scaled into a 100×28 box. */
const path = computed(() => {
  const s = props.spark;
  if (s.length < 2) return "";
  const max = Math.max(...s), min = Math.min(...s), span = max - min || 1;
  return s.map((v, i) => `${i ? "L" : "M"}${(i / (s.length - 1)) * 100},${26 - ((v - min) / span) * 24}`).join(" ");
});
</script>

<template>
  <div class="kpi group relative overflow-hidden bg-surface rounded-card shadow-soft p-4 min-w-0"
       :class="action ? 'cursor-pointer hover:ring-2 hover:ring-sky-200' : ''"
       :role="action ? 'button' : undefined" :tabindex="action ? 0 : undefined">
    <span class="absolute top-0 right-0 h-full w-1 rounded-l" :style="{ background: accent }" />
    <span v-if="action" class="absolute top-3 left-3 text-[10px] text-sky-600 opacity-0 group-hover:opacity-100 transition-opacity">جزئیات ←</span>
    <p class="text-xs text-slate-500 truncate">{{ label }}</p>
    <p ref="num" class="text-xl lg:text-2xl font-extrabold text-ink mt-1 ltr-nums whitespace-nowrap overflow-hidden leading-tight">
      <template v-if="value == null">—</template>
      <template v-else>{{ format(shown) }}</template>
    </p>
    <p v-if="value == null && missing" class="text-[11px] text-amber-600 mt-1">{{ missing }}</p>
    <p v-else-if="delta" class="text-[11px] mt-1 font-medium" :class="good ? 'text-emerald-600' : delta.d === 0 ? 'text-slate-400' : 'text-red-500'">
      {{ delta.d > 0 ? "▲" : delta.d < 0 ? "▼" : "●" }} {{ delta.text }}
      <span class="text-slate-400 font-normal">نسبت به دوره‌ی قبل</span>
    </p>
    <p v-if="sub" class="text-[11px] text-slate-400 mt-0.5 truncate">{{ sub }}</p>
    <svg v-if="path" viewBox="0 0 100 28" preserveAspectRatio="none" class="absolute bottom-0 left-0 w-1/2 h-8 opacity-60 pointer-events-none">
      <path :d="path" fill="none" :stroke="accent" stroke-width="1.6" vector-effect="non-scaling-stroke" />
    </svg>
  </div>
</template>

<style scoped>
.kpi { transition: transform .2s ease; }
.kpi:hover { transform: translateY(-2px); }
</style>
