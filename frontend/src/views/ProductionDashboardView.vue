<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { salesApi } from "@/api/sales";
import { productionApi } from "@/api/production";
import { defaultPeriodId } from "@/types";
import type { KpiResult, Period, ProductionDashboard } from "@/types";
import ComparisonBar from "@/components/charts/ComparisonBar.vue";
import DonutChart from "@/components/charts/DonutChart.vue";
import StackedMachineBar from "@/components/charts/StackedMachineBar.vue";
import ShiftComparisonBar from "@/components/charts/ShiftComparisonBar.vue";
import ActualProductionBar from "@/components/charts/ActualProductionBar.vue";
import ProfitLossBar from "@/components/charts/ProfitLossBar.vue";
import BarChart from "@/components/BarChart.vue";
import DashboardSkeleton from "@/components/DashboardSkeleton.vue";
import ExportActions from "@/components/ExportActions.vue";
import { kpiValue, num, rial } from "@/utils/format";
import { downtimePct, wastePct, weightedEquivalentOf } from "@/utils/production";
import ProductionTable from "@/components/production/ProductionTable.vue";
import ProductionDaily from "@/components/production/ProductionDaily.vue";

const periods = ref<Period[]>([]);
const selectedPeriod = ref<number | null>(null);
const data = ref<ProductionDashboard | null>(null);
const loading = ref(false);
/** «ماهانه» is the dashboard as it was; «روزانه» the month day by day. */
const view = ref<"month" | "daily">("month");

function kpi(code: string): KpiResult | undefined {
  return data.value?.kpis.find((k) => k.kpi_code === code);
}
const n = (v: string | number | null | undefined) => (v == null ? null : Number(v));

// Per-machine (cutting lines only) for the machine charts.
const cutting = computed(() => (data.value?.machines ?? []).filter((m) => m.machine__kind === "cutting"));
const machineNames = computed(() => cutting.value.map((m) => m.machine__name_fa));
const revenueShare = (amount: number) =>
  data.value?.financials.revenue ? (100 * Number(amount)) / Number(data.value.financials.revenue) : 0;
const lineNotes = computed(() => data.value?.line_notes ?? []);
const printNotes = computed(() => lineNotes.value.filter((x) => x.kind === "print"));
const cuttingNotes = computed(() => lineNotes.value.filter((x) => x.kind === "cutting" && x.description));
const machineAvg = computed(() =>
  cutting.value.map((m) => (m.active_shifts ? Math.round(m.output_units / m.active_shifts) : 0)),
);
const days = computed(() => data.value?.days_in_month ?? 30);

// Day and night, from the server's per-shift summary.
type ShiftKey = "index_output" | "journal" | "pos" | "receipt" | "actual_total" | "weighted_equivalent" | "active_shifts"
  | "downtime" | "shifts" | "waste_kg" | "print_area" | "cost" | "revenue" | "headcount";
const EMPTY: Record<ShiftKey, number> = { index_output: 0, journal: 0, pos: 0, receipt: 0, actual_total: 0,
  weighted_equivalent: 0, active_shifts: 0, downtime: 0, shifts: 0, waste_kg: 0, print_area: 0, cost: 0, revenue: 0, headcount: 0 };
const shiftOf = (s: "day" | "night") =>
  computed<Record<ShiftKey, number>>(() => {
    const raw = data.value?.shift_summary?.find((r) => r.shift === s);
    if (!raw) return EMPTY;
    const j = Number(raw.journal) || 0;
    const pos = Number(raw.pos) || 0;
    const rec = Number(raw.receipt) || 0;
    const we = Number(raw.weighted_equivalent)
      || weightedEquivalentOf({ actual_journal: j, actual_receipt: rec, actual_pos: pos });
    return {
      index_output: Number(raw.index_output) || 0,
      journal: j,
      pos: pos,
      receipt: rec,
      actual_total: Number(raw.actual_total) || (j + pos + rec),
      weighted_equivalent: we,
      active_shifts: Number(raw.active_shifts) || 0,
      downtime: Number(raw.downtime) || 0,
      shifts: Number(raw.shifts) || 0,
      waste_kg: Number(raw.waste_kg) || 0,
      print_area: Number(raw.print_area) || 0,
      cost: Number(raw.cost) || 0,
      revenue: Number(raw.revenue) || 0,
      headcount: Number(raw.headcount) || 0,
    };
  });
const day = shiftOf("day");
const night = shiftOf("night");
const total = (k: ShiftKey) => Number(day.value[k]) + Number(night.value[k]);

/** A line has as many shifts a month as there are shifts with figures in it. */
const shiftsRun = computed(() => (night.value.active_shifts > 0 ? 2 : 1));
const activeShifts = computed(() => cutting.value.map((m) => m.active_shifts));
const inactiveShifts = computed(() =>
  cutting.value.map((m) => Math.max(0, days.value * shiftsRun.value - m.active_shifts)),
);

// The comparison table: every section of the input form, day against night.
const SHIFT_ROWS: { key: ShiftKey; label: string; rial?: boolean }[] = [
  { key: "index_output", label: "تولید (شاخص)" },
  { key: "weighted_equivalent", label: "معادل وزنی" },
  { key: "active_shifts", label: "شیفت فعال خطوط برش" },
  { key: "downtime", label: "خواب دستگاه (ساعت)" },
  { key: "print_area", label: "متراژ چاپ (م²)" },
  { key: "headcount", label: "نیروی انسانی (نفرروز)" },
  { key: "revenue", label: "درآمد اجرت", rial: true },
];
const nightShare = (k: ShiftKey) => {
  const t = total(k);
  return t ? (100 * Number(night.value[k])) / t : 0;
};
const fmt = (v: number, isRial?: boolean) => (isRial ? rial(v) : num(v));

// Per line: day vs night actual output, and its three branches.
const byMachine = computed(() => {
  const map = new Map<string, number>();
  for (const b of data.value?.shifts_by_machine ?? []) {
    map.set(`${b.machine__name_fa}|${b.shift}`,
      Number(b.actual_journal) + Number(b.actual_pos) + Number(b.actual_receipt));
  }
  return map;
});
const machineActual = (s: "day" | "night") =>
  computed(() => machineNames.value.map((name) => byMachine.value.get(`${name}|${s}`) ?? 0));
const machineDayActual = machineActual("day");
const machineNightActual = machineActual("night");
const machineJournal = computed(() => cutting.value.map((m) => Number(m.actual_journal || 0)));
const machinePos = computed(() => cutting.value.map((m) => Number(m.actual_pos || 0)));
const machineReceipt = computed(() => cutting.value.map((m) => Number(m.actual_receipt || 0)));
const machineDowntimeHours = computed(() =>
  cutting.value.map(
    (m) =>
      Number(m.downtime_breakdown_hours || 0) +
      Number(m.downtime_sizechange_hours || 0) +
      Number(m.downtime_nowork_hours || 0),
  ),
);
const machineWastePct = computed(() =>
  cutting.value.map((m) => {
    const we = weightedEquivalentOf(m);
    return Number(wastePct(Number(m.waste_kg || 0), we).toFixed(2));
  }),
);
const overallWastePct = computed(() => {
  const we = total("weighted_equivalent");
  const kg = cutting.value.reduce((s, m) => s + Number(m.waste_kg || 0), 0);
  return we > 0 ? Number(((kg / we) * 100).toFixed(2)) : null;
});
/** Idle hours over the hours of every shift the lines were down for (8 to a shift). */
const overallDowntimePct = computed(() => downtimePct(total("downtime"), total("shifts")));
const efficiency = computed(() => {
  const v = kpi("prod_productivity")?.efficiency_pct;
  return v == null ? "—" : Number(v).toFixed(1) + "٪";
});

// The 7-row KPI comparison table
const KPI_ORDER = [
  "prod_productivity", "waste_rate", "line_stoppage_rate", "labor_productivity",
  "defect_free_rate", "cost_per_roll", "financial_return",
];
const kpiRows = computed(() =>
  KPI_ORDER.map((c) => kpi(c)).filter((k): k is KpiResult => !!k),
);

let latest = 0;

async function load() {
  if (!selectedPeriod.value) return;
  const mine = ++latest;
  loading.value = true;
  try {
    const result = await productionApi.dashboard(selectedPeriod.value);
    if (mine === latest) data.value = result;
  } finally {
    if (mine === latest) loading.value = false;
  }
}
onMounted(async () => {
  periods.value = await salesApi.periods();
  // Setting the period *is* the load: the watcher below fires on it.
  selectedPeriod.value = defaultPeriodId(periods.value);
});
watch(selectedPeriod, load);

function fmtCell(v: string | null, unit: string) {
  return v == null ? "—" : kpiValue(v, unit);
}
</script>

<template>
  <div class="space-y-4">
    <div class="flex items-center justify-between">
      <h2 class="text-lg font-bold text-ink">داشبورد مدیریتی تولید</h2>
      <div class="flex items-center gap-2">
        <div data-tour="prod-view" class="flex rounded-xl bg-slate-100 p-0.5 text-sm">
          <button class="px-3 py-1 rounded-lg" :class="view === 'month' ? 'bg-surface shadow-sm text-ink' : 'text-slate-500'" @click="view = 'month'">ماهانه</button>
          <button class="px-3 py-1 rounded-lg" :class="view === 'daily' ? 'bg-surface shadow-sm text-ink' : 'text-slate-500'" @click="view = 'daily'">روزانه</button>
        </div>
        <ExportActions section="production" :period="selectedPeriod" />
        <select v-model.number="selectedPeriod" data-tour="month" class="bg-surface border border-slate-200 rounded-xl px-3 py-1.5 text-sm focus:outline-none focus:ring-2 focus:ring-brand-500/30 transition">
          <option v-for="p in periods" :key="p.id" :value="p.id">{{ p.label }}</option>
        </select>
      </div>
    </div>

    <ProductionDaily v-if="view === 'daily'" :period="selectedPeriod" />

    <DashboardSkeleton v-else-if="loading || !data" :cards="3" :charts="4" />

    <template v-else>
      <!-- Headline figures -->
      <div data-tour="prod-cards" class="grid grid-cols-2 lg:grid-cols-3 2xl:grid-cols-6 gap-4">
        <div class="bg-surface rounded-card shadow-soft p-4">
          <div class="text-xs text-slate-400 mb-1">تولید (شاخص)</div>
          <div class="text-2xl font-bold ltr-nums text-ink">{{ num(total('index_output')) }}</div>
          <div class="mt-2 pt-2 border-t border-slate-100 flex justify-between gap-2 text-xs text-slate-500">
            <span class="flex items-center gap-1"><span class="w-1.5 h-1.5 rounded-full bg-amber-500"></span>روز <b class="text-ink ltr-nums">{{ num(day.index_output) }}</b></span>
            <span class="flex items-center gap-1"><span class="w-1.5 h-1.5 rounded-full bg-indigo-500"></span>شب <b class="text-ink ltr-nums">{{ num(night.index_output) }}</b></span>
          </div>
        </div>
        <div class="bg-surface rounded-card shadow-soft p-4">
          <div class="text-xs text-slate-400 mb-1">معادل وزنی</div>
          <div class="text-2xl font-bold ltr-nums text-ink">{{ num(Math.round(total('weighted_equivalent'))) }}</div>
          <div class="mt-2 pt-2 border-t border-slate-100 flex justify-between gap-2 text-xs text-slate-500">
            <span>ژورنال <b class="text-ink ltr-nums">{{ num(total('journal')) }}</b></span>
            <span>پوز <b class="text-ink ltr-nums">{{ num(total('pos')) }}</b></span>
            <span>رسید <b class="text-ink ltr-nums">{{ num(total('receipt')) }}</b></span>
          </div>
        </div>
        <div class="bg-surface rounded-card shadow-soft p-4">
          <div class="text-xs text-slate-400 mb-1" title="ضایعات (کیلو) ÷ معادل وزنی">ضایعات</div>
          <div class="text-2xl font-bold ltr-nums text-ink">{{ overallWastePct == null ? "—" : overallWastePct.toFixed(1) + "٪" }}</div>
          <div class="mt-2 pt-2 border-t border-slate-100 text-xs text-slate-500">
            وزن ضایعات <b class="text-ink ltr-nums">{{ num(Math.round(total('waste_kg'))) }}</b> کیلو
          </div>
        </div>
        <div class="bg-surface rounded-card shadow-soft p-4">
          <div class="text-xs text-slate-400 mb-1" title="ساعت خواب ÷ (۸ ساعت × شیفت‌ها)">خواب دستگاه</div>
          <div class="text-2xl font-bold ltr-nums text-ink">{{ num(Math.round(total('downtime'))) }} <span class="text-sm font-medium text-slate-400">ساعت</span></div>
          <div class="mt-2 pt-2 border-t border-slate-100 text-xs text-slate-500">
            از ساعت شیفت‌ها <b class="text-ink ltr-nums">{{ overallDowntimePct.toFixed(1) }}٪</b>
          </div>
        </div>
        <div class="bg-surface rounded-card shadow-soft p-4">
          <div class="text-xs text-slate-400 mb-1">درآمد اجرت</div>
          <div class="text-2xl font-bold ltr-nums text-accent-600">{{ rial(data.financials.revenue) }}</div>
          <div class="mt-2 pt-2 border-t border-slate-100 text-xs text-slate-500">
            هزینه <b class="text-ink ltr-nums">{{ rial(data.financials.cost) }}</b>
          </div>
        </div>
        <div class="bg-surface rounded-card shadow-soft p-4">
          <div class="text-xs text-slate-400 mb-1">کارکرد خالص (سود تولید)</div>
          <div class="text-2xl font-bold ltr-nums" :class="data.financials.net >= 0 ? 'text-accent-600' : 'text-red-600'">
            {{ rial(data.financials.net) }}
          </div>
          <div class="mt-2 pt-2 border-t border-slate-100 text-xs text-slate-500">
            درصد بهره‌وری <b class="text-ink ltr-nums">{{ efficiency }}</b>
          </div>
        </div>
      </div>

      <!-- Day against night: every section of the input form, then line by line -->
      <div class="grid grid-cols-1 xl:grid-cols-5 gap-4">
        <div data-tour="prod-shift-table" class="xl:col-span-3 bg-surface rounded-card shadow-soft p-5 overflow-x-auto">
          <div class="flex items-center justify-between mb-3">
            <h3 class="font-bold text-ink">شیفت روز در برابر شیفت شب</h3>
            <div class="flex items-center gap-3 text-xs text-slate-400">
              <span class="flex items-center gap-1"><span class="w-2 h-2 rounded-full bg-amber-500"></span>روز</span>
              <span class="flex items-center gap-1"><span class="w-2 h-2 rounded-full bg-indigo-500"></span>شب</span>
            </div>
          </div>
          <table class="w-full text-sm min-w-[520px]">
            <thead>
              <tr class="text-slate-400 border-b border-slate-100 text-xs">
                <th class="text-right font-medium py-2"></th>
                <th class="font-medium py-2 px-2 text-center">روز</th>
                <th class="font-medium py-2 px-2 text-center">شب</th>
                <th class="font-medium py-2 px-2 text-center">جمع</th>
                <th class="font-medium py-2 px-2 text-right w-1/4">سهم شب</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in SHIFT_ROWS" :key="r.key" class="border-b border-slate-50">
                <td class="py-2 font-medium text-ink whitespace-nowrap">{{ r.label }}</td>
                <td class="py-2 px-2 text-center ltr-nums text-slate-600">{{ fmt(day[r.key], r.rial) }}</td>
                <td class="py-2 px-2 text-center ltr-nums text-slate-600">{{ fmt(night[r.key], r.rial) }}</td>
                <td class="py-2 px-2 text-center ltr-nums font-bold text-ink">{{ fmt(total(r.key), r.rial) }}</td>
                <td class="py-2 px-2">
                  <div class="flex items-center gap-2">
                    <div class="flex-1 h-1.5 rounded-full bg-amber-500/70 overflow-hidden">
                      <div class="h-full bg-indigo-500 rounded-full" :style="{ width: nightShare(r.key) + '%' }"></div>
                    </div>
                    <span class="text-[11px] text-slate-400 ltr-nums w-8 text-left">{{ total(r.key) ? Math.round(nightShare(r.key)) + '٪' : '—' }}</span>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="xl:col-span-2">
          <ShiftComparisonBar
            title="تولید واقعی هر خط — روز و شب"
            :categories="machineNames"
            :dayValues="machineDayActual"
            :nightValues="machineNightActual"
          />
        </div>
      </div>

      <!-- «سایر» costs, as each shift explained them -->
      <div v-if="data.other_cost_notes?.length" data-tour="prod-other-costs" class="bg-surface rounded-card shadow-soft p-4">
        <h4 class="text-sm font-bold text-ink mb-2">شرح هزینه‌های سایر</h4>
        <ul class="space-y-1.5">
          <li v-for="(note, i) in data.other_cost_notes" :key="i" class="flex items-start justify-between gap-3 text-xs">
            <span class="text-slate-600 leading-relaxed">
              <span class="inline-flex items-center gap-1 ml-1.5 font-medium text-slate-500">
                <span class="w-1.5 h-1.5 rounded-full" :class="note.shift === 'night' ? 'bg-indigo-500' : 'bg-amber-500'"></span>{{ note.shift_label }}:
              </span>{{ note.description }}
            </span>
            <b class="text-ink ltr-nums whitespace-nowrap">{{ rial(note.amount_rial) }}</b>
          </li>
        </ul>
      </div>

      <!-- The form's notes: what ran on the press, and what each line reported -->
      <div v-if="cuttingNotes.length || printNotes.length" data-tour="prod-notes" class="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div v-if="printNotes.length" class="bg-surface rounded-card shadow-soft p-4">
          <h4 class="text-sm font-bold text-ink mb-2">چاپ — طرح‌ها و توضیحات</h4>
          <ul class="space-y-2">
            <li v-for="(note, i) in printNotes" :key="i" class="text-xs leading-relaxed">
              <div class="flex items-center gap-1.5 text-slate-500">
                <span class="w-1.5 h-1.5 rounded-full" :class="note.shift === 'night' ? 'bg-indigo-500' : 'bg-amber-500'"></span>
                <span class="font-medium">{{ note.shift_label }}</span>
                <span v-if="note.period_label !== data.period.label" class="text-slate-400">· {{ note.period_label }}</span>
                <span v-if="note.print_design" class="mr-auto px-2 py-0.5 rounded-md bg-accent-50 text-accent-600 font-medium">
                  طرح: {{ note.print_design }}
                </span>
              </div>
              <p v-if="note.description" class="text-slate-600 mt-0.5 pr-3">{{ note.description }}</p>
            </li>
          </ul>
        </div>
        <div v-if="cuttingNotes.length" class="bg-surface rounded-card shadow-soft p-4">
          <h4 class="text-sm font-bold text-ink mb-2">توضیحات خطوط برش</h4>
          <ul class="space-y-1.5">
            <li v-for="(note, i) in cuttingNotes" :key="i" class="text-xs leading-relaxed text-slate-600">
              <span class="inline-flex items-center gap-1 ml-1.5 font-medium text-slate-500">
                <span class="w-1.5 h-1.5 rounded-full" :class="note.shift === 'night' ? 'bg-indigo-500' : 'bg-amber-500'"></span>
                {{ note.machine }} · {{ note.shift_label }}<template v-if="note.period_label !== data.period.label"> · {{ note.period_label }}</template>:
              </span>{{ note.description }}
            </li>
          </ul>
        </div>
      </div>

      <!-- Actual output by line, and productivity -->
      <div class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4">
        <div class="md:col-span-2">
          <ActualProductionBar
            title="تولید واقعی هر خط (ژورنال / پوز / رسید)"
            :categories="machineNames"
            :journal="machineJournal"
            :pos="machinePos"
            :receipt="machineReceipt"
          />
        </div>
        <ComparisonBar title="بهره‌وری تولید"
          :actual="n(kpi('prod_productivity')?.actual)" :target="n(kpi('prod_productivity')?.target)" :ideal="n(kpi('prod_productivity')?.ideal)" />
        <DonutChart title="درصد بهره‌وری" :value="n(kpi('prod_productivity')?.efficiency_pct)" />
      </div>

      <!-- Labour, average per shift, waste, machine utilisation -->
      <div class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4">
        <ComparisonBar title="بهره‌وری نیروی انسانی"
          :actual="n(kpi('labor_productivity')?.actual)" :target="n(kpi('labor_productivity')?.target)" :ideal="n(kpi('labor_productivity')?.ideal)" />
        <BarChart title="میانگین تولید هر شیفت" :categories="machineNames" :values="machineAvg" color="#8b7cf6" />
        <ComparisonBar title="نرخ ضایعات (٪)"
          :actual="n(kpi('waste_rate')?.actual) ?? overallWastePct" :target="n(kpi('waste_rate')?.target) ?? 1" :ideal="n(kpi('waste_rate')?.ideal) ?? 1" />
        <StackedMachineBar title="شیفت‌های دستگاه‌ها (فعال / غیرفعال)" :categories="machineNames" :active="activeShifts" :inactive="inactiveShifts" />
      </div>

      <!-- Per-line downtime (hours) & waste % -->
      <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
        <BarChart title="توقفات هر خط (ساعت)" :categories="machineNames" :values="machineDowntimeHours" color="#f59e0b" />
        <BarChart title="درصد ضایعات هر خط (٪)" :categories="machineNames" :values="machineWastePct" color="#ef4444" />
      </div>

      <!-- Piece-rate by product: what the roll counts (worked out from the
           real output and the print metres) earn at each product's rate. -->
      <div v-if="data.revenue.length" class="bg-surface rounded-card shadow-soft p-5 overflow-x-auto">
        <div class="flex items-baseline justify-between gap-3 mb-3 flex-wrap">
          <h4 class="text-sm font-bold text-ink">درآمد اجرت هر محصول</h4>
          <span class="text-xs text-slate-400">تعداد خودکار از تولید واقعی و متراژ چاپ × نرخ اجرت</span>
        </div>
        <table class="w-full text-sm min-w-[620px]">
          <thead>
            <tr class="text-slate-400 border-b border-slate-100 text-xs">
              <th class="text-right font-medium py-2">محصول</th>
              <th class="font-medium py-2 px-2 text-center">شیفت روز</th>
              <th class="font-medium py-2 px-2 text-center">شیفت شب</th>
              <th class="font-medium py-2 px-2 text-center">جمع</th>
              <th class="font-medium py-2 px-2 text-center">نرخ اجرت</th>
              <th class="font-medium py-2 px-2 text-center">درآمد اجرت</th>
              <th class="font-medium py-2 px-2 text-right w-1/5">سهم</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="r in data.revenue" :key="r.product" class="border-b border-slate-50">
              <td class="py-2 font-medium text-ink whitespace-nowrap">
                {{ r.product }} <span class="text-xs text-slate-400">({{ r.unit === 'sqm' ? 'م²' : 'رول' }})</span>
              </td>
              <td class="py-2 px-2 text-center ltr-nums text-slate-600">{{ num(r.day) }}</td>
              <td class="py-2 px-2 text-center ltr-nums text-slate-600">{{ num(r.night) }}</td>
              <td class="py-2 px-2 text-center ltr-nums font-semibold text-ink">{{ num(r.quantity) }}</td>
              <td class="py-2 px-2 text-center ltr-nums text-slate-500">{{ num(r.piece_rate_rial) }}</td>
              <td class="py-2 px-2 text-center ltr-nums font-bold text-accent-600">{{ rial(r.amount) }}</td>
              <td class="py-2 px-2">
                <div class="flex items-center gap-2">
                  <div class="flex-1 h-1.5 rounded-full bg-slate-100 overflow-hidden">
                    <div class="h-full bg-accent-500 rounded-full" :style="{ width: revenueShare(r.amount) + '%' }"></div>
                  </div>
                  <span class="text-[11px] text-slate-400 ltr-nums w-8 text-left">{{ Math.round(revenueShare(r.amount)) }}٪</span>
                </div>
              </td>
            </tr>
          </tbody>
          <tfoot>
            <tr class="text-xs font-semibold text-slate-600">
              <td class="py-2.5">جمع</td>
              <td colspan="4"></td>
              <td class="py-2.5 text-center ltr-nums font-bold text-accent-600">{{ rial(data.financials.revenue) }}</td>
              <td></td>
            </tr>
          </tfoot>
        </table>
      </div>

      <div class="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <ComparisonBar title="هزینه تولید به ازای هر رول"
          :actual="n(kpi('cost_per_roll')?.actual)" :target="n(kpi('cost_per_roll')?.target)" :ideal="n(kpi('cost_per_roll')?.ideal)" />
        <div class="lg:col-span-2">
          <ProfitLossBar :revenue="data.financials.revenue" :cost="data.financials.cost" />
        </div>
      </div>

      <!-- The KPI comparison table -->
      <div data-tour="prod-kpi-table" class="bg-surface rounded-card shadow-soft p-5 overflow-x-auto">
        <h3 class="font-bold text-ink mb-3">جدول شاخص‌های تولید</h3>
        <table class="w-full text-sm min-w-[640px]">
          <thead>
            <tr class="text-slate-400 border-b border-slate-100">
              <th class="text-right font-medium py-2">شاخص</th>
              <th class="text-center font-medium py-2">واقعی</th>
              <th class="text-center font-medium py-2">مطلوب</th>
              <th class="text-center font-medium py-2">ایده‌آل</th>
              <th class="text-center font-medium py-2">انحراف</th>
              <th class="text-center font-medium py-2">درصد بهره‌وری</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="k in kpiRows" :key="k.id" class="border-b border-slate-50 hover:bg-slate-50/60 transition-colors">
              <td class="py-2.5 font-medium">{{ k.kpi_name_fa }}</td>
              <td class="py-2.5 text-center ltr-nums bg-blue-50/50">{{ fmtCell(k.actual, k.unit) }}</td>
              <td class="py-2.5 text-center ltr-nums">{{ fmtCell(k.target, k.unit) }}</td>
              <td class="py-2.5 text-center ltr-nums">{{ fmtCell(k.ideal, k.unit) }}</td>
              <td class="py-2.5 text-center ltr-nums text-slate-500">{{ k.deviation == null ? "—" : num(k.deviation) }}</td>
              <td class="py-2.5 text-center ltr-nums font-semibold"
                :class="k.efficiency_pct == null ? 'text-slate-300' : (Number(k.efficiency_pct) >= 90 ? 'text-green-600' : Number(k.efficiency_pct) >= 60 ? 'text-amber-600' : 'text-red-600')">
                {{ k.efficiency_pct == null ? "—" : Number(k.efficiency_pct).toFixed(1) + "٪" }}
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
    <!-- گزارش این بخش، روی همین صفحه -->
    <ProductionTable v-if="view === 'month' && data && !loading" :data="data" :period="selectedPeriod" />
  </div>
</template>
