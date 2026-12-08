<script setup lang="ts">
import { computed, getCurrentInstance, ref, watch } from "vue";
import type { EChartsOption } from "echarts";
import { useChart } from "@/composables/useChart";
import { useUiStore } from "@/stores/ui";
import {
  AXIS, TOOLTIP, barGradient, barRadius, compact, labelColor, mutedColor,
  seriesColor, surfaceColor,
} from "./theme";

/**
 * One chart for the workbook's chart sheets: 1..n series over shared
 * categories, as bars or a pie. Styling follows the CEO's chosen theme.
 */
/**
 * What this chart measures, so it can be re-drawn across several months in a
 * close-up. A chart without a `compare` spec simply shows no compare button —
 * the pie of volume share, for instance, has no single metric to line up.
 */
export interface CompareSpec {
  scope: "people" | "teams" | "provinces";
  metrics: { key: string; label: string; percent?: boolean }[];
}

const props = withDefaults(defineProps<{
  title: string;
  categories: string[];
  series: { name: string; values: (number | null)[] }[];
  kind?: "bar" | "pie";
  height?: number;
  percent?: boolean;
  compare?: CompareSpec | null;
  /**
   * A second measure drawn as a line on its own axis beside the bars — «سود
   * فروش» in rial next to «درصد سود فروش» in percent. The bars stay the
   * emphasis; the line gives the amount behind each percentage.
   */
  lines?: { name: string; values: (number | null)[] }[];
  linePercent?: boolean;
}>(), { kind: "bar", height: 240, percent: false, compare: null, lines: () => [], linePercent: false });

const emit = defineEmits<{
  (e: "compare", spec: CompareSpec, title: string): void;
  /** A click on a category (its bar, its label or the space above it) or a pie slice. */
  (e: "pick", p: { name: string; index: number }): void;
}>();
/** Only a page that listens for `pick` gets clickable charts and a hand cursor. */
const pickable = !!getCurrentInstance()?.vnode.props?.onPick;

const ui = useUiStore();

/**
 * Every value zero or missing: a field nobody keys (تماس، مشتری جدید) drew an
 * empty 0–1 axis that read as «everyone scored zero». Say what it is instead.
 */
const empty = computed(() =>
  [...props.series, ...props.lines].every((s) => s.values.every((v) => !v)),
);
const el = ref<HTMLElement | null>(null);

const option = computed<EChartsOption>(() => {
  // Re-read the theme so switching it re-renders every chart.
  void ui.chartTheme;
  const fmt = (v: number) => (props.percent ? `${Math.round(v * 10) / 10}٪` : compact(v));

  if (props.kind === "pie") {
    // Slices worth nothing still drew a label ("پارسا مروتی ۰٪") that collided
    // with its neighbours, and the names were already in the legend below —
    // so the labels now carry only the value and the legend names them.
    const slices = props.categories
      .map((name, i) => ({ name, value: Number(props.series[0]?.values[i] ?? 0), i }))
      .filter((s) => s.value > 0);

    return {
      tooltip: { ...TOOLTIP, trigger: "item", formatter: (p: any) => `${p.name}: ${fmt(p.value)}` },
      legend: {
        type: "scroll",
        bottom: 0,
        itemWidth: 9,
        itemHeight: 9,
        textStyle: { fontSize: 10, color: mutedColor() },
        pageTextStyle: { color: mutedColor() },
      },
      series: [{
        type: "pie",
        radius: ["45%", "68%"],
        center: ["50%", "42%"],
        minAngle: 4,             // a 1% slice stays clickable
        avoidLabelOverlap: true,
        itemStyle: {
          borderRadius: 6,
          // Match the card, not white — otherwise dark mode gets bright seams.
          borderColor: surfaceColor(),
          borderWidth: 2,
        },
        label: { fontSize: 10, color: labelColor(), formatter: (p: any) => fmt(p.value) },
        labelLine: { length: 6, length2: 6, lineStyle: { color: mutedColor() } },
        data: slices.map((s) => ({
          name: s.name, value: s.value,
          itemStyle: { color: seriesColor(s.i) },
        })),
      }],
    };
  }

  const lines = props.lines ?? [];
  const lineFmt = (v: number) => (props.linePercent ? `${Math.round(v * 10) / 10}٪` : compact(v));
  const multi = props.series.length + lines.length > 1;
  const barAxis = { ...AXIS.value, axisLabel: { ...AXIS.value.axisLabel, formatter: (v: number) => fmt(v) } };
  return {
    grid: { top: multi ? 34 : 26, right: lines.length ? 50 : 14, bottom: 46, left: 46 },
    tooltip: {
      ...TOOLTIP, trigger: "axis",
      // Bars and line are in different units, so each row is formatted by
      // which of the two it belongs to.
      formatter: (items: any) => {
        const rows = (Array.isArray(items) ? items : [items]);
        const head = rows[0]?.axisValueLabel ?? "";
        return [head, ...rows.map((r: any) =>
          `${r.marker}${r.seriesName}: ${r.seriesIndex < props.series.length ? fmt(Number(r.value ?? 0)) : lineFmt(Number(r.value ?? 0))}`,
        )].join("<br/>");
      },
    },
    legend: multi
      ? { top: 0, itemWidth: 10, itemHeight: 10, textStyle: { fontSize: 11, color: mutedColor() } }
      : undefined,
    xAxis: { ...AXIS.category, data: props.categories,
      axisLabel: { ...AXIS.category.axisLabel, rotate: 38, fontSize: 10 } },
    yAxis: lines.length
      ? [barAxis, {
          ...AXIS.value, splitLine: { show: false },
          axisLabel: { ...AXIS.value.axisLabel, formatter: (v: number) => lineFmt(v) },
        }]
      : barAxis,
    series: [
      ...props.series.map((s, i) => ({
        name: s.name,
        type: "bar" as const,
        data: s.values,
        barMaxWidth: 30,
        itemStyle: {
          color: barGradient(seriesColor(i)),
          borderRadius: [barRadius(), barRadius(), 0, 0],
        },
      })),
      ...lines.map((s, i) => ({
        name: s.name,
        type: "line" as const,
        yAxisIndex: 1,
        data: s.values,
        // Straight segments: a smoothed curve bulges past the real points
        // between them, and this line has to read as exact amounts.
        smooth: false,
        symbol: "circle",
        symbolSize: 7,
        lineStyle: { width: 2 },
        itemStyle: { color: seriesColor(props.series.length + i) },
      })),
    ],
  };
});

const { chart } = useChart(el, option);

watch(chart, (c) => {
  if (!c || !pickable) return;
  const zr = c.getZr();
  // Our handlers only — a bare `off` would also strip ECharts' own.
  c.on("click", (p: any) => {
    if (props.kind === "pie" && p.componentType === "series") emit("pick", { name: p.name, index: props.categories.indexOf(p.name) });
  });
  const at = (e: any): number | null => {
    if (props.kind === "pie") return null;
    const h = c.getHeight();
    if (!c.containPixel({ gridIndex: 0 }, [e.offsetX, Math.min(Math.max(e.offsetY, 30), h - 50)])) return null;
    const v = c.convertFromPixel({ gridIndex: 0 } as any, [e.offsetX, e.offsetY]) as unknown as number[];
    const i = Math.round(v[0]);
    return i >= 0 && i < props.categories.length ? i : null;
  };
  zr.on("click", (e: any) => {
    const i = at(e);
    if (i != null) emit("pick", { name: props.categories[i], index: i });
  });
  zr.on("mousemove", (e: any) => {
    if (props.kind !== "pie") zr.setCursorStyle(at(e) != null ? "pointer" : "default");
  });
}, { immediate: true });
</script>

<template>
  <div class="bg-surface rounded-card shadow-soft p-4 relative group" data-tour="chart" :data-chart-kind="kind" :data-chart-percent="percent ? 1 : null">
    <h3 class="text-sm font-semibold text-ink mb-1 text-center">{{ title }}</h3>

    <!-- Opens this one chart across several months. Kept quiet until hover so
         twenty cards do not each shout a button. -->
    <button
      v-if="compare"
      class="absolute top-3 left-3 text-[11px] rounded-lg px-2 py-1 bg-slate-100 text-slate-500
             opacity-0 group-hover:opacity-100 focus:opacity-100 hover:bg-slate-200 hover:text-ink
             transition-opacity no-print"
      title="مقایسه این نمودار در چند ماه"
      @click="emit('compare', compare, title)"
    >مقایسه ماه‌ها</button>

    <div class="relative">
      <div ref="el" :style="{ height: height + 'px' }" :class="empty ? 'opacity-30' : ''"></div>
      <p v-if="empty" class="absolute inset-0 flex items-center justify-center text-xs text-slate-400">
        برای این دوره ثبت نشده است
      </p>
    </div>
  </div>
</template>
