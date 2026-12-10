<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import type { EChartsOption } from "@/lib/echarts";
import { graphic } from "@/lib/echarts";
import { sales2Api, type LedgerBookFilter, type LedgerReport, type LedgerRow } from "@/api/sales2";
import JalaliDateField from "@/components/JalaliDateField.vue";
import Skeleton from "@/components/Skeleton.vue";
import EmptyState from "@/components/EmptyState.vue";
import { apiError } from "@/components/crm/formError";
import { AXIS, TOOLTIP, mutedColor, surfaceColor } from "@/components/charts/theme";
import { faDigits, isoToJalali, todayIso } from "@/utils/jalali";
import DashChart, { type Pick } from "./dash/DashChart.vue";
import KpiTile from "./dash/KpiTile.vue";
import LedgerReceivables from "./LedgerReceivables.vue";
import LedgerAccountPanel from "./LedgerAccountPanel.vue";
import { NO_FILTERS, oldAmount, type LedgerFilters, type SortKey } from "./ledgerView";

/**
 * فروش ۲ › مطالبات — the receivables to read, as charts: how much is owed
 * and to whom, how old it is, who chases it, which book it sits in, and what
 * finance has corrected by hand. Nothing here changes anything; finance works
 * the same figures on مالی › مطالبات.
 *
 * Every tile, bar and slice opens the parties behind it (the list, read-only,
 * already filtered) and every party opens its account; each step has a way
 * back to where it came from.
 */
const FA = new Intl.NumberFormat("fa-IR");
const FA1 = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 1 });
const n = (v: string | number | null | undefined) => Number(v ?? 0);
/** میلیارد ریال once it is that large: what a reader takes in at a glance. */
const money = (v: number) => {
  const a = Math.abs(v);
  if (a >= 1e9) return `${FA1.format(a / 1e9)} میلیارد`;
  if (a >= 1e6) return `${FA1.format(a / 1e6)} میلیون`;
  return FA.format(Math.round(a));
};
const exact = (v: number) => `${FA.format(Math.round(Math.abs(v)))} ریال`;
const jd = (iso: string | null | undefined) => {
  const j = iso ? isoToJalali(iso) : null;
  return j ? faDigits(`${j.jy}/${String(j.jm).padStart(2, "0")}/${String(j.jd).padStart(2, "0")}`) : "—";
};

const BOOKS: { key: LedgerBookFilter; label: string }[] = [
  { key: "all", label: "هر دو دفتر" },
  { key: "main", label: "رسمی (دفتر اصلی)" },
  { key: "second", label: "غیر رسمی (رول مارکت)" },
];
const BOOK_COLOR = { main: "#3b6fed", second: "#8b5cf6" } as const;

const book = ref<LedgerBookFilter>("all");
const asOf = ref(todayIso());
const data = ref<LedgerReport | null>(null);
const loading = ref(true);
const error = ref("");

async function load() {
  loading.value = true;
  error.value = "";
  try {
    data.value = await sales2Api.ledgerReceivables({ book: book.value, as_of: asOf.value, months: 11, open: 1 });
  } catch (e) {
    error.value = apiError(e);
  } finally {
    loading.value = false;
  }
}
watch([book, asOf], load);
onMounted(load);

// ---- where the reader is: the charts, a list behind one, or one account -----
type Preset = { title: string; book?: LedgerBookFilter; filters?: Partial<LedgerFilters>; sortKey?: SortKey;
  sortDir?: "asc" | "desc" };
const list = ref<Preset | null>(null);
const account = ref<LedgerRow | null>(null);
/** Back from an account goes to the list it was opened from, if any. */
function back() {
  if (account.value) account.value = null;
  else list.value = null;
  window.scrollTo({ top: 0, behavior: "smooth" });
}
function openList(p: Preset) {
  list.value = { book: book.value, sortKey: "balance", sortDir: "desc", ...p };
  account.value = null;
  window.scrollTo({ top: 0, behavior: "smooth" });
}

// ---- the figures --------------------------------------------------------------
const rows = computed(() => data.value?.rows ?? []);
const cols = computed(() => data.value?.columns ?? []);
const debtors = computed(() => rows.value.filter((r) => n(r.balance) > 0));
const creditors = computed(() => rows.value.filter((r) => n(r.balance) < 0));
const owed = computed(() => debtors.value.reduce((s, r) => s + n(r.balance), 0));
const owedUs = computed(() => -creditors.value.reduce((s, r) => s + n(r.balance), 0));
const old = computed(() => rows.value.reduce((s, r) => s + oldAmount(r, cols.value), 0));
const before = computed(() => rows.value.reduce((s, r) => s + n(r.buckets.before), 0));
const adjusted = computed(() => rows.value.filter((r) => r.adjustments?.length));
const adjustment = computed(() => adjusted.value.reduce((s, r) => s + n(r.adjustment), 0));
const pct = (part: number, whole: number) => (whole ? `${FA1.format((part / whole) * 100)}٪ از مطالبات` : "");

const tip = (extra: object = {}) => ({ ...TOOLTIP, confine: true, hideDelay: 250, ...extra });
const gradV = (hex: string) => new graphic.LinearGradient(0, 0, 0, 1, [{ offset: 0, color: hex }, { offset: 1, color: hex + "66" }]);
const gradH = (hex: string) => new graphic.LinearGradient(1, 0, 0, 0, [{ offset: 0, color: hex }, { offset: 1, color: hex + "88" }]);
const axisMoney = { ...AXIS.value, axisLabel: { ...AXIS.value.axisLabel, formatter: (v: number) => (v ? FA1.format(v / 1e9) : "۰") } };

/** Age: what is open in each month column, oldest (ماه های قبل) first. */
const ageColor = (k: number) => (k === 0 ? "#dc2626" : k < cols.value.length - 3 ? "#f59e0b" : "#3b6fed");
const ageOption = computed<EChartsOption>(() => {
  const c = cols.value;
  const vals = c.map((col) => debtors.value.reduce((s, r) => s + n(r.buckets[col.key]), 0));
  return {
    tooltip: tip({ trigger: "axis", formatter: (it: any) => {
      const i = it[0].dataIndex;
      const parties = debtors.value.filter((r) => n(r.buckets[c[i].key]) > 0).length;
      return `<b>${c[i].label}</b><br/>${exact(vals[i])}<br/>${FA.format(parties)} طرف حساب<br/><span style="opacity:.7">کلیک: همین‌ها</span>`;
    } }),
    grid: { top: 16, right: 8, bottom: 8, left: 8, containLabel: true },
    xAxis: { ...AXIS.category, data: c.map((x) => x.label), axisLabel: { ...AXIS.category.axisLabel, interval: 0, rotate: c.length > 8 ? 35 : 0 } },
    yAxis: { ...axisMoney, name: "میلیارد", nameTextStyle: { color: mutedColor(), fontSize: 10 } },
    series: [{ type: "bar", barMaxWidth: 34, cursor: "pointer",
      data: vals.map((v, k) => ({ value: v, itemStyle: { color: gradV(ageColor(k)), borderRadius: [6, 6, 0, 0] } })),
      label: { show: true, position: "top", fontSize: 10, color: mutedColor(), formatter: (p: any) => (p.value ? FA1.format(p.value / 1e9) : "") } }],
  };
});

/** The biggest debtors. */
const top = computed(() => [...debtors.value].sort((a, b) => n(b.balance) - n(a.balance)).slice(0, 12));
const topOption = computed<EChartsOption>(() => {
  const r = [...top.value].reverse();
  return {
    tooltip: tip({ trigger: "axis", formatter: (it: any) => {
      const x = r[it[0].dataIndex];
      const o = oldAmount(x, cols.value);
      return `<b>${x.name}</b><br/>${exact(n(x.balance))}${o ? `<br/>بیش از سه ماه: ${money(o)}` : ""}`
        + `${x.marketer ? `<br/>بازاریاب: ${x.marketer}` : ""}<br/><span style="opacity:.7">کلیک: حساب</span>`;
    } }),
    grid: { top: 4, right: 46, bottom: 4, left: 8, containLabel: true },
    xAxis: { ...axisMoney, show: false },
    yAxis: { ...AXIS.category, data: r.map((x) => x.name),
      axisLabel: { ...AXIS.category.axisLabel, width: 150, overflow: "truncate", fontSize: 10 } },
    series: [
      { type: "bar", stack: "t", barWidth: 13, cursor: "pointer", name: "بیش از سه ماه",
        itemStyle: { color: "#f59e0b" }, data: r.map((x) => Math.min(n(x.balance), oldAmount(x, cols.value))) },
      { type: "bar", stack: "t", barWidth: 13, cursor: "pointer", name: "سه ماه اخیر",
        itemStyle: { color: gradH("#3b6fed"), borderRadius: [0, 6, 6, 0] },
        data: r.map((x) => Math.max(0, n(x.balance) - oldAmount(x, cols.value))),
        label: { show: true, position: "right", fontSize: 10, color: mutedColor(),
          formatter: (p: any) => FA1.format(n(r[p.dataIndex].balance) / 1e9) } },
    ],
  };
});

/** Who chases it: owed per marketer, old part apart. */
const byMarketer = computed(() => {
  const m = new Map<string, { name: string; total: number; old: number; count: number }>();
  for (const r of debtors.value) {
    const name = (r.marketer || "").trim() || "—";
    const x = m.get(name) ?? { name, total: 0, old: 0, count: 0 };
    x.total += n(r.balance);
    x.old += Math.min(n(r.balance), oldAmount(r, cols.value));
    x.count += 1;
    m.set(name, x);
  }
  return [...m.values()].sort((a, b) => b.total - a.total).slice(0, 12);
});
const marketerOption = computed<EChartsOption>(() => {
  const r = [...byMarketer.value].reverse();
  const label = (x: { name: string }) => (x.name === "—" ? "بدون بازاریاب" : x.name);
  return {
    tooltip: tip({ trigger: "axis", formatter: (it: any) => {
      const x = r[it[0].dataIndex];
      return `<b>${label(x)}</b><br/>${exact(x.total)} · ${FA.format(x.count)} طرف حساب`
        + `${x.old ? `<br/>بیش از سه ماه: ${money(x.old)}` : ""}<br/><span style="opacity:.7">کلیک: همین‌ها</span>`;
    } }),
    legend: { top: 0, itemWidth: 10, itemHeight: 10, icon: "roundRect", textStyle: { fontSize: 11, color: mutedColor() } },
    grid: { top: 26, right: 46, bottom: 4, left: 8, containLabel: true },
    xAxis: { ...axisMoney, show: false },
    yAxis: { ...AXIS.category, data: r.map(label), axisLabel: { ...AXIS.category.axisLabel, width: 120, overflow: "truncate", fontSize: 10 } },
    series: [
      { type: "bar", stack: "t", barWidth: 13, cursor: "pointer", name: "بیش از سه ماه",
        itemStyle: { color: "#f59e0b" }, data: r.map((x) => x.old) },
      { type: "bar", stack: "t", barWidth: 13, cursor: "pointer", name: "سه ماه اخیر",
        itemStyle: { color: gradH("#10b981"), borderRadius: [0, 6, 6, 0] }, data: r.map((x) => x.total - x.old),
        label: { show: true, position: "right", fontSize: 10, color: mutedColor(),
          formatter: (p: any) => FA1.format(r[p.dataIndex].total / 1e9) } },
    ],
  };
});

/** Which book it sits in — with both books on screen. */
const bookOption = computed<EChartsOption>(() => {
  const by = { main: 0, second: 0 };
  for (const r of debtors.value) {
    by.main += Math.max(0, n(r.by_book.main));
    by.second += Math.max(0, n(r.by_book.second));
  }
  return {
    tooltip: tip({ trigger: "item", formatter: (p: any) => `<b>${p.name}</b><br/>${exact(p.value)} · ${FA1.format(p.percent)}٪<br/><span style="opacity:.7">کلیک: همین دفتر</span>` }),
    legend: { bottom: 0, itemWidth: 10, itemHeight: 10, icon: "roundRect", textStyle: { fontSize: 11, color: mutedColor() } },
    series: [{ type: "pie", radius: ["50%", "76%"], center: ["50%", "44%"], cursor: "pointer",
      itemStyle: { borderRadius: 10, borderColor: surfaceColor(), borderWidth: 3 },
      label: { formatter: (p: any) => `${FA1.format(p.percent)}٪`, fontSize: 12, fontWeight: 700, color: mutedColor() },
      data: [
        { name: "رسمی (دفتر اصلی)", value: by.main, id: "main", itemStyle: { color: BOOK_COLOR.main } },
        { name: "غیر رسمی (رول مارکت)", value: by.second, id: "second", itemStyle: { color: BOOK_COLOR.second } },
      ] }],
  };
});

// ---- clicks ---------------------------------------------------------------------
function pickAge(p: Pick) {
  const c = cols.value[p.dataIndex];
  if (c) openList({ title: `مانده‌ی باز در «${c.label}»`, filters: { side: "debit", bucket: c.key }, sortKey: `b:${c.key}` });
}
function pickTop(p: Pick) {
  const r = [...top.value].reverse()[p.dataIndex];
  if (r) { account.value = r; window.scrollTo({ top: 0, behavior: "smooth" }); }
}
function pickMarketer(p: Pick) {
  const x = [...byMarketer.value].reverse()[p.dataIndex];
  if (x) openList({ title: x.name === "—" ? "بدون بازاریاب" : `بازاریاب: ${x.name}`, filters: { side: "debit", marketer: x.name } });
}
function pickBook(p: Pick) {
  const key = (p.data?.id ?? "") as "main" | "second";
  if (key) openList({ title: BOOKS.find((b) => b.key === key)!.label, book: key, filters: { side: "debit" } });
}
const tiles = computed(() => [
  { label: "مطالبات (بدهکاران)", value: owed.value, accent: "#3b6fed", sub: `${FA.format(debtors.value.length)} طرف حساب`,
    open: () => openList({ title: "همه‌ی بدهکاران", filters: { side: "debit" } }) },
  { label: "بستانکاران (پیش‌دریافت)", value: owedUs.value, accent: "#10b981", sub: `${FA.format(creditors.value.length)} طرف حساب — بیش از بدهی پرداخت کرده‌اند`,
    open: () => openList({ title: "بستانکاران", filters: { side: "credit" }, sortDir: "asc" }) },
  { label: "معوق بیش از سه ماه", value: old.value, accent: "#f59e0b", sub: pct(old.value, owed.value),
    open: () => openList({ title: "معوق بیش از سه ماه", filters: { age: "old" }, sortKey: "oldest_open", sortDir: "asc" }) },
  { label: "ماه‌های قبل", value: before.value, accent: "#dc2626", sub: pct(before.value, owed.value),
    open: () => openList({ title: "مانده‌ی ماه‌های قبل", filters: { side: "debit", bucket: "before" }, sortKey: "b:before" }) },
  { label: "اصلاح حسابدار", value: Math.abs(adjustment.value), accent: "#64748b",
    sub: adjusted.value.length ? `${FA.format(adjusted.value.length)} حساب · ${adjustment.value < 0 ? "کم" : "اضافه"} شده بیرون از آرپا` : "اصلاحی ثبت نشده",
    open: () => openList({ title: "حساب‌های اصلاح‌شده توسط حسابداری", filters: { ...NO_FILTERS, adjusted: true } }) },
]);
</script>

<template>
  <!-- One party's account -->
  <div v-if="account" class="space-y-3">
    <button class="rounded-xl px-3 py-2 text-sm bg-slate-100 text-slate-700 hover:bg-slate-200" @click="back">
      → بازگشت {{ list ? `به «${list.title}»` : "به نمودارها" }}
    </button>
    <LedgerAccountPanel
      :key="account.id + asOf" :accounts="account.accounts" :customer="account.customer" :as-of="asOf"
      @close="back"
    />
  </div>

  <!-- The parties behind a chart -->
  <LedgerReceivables
    v-else-if="list" :key="JSON.stringify(list)" readonly
    :preset="{ ...list, asOf, months: 11 }" @back="back"
  />

  <!-- The charts -->
  <div v-else class="space-y-4">
    <div class="bg-surface rounded-card shadow-soft p-3 flex flex-wrap items-center gap-2">
      <div class="flex rounded-xl bg-slate-100 p-1">
        <button
          v-for="b in BOOKS" :key="b.key"
          class="rounded-lg px-3 py-1.5 text-sm transition"
          :class="book === b.key ? 'bg-surface shadow-sm text-ink font-medium' : 'text-slate-500'"
          @click="book = b.key"
        >{{ b.label }}</button>
      </div>
      <div class="flex items-center gap-2 text-sm text-slate-500">
        منتهی به <JalaliDateField v-model="asOf" class="w-40" />
      </div>
      <span class="flex-1" />
      <button
        class="rounded-xl px-3 py-2 text-sm bg-slate-100 text-slate-700 hover:bg-slate-200"
        @click="openList({ title: 'همه‌ی طرف حساب‌ها' })"
      >جدول کامل</button>
    </div>
    <p v-if="data" class="text-[11px] text-slate-400 px-1">
      از دفتر آرپا<template v-for="s in data.sources" :key="s.book"> · {{ s.label }} تا {{ jd(s.last_date) }}</template>
      · مبالغ به ریال · روی هر عدد و نمودار بزنید تا حساب‌های پشتش بیاید
    </p>

    <p v-if="error" class="bg-red-50 text-red-600 text-sm rounded-xl px-3 py-2">{{ error }}</p>
    <div v-if="loading && !data" class="grid grid-cols-2 lg:grid-cols-5 gap-3">
      <Skeleton v-for="i in 5" :key="i" class="h-24 rounded-card" />
    </div>
    <EmptyState
      v-else-if="data && !rows.length" title="هنوز دفتری وارد نشده"
      hint="حسابداری دفترهای آرپا را از «مالی › مطالبات» وارد می‌کند."
    />

    <template v-else-if="data">
      <div class="grid grid-cols-2 lg:grid-cols-5 gap-3" :class="loading ? 'opacity-60' : ''">
        <KpiTile
          v-for="t in tiles" :key="t.label" :label="t.label" :value="t.value" :format="money"
          :accent="t.accent" :sub="t.sub" action :title="exact(t.value)" @click="t.open()"
        />
      </div>

      <div class="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <DashChart
          class="lg:col-span-2" title="سن مطالبات" hint="کلیک روی ماه: حساب‌های همان ماه"
          note="هر ستون: آنچه از فاکتورهای آن ماه هنوز باز است · قرمز ماه‌های قبل، کهربایی بیش از سه ماه، آبی سه ماه اخیر · میلیارد ریال"
          :option="ageOption" :height="300" @pick="pickAge"
        />
        <DashChart
          v-if="book === 'all'" title="سهم هر دفتر" hint="کلیک: همان دفتر"
          :option="bookOption" :height="300" @pick="pickBook"
        />
        <DashChart
          v-else title="بستانکاران و بدهکاران" hint="کلیک: همان دسته"
          :option="{
            tooltip: tip({ trigger: 'item', formatter: (p: any) => `<b>${p.name}</b><br/>${exact(p.value)}` }),
            legend: { bottom: 0, itemWidth: 10, itemHeight: 10, icon: 'roundRect', textStyle: { fontSize: 11, color: mutedColor() } },
            series: [{ type: 'pie', radius: ['50%', '76%'], center: ['50%', '44%'], cursor: 'pointer',
              itemStyle: { borderRadius: 10, borderColor: surfaceColor(), borderWidth: 3 },
              label: { formatter: (p: any) => `${FA1.format(p.percent)}٪`, fontSize: 12, fontWeight: 700, color: mutedColor() },
              data: [
                { name: 'بدهکاران', value: owed, id: 'debit', itemStyle: { color: '#3b6fed' } },
                { name: 'بستانکاران', value: owedUs, id: 'credit', itemStyle: { color: '#10b981' } },
              ] }],
          }"
          :height="300"
          @pick="(p) => (p.data?.id === 'credit' ? tiles[1] : tiles[0]).open()"
        />
      </div>

      <div class="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <DashChart
          title="بزرگ‌ترین بدهکاران" hint="کلیک: حساب همان شخص"
          note="کهربایی: بخشی که بیش از سه ماه مانده · میلیارد ریال"
          :option="topOption" :height="Math.max(300, top.length * 30 + 30)" @pick="pickTop"
        />
        <DashChart
          title="مطالبات هر بازاریاب" hint="کلیک: حساب‌های همان بازاریاب"
          :option="marketerOption" :height="Math.max(300, byMarketer.length * 30 + 50)" @pick="pickMarketer"
        />
      </div>
    </template>
  </div>
</template>
