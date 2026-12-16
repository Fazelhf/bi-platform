<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import type { DashChannel, DashData, DashParams, DashRep } from "@/api/sales2";
import { useMoney, loadMoneySettings } from "@/composables/useMoney";
import { useUiStore } from "@/stores/ui";
import ExcelButton from "@/components/sales2/ExcelButton.vue";
import Skeleton from "@/components/Skeleton.vue";
import { apiError } from "@/components/crm/formError";
import DashChart, { type Pick } from "./DashChart.vue";
import KpiTile from "./KpiTile.vue";
import RepModal from "./RepModal.vue";
import MonthModal from "./MonthModal.vue";
import DetailDrawer from "./DetailDrawer.vue";
import InvoiceDrawer from "./InvoiceDrawer.vue";
import ProvinceMap from "./ProvinceMap.vue";
import ProductsPanel from "./ProductsPanel.vue";
import {
  CHANNEL_COLOR, CHANNEL_LABEL, calendarOption, channelDonutOption, dailyOption, faNum, faPct,
  gaugeOption, halfDonutOption, newVsRepeatOption, paretoOption, provincesOption,
  repBarsOption, repTargetOption, topCustomersOption, trendOption, weekdayOption,
  type Fmt, type RepMetric,
} from "./options";
import { CHANNEL_TABS, fetchDash, useDashState } from "./state";

/**
 * داشبورد یک کانال فروش (یا هر سه با هم) — from آرپا only.
 *
 * Every chart of فروش ۱'s «داشبورد فروشنده» is here, plus trend, map,
 * products, customers and the calendar. Everything is clickable and each
 * click opens the detail of *that* section — a rep's new customers, their
 * receipts, their calls — not a generic page. Each step is in the URL, so
 * Back steps out of it.
 */
const props = defineProps<{ channel: DashChannel }>();
const { q, push, replace, back } = useDashState();
const router = useRouter();

const { money, toUnit, compact, unitLabel } = useMoney();
const ui = useUiStore();
const fmt: Fmt = { toUnit, compact };

const d = ref<DashData | null>(null);
const error = ref("");
const loading = ref(false);
const showPrev = ref(false);

const params = computed<DashParams>(() => ({
  channel: props.channel, from: q.value.from || undefined, to: q.value.to || undefined, province: q.value.province,
}));

let seq = 0;
async function load() {
  const my = ++seq;
  loading.value = true;
  error.value = "";
  try {
    const res = await fetchDash(params.value);
    if (my !== seq) return;
    d.value = res;
    if (!q.value.from) {
      const ym = (y: number, m: number) => `${y}-${String(m).padStart(2, "0")}`;
      replace({ from: ym(...res.range.from), to: ym(...res.range.to) });
    }
    // Warm the other channels for this range, so switching is instant.
    for (const c of CHANNEL_TABS) if (c !== props.channel) fetchDash({ ...params.value, channel: c }).catch(() => {});
  } catch (e) {
    if (my === seq) error.value = apiError(e);
  } finally {
    if (my === seq) loading.value = false;
  }
}
watch(() => JSON.stringify(params.value), load);
onMounted(async () => {
  await loadMoneySettings();
  await load();
});

// ---- range ------------------------------------------------------------------
const ymOf = (m: { jy: number; jm: number }) => `${m.jy}-${String(m.jm).padStart(2, "0")}`;
const PRESETS = [
  { key: "month", label: "ماه جاری" }, { key: "prev", label: "ماه قبل" },
  { key: "q", label: "سه ماه اخیر" }, { key: "ytd", label: "از اول سال" },
] as const;
function presetRange(p: (typeof PRESETS)[number]["key"]) {
  const months = d.value?.months ?? [];
  const last = months.length - 1;
  const at = (i: number) => ymOf(months[Math.max(0, Math.min(last, i))]);
  if (p === "month") return [at(last), at(last)];
  if (p === "prev") return [at(last - 1), at(last - 1)];
  if (p === "q") return [at(last - 2), at(last)];
  const y = months[last].jy;
  return [ymOf(months.find((m) => m.jy === y) ?? months[0]), at(last)];
}
const activePreset = computed(() => {
  if (!d.value?.months.length) return null;
  return PRESETS.find((p) => { const [f, t] = presetRange(p.key); return f === q.value.from && t === q.value.to; })?.key ?? null;
});
const custom = ref(false);
function setRange(f: string, t: string) { push({ from: f, to: t, det: null, inv: null }); }

// ---- کارنامه‌ی ماه ------------------------------------------------------------
// A month clicked on a chart opens its card; whatever is opened from the card
// (a کارشناس, a drawer) is then about that month, not the page's range.
const md = ref<DashData | null>(null);
const mdFailed = ref(false);
const mdLoading = ref(false);
const monthParams = computed<DashParams>(() => ({ ...params.value, from: q.value.month ?? undefined, to: q.value.month ?? undefined }));
let mseq = 0;
async function loadMonth() {
  const my = ++mseq;
  mdFailed.value = false;
  if (!q.value.month) { md.value = null; mdLoading.value = false; return; }
  mdLoading.value = true;
  try {
    const res = await fetchDash(monthParams.value);
    if (my === mseq) md.value = res;
  } catch {
    if (my === mseq) { md.value = null; mdFailed.value = true; }
  } finally {
    if (my === mseq) mdLoading.value = false;
  }
}
watch(() => (q.value.month ? JSON.stringify(monthParams.value) : ""), loadMonth, { immediate: true });
function openMonth(label: string, trend = d.value?.trend) {
  const t = trend?.find((x) => x.label === label);
  if (t) push({ month: ymOf(t), det: null, inv: null });
}
/** What the open cards and drawers are about: the open month, or the page. */
const at = computed(() => (q.value.month ? monthParams.value : params.value));
const atData = computed(() => (q.value.month ? md.value : d.value));
const atReps = computed<DashRep[]>(() => {
  const rows = (atData.value?.reps ?? []).filter((r) => r.id != null);
  if (q.value.rep == null || rows.some((r) => r.id === q.value.rep)) return rows;
  // Sold nothing that month: still a card, with zeros, not a nameless one.
  const r = reps.value.find((x) => x.id === q.value.rep);
  return r ? [...rows, { ...r, net_rial: 0, share_pct: 0, rolls: 0, roll_price_rial: null }] : rows;
});

// ---- data shortcuts ---------------------------------------------------------
const k = computed(() => d.value?.kpis);
const p = computed(() => d.value?.kpis_prev);
const reps = computed<DashRep[]>(() => d.value?.reps ?? []);
const spark = (key: "net_rial" | "invoices" | "active_customers" | "new_customers") =>
  d.value?.trend.map((t) => t[key]) ?? [];
const accent = computed(() => CHANNEL_COLOR[props.channel] ?? "#3b6fed");
const provinceName = computed(() =>
  q.value.province == null ? undefined : d.value?.provinces.find((r) => r.id === q.value.province)?.name);

// ---- what a click opens -------------------------------------------------------
const openDetail = (metric: string, rep?: number | null) => push({ det: rep ? `${metric}:${rep}` : metric });
const openCard = (rep: number | null | undefined) => { if (rep != null) push({ rep, det: null, inv: null }); };
const openInv = (inv: string) => push({ inv });
const repByName = (name: string) => reps.value.find((r) => r.name === name);

const REP_CHARTS = computed<{ title: string; note?: string; metric: string; metrics: RepMetric[]; line?: RepMetric; empty?: (r: DashRep) => boolean; emptyText?: string }[]>(() => [
  { title: "تعداد مشتری جدید", note: "اولین خرید مشتری در این بازه", metric: "new_customers",
    metrics: [{ key: "new_customers", label: "مشتری جدید", kind: "count", color: "#ec4899" }] },
  { title: "سود فروش و درصد سود", metric: "products", metrics: [{ key: "profit_rial", label: "سود فروش", kind: "money", color: "#10b981" }],
    line: { key: "margin_pct", label: "درصد سود", kind: "pct" },
    empty: (r) => r.margin_pct == null, emptyText: "بهای تمام‌شده‌ی فاکتورها هنوز از آرپا نیامده؛ بدون آن سود قابل محاسبه نیست." },
  { title: "تعداد فاکتور / مشتری فعال", metric: "customers", metrics: [
    { key: "invoices", label: "تعداد فاکتور", kind: "count", color: "#8b5cf6" },
    { key: "active_customers", label: "مشتری فعال", kind: "count", color: "#0ea5e9" }] },
  { title: "درصد رسیدن به تارگت", metric: "target", metrics: [{ key: "target_pct", label: "تحقق تارگت", kind: "pct", color: "#f59e0b" }],
    empty: (r) => r.target_pct == null, emptyText: "برای این بازه تارگتی تعریف نشده" },
  { title: "وصول‌شده / مانده مطالبات", note: "دریافت‌های تأییدشده‌ی مالی", metric: "collection", metrics: [
    { key: "collected_rial", label: "وصول‌شده", kind: "money", color: "#10b981" },
    { key: "receivable_rial", label: "مانده مطالبات", kind: "money", color: "#f43f5e" }] },
  { title: "نرخ وصول", note: "وصول بازه ÷ فروش بازه", metric: "collection",
    metrics: [{ key: "collection_pct", label: "نرخ وصول", kind: "pct", color: "#14b8a6" }],
    empty: (r) => r.collection_pct == null, emptyText: "وصولی ثبت نشده" },
  { title: "مقدار فروش (رول)", metric: "products", metrics: [{ key: "rolls", label: "رول", kind: "count", color: "#6366f1" }],
    line: { key: "roll_price_rial", label: "قیمت هر رول", kind: "money", color: "#f59e0b" } },
  { title: "تماس‌ها و نرخ تماس موفق", note: "از فعالیت‌های ثبت‌شده در CRM", metric: "calls",
    metrics: [{ key: "calls", label: "تعداد تماس", kind: "count", color: "#64748b" }],
    line: { key: "call_success_pct", label: "تماس موفق", kind: "pct", color: "#10b981" },
    empty: (r) => !r.calls, emptyText: "در این بازه تماسی در CRM ثبت نشده" },
  { title: "میانگین مبلغ هر فاکتور", metric: "invoices",
    metrics: [{ key: "avg_invoice_rial", label: "میانگین فاکتور", kind: "money", color: "#0ea5e9" }] },
]);

const opts = computed(() => {
  void ui.chartTheme;
  void unitLabel.value;
  const x = d.value;
  if (!x) return null;
  return {
    trend: trendOption(x.trend, props.channel, fmt),
    gauge: gaugeOption(x.kpis.target_pct, "تحقق تارگت بازه"),
    channels: x.channels ? channelDonutOption(x.channels, fmt) : null,
    repTarget: repTargetOption(reps.value, fmt, showPrev.value, x.previous.label),
    share: halfDonutOption(reps.value, money(x.kpis.gross_rial)),
    repCharts: REP_CHARTS.value.map((c) => ({
      ...c, option: repBarsOption(reps.value, c.metrics, fmt, c.line),
      isEmpty: c.empty ? reps.value.every(c.empty) : reps.value.every((r) => !(r[c.metrics[0].key] as number)),
    })),
    provinces: provincesOption(x.provinces, fmt),
    customers: topCustomersOption(x.top_customers, fmt),
    pareto: paretoOption(x.pareto, fmt),
    newRepeat: newVsRepeatOption(x.trend),
    calendar: calendarOption(x.daily, fmt),
    weekday: weekdayOption(x.weekday, fmt),
    daily: dailyOption(x.daily, fmt),
  };
});

function pickProvince(e: Pick) {
  const r = d.value?.provinces.find((x) => x.name === e.name);
  if (r?.id) {
    push({ geo: q.value.geo === r.id ? null : r.id });
    document.querySelector(".province-map")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }
}
function pickChannel(e: Pick) { if (e.data?.id) push({ tab: e.data.id }); }
function pickCustomer(id: number | undefined) {
  if (id) router.push({ name: "sales2-customer", params: { id } });
}
function pickDay(e: Pick) {
  // Heatmap cells are built from `daily` in order, so the index is the day.
  const day = d.value?.daily[e.dataIndex];
  if (day) openInv(`day:${day.date}`);
}

// ---- leaderboard ------------------------------------------------------------
const sortKey = ref<keyof DashRep>("net_rial");
const sorted = computed(() =>
  [...reps.value].sort((a, b) => Number(b[sortKey.value] ?? -1) - Number(a[sortKey.value] ?? -1)));
const maxNet = computed(() => Math.max(1, ...reps.value.map((r) => r.net_rial)));
const COLS: { key: keyof DashRep; label: string; f: (r: DashRep) => string; metric: string }[] = [
  { key: "net_rial", label: "فروش", f: (r) => money(r.net_rial, false), metric: "invoices" },
  { key: "target_pct", label: "تحقق", f: (r) => faPct(r.target_pct), metric: "target" },
  { key: "invoices", label: "فاکتور", f: (r) => faNum(r.invoices), metric: "invoices" },
  { key: "active_customers", label: "مشتری", f: (r) => faNum(r.active_customers), metric: "customers" },
  { key: "new_customers", label: "جدید", f: (r) => faNum(r.new_customers), metric: "new_customers" },
  { key: "rolls", label: "رول", f: (r) => faNum(r.rolls), metric: "products" },
  { key: "collected_rial", label: "وصول", f: (r) => money(r.collected_rial, false), metric: "collection" },
  { key: "receivable_rial", label: "مطالبات", f: (r) => money(r.receivable_rial, false), metric: "receivables" },
  { key: "calls", label: "تماس", f: (r) => faNum(r.calls), metric: "calls" },
];
const growth = (r: DashRep) => (r.prev_net_rial ? ((r.net_rial - r.prev_net_rial) / r.prev_net_rial) * 100 : null);

// ---- the drawers ------------------------------------------------------------
const det = computed(() => {
  if (!q.value.det) return null;
  const [metric, rep] = q.value.det.split(":");
  const repId = rep && /^\d+$/.test(rep) ? Number(rep) : null;
  return { metric, repId, repName: repId == null ? undefined : [...atReps.value, ...reps.value].find((r) => r.id === repId)?.name };
});
const scope = computed(() => [CHANNEL_LABEL[props.channel], atData.value?.range.label, provinceName.value].filter(Boolean).join(" · "));
</script>

<template>
  <div class="space-y-4">
    <!-- ===== Filter + path bar ===== -->
    <div class="sticky top-0 z-20 -mx-1 px-1 py-2 bg-canvas/90 backdrop-blur space-y-2">
      <div class="flex flex-wrap items-center gap-2">
        <div class="flex flex-wrap gap-1 bg-surface rounded-2xl p-1 shadow-soft">
          <button v-for="pr in PRESETS" :key="pr.key"
                  class="px-3 py-1.5 text-xs rounded-xl transition-colors"
                  :class="activePreset === pr.key && !custom ? 'bg-panel text-white' : 'text-slate-500 hover:bg-slate-100'"
                  @click="custom = false; setRange(...(presetRange(pr.key) as [string, string]))">{{ pr.label }}</button>
          <button class="px-3 py-1.5 text-xs rounded-xl transition-colors"
                  :class="custom || (!activePreset && d) ? 'bg-panel text-white' : 'text-slate-500 hover:bg-slate-100'"
                  @click="custom = !custom">دلخواه</button>
        </div>
        <template v-if="(custom || !activePreset) && d">
          <select :value="q.from" class="bg-surface border border-slate-200 rounded-xl px-2 py-1.5 text-xs" @change="setRange(($event.target as HTMLSelectElement).value, q.to < ($event.target as HTMLSelectElement).value ? ($event.target as HTMLSelectElement).value : q.to)">
            <option v-for="m in d.months" :key="ymOf(m)" :value="ymOf(m)">{{ m.label }}</option>
          </select>
          <span class="text-xs text-slate-400">تا</span>
          <select :value="q.to" class="bg-surface border border-slate-200 rounded-xl px-2 py-1.5 text-xs" @change="setRange(q.from, ($event.target as HTMLSelectElement).value)">
            <option v-for="m in d.months" :key="ymOf(m)" :value="ymOf(m)">{{ m.label }}</option>
          </select>
        </template>
        <select v-if="d" :value="q.province ?? ''" class="bg-surface border border-slate-200 rounded-xl px-2 py-1.5 text-xs"
                @change="push({ province: ($event.target as HTMLSelectElement).value ? Number(($event.target as HTMLSelectElement).value) : null })">
          <option value="">همه‌ی استان‌ها</option>
          <option v-for="r in d.provinces.filter((x) => x.id)" :key="r.id!" :value="r.id!">{{ r.name }}</option>
        </select>
        <label class="flex items-center gap-1.5 text-xs text-slate-500 bg-surface rounded-xl px-3 py-1.5 shadow-soft cursor-pointer">
          <input v-model="showPrev" type="checkbox" class="accent-brand-600" /> نمایش دوره‌ی قبل
        </label>
        <ExcelButton what="dashboard" :params="{ ...params }" />
        <span v-if="loading" class="w-4 h-4 rounded-full border-2 border-sky-500 border-t-transparent animate-spin" />
      </div>
      <!-- Where you are; each chip steps back out -->
      <div v-if="d" class="flex flex-wrap items-center gap-1.5 text-xs">
        <button v-if="q.province" class="h-7 px-2.5 rounded-lg bg-surface shadow-soft hover:bg-slate-50 text-slate-600" @click="back()">→ بازگشت</button>
        <span class="h-7 px-2.5 rounded-lg inline-flex items-center bg-surface shadow-soft text-ink">{{ d.range.label }}</span>
        <template v-if="provinceName">
          <span class="text-slate-300">‹</span>
          <button class="h-7 px-2.5 rounded-lg inline-flex items-center gap-1 bg-sky-50 text-sky-700 hover:bg-sky-100" @click="push({ province: null })">{{ provinceName }} <b>×</b></button>
        </template>
        <span class="text-slate-400 mr-2 hidden sm:inline">مقایسه با {{ d.previous.label }}</span>
      </div>
    </div>

    <p v-if="error" class="bg-red-50 text-red-600 text-sm rounded-xl px-3 py-2">{{ error }}</p>
    <div v-if="!d && !error" class="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-4 2xl:grid-cols-6 gap-3">
      <Skeleton v-for="i in 12" :key="i" class="h-24 rounded-card" />
      <Skeleton class="h-72 rounded-card col-span-2 lg:col-span-6" />
    </div>

    <template v-if="d && k && p && opts">
      <div class="space-y-4 transition-opacity duration-200" :class="loading ? 'opacity-70' : ''">
        <!-- ===== KPI strip: every tile opens its own list ===== -->
        <div class="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-4 2xl:grid-cols-6 gap-3">
          <KpiTile label="فروش خالص" :value="k.net_rial" :prev="p.net_rial" :format="(n) => money(n)" :spark="spark('net_rial')" :accent="accent"
                   :sub="k.returns_rial ? `پس از ${money(k.returns_rial)} مرجوعی` : ''" action @click="openDetail('invoices')" />
          <KpiTile label="تعداد فاکتور" :value="k.invoices" :prev="p.invoices" :format="(n) => faNum(Math.round(n))" :spark="spark('invoices')" accent="#8b5cf6" action @click="openDetail('invoices')" />
          <KpiTile label="میانگین هر فاکتور" :value="k.avg_invoice_rial" :prev="p.avg_invoice_rial" :format="(n) => money(n)" accent="#0ea5e9" action @click="openDetail('invoices')" />
          <KpiTile label="مشتری فعال" :value="k.active_customers" :prev="p.active_customers" :format="(n) => faNum(Math.round(n))" :spark="spark('active_customers')" accent="#14b8a6"
                   :sub="`${faNum(k.new_customers)} مشتری جدید`" action @click="openDetail('customers')" />
          <KpiTile label="تحقق تارگت" :value="k.target_pct" :prev="p.target_pct" points :format="(n) => faPct(Math.round(n * 10) / 10)" accent="#f59e0b"
                   :sub="k.target_rial ? `تارگت ${money(k.target_rial)}` : ''" missing="تارگتی تعریف نشده" action @click="openDetail('target')" />
          <KpiTile label="وصول در بازه" :value="k.collected_rial" :prev="p.collected_rial" :format="(n) => money(n)" accent="#10b981"
                   :sub="`نرخ وصول ${faPct(k.collection_pct)}`" action @click="openDetail('collection')" />
          <KpiTile label="مانده مطالبات" :value="k.receivable_rial" :prev="p.receivable_rial" lower-is-better :format="(n) => money(n)" accent="#f43f5e" sub="تا پایان بازه" action @click="openDetail('receivables')" />
          <KpiTile label="مشتری جدید" :value="k.new_customers" :prev="p.new_customers" :format="(n) => faNum(Math.round(n))" :spark="spark('new_customers')" accent="#ec4899" action @click="openDetail('new_customers')" />
          <KpiTile label="تعداد رول" :value="d.rolls.quantity" :format="(n) => faNum(Math.round(n))" accent="#6366f1"
                   :sub="d.rolls.avg_price_rial ? `میانگین ${money(d.rolls.avg_price_rial)} هر رول` : ''" action @click="openDetail('products')" />
          <KpiTile label="حاشیه سود ناخالص" :value="k.margin_pct" :prev="p.margin_pct" points :format="(n) => faPct(Math.round(n * 10) / 10)" accent="#22c55e"
                   :missing="`بها فقط برای ${faPct(k.cost_coverage_pct)} فروش ثبت شده`" />
          <KpiTile label="تماس‌های CRM" :value="k.calls" :prev="p.calls" :format="(n) => faNum(Math.round(n))" accent="#64748b"
                   :sub="`تماس موفق ${faPct(k.call_success_pct)}`" action @click="openDetail('calls')" />
          <KpiTile label="مرجوعی" :value="k.returns_rial" :prev="p.returns_rial" lower-is-better :format="(n) => money(n)" accent="#a855f7" action @click="router.push({ name: 'sales2-returns' })" />
        </div>

        <!-- ===== Trend ===== -->
        <div class="grid grid-cols-1 lg:grid-cols-3 gap-4">
          <DashChart class="lg:col-span-2" title="روند فروش ماهانه" hint="کلیک روی ماه: کارنامه‌ی ماه"
                     :note="channel === 'all' ? 'به تفکیک کانال، با تارگت و مشتری جدید' : 'فروش هر ماه، تارگت و مشتری جدید'"
                     :option="opts.trend" :height="300" @pick="(e) => openMonth(e.name)" />
          <DashChart v-if="opts.channels" title="سهم کانال‌ها" hint="کلیک: داشبورد کانال"
                     :option="opts.channels" :height="300" @pick="pickChannel" />
          <DashChart v-else title="تحقق تارگت بازه" hint="کلیک: ماه به ماه" :note="k.target_rial ? `${money(k.net_rial)} از ${money(k.target_rial)}` : ''"
                     :option="opts.gauge" whole :height="300" :empty-text="k.target_rial ? null : 'برای این بازه تارگتی تعریف نشده'" @pick="openDetail('target')" />
        </div>

        <!-- ===== کارشناس‌ها ===== -->
        <h2 class="text-base font-extrabold text-ink pt-2 flex items-center gap-2">
          <span class="w-1.5 h-5 rounded-full" :style="{ background: accent }" /> کارشناس‌ها
        </h2>
        <div class="grid grid-cols-1 lg:grid-cols-5 gap-4">
          <DashChart class="lg:col-span-3" title="فروش هر کارشناس در برابر تارگت" hint="کلیک: تارگت ماه به ماه"
                     note="نوار پررنگ فروش است و قاب نقطه‌چین تارگت"
                     :option="opts.repTarget" :height="Math.max(280, reps.length * 34 + 60)"
                     @pick="(e) => openDetail('target', repByName(e.name)?.id)" />
          <DashChart class="lg:col-span-2" title="سهم هر کارشناس از حجم فروش" hint="کلیک: کارنامه‌ی کارشناس" :option="opts.share"
                     :height="Math.max(280, reps.length * 34 + 60)" @pick="(e) => openCard(repByName(e.name)?.id)" />
        </div>

        <div class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          <DashChart v-for="c in opts.repCharts.filter((x) => !x.isEmpty)" :key="c.title" :title="c.title" :note="c.note" :option="c.option" :height="260"
                     hint="کلیک: جزئیات" @pick="(e) => openDetail(c.metric, repByName(e.name)?.id)" />
        </div>
        <!-- A chart with nothing to draw is left out, and said so once, here. -->
        <p v-if="opts.repCharts.some((x) => x.isEmpty)" class="text-[11px] text-slate-400 leading-6">
          نمودارهای بدون داده در این بازه نمایش داده نشده‌اند:
          <template v-for="(c, i) in opts.repCharts.filter((x) => x.isEmpty)" :key="c.title">
            <span v-if="i" class="mx-1">·</span><b class="font-medium text-slate-500">{{ c.title }}</b> ({{ c.emptyText ?? "داده‌ای نیست" }})
          </template>
        </p>

        <!-- Leaderboard: the name opens the card, each figure its own detail -->
        <section class="bg-surface rounded-card shadow-soft p-4 min-w-0">
          <h3 class="text-sm font-bold text-ink mb-3">جدول رتبه‌بندی کارشناس‌ها
            <span class="text-xs font-normal text-slate-400">— سرستون: مرتب‌سازی · نام: کارنامه · هر عدد: جزئیات همان عدد · مبالغ به {{ unitLabel }}</span></h3>
          <div class="overflow-x-auto">
            <table class="w-full text-sm whitespace-nowrap">
              <thead>
                <tr class="text-xs text-slate-400">
                  <th class="text-right font-normal py-2 pl-3">#</th>
                  <th class="text-right font-normal pl-3">کارشناس</th>
                  <th v-for="c in COLS" :key="c.key" class="text-left font-normal px-2 cursor-pointer select-none hover:text-ink"
                      :class="sortKey === c.key ? 'text-ink' : ''" @click="sortKey = c.key">{{ c.label }}{{ sortKey === c.key ? " ▾" : "" }}</th>
                  <th class="text-left font-normal px-2">رشد</th>
                </tr>
              </thead>
              <tbody class="divide-y divide-slate-100">
                <tr v-for="(r, i) in sorted" :key="r.id ?? -1" class="hover:bg-slate-50">
                  <td class="py-2 pl-3 text-slate-400">
                    <span v-if="i < 3" class="inline-flex w-6 h-6 items-center justify-center rounded-full text-[11px] font-bold text-white"
                          :class="['bg-amber-400', 'bg-slate-400', 'bg-orange-400'][i]">{{ faNum(i + 1) }}</span>
                    <template v-else>{{ faNum(i + 1) }}</template>
                  </td>
                  <td class="pl-3">
                    <button class="font-medium text-ink hover:text-sky-600 text-right" :disabled="r.id == null" @click="openCard(r.id)">{{ r.name }}</button>
                    <div class="h-1 mt-1 rounded-full bg-slate-100 w-36 overflow-hidden">
                      <div class="h-full rounded-full" :style="{ width: (r.net_rial / maxNet) * 100 + '%', background: accent }" />
                    </div>
                  </td>
                  <td v-for="c in COLS" :key="c.key" class="text-left px-1 ltr-nums">
                    <button class="px-1.5 py-0.5 rounded-md hover:bg-sky-100 hover:text-sky-700"
                            :class="c.key === 'target_pct' && r.target_pct != null ? (r.target_pct >= 100 ? 'text-emerald-600 font-bold' : r.target_pct < 60 ? 'text-red-500' : '') : ''"
                            @click="openDetail(c.metric, r.id)">{{ c.f(r) }}</button>
                  </td>
                  <td class="text-left px-2 ltr-nums text-xs" :class="(growth(r) ?? 0) >= 0 ? 'text-emerald-600' : 'text-red-500'">
                    <template v-if="growth(r) != null">{{ growth(r)! >= 0 ? "▲" : "▼" }} {{ faPct(Math.abs(Math.round(growth(r)!))) }}</template>
                    <template v-else>—</template>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <!-- ===== جغرافیا ===== -->
        <h2 class="text-base font-extrabold text-ink pt-2 flex items-center gap-2">
          <span class="w-1.5 h-5 rounded-full bg-sky-500" /> جغرافیا
        </h2>
        <ProvinceMap :params="params" :province-id="q.geo" :accent="accent"
                     @select="(id) => push({ geo: id })" @rep="openCard"
                     @customer="pickCustomer" @invoices="(id) => openInv(`prov:${id}`)" />
        <div v-if="q.province == null" class="grid grid-cols-1 gap-4">
          <div class="grid grid-cols-1 lg:grid-cols-3 gap-4 items-stretch">
            <DashChart class="lg:col-span-2" title="فروش و تارگت استان‌ها (بدون تهران)" hint="کلیک: ورود به استان" :option="opts.provinces" :height="270" @pick="pickProvince" />
            <button v-for="t in d.provinces.filter((x) => x.name.trim() === 'تهران')" :key="t.name"
                    class="text-right bg-surface rounded-card shadow-soft p-4 flex flex-col justify-center gap-4 hover:ring-2 hover:ring-sky-200 transition"
                    @click="pickProvince({ name: t.name, data: null, dataIndex: 0 })">
              <div>
                <p class="text-xs text-slate-500">تهران <span class="text-sky-600">· کلیک: جزئیات روی نقشه</span></p>
                <p class="text-xl font-extrabold text-ink ltr-nums">{{ money(t.net_rial) }}</p>
              </div>
              <div class="text-xs text-slate-500 space-y-0.5">
                <p>سهم از کل: <b class="text-ink">{{ faPct(t.share_pct) }}</b></p>
                <p>تارگت: <b class="text-ink">{{ t.target_rial ? money(t.target_rial) : "—" }}</b></p>
              </div>
              <div class="text-xs text-slate-500 space-y-0.5">
                <p>مشتری: <b class="text-ink">{{ faNum(t.customers) }}</b></p>
                <p>فاکتور: <b class="text-ink">{{ faNum(t.invoices) }}</b></p>
              </div>
              <div v-if="t.target_rial" class="flex-1 min-w-[10rem]">
                <div class="h-2.5 rounded-full bg-slate-100 overflow-hidden">
                  <div class="h-full rounded-full bg-gradient-to-l from-sky-500 to-indigo-500" :style="{ width: Math.min(100, (t.net_rial / t.target_rial) * 100) + '%' }" />
                </div>
                <p class="text-[11px] text-slate-400 mt-1">{{ faPct(Math.round((t.net_rial / t.target_rial) * 100)) }} از تارگت تهران</p>
              </div>
            </button>
          </div>
        </div>

        <!-- ===== محصول و مشتری ===== -->
        <h2 class="text-base font-extrabold text-ink pt-2 flex items-center gap-2">
          <span class="w-1.5 h-5 rounded-full bg-indigo-500" /> محصول و مشتری
        </h2>
        <ProductsPanel :products="d.products" @inv="openInv" />
        <div class="grid grid-cols-1 lg:grid-cols-3 gap-4">
          <DashChart title="۱۵ مشتری اول" hint="کلیک: صفحه‌ی مشتری" :option="opts.customers" :height="320"
                     :empty-text="d.top_customers.length ? null : 'فروشی ثبت نشده'"
                     @pick="(e) => pickCustomer([...d!.top_customers].reverse()[e.dataIndex]?.id)" />
          <DashChart title="تمرکز فروش (پارتو)" hint="کلیک: صفحه‌ی مشتری"
                     :note="d.pareto.customers_for_80 ? `${faNum(d.pareto.customers_for_80)} مشتری از ${faNum(d.pareto.customers)} مشتری، ۸۰٪ فروش را ساخته‌اند` : ''"
                     :option="opts.pareto" :height="320" :empty-text="d.pareto.rows.length ? null : 'فروشی ثبت نشده'"
                     @pick="(e) => pickCustomer(d!.pareto.rows[e.dataIndex]?.id)" />
          <DashChart title="مشتری جدید و قدیمی" hint="کلیک روی ماه: کارنامه‌ی ماه" note="هر ماه، چند مشتری اولین خریدشان بود"
                     :option="opts.newRepeat" :height="320" @pick="(e) => openMonth(e.name)" />
        </div>

        <!-- ===== زمان ===== -->
        <h2 class="text-base font-extrabold text-ink pt-2 flex items-center gap-2">
          <span class="w-1.5 h-5 rounded-full bg-amber-500" /> الگوی زمانی
        </h2>
        <div class="grid grid-cols-1 lg:grid-cols-3 gap-4">
          <DashChart class="lg:col-span-2" title="تقویم فروش" hint="کلیک روی روز: فاکتورها" note="هر خانه یک روز؛ هرچه پررنگ‌تر، فروش بیشتر"
                     :option="opts.calendar" :height="250" @pick="pickDay" />
          <DashChart title="فروش بر حسب روز هفته" hint="کلیک: فاکتورهای آن روز" :option="opts.weekday" :height="250"
                     @pick="(e) => openInv(`wd:${e.dataIndex}`)" />
          <DashChart class="lg:col-span-3" title="فروش روزانه" hint="کلیک روی روز: فاکتورها" :option="opts.daily" :height="230"
                     @pick="(e) => d!.daily[e.dataIndex] && openInv(`day:${d!.daily[e.dataIndex].date}`)" />
        </div>
      </div>
    </template>

    <!-- Drill-downs: each is a step in the URL; Back closes it -->
    <MonthModal v-if="q.month && d" :month="q.month" :months="d.months" :data="md" :loading="mdLoading" :failed="mdFailed"
                :params="monthParams" :province-name="provinceName"
                @update:month="(m) => replace({ month: m })" @close="back()" @retry="loadMonth"
                @whole="(m) => push({ from: m, to: m, month: null, det: null, inv: null })"
                @detail="(m, rep) => openDetail(m, rep)" @inv="openInv" @rep="openCard" @channel="(c) => push({ tab: c })" />
    <RepModal v-if="q.rep != null && atData" :rep-id="q.rep" :channel="channel" :from="at.from ?? ''" :to="at.to ?? ''"
              :reps="atReps" @update:rep-id="(id) => replace({ rep: id })" @close="back()"
              @detail="(m) => openDetail(m, q.rep)" @inv="openInv" @month="(l, t) => openMonth(l, t)" />
    <DetailDrawer v-if="det" :metric="det.metric" :rep-name="det.repName" :scope="scope"
                  :params="{ ...at, rep: det.repId }" @close="back()" @card="openCard(det.repId)" />
    <InvoiceDrawer v-if="q.inv && d" :inv="q.inv" :scope="scope" :params="{ ...at, rep: q.rep }"
                   @close="back()" @rep="(id) => openCard(id)" />
  </div>
</template>
