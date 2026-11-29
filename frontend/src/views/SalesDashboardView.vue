<script setup lang="ts">
import { defaultPeriodId, type MonthProgress, type Period } from "@/types";
import { computed, onMounted, ref, watch } from "vue";
import api from "@/api/client";
import { salesApi } from "@/api/sales";
import SeriesChart, { type CompareSpec } from "@/components/charts/SeriesChart.vue";
import ChartCompareModal from "@/components/ChartCompareModal.vue";
import DashboardSkeleton from "@/components/DashboardSkeleton.vue";
import EmptyState from "@/components/EmptyState.vue";
import ExportActions from "@/components/ExportActions.vue";
import WeekProgress from "@/components/WeekProgress.vue";
import PeriodCalendar from "@/components/PeriodCalendar.vue";
import ReconcilePanel from "@/components/ReconcilePanel.vue";
import PeriodReport from "@/components/PeriodReport.vue";
import { num, pct, rial } from "@/utils/format";
import SectionBoard from "@/components/boards/SectionBoard.vue";

/** One component serves three channels, so its board follows the channel. */
const SECTION_BY_CHANNEL: Record<string, string> = {
  team: "sales_team",
  organizational: "sales_org",
  b2b: "sales_b2b",
};

/**
 * Mirrors the workbook's two chart sheets:
 *   داشبورد فروشنده — 11 charts (9 per-salesperson + 2 provincial)
 *   داشبورد تیم     — 9 charts across the 5 teams
 */
const props = withDefaults(defineProps<{ channel?: string; title?: string }>(), {
  channel: "team",
  title: "داشبورد فروش",
});

const boardSection = computed(() => SECTION_BY_CHANNEL[props.channel] ?? "sales_team");

interface Detail {
  period: { id: number; label: string };
  salespeople: Record<string, any>[];
  teams: Record<string, any>[];
  provinces: { name: string; sales: number; target: number }[];
  /** The period's headline figures, and the same per day (or week) it was entered in. */
  totals?: Record<string, number>;
  daily?: ({ period_id: number; label: string } & Record<string, number>)[];
  /** Entered for this period but not approved — so not on these charts. */
  pending?: { rows: number; revenue: number; draft: number; submitted: number };
}

const periods = ref<Period[]>([]);
const periodA = ref<number | null>(null);
const periodB = ref<number | null>(null);   // side-by-side comparison month
const compare = ref(false);
const data = ref<Detail | null>(null);
const dataB = ref<Detail | null>(null);
const tab = ref<"people" | "teams" | "period">("people");
/**
 * «داشبورد تیم» is off for now, at the company's request. Its charts and
 * data stay in place — set this back to true to bring the tab back.
 */
const SHOW_TEAM_DASHBOARD = false;
const loading = ref(false);

// When a week is picked from the strip the charts show just that week;
// otherwise they show the whole month (its weeks rolled up).
const weekId = ref<number | null>(null);
const progress = ref<MonthProgress | null>(null);
const showBreakdown = ref(false);
/**
 * A day inside the picked week, when the channel records daily. Without it a
 * day entered on the sheet could only be seen inside its whole week.
 */
const dayId = ref<number | null>(null);
const weekDays = computed(
  () => progress.value?.weeks.find((w) => w.id === weekId.value)?.day_periods ?? [],
);
/** The period on screen: the day, else the week, else the month. */
const subPeriod = computed(() => dayId.value ?? weekId.value);
const viewedPeriod = computed(() => subPeriod.value ?? periodA.value);

const ENTRY_ROUTE: Record<string, string> = {
  team: "sales-entry", organizational: "sales-org-entry", b2b: "sales-b2b-entry",
};

async function fetchDetail(pid: number): Promise<Detail> {
  const { data } = await api.get("/sales/dashboard/detail/", {
    params: { period: pid, channel: props.channel },
  });
  return data;
}

async function loadProgress() {
  if (!periodA.value) return;
  try {
    progress.value = await salesApi.monthProgress(periodA.value, { channel: props.channel });
  } catch {
    progress.value = null; // months that were never split have no strip
  }
}

async function load() {
  if (!viewedPeriod.value) return;
  loading.value = true;
  try {
    data.value = await fetchDetail(viewedPeriod.value);
    dataB.value = compare.value && periodB.value ? await fetchDetail(periodB.value) : null;
  } finally {
    loading.value = false;
  }
}

function pickWeek(id: number | null) {
  weekId.value = id;
  dayId.value = null;
}

/* ==========================================================================
 * Charts, declared as data.
 *
 * They used to be written out one by one with their series inline, and only
 * the six built through helper functions ever looked at the comparison month.
 * The other fourteen — سود/هزینه, فاکتور/مشتری, وصول/مطالبات, استان and the
 * whole team tab — silently ignored it, which is why "مقایسه با ماه دیگر"
 * looked broken: ticking it changed six charts out of twenty.
 *
 * Declaring each chart's metrics instead of its series means one builder
 * produces the bars, and comparison is simply "do it twice per metric". A
 * chart added later gets both comparison modes for free.
 * ======================================================================== */
type Scope = "people" | "teams" | "provinces";
interface Metric { key: string; label: string; percent?: boolean }
interface ChartDef {
  title: string;
  scope: Scope;
  metrics: Metric[];
  percent?: boolean;
  height?: number;
  /** Drawn as a line on a second axis beside the bars (see SeriesChart). */
  line?: Metric;
}

function rowsOf(d: Detail | null, scope: Scope): Record<string, any>[] {
  if (!d) return [];
  if (scope === "teams") return d.teams ?? [];
  if (scope === "provinces") return d.provinces ?? [];
  return d.salespeople ?? [];
}

/** Names present in either month, so nobody is dropped by comparing. */
function categoriesFor(scope: Scope): string[] {
  const out = rowsOf(data.value, scope).map((r) => r.name);
  if (!dataB.value) return out;
  const seen = new Set(out);
  for (const r of rowsOf(dataB.value, scope)) {
    if (!seen.has(r.name)) { seen.add(r.name); out.push(r.name); }
  }
  return out;
}

function seriesFor(def: ChartDef) {
  const cats = def.scope === "provinces" ? provinceCategories.value : categoriesFor(def.scope);
  const rowsA = rowsOf(data.value, def.scope);
  const rowsB = dataB.value ? rowsOf(dataB.value, def.scope) : null;
  const at = (rows: Record<string, any>[], name: string, key: string) =>
    Number(rows.find((r) => r.name === name)?.[key] ?? 0);

  const out: { name: string; values: number[] }[] = [];
  for (const m of def.metrics) {
    // With a comparison month the month has to be in the legend, or two
    // identically-named series sit side by side.
    out.push({
      name: rowsB ? `${m.label} (${data.value?.period.label})` : m.label,
      values: cats.map((n) => at(rowsA, n, m.key)),
    });
    if (rowsB) {
      out.push({
        name: `${m.label} (${dataB.value!.period.label})`,
        values: cats.map((n) => at(rowsB, n, m.key)),
      });
    }
  }
  return out;
}

function specOf(def: ChartDef): CompareSpec {
  // The line's measure can be compared across months too.
  return { scope: def.scope, metrics: def.line ? [...def.metrics, def.line] : def.metrics };
}

/** The line series for a chart that has one — one per month when comparing. */
function linesFor(def: ChartDef) {
  if (!def.line) return [];
  const cats = categoriesFor(def.scope);
  const at = (d: Detail | null, name: string) =>
    Number(rowsOf(d, def.scope).find((r) => r.name === name)?.[def.line!.key] ?? 0);
  const out = [{
    name: dataB.value ? `${def.line.label} (${data.value?.period.label})` : def.line.label,
    values: cats.map((n) => at(data.value, n)),
  }];
  if (dataB.value) {
    out.push({
      name: `${def.line.label} (${dataB.value.period.label})`,
      values: cats.map((n) => at(dataB.value, n)),
    });
  }
  return out;
}

// B2B is wholesale on credit: tonnage and collection replace call activity,
// and the counterparty is a company rather than a retail customer.
const isB2B = computed(() => props.channel === "b2b");
/** فروش بانکی leads with the seven figures it enters every day. */
const isBank = computed(() => props.channel === "organizational");
const buyer = computed(() => (isB2B.value ? "شرکت" : "مشتری"));

const peopleCharts = computed<ChartDef[]>(() => {
  const base: ChartDef[] = [
    // No «فروش ریالی» here: the board's «فروش هر کارشناس» above is the same
    // chart (with the target beside it), and showing both read as two numbers.
    { title: `تعداد ${buyer.value} جدید`, scope: "people", metrics: [{ key: "new_customers", label: `${buyer.value} جدید` }] },
    // Profit in rial as the bars, the margin as a line on its own percent axis
    // — so the amount and how good a margin it was read off one chart.
    { title: "درصد سود فروش", scope: "people",
      metrics: [{ key: "profit", label: "سود فروش" }],
      line: { key: "profit_margin", label: "درصد سود", percent: true } },
    { title: `تعداد فروش / تعداد ${buyer.value}`, scope: "people", metrics: [
      { key: "invoices", label: isB2B.value ? "تعداد قرارداد / فاکتور" : "تعداد فاکتور فروش" },
      { key: "active_customers", label: `${buyer.value} فعال` }] },
    { title: "درصد رسیدن به تارگت", scope: "people", percent: true,
      metrics: [{ key: "target_achievement", label: "تحقق تارگت", percent: true }] },
  ];
  const bank: ChartDef[] = isBank.value
    ? [
        { title: "مبلغ استعلام‌های ثبت‌شده", scope: "people",
          metrics: [{ key: "inquiries", label: "مبلغ استعلام‌های ثبت‌شده" }] },
        { title: "پیش‌فاکتور صادره / کنسل‌شده", scope: "people", metrics: [
          { key: "proforma_issued", label: "پیش‌فاکتور صادره" },
          { key: "proforma_cancelled", label: "پیش‌فاکتور کنسل‌شده" }] },
        { title: "وصول نقدی", scope: "people", metrics: [{ key: "collected", label: "وصول نقدی" }] },
      ]
    : [];
  const tail: ChartDef[] = isB2B.value
    ? [
        { title: "مقدار فروش (تن)", scope: "people", metrics: [{ key: "quantity_ton", label: "مقدار فروش (تن)" }] },
        { title: "نرخ وصول مطالبات", scope: "people", percent: true,
          metrics: [{ key: "collection_rate", label: "نرخ وصول", percent: true }] },
        { title: "وصول‌شده / مانده مطالبات", scope: "people", metrics: [
          { key: "collected", label: "مبلغ وصول‌شده" }, { key: "receivables", label: "مانده مطالبات" }] },
        { title: "میانگین قیمت هر تن", scope: "people", metrics: [{ key: "price_per_ton", label: "قیمت هر تن" }] },
      ]
    : [
        { title: "تعداد تماس", scope: "people", metrics: [{ key: "calls", label: "تعداد تماس" }] },
        { title: "نرخ تماس موفق", scope: "people", percent: true,
          metrics: [{ key: "call_conversion", label: "تماس به فروش", percent: true }] },
      ];
  return [...base, ...bank, ...tail];
});

const teamCharts = computed<ChartDef[]>(() => [
  { title: "فروش ریالی تیم‌ها", scope: "teams", metrics: [{ key: "revenue", label: "فروش ریالی" }] },
  { title: "تعداد فاکتور فروش", scope: "teams", metrics: [{ key: "invoices", label: "تعداد فاکتور" }] },
  { title: "مشتری فعال / مشتری جدید", scope: "teams", metrics: [
    { key: "active_customers", label: "مشتری فعال" }, { key: "new_customers", label: "مشتری جدید" }] },
  { title: "فروش در برابر تارگت", scope: "teams", metrics: [
    { key: "revenue", label: "فروش ریالی" }, { key: "target", label: "تارگت فروش" }] },
  { title: "سود / هزینه فروش", scope: "teams", metrics: [
    { key: "profit", label: "سود فروش" }, { key: "cost", label: "هزینه فروش" }] },
  { title: "درصد سود فروش", scope: "teams", percent: true,
    metrics: [{ key: "profit_margin", label: "درصد سود", percent: true }] },
  { title: "نسبت تماس موفق", scope: "teams", metrics: [{ key: "success_call_ratio", label: "نسبت تماس موفق" }] },
  { title: "درصد تحقق تارگت", scope: "teams", percent: true,
    metrics: [{ key: "target_achievement", label: "تحقق تارگت", percent: true }] },
  { title: "سهم تیم از فروش به تارگت", scope: "teams", percent: true,
    metrics: [{ key: "share_of_total_target", label: "سهم از تارگت کل", percent: true }] },
  { title: "هزینه به فروش", scope: "teams", percent: true,
    metrics: [{ key: "cost_to_sales", label: "هزینه به فروش", percent: true }] },
]);

// ---- the charts that are not plain per-entity bars ------------------------
const names = computed(() => categoriesFor("people"));
const teamNames = computed(() => categoriesFor("teams"));

/**
 * Every province except تهران, which has its own chart: beside it the other
 * provinces' bars were slivers. Provinces that sold nothing stay on the
 * chart — «کجا فروش نداشتیم» is as much the question as «کجا داشتیم». The
 * server sends them ordered by sales, then by plan; the comparison month
 * reuses the same list so the bars line up.
 */
const isTehran = (name: string) => name.trim() === "تهران";
const provinceCategories = computed(() =>
  (data.value?.provinces ?? []).filter((p) => !isTehran(p.name)).map((p) => p.name),
);
const provinceChart: ChartDef = {
  title: "فروش و تارگت استان‌ها (بدون تهران)", scope: "provinces", height: 340,
  metrics: [{ key: "sales", label: "فروش" }, { key: "target", label: "تارگت" }],
};

const tehran = computed(() => (data.value?.provinces ?? []).find((p) => isTehran(p.name)));
const tehranB = computed(() => (dataB.value?.provinces ?? []).find((p) => isTehran(p.name)));
const tehranSeries = computed(() => {
  const a = data.value?.period.label;
  const out = [
    { name: dataB.value ? `فروش (${a})` : "فروش", values: [tehran.value?.sales ?? 0] },
    { name: dataB.value ? `تارگت (${a})` : "تارگت", values: [tehran.value?.target ?? 0] },
  ];
  if (dataB.value) {
    const b = dataB.value.period.label;
    out.push(
      { name: `فروش (${b})`, values: [tehranB.value?.sales ?? 0] },
      { name: `تارگت (${b})`, values: [tehranB.value?.target ?? 0] },
    );
  }
  return out;
});

/**
 * Share of volume, per month.
 *
 * A pie shows one whole split into parts, so two months cannot share one —
 * the slices would no longer sum to anything. When comparing, the chart
 * becomes two donuts side by side, which is what you actually want to look
 * at: the same names in the same colours, two shapes to eyeball.
 */
function volumeShareOf(d: Detail | null) {
  return [{
    name: "سهم",
    values: names.value.map((n) =>
      Number(rowsOf(d, "people").find((p) => p.name === n)?.volume_share ?? 0)),
  }];
}
const volumeShare = computed(() => volumeShareOf(data.value));
const volumeShareB = computed(() => volumeShareOf(dataB.value));

const fa = (n: number) => new Intl.NumberFormat("fa-IR").format(n);

/* ---- فروش بانکی: the seven daily figures --------------------------------
 * The tiles are the period's totals; the charts below them are the same
 * figures day by day, one bar per day entered on the sheet. */
const BANK_TILES: { key: string; label: string; money?: boolean }[] = [
  { key: "revenue", label: "فروش (طبق فاکتورهای ثبت‌شده)", money: true },
  { key: "inquiries", label: "استعلام‌های ثبت‌شده", money: true },
  { key: "proforma_issued", label: "پیش‌فاکتورهای صادره", money: true },
  { key: "proforma_cancelled", label: "پیش‌فاکتورهای کنسل‌شده", money: true },
  { key: "collected", label: "وصول نقدی", money: true },
  { key: "invoices", label: "تعداد فروش" },
  { key: "new_customers", label: "تعداد مشتری جدید" },
];
const bankTotal = (key: string) => Number(data.value?.totals?.[key] ?? 0);
/** Of what was quoted, how much fell through; of what was sold, how much came in as cash. */
const cancelRate = computed(() => {
  const issued = bankTotal("proforma_issued");
  return issued ? (bankTotal("proforma_cancelled") / issued) * 100 : null;
});
const collectionRate = computed(() => {
  const sold = bankTotal("revenue");
  return sold ? (bankTotal("collected") / sold) * 100 : null;
});
const dailyRows = computed(() => data.value?.daily ?? []);
const dailyLabels = computed(() =>
  dailyRows.value.map((d) => (/^\d+$/.test(d.label) ? fa(Number(d.label)) : d.label)),
);
const dailySeries = (metrics: { key: string; label: string }[]) =>
  metrics.map((m) => ({ name: m.label, values: dailyRows.value.map((d) => Number(d[m.key] ?? 0)) }));
const DAILY_CHARTS = [
  { title: "فروش و وصول نقدی روزانه", metrics: [
    { key: "revenue", label: "فروش" }, { key: "collected", label: "وصول نقدی" }] },
  { title: "استعلام و پیش‌فاکتور روزانه", metrics: [
    { key: "inquiries", label: "استعلام ثبت‌شده" },
    { key: "proforma_issued", label: "پیش‌فاکتور صادره" },
    { key: "proforma_cancelled", label: "پیش‌فاکتور کنسل‌شده" }] },
  { title: "تعداد فروش و مشتری جدید روزانه", metrics: [
    { key: "invoices", label: "تعداد فروش" },
    { key: "new_customers", label: "مشتری جدید" }] },
];

const totalRevenue = computed(() =>
  (data.value?.salespeople ?? []).reduce((s, p) => s + Number(p.revenue || 0), 0),
);

/* ==========================================================================
 * Multi-month close-up.
 *
 * The checkbox above answers "this month against that one". When the manager
 * wants several at once, cramming them into twenty small cards makes all
 * twenty unreadable — so the months are chosen here and one chart is opened
 * big across them.
 * ======================================================================== */
const compareMonths = ref<number[]>([]);
const compareOpen = ref<{ spec: CompareSpec; title: string } | null>(null);

function toggleCompareMonth(id: number) {
  const i = compareMonths.value.indexOf(id);
  if (i >= 0) compareMonths.value.splice(i, 1);
  else compareMonths.value.push(id);
  compareMonths.value.sort(
    (a, b) => periods.value.findIndex((p) => p.id === a) - periods.value.findIndex((p) => p.id === b),
  );
}

function openCompare(spec: CompareSpec, title: string) {
  // Opening with nothing chosen would show an empty modal; fall back to the
  // month on screen plus the one before it.
  if (!compareMonths.value.length && periodA.value) {
    const i = periods.value.findIndex((p) => p.id === periodA.value);
    compareMonths.value = [periods.value[i - 1]?.id, periodA.value].filter(Boolean) as number[];
  }
  compareOpen.value = { spec, title };
}

onMounted(async () => {
  periods.value = await salesApi.periods();
  // Main period = latest month that has data; comparison starts unset.
  periodA.value = defaultPeriodId(periods.value);
  periodB.value = null;
  await Promise.all([load(), loadProgress()]);
});
watch([periodA, periodB, compare, weekId, dayId, () => props.channel], load);
// Changing the month reloads the strip and drops any week drill-down.
watch([periodA, () => props.channel], () => {
  weekId.value = null;
  dayId.value = null;
  loadProgress();
});
</script>

<template>
  <div class="space-y-4">
    <!-- Header: month picker + comparison toggle -->
    <div class="flex items-center justify-between flex-wrap gap-3">
      <div>
        <h2 class="text-lg font-bold text-ink">{{ title }}</h2>
        <p v-if="data" class="text-xs text-slate-400 mt-0.5">
          فروش کل این کانال: <span class="ltr-nums">{{ rial(totalRevenue) }}</span>
        </p>
      </div>
      <div class="flex items-center gap-2 flex-wrap" data-tour="month">
        <ExportActions :section="channel" :period="periodA" />
        <select v-model.number="periodA" class="bg-surface border border-slate-200 rounded-xl px-3 py-1.5 text-sm">
          <option v-for="p in periods" :key="p.id" :value="p.id">{{ p.label }}</option>
        </select>
        <label class="flex items-center gap-1.5 text-sm text-slate-500 bg-surface border border-slate-200 rounded-xl px-3 py-1.5 cursor-pointer hover:bg-slate-50 transition-colors">
          <input v-model="compare" type="checkbox" class="rounded accent-brand-600" /> مقایسه با ماه دیگر
        </label>
        <select
          v-if="compare"
          v-model.number="periodB"
          class="bg-surface border border-slate-200 rounded-xl px-3 py-1.5 text-sm"
        >
          <option :value="null">— ماه مقایسه —</option>
          <option v-for="p in periods" :key="p.id" :value="p.id">{{ p.label }}</option>
        </select>
      </div>
    </div>

    <!-- Several months at once: choose here, then open any chart close-up -->
    <details data-tour="multi-month" class="bg-surface rounded-card shadow-soft no-print">
      <summary class="px-4 py-2.5 text-sm text-slate-500 cursor-pointer select-none flex items-center gap-2">
        <span>مقایسه چند ماه</span>
        <span v-if="compareMonths.length" class="text-[11px] bg-panel text-white rounded-full px-2 py-0.5">
          {{ compareMonths.length }} ماه
        </span>
        <span class="text-xs text-slate-300 mr-auto hidden sm:inline">
          ماه‌ها را انتخاب کنید، سپس روی «مقایسه ماه‌ها» در هر نمودار بزنید
        </span>
      </summary>
      <div class="px-4 pb-3 flex flex-wrap gap-1.5">
        <button
          v-for="p in periods" :key="p.id"
          class="text-xs rounded-xl px-3 py-1.5 border transition-colors"
          :class="compareMonths.includes(p.id)
            ? 'bg-panel text-white border-panel'
            : 'bg-surface text-slate-500 border-slate-200 hover:bg-slate-50'"
          @click="toggleCompareMonth(p.id)"
        >{{ p.label }}</button>
        <button
          v-if="compareMonths.length"
          class="text-xs text-red-500 hover:bg-red-50 rounded-xl px-3 py-1.5"
          @click="compareMonths = []"
        >پاک کردن</button>
      </div>
    </details>

    <ChartCompareModal
      v-if="compareOpen"
      :spec="compareOpen.spec"
      :title="compareOpen.title"
      :channel="channel"
      :periods="periods"
      :selected="compareMonths"
      @update:selected="compareMonths = $event"
      @close="compareOpen = null"
    />

    <!-- Week strip: progress through the month + drill-down -->
    <div class="flex items-center gap-3 flex-wrap">
      <WeekProgress :progress="progress" :selected="weekId" @pick="pickWeek" />
      <button
        v-if="(progress?.weeks.length ?? 0) > 1"
        class="text-xs text-brand-600 hover:underline no-print"
        @click="showBreakdown = !showBreakdown"
      >{{ showBreakdown ? "بستن تفکیک هفته‌ها" : "تفکیک هفته‌ها و تقویم" }}</button>
    </div>

    <!-- Days of the picked week, for a channel that records daily -->
    <div v-if="weekDays.length" data-tour="days" class="flex items-center gap-1.5 flex-wrap no-print">
      <span class="text-xs text-slate-500 px-1">روز:</span>
      <button
        class="px-3 h-8 rounded-xl text-xs transition-colors"
        :class="dayId === null ? 'bg-panel text-white' : 'bg-surface border border-slate-200 hover:bg-slate-50 text-slate-600'"
        @click="dayId = null"
      >کل هفته</button>
      <button
        v-for="d in weekDays" :key="d.id"
        class="w-8 h-8 rounded-xl text-xs transition-colors"
        :class="dayId === d.id ? 'bg-panel text-white' : 'bg-surface border border-slate-200 hover:bg-slate-50 text-slate-600'"
        :title="d.label"
        @click="dayId = d.id"
      >{{ d.jalali_day === null ? "—" : fa(d.jalali_day) }}</button>
    </div>

    <!-- Entered but not approved: the sheet shows it, these charts do not.
         Said out loud, so the two pages never just disagree. -->
    <div
      v-if="data?.pending?.rows"
      data-tour="pending"
      class="bg-amber-50 border border-amber-200 text-amber-800 rounded-card px-4 py-3 text-sm leading-6 flex flex-wrap items-center gap-x-3 no-print"
    >
      <span>
        {{ fa(data.pending.rows) }} ستون فروش این دوره هنوز تأیید نشده
        <template v-if="data.pending.submitted">({{ fa(data.pending.submitted) }} در انتظار تأیید<template v-if="data.pending.draft">، {{ fa(data.pending.draft) }} پیش‌نویس</template>)</template>
        <template v-else>(پیش‌نویس)</template>
        — جمعاً <span class="ltr-nums font-medium">{{ rial(data.pending.revenue) }}</span> فروش
        که در جدول ورود اطلاعات دیده می‌شود ولی در این داشبورد نیست. داشبورد فقط ارقام تأییدشده را نشان می‌دهد.
      </span>
      <RouterLink
        v-if="ENTRY_ROUTE[channel]"
        :to="{ name: ENTRY_ROUTE[channel] }"
        class="text-brand-600 hover:underline whitespace-nowrap"
      >رفتن به ورود اطلاعات</RouterLink>
    </div>

    <!-- Calendar + the proof that the weeks add up to the month -->
    <div
      v-if="showBreakdown && progress"
      class="bg-surface rounded-card shadow-soft p-5 grid grid-cols-1 lg:grid-cols-2 gap-6"
    >
      <PeriodCalendar
        :calendar="progress.calendar"
        :selected-week="progress.weeks.find(w => w.id === weekId)?.seq ?? null"
        @pick="(seq) => pickWeek(progress!.weeks.find(w => w.seq === seq)?.id ?? null)"
      />
      <div>
        <h4 class="font-semibold text-ink text-sm mb-3">کنترل مغایرت</h4>
        <ReconcilePanel :recon="progress.reconciliation" />
      </div>
    </div>

    <!-- Tabs -->
    <div class="flex gap-1 w-fit" data-tour="tabs">
      <button
        class="px-4 py-1.5 rounded-xl text-sm"
        :class="tab === 'people' ? 'bg-panel text-white' : 'bg-surface border border-slate-200 hover:bg-slate-50'"
        @click="tab = 'people'"
      >داشبورد فروشنده</button>
      <button
        v-if="SHOW_TEAM_DASHBOARD"
        class="px-4 py-1.5 rounded-xl text-sm"
        :class="tab === 'teams' ? 'bg-panel text-white' : 'bg-surface border border-slate-200 hover:bg-slate-50'"
        @click="tab = 'teams'"
      >داشبورد تیم</button>
      <button
        class="px-4 py-1.5 rounded-xl text-sm"
        :class="tab === 'period' ? 'bg-panel text-white' : 'bg-surface border border-slate-200 hover:bg-slate-50'"
        @click="tab = 'period'"
      >گزارش دوره‌ای</button>
    </div>

    <!-- The section's board — the month's headline figures — first, above
         the per-salesperson charts: they are what a manager opens this page
         to see. Not on «گزارش دوره‌ای», which picks its own range of months. -->
    <SectionBoard v-if="tab !== 'period'" :section="boardSection" :period="periodA" :week="subPeriod" part="top" />

    <!-- ========== گزارش دوره‌ای ==========
         A range of months rather than one, so it owns its own period picker
         and ignores the month selector above. -->
    <PeriodReport v-if="tab === 'period'" :channel="channel" />

    <DashboardSkeleton v-else-if="loading || !data" :cards="0" :charts="6" :table="false" />

    <!-- ========== داشبورد فروشنده ========== -->
    <template v-else-if="tab === 'people'">
      <!-- ===== فروش بانکی: the daily figures, totals then day by day ===== -->
      <section v-if="isBank" class="bg-surface rounded-card shadow-soft p-5 space-y-4">
        <div class="flex items-baseline justify-between flex-wrap gap-2">
          <h3 class="font-bold text-ink">شاخص‌های روزانه‌ی فروش بانکی — {{ data.period.label }}</h3>
          <span class="text-xs text-slate-400">جمع ارقام تأییدشده‌ی همین دوره، همان‌طور که روزانه وارد شده</span>
        </div>
        <div class="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3">
          <div v-for="t in BANK_TILES" :key="t.key" class="bg-slate-50 rounded-xl px-3 py-2">
            <p class="text-[11px] text-slate-400">{{ t.label }}</p>
            <p class="text-sm font-bold text-ink ltr-nums">{{ t.money ? rial(bankTotal(t.key)) : num(bankTotal(t.key)) }}</p>
          </div>
          <div class="bg-slate-50 rounded-xl px-3 py-2" title="پیش‌فاکتور کنسل‌شده ÷ پیش‌فاکتور صادره">
            <p class="text-[11px] text-slate-400">نرخ کنسلی پیش‌فاکتور</p>
            <p class="text-sm font-bold ltr-nums" :class="cancelRate === null ? 'text-slate-300' : 'text-ink'">
              {{ cancelRate === null ? "—" : pct(cancelRate) }}
            </p>
          </div>
          <div class="bg-slate-50 rounded-xl px-3 py-2" title="وصول نقدی ÷ فروش">
            <p class="text-[11px] text-slate-400">وصول نقدی به فروش</p>
            <p class="text-sm font-bold ltr-nums" :class="collectionRate === null ? 'text-slate-300' : 'text-ink'">
              {{ collectionRate === null ? "—" : pct(collectionRate) }}
            </p>
          </div>
        </div>
        <div v-if="dailyRows.length" class="grid grid-cols-1 lg:grid-cols-3 gap-4">
          <SeriesChart
            v-for="c in DAILY_CHARTS" :key="c.title"
            :title="c.title" :categories="dailyLabels" :series="dailySeries(c.metrics)"
          />
        </div>
      </section>

      <div v-if="!names.length" class="bg-surface rounded-card shadow-soft">
        <EmptyState
          icon="📊"
          title="داده‌ای برای این ماه نیست"
          hint="برای این دوره هنوز فروش تاییدشده‌ای ثبت نشده است. پس از ثبت و تأیید داده، نمودارها اینجا ظاهر می‌شوند."
        />
      </div>
      <template v-else>
        <div class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          <SeriesChart
            v-for="def in peopleCharts" :key="def.title"
            :title="def.title"
            :categories="names"
            :series="seriesFor(def)"
            :percent="def.percent"
            :lines="linesFor(def)"
            :line-percent="!!def.line?.percent"
            :compare="specOf(def)"
            @compare="openCompare"
          />

          <!-- Share of volume: one whole split into parts. Two months cannot
               share a pie, so comparing splits it into two donuts. -->
          <template v-if="dataB">
            <SeriesChart
              :title="`درصد از حجم فروش — ${data.period.label}`" kind="pie" percent
              :categories="names" :series="volumeShare"
            />
            <SeriesChart
              :title="`درصد از حجم فروش — ${dataB.period.label}`" kind="pie" percent
              :categories="names" :series="volumeShareB"
            />
          </template>
          <SeriesChart
            v-else
            title="درصد از حجم فروش" kind="pie" percent
            :categories="names" :series="volumeShare"
          />
        </div>

        <!-- The other provinces get the room; تهران is one bar pair. -->
        <div class="grid grid-cols-1 lg:grid-cols-4 gap-4">
          <SeriesChart
            class="lg:col-span-3"
            :title="provinceChart.title" :height="provinceChart.height"
            :categories="provinceCategories"
            :series="seriesFor(provinceChart)"
            :compare="specOf(provinceChart)"
            @compare="openCompare"
          />
          <SeriesChart
            v-if="tehran"
            title="تهران" :height="provinceChart.height"
            :categories="['تهران']" :series="tehranSeries"
          />
        </div>
      </template>
    </template>

    <!-- ========== داشبورد تیم ========== -->
    <template v-else-if="SHOW_TEAM_DASHBOARD && tab === 'teams'">
      <div v-if="!teamNames.length" class="bg-surface rounded-card shadow-soft">
        <EmptyState
          icon="📊"
          title="داده‌ای برای این ماه نیست"
          hint="برای این دوره هنوز فروش تیمی تاییدشده‌ای ثبت نشده است. پس از ثبت و تأیید داده، نمودارها اینجا ظاهر می‌شوند."
        />
      </div>
      <div v-else class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
        <SeriesChart
          v-for="def in teamCharts" :key="def.title"
          :title="def.title"
          :categories="teamNames"
          :series="seriesFor(def)"
          :percent="def.percent"
          :compare="specOf(def)"
          @compare="openCompare"
        />
      </div>
    </template>

    <!-- The board's trend and detail table, under the charts. -->
    <SectionBoard v-if="tab !== 'period'" :section="boardSection" :period="periodA" :week="subPeriod" part="bottom" />
</div>
</template>
