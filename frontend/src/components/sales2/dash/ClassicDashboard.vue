<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import SeriesChart from "@/components/charts/SeriesChart.vue";
import DashboardSkeleton from "@/components/DashboardSkeleton.vue";
import ExcelButton from "@/components/sales2/ExcelButton.vue";
import EmptyState from "@/components/EmptyState.vue";
import type { DashChannel, DashData, DashRep } from "@/api/sales2";
import { rial } from "@/utils/format";
import DetailDrawer from "./DetailDrawer.vue";
import { fetchDash, useDashState } from "./state";

/**
 * «داشبورد قدیم» — the look of فروش ۱'s «داشبورد فروشنده», the same cards in
 * the same order, but drawn from آرپا like the new dashboards rather than
 * from the hand-entered sheets.
 *
 * Its figures map one-to-one onto the analytics rows: revenue → فروش خالص,
 * quantity → رول (no weights are recorded, so no tonnage), call conversion →
 * the CRM's successful-call rate.
 */
const props = defineProps<{ channel: Exclude<DashChannel, "all">; title: string }>();

const months = ref<{ jy: number; jm: number; label: string }[]>([]);
const month = ref("");
const compare = ref(false);
const monthB = ref("");
const data = ref<DashData | null>(null);
const dataB = ref<DashData | null>(null);
const loading = ref(false);
const ym = (m: { jy: number; jm: number }) => `${m.jy}-${String(m.jm).padStart(2, "0")}`;

async function load() {
  loading.value = true;
  try {
    const p = (m: string) => fetchDash({ channel: props.channel, from: m || undefined, to: m || undefined });
    data.value = await p(month.value);
    months.value = data.value.months;
    if (!month.value) month.value = ym({ jy: data.value.range.to[0], jm: data.value.range.to[1] });
    dataB.value = compare.value && monthB.value ? await p(monthB.value) : null;
  } finally {
    loading.value = false;
  }
}
onMounted(load);
watch([month, monthB, compare, () => props.channel], load);

const isB2B = computed(() => props.channel === "b2b");
const isBank = computed(() => props.channel === "organizational");
const buyer = computed(() => (isB2B.value ? "شرکت" : "مشتری"));

// ---- per-salesperson bars, with the comparison month side by side ---------
const labelA = computed(() => data.value?.range.label ?? "");
const labelB = computed(() => dataB.value?.range.label ?? "");
const names = computed(() => {
  const out = (data.value?.reps ?? []).map((r) => r.name);
  for (const r of dataB.value?.reps ?? []) if (!out.includes(r.name)) out.push(r.name);
  return out;
});
type Key = keyof DashRep;
const val = (d: DashData | null, name: string, key: Key) =>
  Number(d?.reps.find((r) => r.name === name)?.[key] ?? 0);

interface Def { title: string; metric: string; metrics: { key: Key; label: string }[]; percent?: boolean; line?: { key: Key; label: string } }
function series(def: Def) {
  const out: { name: string; values: number[] }[] = [];
  for (const m of def.metrics) {
    out.push({ name: dataB.value ? `${m.label} (${labelA.value})` : m.label, values: names.value.map((n) => val(data.value, n, m.key)) });
    if (dataB.value) out.push({ name: `${m.label} (${labelB.value})`, values: names.value.map((n) => val(dataB.value, n, m.key)) });
  }
  return out;
}
function lines(def: Def) {
  if (!def.line) return [];
  const l = def.line;
  const out = [{ name: dataB.value ? `${l.label} (${labelA.value})` : l.label, values: names.value.map((n) => val(data.value, n, l.key)) }];
  if (dataB.value) out.push({ name: `${l.label} (${labelB.value})`, values: names.value.map((n) => val(dataB.value, n, l.key)) });
  return out;
}

const charts = computed<Def[]>(() => [
  { title: "فروش هر کارشناس و تارگت", metric: "target", metrics: [{ key: "net_rial", label: "فروش" }, { key: "target_rial", label: "تارگت" }] },
  { title: `تعداد ${buyer.value} جدید`, metric: "new_customers", metrics: [{ key: "new_customers", label: `${buyer.value} جدید` }] },
  { title: "درصد سود فروش", metric: "products", metrics: [{ key: "profit_rial", label: "سود فروش" }], line: { key: "margin_pct", label: "درصد سود" } },
  { title: `تعداد فروش / تعداد ${buyer.value}`, metric: "customers", metrics: [
    { key: "invoices", label: isB2B.value ? "تعداد قرارداد / فاکتور" : "تعداد فاکتور فروش" },
    { key: "active_customers", label: `${buyer.value} فعال` }] },
  { title: "درصد رسیدن به تارگت", metric: "target", percent: true, metrics: [{ key: "target_pct", label: "تحقق تارگت" }] },
  ...(isBank.value ? [{ title: "وصول نقدی", metric: "collection", metrics: [{ key: "collected_rial" as Key, label: "وصول نقدی" }] }] : []),
  ...(isB2B.value
    ? [
        { title: "مقدار فروش (رول)", metric: "products", metrics: [{ key: "rolls" as Key, label: "مقدار فروش (رول)" }] },
        { title: "نرخ وصول مطالبات", metric: "collection", percent: true, metrics: [{ key: "collection_pct" as Key, label: "نرخ وصول" }] },
        { title: "وصول‌شده / مانده مطالبات", metric: "collection", metrics: [
          { key: "collected_rial" as Key, label: "مبلغ وصول‌شده" }, { key: "receivable_rial" as Key, label: "مانده مطالبات" }] },
        { title: "میانگین قیمت هر رول", metric: "products", metrics: [{ key: "roll_price_rial" as Key, label: "قیمت هر رول" }] },
      ]
    : [
        { title: "تعداد تماس", metric: "calls", metrics: [{ key: "calls" as Key, label: "تعداد تماس" }] },
        { title: "نرخ تماس موفق", metric: "calls", percent: true, metrics: [{ key: "call_success_pct" as Key, label: "تماس موفق" }] },
      ]),
]);

// ---- share of volume, provinces --------------------------------------------
const share = (d: DashData | null) => [{ name: "سهم", values: names.value.map((n) => val(d, n, "share_pct")) }];
const isTehran = (n: string) => n.trim() === "تهران";
const provNames = computed(() => (data.value?.provinces ?? []).filter((p) => !isTehran(p.name)).map((p) => p.name));
function provSeries(names: string[]) {
  const at = (d: DashData | null, n: string, k: "net_rial" | "target_rial") => Number(d?.provinces.find((p) => p.name === n)?.[k] ?? 0);
  const out = [
    { name: dataB.value ? `فروش (${labelA.value})` : "فروش", values: names.map((n) => at(data.value, n, "net_rial")) },
    { name: dataB.value ? `تارگت (${labelA.value})` : "تارگت", values: names.map((n) => at(data.value, n, "target_rial")) },
  ];
  if (dataB.value) {
    out.push({ name: `فروش (${labelB.value})`, values: names.map((n) => at(dataB.value, n, "net_rial")) },
             { name: `تارگت (${labelB.value})`, values: names.map((n) => at(dataB.value, n, "target_rial")) });
  }
  return out;
}
const total = computed(() => data.value?.kpis.net_rial ?? 0);

// ---- every chart opens its own detail, like the new dashboard -------------
const { q, push, back } = useDashState();
const repId = (name: string) => data.value?.reps.find((r) => r.name === name)?.id ?? null;
const openDetail = (metric: string, name: string) => {
  const id = repId(name);
  push({ det: id != null ? `${metric}:${id}` : metric });
};
const det = computed(() => {
  if (!q.value.det) return null;
  const [metric, rep] = q.value.det.split(":");
  const id = rep && /^\d+$/.test(rep) ? Number(rep) : null;
  return { metric, repId: id, repName: id == null ? undefined : data.value?.reps.find((r) => r.id === id)?.name };
});
</script>

<template>
  <div class="space-y-4">
    <div class="flex items-center justify-between flex-wrap gap-3">
      <div>
        <h2 class="text-lg font-bold text-ink">{{ title }}</h2>
        <p v-if="data" class="text-xs text-slate-400 mt-0.5">فروش کل این کانال: <span class="ltr-nums">{{ rial(total) }}</span> · از آرپا</p>
      </div>
      <div class="flex items-center gap-2 flex-wrap">
        <select v-model="month" class="bg-surface border border-slate-200 rounded-xl px-3 py-1.5 text-sm">
          <option v-for="m in months" :key="ym(m)" :value="ym(m)">{{ m.label }}</option>
        </select>
        <ExcelButton what="dashboard" :params="{ channel, from: month, to: month }" />
        <label class="flex items-center gap-1.5 text-sm text-slate-500 bg-surface border border-slate-200 rounded-xl px-3 py-1.5 cursor-pointer hover:bg-slate-50">
          <input v-model="compare" type="checkbox" class="rounded accent-brand-600" /> مقایسه با ماه دیگر
        </label>
        <select v-if="compare" v-model="monthB" class="bg-surface border border-slate-200 rounded-xl px-3 py-1.5 text-sm">
          <option value="">— ماه مقایسه —</option>
          <option v-for="m in months" :key="ym(m)" :value="ym(m)">{{ m.label }}</option>
        </select>
      </div>
    </div>

    <DashboardSkeleton v-if="!data" :cards="0" :charts="6" :table="false" />
    <div v-else-if="!names.length" class="bg-surface rounded-card shadow-soft">
      <EmptyState icon="" title="داده‌ای برای این ماه نیست" hint="برای این ماه فاکتوری از آرپا ثبت نشده است." />
    </div>
    <template v-else>
      <div class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4 transition-opacity" :class="loading ? 'opacity-60' : ''">
        <SeriesChart v-for="def in charts" :key="def.title" :title="def.title" :categories="names"
                     :series="series(def)" :percent="def.percent" :lines="lines(def)" :line-percent="!!def.line"
                     @pick="(e) => openDetail(def.metric, e.name)" />
        <template v-if="dataB">
          <SeriesChart :title="`درصد از حجم فروش — ${labelA}`" kind="pie" percent :categories="names" :series="share(data)" @pick="(e) => openDetail('invoices', e.name)" />
          <SeriesChart :title="`درصد از حجم فروش — ${labelB}`" kind="pie" percent :categories="names" :series="share(dataB)" />
        </template>
        <SeriesChart v-else title="درصد از حجم فروش" kind="pie" percent :categories="names" :series="share(data)" @pick="(e) => openDetail('invoices', e.name)" />
      </div>
      <div class="grid grid-cols-1 lg:grid-cols-4 gap-4">
        <SeriesChart class="lg:col-span-3" title="فروش و تارگت استان‌ها (بدون تهران)" :height="340"
                     :categories="provNames" :series="provSeries(provNames)" />
        <SeriesChart title="تهران" :height="340" :categories="['تهران']" :series="provSeries(['تهران'])" />
      </div>
    </template>

    <DetailDrawer v-if="det && data" :metric="det.metric" :rep-name="det.repName"
                  :scope="`${title} · ${data.range.label}`"
                  :params="{ channel, from: month, to: month, rep: det.repId }" @close="back()" />
  </div>
</template>
