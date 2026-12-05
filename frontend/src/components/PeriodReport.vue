<script setup lang="ts">
/**
 * گزارش دوره‌ای — the one thing the B2B manager's workbook did that the
 * platform could not: report across a *range* of months and put it beside the
 * equal range before it.
 *
 * Lives as a tab inside the sales dashboard rather than a page of its own:
 * it answers the same question as the rest of the dashboard, only over a
 * longer window, so splitting it out would have meant two places to look for
 * one channel's performance. It brings its own range picker and ignores the
 * dashboard's single-month selector.
 *
 * Growth is only shown when the prior span is the same length and exists in
 * the calendar. A shorter tail is reported as "no comparable period" rather
 * than divided into a number that would read as real.
 */
import { computed, onMounted, ref, watch } from "vue";
import {
  periodReportApi,
  type ComparisonRow,
  type PeriodPresets,
  type PeriodReport,
  type PeriodReportRow,
} from "@/api/periodReport";
import { toast } from "@/composables/useUi";
import { num, pct, rial } from "@/utils/format";
import SeriesChart from "@/components/charts/SeriesChart.vue";
import DashboardSkeleton from "@/components/DashboardSkeleton.vue";

const props = withDefaults(defineProps<{ channel?: string; title?: string }>(), {
  channel: "b2b",
  title: "گزارش دوره‌ای",
});

const presets = ref<PeriodPresets | null>(null);
const report = ref<PeriodReport | null>(null);
const loading = ref(true);
const error = ref("");

const year = ref<number | null>(null);
const fromId = ref<number | null>(null);
const toId = ref<number | null>(null);
const activePreset = ref<string>("");

async function loadPresets() {
  presets.value = await periodReportApi.presets(props.channel, year.value ?? undefined);
  year.value = presets.value.year;
  if (!fromId.value || !toId.value) {
    // Open on the most recent quarter that actually holds figures. Opening on
    // the newest quarter regardless meant that for most of the year the page
    // greeted you with an empty report, which reads as broken rather than as
    // "nothing sold in the future yet".
    const quarters = presets.value.presets.filter((p) => p.key.startsWith("q"));
    const withData = quarters.filter((p) => p.has_data);
    const pick = withData[withData.length - 1]
      ?? quarters[quarters.length - 1]
      ?? presets.value.presets[0];
    if (pick) {
      fromId.value = pick.from;
      toId.value = pick.to;
      activePreset.value = pick.key;
    }
  }
}

async function loadReport() {
  if (!fromId.value || !toId.value) return;
  loading.value = true;
  error.value = "";
  try {
    report.value = await periodReportApi.report(fromId.value, toId.value, props.channel);
  } catch (e: any) {
    report.value = null;
    error.value = e?.response?.status === 403
      ? "این بخش فروش متعلق به شما نیست."
      : e?.response?.data?.detail || "گزارش ساخته نشد.";
  } finally {
    loading.value = false;
  }
}

function applyPreset(key: string) {
  const found = presets.value?.presets.find((p) => p.key === key);
  if (!found) return;
  activePreset.value = key;
  fromId.value = found.from;
  toId.value = found.to;
  loadReport();
}

function onManualRange() {
  activePreset.value = "";
  loadReport();
}

async function onYearChange() {
  fromId.value = null;
  toId.value = null;
  activePreset.value = "";
  await loadPresets();
  await loadReport();
}

onMounted(async () => {
  try {
    await loadPresets();
    await loadReport();
  } catch {
    error.value = "بارگذاری بازه‌ها ناموفق بود.";
    loading.value = false;
  }
});

watch(() => props.channel, async () => {
  fromId.value = toId.value = null;
  await loadPresets();
  await loadReport();
});

// ---- derived ---------------------------------------------------------------
const n = (v: string | null | undefined) => Number(v ?? 0);

const growthTone = (g: number | null | undefined) =>
  g === null || g === undefined ? "text-slate-400"
    : g > 0 ? "text-green-600" : g < 0 ? "text-red-500" : "text-slate-500";

const growthLabel = (g: number | null | undefined) =>
  g === null || g === undefined ? "—" : `${g > 0 ? "+" : ""}${pct(g)}`;

const achievementTone = (a: number | null | undefined) =>
  a === null || a === undefined ? "text-slate-400"
    : a >= 100 ? "text-green-600" : a >= 70 ? "text-amber-600" : "text-red-500";

const trendCategories = computed(() =>
  (report.value?.monthly ?? []).map((m) => m.label),
);
const trendSeries = computed(() => [
  { name: "فروش", values: (report.value?.monthly ?? []).map((m) => n(m.sales_rial)) },
  { name: "تارگت", values: (report.value?.monthly ?? []).map((m) => n(m.target_rial)) },
]);

const groupCategories = computed(() =>
  (report.value?.customer_groups ?? []).map((g) => g.name),
);
const groupSeries = computed(() => [
  {
    name: "فروش",
    values: (report.value?.customer_groups ?? []).map((g) => n(g.sales_rial)),
  },
]);

const topGroup = computed(() => {
  const groups = report.value?.customer_groups ?? [];
  if (!groups.length) return null;
  return groups.reduce((best, g) =>
    n(g.sales_rial) > n(best.sales_rial) ? g : best);
});

// ---- the fuller report ------------------------------------------------------
const isB2B = computed(() => props.channel === "b2b");
const isOrg = computed(() => props.channel === "organizational");
const isOwn = computed(() => report.value?.scope === "own");
const p = (v: number | null | undefined) => (v === null || v === undefined ? "—" : pct(v));

const excelBusy = ref(false);
async function downloadExcel() {
  if (!fromId.value || !toId.value) return;
  excelBusy.value = true;
  try {
    const { blob, name } = await periodReportApi.excel(fromId.value, toId.value, props.channel);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = name;
    a.click();
    URL.revokeObjectURL(url);
  } catch {
    toast.error("خروجی اکسل گزارش دوره‌ای گرفته نشد.");
  } finally {
    excelBusy.value = false;
  }
}

const INSIGHT_STYLE: Record<string, { box: string; mark: string }> = {
  bad: { box: "bg-red-50 text-red-700", mark: "▼" },
  warn: { box: "bg-amber-50 text-amber-800", mark: "!" },
  good: { box: "bg-green-50 text-green-700", mark: "▲" },
  info: { box: "bg-slate-50 text-slate-600", mark: "•" },
};

/** One cell of the comparison table, formatted by the measure's kind. */
function cmp(c: ComparisonRow, v: string | number | null) {
  if (v === null || v === undefined) return "—";
  if (c.kind === "pct") return pct(Number(v));
  if (c.kind === "money") return rial(Number(v));
  return num(Number(v));
}
function cmpChange(c: ComparisonRow) {
  if (c.change === null) return "—";
  const v = Number(c.change);
  const sign = v > 0 ? "+" : "";
  return c.kind === "pct" ? `${sign}${pct(v)} (واحد)` : `${sign}${cmp(c, v)}`;
}

/** The channel's own columns, beside the common ones. */
type Col = { label: string; value: (r: PeriodReportRow) => string };
const extraCols = computed<Col[]>(() =>
  isB2B.value
    ? [
        { label: "تن", value: (r) => num(n(r.quantity_ton)) },
        { label: "وصول‌شده", value: (r) => rial(n(r.collected_rial)) },
        { label: "نرخ وصول", value: (r) => p(r.collection_pct) },
        { label: "مطالبات", value: (r) => rial(n(r.receivables_rial)) },
      ]
    : [
        { label: "تماس", value: (r) => num(r.calls) },
        { label: "تبدیل تماس", value: (r) => p(r.call_conversion_pct) },
        { label: "پیش‌فاکتور", value: (r) => rial(n(r.proforma_issued_rial)) },
        { label: "کنسلی", value: (r) => p(r.cancel_pct) },
      ],
);

const monthCols = computed(() => {
  const base: { label: string; key: string; kind: "rial" | "num" | "pct" }[] = [
    { label: "فروش", key: "sales_rial", kind: "rial" },
    { label: "تارگت", key: "target_rial", kind: "rial" },
    { label: "تحقق", key: "achievement_pct", kind: "pct" },
    { label: "سود", key: "profit_rial", kind: "rial" },
    { label: "حاشیه", key: "margin_pct", kind: "pct" },
    { label: "فاکتور", key: "invoice_count", kind: "num" },
    { label: "مشتری جدید", key: "new_customers", kind: "num" },
  ];
  if (isB2B.value) {
    base.push({ label: "تن", key: "quantity_ton", kind: "num" },
      { label: "وصول", key: "collected_rial", kind: "rial" });
  } else {
    base.push({ label: "پیش‌فاکتور", key: "proforma_issued_rial", kind: "rial" });
    if (isOrg.value) base.push({ label: "وصول نقدی", key: "collected_rial", kind: "rial" });
  }
  base.push({ label: "تحقق تجمعی", key: "cumulative_achievement_pct", kind: "pct" });
  return base;
});
function monthCell(m: Record<string, any>, c: { key: string; kind: string }) {
  const v = m[c.key];
  if (c.kind === "pct") return p(v);
  return c.kind === "rial" ? rial(n(v)) : num(n(v));
}

const cumulativeSeries = computed(() => [
  { name: "فروش تجمعی", values: (report.value?.monthly ?? []).map((m) => n(m.cumulative_sales_rial)) },
  { name: "تارگت تجمعی", values: (report.value?.monthly ?? []).map((m) => n(m.cumulative_target_rial)) },
]);
const profitSeries = computed(() => [
  { name: "سود", values: (report.value?.monthly ?? []).map((m) => n(m.profit_rial)) },
  { name: "هزینه", values: (report.value?.monthly ?? []).map((m) => n(m.cost_rial)) },
]);

/** Each person's month-by-month, as a heat strip: the darker the cell, the bigger the month. */
const matrixMax = computed(() =>
  Math.max(1, ...(report.value?.rows ?? []).flatMap((r) => r.months.map(Number))),
);
const heat = (v: string) => {
  const a = Number(v) / matrixMax.value;
  return a ? `rgba(14, 159, 110, ${0.08 + a * 0.5})` : "transparent";
};

const teamCategories = computed(() => (report.value?.teams ?? []).map((t) => t.name));
const teamSeries = computed(() => [
  { name: "فروش", values: (report.value?.teams ?? []).map((t) => n(t.sales_rial)) },
  { name: "تارگت", values: (report.value?.teams ?? []).map((t) => n(t.target_rial)) },
]);

const peopleCategories = computed(() => (report.value?.rows ?? []).map((r) => r.name));
const peopleSeries = computed(() => {
  const rows = report.value?.rows ?? [];
  const series = [{ name: "دوره جاری", values: rows.map((r) => n(r.sales_rial)) }];
  if (report.value?.previous_range.comparable) {
    series.push({ name: "دوره قبل", values: rows.map((r) => n(r.prev_sales_rial)) });
  }
  return series;
});
</script>

<template>
  <div class="space-y-4">
    <!-- ===== Range picker ===== -->
    <section class="bg-surface rounded-card shadow-soft p-4">
      <div class="flex flex-wrap items-baseline justify-between gap-2 mb-3">
        <h2 class="font-bold text-ink">{{ title }}</h2>
        <div class="flex items-center gap-3">
          <p v-if="report" class="text-xs text-slate-400">
            {{ report.range.from.label }} تا {{ report.range.to.label }}
            · {{ num(report.range.length) }} ماه
            <span v-if="report.employee"> · فقط ارقام {{ report.employee }}</span>
          </p>
          <button
            v-if="report"
            class="no-print flex items-center gap-1 text-xs bg-surface border border-slate-200 rounded-xl px-2.5 py-1.5 hover:bg-slate-50 disabled:opacity-50"
            :disabled="excelBusy"
            title="گزارش کامل با نمودارها، در اکسل"
            @click="downloadExcel"
          >
            <svg class="w-3.5 h-3.5 text-accent-600" viewBox="0 0 24 24" fill="none"
              stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
              <polyline points="7 10 12 15 17 10" />
              <line x1="12" y1="15" x2="12" y2="3" />
            </svg>
            <span>{{ excelBusy ? "…" : "اکسل گزارش کامل" }}</span>
          </button>
        </div>
      </div>

      <div class="flex flex-wrap items-end gap-3">
        <label v-if="presets && presets.years.length > 1" class="block">
          <span class="text-[11px] text-slate-400">سال</span>
          <select
            v-model.number="year"
            class="mt-1 border border-slate-200 rounded-xl px-3 py-1.5 text-sm bg-surface ltr-nums"
            @change="onYearChange"
          >
            <option v-for="y in presets.years" :key="y" :value="y">{{ num(y) }}</option>
          </select>
        </label>

        <div class="flex flex-wrap gap-1.5">
          <button
            v-for="p in presets?.presets ?? []" :key="p.key"
            class="px-3 py-1.5 text-xs rounded-xl border transition"
            :class="activePreset === p.key
              ? 'bg-panel text-white border-panel'
              : 'border-slate-200 text-slate-500 hover:bg-slate-50'"
            @click="applyPreset(p.key)"
          >{{ p.label }}</button>
        </div>

        <div class="flex items-end gap-2">
          <label class="block">
            <span class="text-[11px] text-slate-400">از ماه</span>
            <select
              v-model.number="fromId"
              class="mt-1 border border-slate-200 rounded-xl px-3 py-1.5 text-sm bg-surface"
              @change="onManualRange"
            >
              <option v-for="m in presets?.months ?? []" :key="m.id" :value="m.id">
                {{ m.label }}
              </option>
            </select>
          </label>
          <label class="block">
            <span class="text-[11px] text-slate-400">تا ماه</span>
            <select
              v-model.number="toId"
              class="mt-1 border border-slate-200 rounded-xl px-3 py-1.5 text-sm bg-surface"
              @change="onManualRange"
            >
              <option v-for="m in presets?.months ?? []" :key="m.id" :value="m.id">
                {{ m.label }}
              </option>
            </select>
          </label>
        </div>
      </div>

      <p
        v-if="report && !report.previous_range.comparable"
        class="text-[11px] text-amber-600 bg-amber-50 rounded-lg px-3 py-1.5 mt-3"
      >{{ report.previous_range.note }}</p>
      <p
        v-else-if="report"
        class="text-[11px] text-slate-400 mt-3"
      >
        مقایسه با دوره قبل: {{ report.previous_range.from?.label }}
        تا {{ report.previous_range.to?.label }}
      </p>
    </section>

    <p v-if="error" class="bg-red-50 text-red-600 rounded-card p-4 text-sm">{{ error }}</p>

    <DashboardSkeleton v-else-if="loading && !report" />

    <template v-else-if="report">
      <!-- ===== Headline ===== -->
      <div class="grid grid-cols-2 lg:grid-cols-4 xl:grid-cols-8 gap-3">
        <div class="bg-surface rounded-card shadow-soft p-4 xl:col-span-2">
          <p class="text-[11px] text-slate-400">فروش دوره</p>
          <p class="text-lg font-bold text-ink ltr-nums">{{ rial(n(report.totals.sales_rial)) }}</p>
          <p class="text-[11px]" :class="growthTone(report.totals.growth_pct)">
            {{ growthLabel(report.totals.growth_pct) }} نسبت به دوره قبل
          </p>
        </div>
        <div class="bg-surface rounded-card shadow-soft p-4 xl:col-span-2">
          <p class="text-[11px] text-slate-400">تارگت دوره</p>
          <p class="text-lg font-bold text-slate-500 ltr-nums">{{ rial(n(report.totals.target_rial)) }}</p>
          <p class="text-[11px]" :class="achievementTone(report.totals.achievement_pct)">
            تحقق {{ p(report.totals.achievement_pct) }}
            <span v-if="n(report.totals.gap_to_target_rial)" class="text-slate-400">
              · {{ rial(n(report.totals.gap_to_target_rial)) }} مانده
            </span>
          </p>
        </div>
        <div class="bg-surface rounded-card shadow-soft p-4">
          <p class="text-[11px] text-slate-400">سود فروش</p>
          <p class="text-lg font-bold text-ink ltr-nums">{{ rial(n(report.totals.profit_rial)) }}</p>
          <p class="text-[11px] text-slate-400">حاشیه {{ p(report.totals.margin_pct) }}</p>
        </div>
        <div class="bg-surface rounded-card shadow-soft p-4">
          <p class="text-[11px] text-slate-400">تعداد فاکتور</p>
          <p class="text-lg font-bold text-ink ltr-nums">{{ num(report.totals.invoice_count) }}</p>
          <p class="text-[11px] text-slate-400">
            میانگین {{ report.totals.avg_invoice_rial === null ? "—" : rial(report.totals.avg_invoice_rial) }}
          </p>
        </div>
        <div class="bg-surface rounded-card shadow-soft p-4">
          <p class="text-[11px] text-slate-400">مشتری جدید</p>
          <p class="text-lg font-bold text-ink ltr-nums">{{ num(report.totals.new_customers) }}</p>
          <p class="text-[11px] text-slate-400">{{ num(report.totals.active_customers) }} مشتری فعال</p>
        </div>
        <div v-if="isB2B" class="bg-surface rounded-card shadow-soft p-4">
          <p class="text-[11px] text-slate-400">وصول‌شده</p>
          <p class="text-lg font-bold text-ink ltr-nums">{{ rial(n(report.totals.collected_rial)) }}</p>
          <p class="text-[11px] text-slate-400">
            نرخ وصول {{ p(report.totals.collection_pct) }} · مطالبات {{ rial(n(report.totals.receivables_rial)) }}
          </p>
        </div>
        <div v-else class="bg-surface rounded-card shadow-soft p-4">
          <p class="text-[11px] text-slate-400">پیش‌فاکتور صادره</p>
          <p class="text-lg font-bold text-ink ltr-nums">{{ rial(n(report.totals.proforma_issued_rial)) }}</p>
          <p class="text-[11px] text-slate-400">
            کنسلی {{ p(report.totals.cancel_pct) }} · {{ num(report.totals.calls) }} تماس
          </p>
        </div>
      </div>

      <!-- ===== Written reading ===== -->
      <section v-if="report.insights.length" class="bg-surface rounded-card shadow-soft p-4">
        <h2 class="font-semibold text-ink mb-3">خلاصه‌ی تحلیلی</h2>
        <ul class="grid md:grid-cols-2 gap-2">
          <li
            v-for="(i, k) in report.insights" :key="k"
            class="flex gap-2 rounded-xl px-3 py-2 text-[13px] leading-6"
            :class="INSIGHT_STYLE[i.tone].box"
          >
            <span class="font-bold shrink-0">{{ INSIGHT_STYLE[i.tone].mark }}</span>
            <span>{{ i.text }}</span>
          </li>
        </ul>
      </section>

      <!-- ===== Against the span before ===== -->
      <section class="bg-surface rounded-card shadow-soft overflow-hidden">
        <h2 class="font-semibold text-ink p-4 pb-2">مقایسه با بازه‌ی قبل</h2>
        <div class="overflow-x-auto">
          <table class="w-full text-sm min-w-[560px]">
            <thead class="bg-slate-50/60 text-[11px] text-slate-400">
              <tr>
                <th class="text-right font-medium px-3 py-2">شاخص</th>
                <th class="text-left font-medium px-3 py-2">این بازه</th>
                <th class="text-left font-medium px-3 py-2">بازه‌ی قبل</th>
                <th class="text-left font-medium px-3 py-2">تغییر</th>
                <th class="text-left font-medium px-3 py-2">رشد</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="c in report.comparison" :key="c.key" class="border-t border-slate-50">
                <td class="px-3 py-2 text-ink">{{ c.label }}</td>
                <td class="px-3 py-2 text-left ltr-nums font-medium">{{ cmp(c, c.now) }}</td>
                <td class="px-3 py-2 text-left ltr-nums text-slate-400">{{ cmp(c, c.prev) }}</td>
                <td class="px-3 py-2 text-left ltr-nums"
                  :class="c.change === null ? 'text-slate-400' : growthTone(Number(c.change))">
                  {{ cmpChange(c) }}
                </td>
                <td class="px-3 py-2 text-left ltr-nums" :class="growthTone(c.growth_pct)">
                  {{ c.kind === "pct" ? "" : growthLabel(c.growth_pct) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- ===== Month by month ===== -->
      <section class="bg-surface rounded-card shadow-soft overflow-hidden">
        <h2 class="font-semibold text-ink p-4 pb-2">ماه‌به‌ماه</h2>
        <div class="overflow-x-auto">
          <table class="w-full text-sm min-w-[820px]">
            <thead class="bg-slate-50/60 text-[11px] text-slate-400">
              <tr>
                <th class="text-right font-medium px-3 py-2">ماه</th>
                <th v-for="c in monthCols" :key="c.key" class="text-left font-medium px-3 py-2">{{ c.label }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="m in report.monthly" :key="m.period_id" class="border-t border-slate-50">
                <td class="px-3 py-2 text-ink">{{ m.label }}</td>
                <td v-for="c in monthCols" :key="c.key" class="px-3 py-2 text-left ltr-nums"
                  :class="c.key.includes('achievement') ? achievementTone((m as any)[c.key]) : ''">
                  {{ monthCell(m, c) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <div class="grid lg:grid-cols-2 gap-4">
        <SeriesChart
          title="روند ماهانه — فروش در برابر تارگت"
          :categories="trendCategories"
          :series="trendSeries"
        />
        <SeriesChart
          title="فروش و تارگت تجمعی"
          :categories="trendCategories"
          :series="cumulativeSeries"
        />
        <SeriesChart
          title="سود و هزینه هر ماه"
          :categories="trendCategories"
          :series="profitSeries"
        />
        <SeriesChart
          v-if="report.rows.length && !isOwn"
          title="فروش دوره جاری در برابر دوره قبل، به تفکیک کارشناس"
          :categories="peopleCategories"
          :series="peopleSeries"
        />
      </div>

      <!-- ===== Specialists ===== -->
      <section class="bg-surface rounded-card shadow-soft overflow-hidden">
        <h2 class="font-semibold text-ink p-4 pb-2">
          {{ isOwn ? "عملکرد شما در این بازه" : isB2B ? "عملکرد هر شرکت در این بازه" : "عملکرد کارشناسان در این بازه" }}
        </h2>
        <div v-if="!report.rows.length" class="p-8 text-center text-sm text-slate-400">
          در این بازه فروشی ثبت نشده است.
        </div>
        <div v-else class="overflow-x-auto">
          <table class="w-full text-sm min-w-[1200px]">
            <thead class="bg-slate-50/60 text-[11px] text-slate-400">
              <tr>
                <th class="text-right font-medium px-3 py-2">{{ isB2B ? "شرکت" : "کارشناس" }}</th>
                <th class="text-left font-medium px-3 py-2">فروش</th>
                <th class="text-left font-medium px-3 py-2">تارگت</th>
                <th class="text-left font-medium px-3 py-2">تحقق</th>
                <th v-if="!isOwn" class="text-left font-medium px-3 py-2">سهم</th>
                <th class="text-left font-medium px-3 py-2">سود</th>
                <th class="text-left font-medium px-3 py-2">حاشیه</th>
                <th class="text-left font-medium px-3 py-2">فاکتور</th>
                <th class="text-left font-medium px-3 py-2">مشتری جدید</th>
                <th v-for="c in extraCols" :key="c.label" class="text-left font-medium px-3 py-2">{{ c.label }}</th>
                <th class="text-left font-medium px-3 py-2">دوره قبل</th>
                <th class="text-left font-medium px-3 py-2">رشد</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="r in report.rows" :key="r.employee_id"
                class="border-t border-slate-50 hover:bg-slate-50/60"
              >
                <td class="px-3 py-2 text-ink">
                  {{ r.name }}
                  <span v-if="r.team" class="text-[11px] text-slate-400">· {{ r.team }}</span>
                </td>
                <td class="px-3 py-2 text-left ltr-nums">{{ rial(n(r.sales_rial)) }}</td>
                <td class="px-3 py-2 text-left ltr-nums text-slate-500">{{ rial(n(r.target_rial)) }}</td>
                <td class="px-3 py-2 text-left ltr-nums" :class="achievementTone(r.achievement_pct)">
                  {{ p(r.achievement_pct) }}
                </td>
                <td v-if="!isOwn" class="px-3 py-2 text-left ltr-nums text-slate-500">{{ p(r.share_pct) }}</td>
                <td class="px-3 py-2 text-left ltr-nums">{{ rial(n(r.profit_rial)) }}</td>
                <td class="px-3 py-2 text-left ltr-nums text-slate-500">{{ p(r.margin_pct) }}</td>
                <td class="px-3 py-2 text-left ltr-nums">{{ num(r.invoice_count) }}</td>
                <td class="px-3 py-2 text-left ltr-nums">{{ num(r.new_customers) }}</td>
                <td v-for="c in extraCols" :key="c.label" class="px-3 py-2 text-left ltr-nums text-slate-500">
                  {{ c.value(r) }}
                </td>
                <td class="px-3 py-2 text-left ltr-nums text-slate-400">
                  {{ r.prev_sales_rial === null ? "—" : rial(n(r.prev_sales_rial)) }}
                </td>
                <td class="px-3 py-2 text-left ltr-nums" :class="growthTone(r.growth_pct)">
                  {{ growthLabel(r.growth_pct) }}
                </td>
              </tr>
            </tbody>
            <tfoot v-if="!isOwn">
              <tr class="border-t-2 border-slate-100 font-semibold bg-slate-50/40">
                <td class="px-3 py-2 text-ink">جمع دپارتمان</td>
                <td class="px-3 py-2 text-left ltr-nums">{{ rial(n(report.totals.sales_rial)) }}</td>
                <td class="px-3 py-2 text-left ltr-nums">{{ rial(n(report.totals.target_rial)) }}</td>
                <td class="px-3 py-2 text-left ltr-nums" :class="achievementTone(report.totals.achievement_pct)">
                  {{ p(report.totals.achievement_pct) }}
                </td>
                <td class="px-3 py-2 text-left ltr-nums">{{ p(report.totals.share_pct) }}</td>
                <td class="px-3 py-2 text-left ltr-nums">{{ rial(n(report.totals.profit_rial)) }}</td>
                <td class="px-3 py-2 text-left ltr-nums">{{ p(report.totals.margin_pct) }}</td>
                <td class="px-3 py-2 text-left ltr-nums">{{ num(report.totals.invoice_count) }}</td>
                <td class="px-3 py-2 text-left ltr-nums">{{ num(report.totals.new_customers) }}</td>
                <td v-for="c in extraCols" :key="c.label" class="px-3 py-2 text-left ltr-nums">
                  {{ c.value(report.totals as any) }}
                </td>
                <td class="px-3 py-2 text-left ltr-nums text-slate-400">
                  {{ report.totals.prev_sales_rial === null ? "—" : rial(n(report.totals.prev_sales_rial)) }}
                </td>
                <td class="px-3 py-2 text-left ltr-nums" :class="growthTone(report.totals.growth_pct)">
                  {{ growthLabel(report.totals.growth_pct) }}
                </td>
              </tr>
            </tfoot>
          </table>
        </div>
      </section>

      <!-- ===== Person × month ===== -->
      <section
        v-if="report.rows.length && report.range.months.length > 1"
        class="bg-surface rounded-card shadow-soft overflow-hidden"
      >
        <h2 class="font-semibold text-ink p-4 pb-2">فروش هر نفر در هر ماه</h2>
        <div class="overflow-x-auto">
          <table class="w-full text-sm">
            <thead class="bg-slate-50/60 text-[11px] text-slate-400">
              <tr>
                <th class="text-right font-medium px-3 py-2">نام</th>
                <th v-for="m in report.range.months" :key="m.id" class="text-left font-medium px-3 py-2">{{ m.label }}</th>
                <th class="text-left font-medium px-3 py-2">جمع</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in report.rows" :key="r.employee_id" class="border-t border-slate-50">
                <td class="px-3 py-2 text-ink">{{ r.name }}</td>
                <td
                  v-for="(v, i) in r.months" :key="i"
                  class="px-3 py-2 text-left ltr-nums"
                  :style="{ background: heat(v) }"
                >{{ n(v) ? rial(n(v)) : "—" }}</td>
                <td class="px-3 py-2 text-left ltr-nums font-semibold">{{ rial(n(r.sales_rial)) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- ===== Teams ===== -->
      <section v-if="report.teams.length" class="grid lg:grid-cols-2 gap-4">
        <div class="bg-surface rounded-card shadow-soft overflow-hidden">
          <h2 class="font-semibold text-ink p-4 pb-2">تیم‌ها</h2>
          <div class="overflow-x-auto">
            <table class="w-full text-sm">
              <thead class="bg-slate-50/60 text-[11px] text-slate-400">
                <tr>
                  <th class="text-right font-medium px-3 py-2">تیم</th>
                  <th class="text-left font-medium px-3 py-2">نفرات</th>
                  <th class="text-left font-medium px-3 py-2">فروش</th>
                  <th class="text-left font-medium px-3 py-2">تحقق</th>
                  <th class="text-left font-medium px-3 py-2">سهم</th>
                  <th class="text-left font-medium px-3 py-2">رشد</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="t in report.teams" :key="t.name" class="border-t border-slate-50">
                  <td class="px-3 py-2 text-ink">{{ t.name }}</td>
                  <td class="px-3 py-2 text-left ltr-nums">{{ num(t.people) }}</td>
                  <td class="px-3 py-2 text-left ltr-nums">{{ rial(n(t.sales_rial)) }}</td>
                  <td class="px-3 py-2 text-left ltr-nums" :class="achievementTone(t.achievement_pct)">
                    {{ p(t.achievement_pct) }}
                  </td>
                  <td class="px-3 py-2 text-left ltr-nums text-slate-500">{{ p(t.share_pct) }}</td>
                  <td class="px-3 py-2 text-left ltr-nums" :class="growthTone(t.growth_pct)">
                    {{ growthLabel(t.growth_pct) }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
        <SeriesChart title="فروش و تارگت هر تیم" :categories="teamCategories" :series="teamSeries" />
      </section>

      <!-- ===== Customer segments ===== -->
      <section v-if="report.customer_groups.length" class="grid lg:grid-cols-2 gap-4">
        <div class="bg-surface rounded-card shadow-soft overflow-hidden">
          <div class="flex items-baseline justify-between gap-2 p-4 pb-2">
            <h2 class="font-semibold text-ink">فروش به تفکیک گروه مشتری</h2>
            <span v-if="topGroup" class="text-xs text-slate-400">
              گروه برتر: <span class="text-ink font-medium">{{ topGroup.name }}</span>
            </span>
          </div>
          <div class="overflow-x-auto">
            <table class="w-full text-sm">
              <thead class="bg-slate-50/60 text-[11px] text-slate-400">
                <tr>
                  <th class="text-right font-medium px-3 py-2">گروه</th>
                  <th class="text-left font-medium px-3 py-2">فروش</th>
                  <th class="text-left font-medium px-3 py-2">سهم</th>
                  <th class="text-left font-medium px-3 py-2">حاشیه</th>
                  <th class="text-left font-medium px-3 py-2">رشد</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="g in report.customer_groups" :key="g.group_id"
                  class="border-t border-slate-50"
                >
                  <td class="px-3 py-2 text-ink">{{ g.name }}</td>
                  <td class="px-3 py-2 text-left ltr-nums">{{ rial(n(g.sales_rial)) }}</td>
                  <td class="px-3 py-2 text-left ltr-nums text-slate-500">
                    {{ g.share_pct === null ? "—" : pct(g.share_pct) }}
                  </td>
                  <td class="px-3 py-2 text-left ltr-nums text-slate-500">
                    {{ g.margin_pct === null ? "—" : pct(g.margin_pct) }}
                  </td>
                  <td class="px-3 py-2 text-left ltr-nums" :class="growthTone(g.growth_pct)">
                    {{ growthLabel(g.growth_pct) }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
        <SeriesChart
          title="سهم فروش هر گروه مشتری"
          kind="pie"
          :categories="groupCategories"
          :series="groupSeries"
        />
      </section>
      <p
        v-else-if="!isOwn && isB2B"
        class="bg-surface rounded-card shadow-soft p-4 text-sm text-slate-400"
      >
        برای این بازه فروش به تفکیک گروه مشتری وارد نشده است — در صفحه‌ی ورود اطلاعات
        قابل ثبت است.
      </p>

      <!-- ===== Provinces ===== -->
      <section v-if="report.provinces.length" class="bg-surface rounded-card shadow-soft overflow-hidden">
        <h2 class="font-semibold text-ink p-4 pb-2">فروش استانی در این بازه</h2>
        <div class="overflow-x-auto">
          <table class="w-full text-sm">
            <thead class="bg-slate-50/60 text-[11px] text-slate-400">
              <tr>
                <th class="text-right font-medium px-3 py-2">استان</th>
                <th class="text-left font-medium px-3 py-2">فروش</th>
                <th class="text-left font-medium px-3 py-2">تارگت</th>
                <th class="text-left font-medium px-3 py-2">تحقق</th>
                <th class="text-left font-medium px-3 py-2">سهم</th>
                <th class="text-left font-medium px-3 py-2">رشد</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="p in report.provinces" :key="p.province_id"
                class="border-t border-slate-50"
              >
                <td class="px-3 py-2 text-ink">{{ p.name }}</td>
                <td class="px-3 py-2 text-left ltr-nums">{{ rial(n(p.sales_rial)) }}</td>
                <td class="px-3 py-2 text-left ltr-nums text-slate-500">{{ rial(n(p.target_rial)) }}</td>
                <td class="px-3 py-2 text-left ltr-nums" :class="achievementTone(p.achievement_pct)">
                  {{ p.achievement_pct === null ? "—" : pct(p.achievement_pct) }}
                </td>
                <td class="px-3 py-2 text-left ltr-nums text-slate-500">
                  {{ p.share_pct === null ? "—" : pct(p.share_pct) }}
                </td>
                <td class="px-3 py-2 text-left ltr-nums" :class="growthTone(p.growth_pct)">
                  {{ growthLabel(p.growth_pct) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>
  </div>
</template>
