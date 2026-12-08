<script setup lang="ts">
import { ref, toRef, watch } from "vue";
import type { EChartsOption } from "@/lib/echarts";
import { useChart } from "@/composables/useChart";

/**
 * One card of the channel dashboards: a title, an optional one-line note, and
 * any ECharts option.
 *
 * Clicking must be easy, so on bar and line charts the whole column (or row)
 * of a category is the target — its label, the gap beside a short bar, the
 * empty space above it — not only the bar itself. Pies, maps and treemaps
 * report the slice, region or tile. Either way it comes back as `pick`.
 */
export interface Pick { name: string; data: any; dataIndex: number; seriesName?: string; seriesType?: string }

const props = withDefaults(defineProps<{
  title: string;
  note?: string;
  option: EChartsOption;
  height?: number;
  /** Shown over a faded chart instead of an axis that reads «everyone zero». */
  emptyText?: string | null;
  /** Clicking does something: hand cursor and the hint under the title. */
  hint?: string;
  /** The whole chart is one target (a gauge has nothing else to hit). */
  whole?: boolean;
}>(), { note: "", height: 280, emptyText: null, hint: "", whole: false });

const emit = defineEmits<{ (e: "pick", p: Pick): void }>();

const el = ref<HTMLElement | null>(null);
const { chart } = useChart(el, toRef(props, "option"));

/** The category axis of a grid chart, and which way it runs. */
function categoryAxis(): { dir: "x" | "y"; data: string[] } | null {
  const o: any = props.option;
  const first = (a: any) => (Array.isArray(a) ? a[0] : a);
  const x = first(o?.xAxis), y = first(o?.yAxis);
  if (x?.type === "category" && Array.isArray(x.data) && o?.series?.[0]?.type !== "heatmap") return { dir: "x", data: x.data };
  if (y?.type === "category" && Array.isArray(y.data) && o?.series?.[0]?.type !== "heatmap") return { dir: "y", data: y.data };
  return null;
}

// Our own handlers, kept so that only *they* are removed on a re-bind. A bare
// `zr.off("click")` also strips ECharts' internal zrender listeners — the
// ones that turn a click on a slice, region or tile into a series event and
// a pointer move into a tooltip — which left every pie, map, treemap and
// heatmap here dead to clicks.
let bound: { c: any; zr: any; series: any; click: any; move: any } | null = null;

watch(chart, (c) => {
  if (bound) {
    bound.c.off("click", bound.series);
    bound.zr.off("click", bound.click);
    bound.zr.off("mousemove", bound.move);
    bound = null;
  }
  if (!c) return;
  const zr = c.getZr();

  // Pies, maps, treemaps, heatmaps, gauges: the mark itself.
  const series = (p: any) => {
    if ((props.whole || categoryAxis()) && p.componentType === "series") return; // handled below
    if (p.componentType === "series") {
      emit("pick", { name: p.name, data: p.data, dataIndex: p.dataIndex, seriesName: p.seriesName, seriesType: p.seriesType });
    }
  };
  c.on("click", series);

  // Bars and lines: anywhere in the category's band, labels included.
  const at = (e: any): number | null => {
    const ax = categoryAxis();
    if (!ax) return null;
    const pt = [e.offsetX, e.offsetY];
    const w = c.getWidth(), h = c.getHeight();
    // The label strip outside the grid counts too.
    const inside = c.containPixel({ gridIndex: 0 }, pt)
      || (ax.dir === "y" && e.offsetY > 0 && e.offsetY < h && c.containPixel({ gridIndex: 0 }, [w / 2, e.offsetY]))
      || (ax.dir === "x" && e.offsetX > 0 && e.offsetX < w && c.containPixel({ gridIndex: 0 }, [e.offsetX, h / 2]));
    if (!inside) return null;
    const v = c.convertFromPixel({ gridIndex: 0 } as any, pt) as unknown as number[];
    const i = Math.round(ax.dir === "x" ? v[0] : v[1]);
    return i >= 0 && i < ax.data.length ? i : null;
  };
  const click = (e: any) => {
    if (props.whole) return emit("pick", { name: "", data: null, dataIndex: 0 });
    const i = at(e);
    const ax = categoryAxis();
    if (i != null && ax) emit("pick", { name: String(ax.data[i]), data: null, dataIndex: i });
  };
  const move = (e: any) => {
    if (props.whole) zr.setCursorStyle("pointer");
    else if (categoryAxis()) zr.setCursorStyle(at(e) != null ? "pointer" : "default");
  };
  zr.on("click", click);
  zr.on("mousemove", move);
  bound = { c, zr, series, click, move };
}, { immediate: true });
</script>

<template>
  <section class="dash-card bg-surface rounded-card shadow-soft p-4 flex flex-col min-w-0">
    <header class="flex items-start justify-between gap-2 mb-1">
      <div class="min-w-0">
        <h3 class="text-sm font-bold text-ink truncate">{{ title }}</h3>
        <p v-if="note" class="text-[11px] text-slate-400 mt-0.5 leading-5">{{ note }}</p>
      </div>
      <span v-if="hint && !emptyText" class="shrink-0 text-[10px] text-sky-600 bg-sky-50 rounded-full px-2 py-0.5 whitespace-nowrap">{{ hint }}</span>
      <slot name="actions" />
    </header>
    <div class="relative flex-1">
      <div ref="el" :style="{ height: height + 'px' }" :class="emptyText ? 'opacity-20 pointer-events-none' : ''" />
      <p v-if="emptyText" class="absolute inset-0 flex items-center justify-center text-center px-6 text-xs text-slate-500 leading-6">
        {{ emptyText }}
      </p>
    </div>
    <slot />
  </section>
</template>

<style scoped>
.dash-card { transition: box-shadow .2s ease; }
.dash-card:hover { box-shadow: 0 8px 28px -12px rgba(15, 23, 42, .25); }
</style>
