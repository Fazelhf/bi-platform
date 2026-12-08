<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import { init, registerMap, type EChartsOption, type EChartsType } from "@/lib/echarts";
import type { DashData, DashParams } from "@/api/sales2";
import { useMoney } from "@/composables/useMoney";
import { useUiStore } from "@/stores/ui";
import { isDark, labelColor, surfaceColor, TOOLTIP } from "@/components/charts/theme";
import { faNum, faPct } from "./options";
import { fetchDash } from "./state";

/**
 * نقشه‌ی فروش — the country, then one province, on the same map (as in the
 * CRM's «فروش جغرافیایی»). Clicking a province flies the map into it; the
 * panel beside the map lists who sold there and to whom. Only this section
 * changes — the rest of the dashboard stays on the whole country. Back (or
 * «کل کشور») flies out again.
 *
 * The country colours come from the unfiltered report, so the neighbours keep
 * their shades while one province is in focus.
 */
const props = defineProps<{
  /** The dashboard's params (range, channel, any province filter). */
  params: DashParams;
  /** The province the map is zoomed into, if any. */
  provinceId: number | null;
  accent: string;
}>();
const emit = defineEmits<{
  (e: "select", id: number | null): void;
  (e: "rep", id: number): void;
  (e: "customer", id: number): void;
  (e: "invoices", provinceId: number): void;
}>();

const { money, compact, toUnit } = useMoney();
const ui = useUiStore();
const MAP = "iran-provinces";
const TEHRAN = "تهران";

const el = ref<HTMLElement | null>(null);
let chart: EChartsType | null = null;
let ro: ResizeObserver | null = null;
const boxes = new Map<string, [number, number, number, number]>();
let country: [number, number, number, number] = [44, 25, 63.4, 39.8];
const ready = ref(false);

/** Every province's figures for this range, whatever is in focus. */
const all = shallowRef<DashData["provinces"]>([]);
async function loadCountry() {
  const res = await fetchDash({ ...props.params, province: undefined });
  all.value = res.provinces;
}
watch(() => JSON.stringify({ ...props.params, province: undefined }), loadCountry);

/** The report narrowed to the province in focus — for the panel only. */
const local = shallowRef<DashData | null>(null);
const loadingLocal = ref(false);
async function loadLocal() {
  const id = props.provinceId;
  if (id == null) { local.value = null; return; }
  loadingLocal.value = true;
  try {
    const res = await fetchDash({ ...props.params, province: id });
    if (props.provinceId === id) local.value = res;
  } finally {
    loadingLocal.value = false;
  }
}
watch(() => JSON.stringify([props.params, props.provinceId]), loadLocal, { immediate: true });

const rows = computed(() => all.value.filter((r) => r.id != null));
const byName = computed(() => new Map(rows.value.map((r) => [r.name.trim(), r])));
const focus = computed(() => rows.value.find((r) => r.id === props.provinceId) ?? null);
const total = computed(() => all.value.reduce((s, r) => s + r.net_rial, 0));
const ranked = computed(() => [...rows.value].filter((r) => r.net_rial).sort((a, b) => b.net_rial - a.net_rial));
const unplaced = computed(() => all.value.find((r) => r.id == null));

/** Tehran is the outlier: kept out of the scale so the rest still read. */
const max = computed(() => Math.max(1, ...rows.value.filter((r) => r.name.trim() !== TEHRAN).map((r) => r.net_rial)));

function view(): { center: [number, number]; zoom: number } {
  const box = focus.value ? boxes.get(focus.value.name.trim()) : null;
  const [a, b, c, d] = box ?? country;
  if (!box) return { center: [(a + c) / 2, (b + d) / 2], zoom: 1 };
  const [ca, cb, cc, cd] = country;
  const fit = Math.min((cc - ca) / (c - a), (cd - cb) / (d - b));
  return { center: [(a + c) / 2, (b + d) / 2], zoom: Math.min(8, fit * 0.7) };
}

const option = computed<EChartsOption>(() => {
  void ui.chartTheme;
  const dark = isDark();
  const sel = focus.value?.name.trim();
  const { center, zoom } = view();
  return {
    animationDurationUpdate: 800,
    animationEasingUpdate: "cubicInOut",
    tooltip: {
      ...TOOLTIP, trigger: "item",
      formatter: (x: any) => {
        const r = byName.value.get(x.name);
        if (!r) return `<b>${x.name}</b><br/>فروشی در این بازه ندارد`;
        return `<b>${x.name}</b><br/>فروش: ${compact(toUnit(r.net_rial), true)} · ${faPct(r.share_pct)}`
          + `<br/>مشتری: ${faNum(r.customers)} · فاکتور: ${faNum(r.invoices)}`
          + (r.target_rial ? `<br/>تارگت: ${compact(toUnit(r.target_rial), true)} · تحقق ${faPct(Math.round(r.net_rial / r.target_rial * 100))}` : "")
          + `<br/><span style="opacity:.7">${r.name.trim() === sel ? "کلیک: بیرون آمدن" : "کلیک: ورود به استان"}</span>`;
      },
    },
    visualMap: {
      show: false, min: 0, max: max.value, dimension: 0,
      inRange: { color: dark ? ["#24324d", "#3b6fed", "#93b4fb"] : ["#dbe6fb", "#7aa0f5", "#3b6fed", "#1e3a8a"] },
      outOfRange: { color: dark ? "#2a2a31" : "#eef1f5" },
    },
    series: [{
      type: "map", map: MAP, roam: false, center, zoom, aspectScale: 0.9,
      layoutCenter: ["50%", "50%"], layoutSize: "96%", selectedMode: false,
      label: { show: true, fontSize: sel ? 13 : 9, color: labelColor(), fontWeight: sel ? "bold" : "normal",
               textBorderColor: dark ? "#111" : "#fff", textBorderWidth: sel ? 3 : 0,
               formatter: (x: any) => (sel ? (x.name === sel ? x.name : "") : (byName.value.get(x.name)?.net_rial ? x.name : "")) },
      itemStyle: { areaColor: dark ? "#2a2a31" : "#eef1f5", borderColor: dark ? "#3a3a44" : "#fff", borderWidth: 1 },
      emphasis: { label: { show: true, fontWeight: "bold" }, itemStyle: { areaColor: "#f59e0b" } },
      data: rows.value.map((r) => ({
        name: r.name.trim(),
        // Tehran is beyond the scale's top: drawn at the top colour.
        value: r.net_rial ? Math.min(r.net_rial, max.value) : NaN,
        itemStyle: sel
          ? (r.name.trim() === sel ? { borderColor: surfaceColor(), borderWidth: 2, shadowBlur: 22, shadowColor: "rgba(0,0,0,.3)", opacity: 1 } : { opacity: 0.35 })
          : { opacity: 1 },
      })),
    }],
  };
});

async function loadGeo() {
  const geo = (await import("@/assets/geo/iran-provinces.json")).default as any;
  let minX = 180, minY = 90, maxX = -180, maxY = -90;
  for (const f of geo.features) {
    let a = 180, b = 90, c = -180, d = -90;
    for (const poly of f.geometry.coordinates) for (const [x, y] of poly[0]) {
      a = Math.min(a, x); b = Math.min(b, y); c = Math.max(c, x); d = Math.max(d, y);
    }
    boxes.set(f.properties.name, [a, b, c, d]);
    minX = Math.min(minX, a); minY = Math.min(minY, b); maxX = Math.max(maxX, c); maxY = Math.max(maxY, d);
  }
  country = [minX, minY, maxX, maxY];
  registerMap(MAP, geo);
}

function pick(name: string) {
  const r = byName.value.get(name.trim());
  if (!r?.id) return;
  emit("select", r.id === props.provinceId ? null : r.id);
}

onMounted(async () => {
  await Promise.all([loadGeo(), loadCountry()]);
  if (!el.value) return;
  chart = init(el.value, undefined, { renderer: "canvas" });
  chart.on("click", (e: any) => pick(e.name));
  chart.getZr().on("mousemove", (e: any) => { if (!e.target) chart?.getZr().setCursorStyle("default"); });
  chart.setOption(option.value);
  ro = new ResizeObserver(() => chart?.resize());
  ro.observe(el.value);
  ready.value = true;
});
watch(option, (o) => chart?.setOption(o));
onBeforeUnmount(() => { ro?.disconnect(); chart?.dispose(); chart = null; });

// ---- the panel ---------------------------------------------------------------
const repsHere = computed(() => (local.value?.reps ?? []).filter((r) => r.net_rial > 0).slice(0, 8));
const repMax = computed(() => Math.max(1, ...repsHere.value.map((r) => r.net_rial)));
const custHere = computed(() => (local.value?.top_customers ?? []).slice(0, 8));
const custMax = computed(() => Math.max(1, ...custHere.value.map((c) => c.net_rial)));
const pct = (a: number, b: number) => `${Math.max(3, Math.round((a / b) * 100))}%`;
</script>

<template>
  <section class="province-map scroll-mt-24 bg-surface rounded-card shadow-soft p-4 grid grid-cols-1 lg:grid-cols-5 gap-4 min-w-0">
    <!-- the map -->
    <div class="lg:col-span-3 min-w-0">
      <header class="flex items-center justify-between gap-2 mb-1">
        <div class="min-w-0">
          <h3 class="text-sm font-bold text-ink">نقشه‌ی فروش<template v-if="focus"> · {{ focus.name }}</template></h3>
          <p class="text-[11px] text-slate-400 mt-0.5">
            {{ focus ? "جزئیات همین استان؛ بقیه‌ی داشبورد روی کل کشور می‌ماند" : "روی هر استان بزنید تا نقشه روی آن زوم کند و جزئیاتش بیاید" }}
          </p>
        </div>
        <button v-if="focus" class="shrink-0 h-7 px-3 rounded-lg bg-slate-100 hover:bg-slate-200 text-xs text-slate-700"
                @click="emit('select', null)">→ کل کشور</button>
      </header>
      <div class="relative">
        <div ref="el" class="h-[420px]" />
        <div v-if="!ready" class="absolute inset-0 flex items-center justify-center text-xs text-slate-400">در حال بارگذاری نقشه…</div>
        <div class="absolute bottom-1 right-1 flex items-center gap-1.5 text-[10px] text-slate-400">
          کمتر <span class="w-24 h-2 rounded-full" style="background: linear-gradient(to left, #1e3a8a, #3b6fed, #7aa0f5, #dbe6fb)" /> بیشتر
        </div>
      </div>
      <p v-if="unplaced?.net_rial" class="text-[11px] text-slate-400 mt-1">
        {{ money(unplaced.net_rial) }} فروش به مشتریانی که استانشان ثبت نشده، روی نقشه نیست.
      </p>
    </div>

    <!-- the panel -->
    <div class="lg:col-span-2 min-w-0 flex flex-col gap-3">
      <!-- country: the provinces ranked -->
      <template v-if="!focus">
        <h4 class="text-xs font-bold text-slate-500">رتبه‌ی استان‌ها</h4>
        <div class="flex-1 overflow-y-auto max-h-[440px] -mx-1 px-1 space-y-0.5">
          <button v-for="(r, i) in ranked" :key="r.id!" class="w-full text-right rounded-lg px-2 py-1.5 hover:bg-slate-50 group"
                  @click="emit('select', r.id)">
            <div class="flex items-center gap-2 text-xs">
              <span class="w-5 text-slate-400">{{ faNum(i + 1) }}</span>
              <span class="flex-1 truncate text-ink font-medium group-hover:text-sky-700">{{ r.name }}</span>
              <span class="text-slate-500">{{ faPct(r.share_pct) }}</span>
              <span class="w-24 text-left font-semibold text-ink">{{ money(r.net_rial) }}</span>
            </div>
            <div class="mr-7 mt-1 h-1 rounded-full bg-slate-100">
              <div class="h-1 rounded-full" :style="{ width: pct(r.net_rial, ranked[0].net_rial), background: accent }" />
            </div>
          </button>
          <p v-if="!ranked.length" class="text-xs text-slate-400 py-6 text-center">در این بازه فروشی ثبت نشده.</p>
        </div>
      </template>

      <!-- one province -->
      <template v-else>
        <div class="grid grid-cols-3 gap-2">
          <div class="rounded-xl bg-canvas p-2.5">
            <p class="text-[10px] text-slate-500">فروش</p>
            <p class="text-sm font-extrabold text-ink">{{ money(focus.net_rial) }}</p>
            <p class="text-[10px] text-slate-400">{{ faPct(total ? (focus.net_rial / total) * 100 : null) }} از کل</p>
          </div>
          <div class="rounded-xl bg-canvas p-2.5">
            <p class="text-[10px] text-slate-500">مشتری / فاکتور</p>
            <p class="text-sm font-extrabold text-ink">{{ faNum(focus.customers) }} / {{ faNum(focus.invoices) }}</p>
            <p class="text-[10px] text-slate-400">میانگین {{ money(focus.invoices ? focus.net_rial / focus.invoices : 0) }}</p>
          </div>
          <div class="rounded-xl bg-canvas p-2.5">
            <p class="text-[10px] text-slate-500">تارگت</p>
            <p class="text-sm font-extrabold" :class="!focus.target_rial ? 'text-slate-400' : focus.net_rial >= focus.target_rial ? 'text-emerald-600' : 'text-amber-600'">
              {{ focus.target_rial ? faPct(Math.round((focus.net_rial / focus.target_rial) * 100)) : "ثبت نشده" }}
            </p>
            <p v-if="focus.target_rial" class="text-[10px] text-slate-400">{{ money(focus.target_rial) }}</p>
          </div>
        </div>

        <div :class="loadingLocal ? 'opacity-50 transition-opacity' : ''">
          <h4 class="text-xs font-bold text-slate-500 mb-1">کارشناسانی که این‌جا فروختند</h4>
          <button v-for="r in repsHere" :key="r.name" :disabled="r.id == null"
                  class="w-full text-right rounded-lg px-2 py-1 hover:bg-slate-50 disabled:hover:bg-transparent group"
                  @click="r.id != null && emit('rep', r.id)">
            <div class="flex items-center gap-2 text-xs">
              <span class="flex-1 truncate text-ink group-hover:text-sky-700">{{ r.name }}</span>
              <span class="text-slate-400">{{ faNum(r.active_customers) }} مشتری</span>
              <span class="w-24 text-left font-semibold text-ink">{{ money(r.net_rial) }}</span>
            </div>
            <div class="mt-1 h-1 rounded-full bg-slate-100"><div class="h-1 rounded-full" :style="{ width: pct(r.net_rial, repMax), background: accent }" /></div>
          </button>
          <p v-if="!repsHere.length" class="text-xs text-slate-400 py-2">—</p>
        </div>

        <div>
          <h4 class="text-xs font-bold text-slate-500 mb-1">مشتریان این استان</h4>
          <button v-for="c in custHere" :key="c.id" class="w-full text-right rounded-lg px-2 py-1 hover:bg-slate-50 group" @click="emit('customer', c.id)">
            <div class="flex items-center gap-2 text-xs">
              <span class="flex-1 truncate text-ink group-hover:text-sky-700">{{ c.name }}</span>
              <span class="text-slate-400">{{ faNum(c.invoices) }} فاکتور</span>
              <span class="w-24 text-left font-semibold text-ink">{{ money(c.net_rial) }}</span>
            </div>
            <div class="mt-1 h-1 rounded-full bg-slate-100"><div class="h-1 rounded-full bg-emerald-500" :style="{ width: pct(c.net_rial, custMax) }" /></div>
          </button>
        </div>

        <button class="self-start h-8 px-3 rounded-lg bg-sky-50 text-sky-700 hover:bg-sky-100 text-xs font-medium" @click="emit('invoices', focus.id!)">
          همه‌ی فاکتورهای {{ focus.name }} ←
        </button>
      </template>
    </div>
  </section>
</template>
