<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { salesApi } from "@/api/sales";
import { productionInputApi, type ProdInput, type Shift, type ShiftBlock } from "@/api/productionInput";
import { useUiStore } from "@/stores/ui";
import { num } from "@/utils/format";
import { submitHint, submittedMessage } from "@/utils/approval";
import { selectIfZero } from "@/utils/inputs";
import MoneyInput from "@/components/MoneyInput.vue";
import ExportActions from "@/components/ExportActions.vue";
import {
  PRINT_SQM_PER_METRE, downtimePct, indexOf, wastePct, weightedEquivalentOf as weightedEquivalent,
} from "@/utils/production";

type Row = Record<string, any>;

const ui = useUiStore();
const periods = ref<{ id: number; label: string }[]>([]);
/** The month picked, and within it the week or day تولید records at. */
const selectedMonth = ref<number | null>(null);
const units = ref<{ id: number; label: string }[]>([]);
const grain = ref<"month" | "week" | "day">("month");
const selectedPeriod = ref<number | null>(null);
const data = ref<ProdInput | null>(null);
const loading = ref(true);
const saving = ref("");

/** Every table on the form is recorded once per shift; «مقایسه» reads both. */
const view = ref<Shift | "compare">("day");
const SHIFTS: Shift[] = ["day", "night"];
const SHIFT_FA: Record<Shift, string> = { day: "شیفت روز", night: "شیفت شب" };

/** The shift being typed into — null while comparing. */
const cur = computed<ShiftBlock | null>(() =>
  data.value && view.value !== "compare" ? data.value.shifts[view.value] : null,
);

/*
 * The night shift turns the whole page dark. Only the <html> class is
 * flipped — the stored preference (ui.dark) is left alone, so leaving the
 * page, or going back to the day shift, restores whatever the user chose.
 */
function applyShiftTheme() {
  document.documentElement.classList.toggle("dark", view.value === "night" || ui.dark);
}
watch(view, applyShiftTheme);
onBeforeUnmount(() => document.documentElement.classList.toggle("dark", ui.dark));

// Column groups of the cutting sheet.
const ACTUAL_COLS = [
  { key: "actual_journal", label: "ژورنال" },
  { key: "actual_pos", label: "پوز" },
  { key: "actual_receipt", label: "رسید" },
];
const QUALITY_COLS = [
  { key: "waste_kg", label: "ضایعات (کیلو)" },
  { key: "repair_count", label: "تعمیری" },
];
const DOWNTIME_COLS = [
  { key: "downtime_breakdown_hours", label: "خرابی" },
  { key: "downtime_sizechange_hours", label: "تغییر سایز" },
  { key: "downtime_nowork_hours", label: "ظرفیت خالی" },
];
const COLOR_FA: Record<number, string> = { 1: "تک‌رنگ", 2: "دو‌رنگ", 3: "سه‌رنگ", 4: "چهار‌رنگ" };

/** Costs kept off this form — entered elsewhere (finance), by stable code. */
const HIDDEN_COSTS = new Set(["cost-rent", "cost-production", "cost-salary"]);
const visible = <T extends { category_code: string }>(costs: T[]) =>
  costs.filter((c) => !HIDDEN_COSTS.has(c.category_code));

const n = (v: unknown) => Number(v) || 0;
const sum = <T,>(rows: T[], f: (r: T) => number) => rows.reduce((s, r) => s + f(r), 0);

// شاخص، معادل وزنی و ضریب‌ها: utils/production.ts (همان فرمول‌های سرور)
const wastePctOf = (r: Row) => wastePct(n(r.waste_kg), weightedEquivalent(r));

// مجموع ساعات خواب دستگاه
const downtimeOf = (r: Row) => sum(DOWNTIME_COLS, (c) => n(r[c.key]));

// درصد خواب دستگاه = ساعت خواب ÷ (۸ ساعت × شیفت‌های این ردیف)
const downtimePctOf = (r: Row) => downtimePct(downtimeOf(r), Math.max(n(r.active_shifts), 1));

// بخش ۴ از جدول‌های بالا پر می‌شود؛ سرور می‌گوید هر محصول از کدام جمع (کد محصول، نه اسمش).
type RollSource = "pos" | "journal" | "receipt" | "print" | null;
const SOURCE_KEY = { actual_pos: "pos", actual_journal: "journal", actual_receipt: "receipt", print_sqm: "print" } as const;
const rollSourceOf = (r: { source?: keyof typeof SOURCE_KEY | null }): RollSource =>
  (r.source && SOURCE_KEY[r.source]) || null;

function rollValues(b: ShiftBlock): Record<Exclude<RollSource, null>, number> {
  const cuttingList = b.cutting || [];
  return {
    pos: sum(cuttingList, (m: Row) => n(m.actual_pos)),
    journal: sum(cuttingList, (m: Row) => n(m.actual_journal)),
    receipt: sum(cuttingList, (m: Row) => n(m.actual_receipt)),
    print: Number((sum(b.print_colors || [], (c) => n(c.length_m)) * PRINT_SQM_PER_METRE).toFixed(2)),
  };
}
/** A product's roll count: its total from above, or what was typed. */
function rollQty(b: ShiftBlock, r: ShiftBlock["rolls"][number]) {
  const src = rollSourceOf(r);
  return src ? rollValues(b)[src] : n(r.quantity);
}
/** Write the derived counts into the block, right before it is saved. */
function syncRolls(b: ShiftBlock) {
  for (const r of b.rolls || []) r.quantity = String(rollQty(b, r));
}

/** Every figure the form shows a total for, per shift. */
function totalsOf(b: ShiftBlock) {
  const cuttingList = b.cutting || [];
  const rawPrintMeters = sum(b.print_colors || [], (c) => n(c.length_m));
  const printSqm = rawPrintMeters * PRINT_SQM_PER_METRE; // متر به متر مربع

  const t: Record<string, number> = {
    actual: sum(cuttingList, (r) => sum(ACTUAL_COLS, (c) => n(r[c.key]))),
    weighted_equivalent: sum(cuttingList, weightedEquivalent),
    output_units: sum(cuttingList, indexOf),
    downtime: sum(cuttingList, downtimeOf),
    waste_kg: sum(cuttingList, (r) => n(r.waste_kg)),
    repair_count: sum(cuttingList, (r) => n(r.repair_count)),
    print: rawPrintMeters,
    print_sqm: printSqm,
    cost: sum(visible(b.costs || []), (c) => n(c.amount_rial)),
    revenue: sum(b.rolls || [], (r) => rollQty(b, r) * n(r.piece_rate_rial)),
    headcount: n(b.headcount),
    active_shifts: sum(cuttingList, (r) => n(r.active_shifts)),
  };
  for (const c of [...ACTUAL_COLS, ...DOWNTIME_COLS]) {
    t[c.key] = sum(cuttingList, (r) => n(r[c.key]));
  }
  return t;
}
const totals = computed(() =>
  data.value
    ? { day: totalsOf(data.value.shifts.day), night: totalsOf(data.value.shifts.night) }
    : null,
);
const curTotals = computed(() => (totals.value && view.value !== "compare" ? totals.value[view.value] : null));

/** Day-vs-night rows for the comparison view, line by line. */
const comparisonLines = computed(() => {
  if (!data.value) return [];
  const nights = data.value.shifts.night.cutting;
  return data.value.shifts.day.cutting.map((d) => {
    const nr = nights.find((r) => r.machine === d.machine) ?? {};
    return {
      machine: d.machine,
      name: d.machine_name,
      index: [indexOf(d), indexOf(nr)],
      weighted: [weightedEquivalent(d), weightedEquivalent(nr)],
      downtime: [downtimeOf(d), downtimeOf(nr)],
    };
  });
});
/** And section by section, for the other three tables. */
const COMPARE_ROWS = [
  { key: "headcount", label: "نیروی انسانی (نفرروز)" },
  { key: "active_shifts", label: "شیفت فعال خطوط برش" },
  { key: "print_sqm", label: "متراژ چاپ (م²)" },
  { key: "cost", label: "هزینه‌ها (ریال)" },
  { key: "revenue", label: "درآمد اجرت (ریال)" },
];

async function load() {
  if (!selectedPeriod.value) return;
  loading.value = true;
  try {
    data.value = await productionInputApi.get(selectedPeriod.value);
  } finally {
    loading.value = false;
  }
}

async function save(submit: boolean) {
  const d = data.value!;
  saving.value = submit ? "در حال ارسال…" : "در حال ذخیره…";

  // پیش از ذخیره، مقادیر شاخص و رول‌ها همگام می‌شوند
  for (const s of SHIFTS) {
    const block = d.shifts[s];
    if (!block) continue;
    for (const m of block.cutting || []) {
      m.output_units = indexOf(m);
    }
    syncRolls(block);
  }

  try {
    await productionInputApi.save({ period: selectedPeriod.value, submit, shifts: d.shifts });
    saving.value = submit ? `${submittedMessage()} ✓` : "ذخیره شد ✓";
    if (submit) await load();
  } catch (e: any) {
    saving.value = "خطا: " + (e?.response?.status === 403 ? "دسترسی ندارید" : "ذخیره نشد");
  }
}

/**
 * The periods تولید records at inside the chosen month — the month itself,
 * its weeks, or its days, as the CEO set it for this section.
 */
async function loadUnits() {
  if (!selectedMonth.value) return;
  const progress = await salesApi.monthProgress(selectedMonth.value, { department: "production" });
  grain.value = (progress.grain ?? "month") as typeof grain.value;
  if (grain.value === "month") {
    units.value = [{ id: selectedMonth.value, label: progress.period.label }];
  } else if (grain.value === "week") {
    units.value = progress.weeks.map((w) => ({ id: w.id, label: w.label }));
  } else {
    units.value = progress.weeks.flatMap((w) =>
      (w.day_periods ?? []).map((d) => ({ id: d.id, label: d.label })),
    );
  }
  // Open on the first week/day of the month.
  selectedPeriod.value = units.value[0]?.id ?? null;
}

onMounted(async () => {
  periods.value = await salesApi.periods();
  selectedMonth.value = periods.value[0]?.id ?? null;
  await loadUnits();
  await load();
});
watch(selectedMonth, loadUnits);
watch(selectedPeriod, load);

const INPUT =
  "w-full bg-slate-50 focus:bg-surface border border-transparent focus:border-accent-500 rounded-lg px-2 py-1.5 text-center ltr-nums outline-none transition";
const FIELD =
  "w-40 bg-slate-50 focus:bg-surface border border-transparent focus:border-accent-500 rounded-lg px-3 py-1.5 text-left ltr-nums outline-none transition";
const TEXT =
  "w-full bg-slate-50 focus:bg-surface text-ink border border-transparent focus:border-accent-500 rounded-lg px-3 py-1.5 text-sm outline-none transition";
const CARD = "bg-surface rounded-card shadow-soft p-5 transition-colors duration-300";
const BADGE = "w-7 h-7 rounded-lg bg-panel text-white text-xs flex items-center justify-center font-bold";
</script>

<template>
  <div class="space-y-4 pb-8">
    <!-- Header -->
    <div class="flex items-center justify-between flex-wrap gap-3">
      <div>
        <h2 class="text-lg font-bold text-ink">ورود اطلاعات تولید</h2>
        <p class="text-xs text-slate-400 mt-0.5">
          هر روز دو شیفت دارد؛ همه‌ی جدول‌ها را برای شیفت روز و شیفت شب جداگانه پر کنید.
        </p>
      </div>
      <div class="flex items-center gap-3 flex-wrap">
        <span class="text-sm" :class="saving.startsWith('خطا') ? 'text-red-500' : 'text-accent-600'">{{ saving }}</span>
        <ExportActions :excel="false" />
        <select v-model.number="selectedMonth" data-tour="month" class="bg-surface text-ink border border-slate-200 rounded-xl px-3 py-1.5 text-sm">
          <option v-for="p in periods" :key="p.id" :value="p.id">{{ p.label }}</option>
        </select>
        <select
          v-if="grain !== 'month'"
          v-model.number="selectedPeriod"
          data-tour="prod-unit"
          class="bg-surface text-ink border border-slate-200 rounded-xl px-3 py-1.5 text-sm"
          :title="grain === 'week' ? 'تولید هفتگی ثبت می‌شود' : 'تولید روزانه ثبت می‌شود'"
        >
          <option v-for="u in units" :key="u.id" :value="u.id">{{ u.label }}</option>
        </select>
      </div>
    </div>

    <div v-if="loading || !data || !totals" class="text-slate-400">در حال بارگذاری…</div>

    <template v-else>
      <!-- Shift switch: it decides which shift every table below shows.
           Each tab carries its shift's actual output, so an empty shift is
           visible before switching to it. -->
      <div :class="CARD" data-tour="prod-shift" class="!p-3 flex items-center justify-between flex-wrap gap-3">
        <div class="flex items-center gap-2.5 px-1">
          <span
            class="w-9 h-9 rounded-xl flex items-center justify-center"
            :class="view === 'night' ? 'bg-indigo-500/20 text-indigo-300' : view === 'day' ? 'bg-amber-500/15 text-amber-600' : 'bg-slate-100 text-slate-500'"
          >
            <svg v-if="view === 'day'" class="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
              <circle cx="12" cy="12" r="4" />
              <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41" />
            </svg>
            <svg v-else-if="view === 'night'" class="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />
            </svg>
            <svg v-else class="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">
              <path d="M8 3v18M16 3v18M3 8h5M3 16h5M16 8h5M16 16h5" />
            </svg>
          </span>
          <div>
            <div class="text-xs text-slate-400">{{ view === 'compare' ? 'نمای مقایسه (فقط خواندنی)' : 'در حال ثبت' }}</div>
            <div class="text-sm font-bold text-ink">{{ view === 'compare' ? 'شیفت روز و شب' : SHIFT_FA[view] }}</div>
          </div>
        </div>

        <div class="flex items-center gap-1 p-1 rounded-xl bg-slate-100" role="tablist">
          <button
            v-for="s in SHIFTS"
            :key="s"
            type="button"
            role="tab"
            :aria-selected="view === s"
            class="px-3 py-1.5 rounded-lg text-sm transition flex items-center gap-2"
            :class="view === s ? 'bg-surface text-ink shadow-soft font-semibold' : 'text-slate-500 hover:text-ink'"
            @click="view = s"
          >
            <span class="w-2 h-2 rounded-full" :class="s === 'night' ? 'bg-indigo-500' : 'bg-amber-500'"></span>
            {{ SHIFT_FA[s] }}
            <span class="text-xs text-slate-400 ltr-nums">{{ num(totals[s].actual) }}</span>
          </button>
          <button
            type="button"
            role="tab"
            :aria-selected="view === 'compare'"
            class="px-3 py-1.5 rounded-lg text-sm transition"
            :class="view === 'compare' ? 'bg-surface text-ink shadow-soft font-semibold' : 'text-slate-500 hover:text-ink'"
            @click="view = 'compare'"
          >
            مقایسه
          </button>
        </div>
      </div>

      <!-- ============ One shift: the four tables ============ -->
      <template v-if="cur && curTotals">
        <!-- Table 1: cutting lines -->
        <section :class="CARD" data-tour="prod-cutting">
          <div class="flex items-center gap-2 mb-4">
            <span :class="BADGE">۱</span>
            <h3 class="font-bold text-ink">خطوط برش</h3>
          </div>
          <div class="overflow-x-auto">
            <table v-entry-table class="w-full text-sm min-w-[1080px]">
              <thead>
                <tr class="text-xs text-slate-400">
                  <th></th>
                  <th></th>
                  <th></th>
                  <th :colspan="ACTUAL_COLS.length + 1" class="font-semibold text-accent-600 pt-1 pb-1.5 border-b-2 border-accent-500/40 bg-accent-50/60 rounded-t-lg">
                    تولید واقعی
                  </th>
                  <th :colspan="QUALITY_COLS.length + 1" class="font-semibold pt-1 pb-1.5 border-b-2 border-slate-200">کیفیت</th>
                  <th :colspan="DOWNTIME_COLS.length + 1" class="font-semibold pt-1 pb-1.5 border-b-2 border-slate-200">خواب دستگاه (ساعت)</th>
                  <th></th>
                </tr>
                <tr class="text-slate-400 border-b border-slate-100 text-xs">
                  <th class="text-right font-medium py-2 pr-2">خط تولید</th>
                  <th class="font-medium py-2 px-1.5 text-center">شیفت فعال</th>
                  <th class="font-medium py-2 px-1.5 text-center border-l border-slate-100">تولید (شاخص)</th>
                  <th v-for="c in ACTUAL_COLS" :key="c.key" class="font-medium py-2 px-1.5 text-center bg-accent-50/60">
                    <span class="sr-only">تولید واقعی — </span>{{ c.label }}
                  </th>
                  <th class="font-medium py-2 px-1.5 text-center bg-accent-50/60 border-l border-slate-100">
                    <span class="sr-only">تولید واقعی — </span>معادل وزنی
                  </th>
                  <th class="font-medium py-2 px-1.5 text-center">ضایعات (کیلو)</th>
                  <th class="font-medium py-2 px-1 text-center">درصد ضایعات</th>
                  <th class="font-medium py-2 px-1.5 text-center">تعمیری</th>
                  <th v-for="(c, i) in DOWNTIME_COLS" :key="c.key" class="font-medium py-2 px-1.5 text-center" :class="i === 0 ? 'border-r border-slate-100' : ''">
                    <span class="sr-only">خواب دستگاه — </span>{{ c.label }}
                  </th>
                  <th class="font-medium py-2 px-1 text-center">درصد خواب</th>
                  <th class="text-right font-medium py-2 px-1.5 border-r border-slate-100 w-48">توضیحات</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="m in cur.cutting" :key="m.machine" class="border-b border-slate-50">
                  <td class="py-2 pr-2 font-medium text-ink whitespace-nowrap">{{ m.machine_name }}</td>
                  <td class="py-1.5 px-1">
                    <input v-model="m.active_shifts" type="number" step="any" :class="INPUT" @focus="selectIfZero" />
                  </td>
                  <td class="py-1.5 px-1 border-l border-slate-100">
                    <div :class="[INPUT, 'font-semibold bg-slate-100 text-ink cursor-default select-all']" title="محاسبه خودکار: ژورنال + پوز×۹.۲ + رسید×۲.۱">
                      {{ num(indexOf(m)) }}
                    </div>
                  </td>
                  <td v-for="c in ACTUAL_COLS" :key="c.key" class="py-1.5 px-1 bg-accent-50/40">
                    <input v-model="m[c.key]" type="number" step="any" :class="INPUT" @focus="selectIfZero" />
                  </td>
                  <td class="sum-cell py-1.5 px-2 text-center font-bold text-accent-600 ltr-nums bg-accent-50/40 border-l border-slate-100" title="۰.۱۵۹۵×ژورنال + ۱.۰۶۳۶×رسید + ۰.۰۵۱۱×پوز">
                    {{ num(weightedEquivalent(m).toFixed(2)) }}
                  </td>
                  <td class="py-1.5 px-1">
                    <input v-model="m.waste_kg" type="number" step="any" :class="INPUT" placeholder="کیلو" @focus="selectIfZero" />
                  </td>
                  <td class="py-1.5 px-1 text-center ltr-nums text-xs text-slate-500 font-medium">
                    <span :class="wastePctOf(m) > 5 ? 'text-amber-600 font-bold' : ''">{{ wastePctOf(m) ? `${wastePctOf(m).toFixed(1)}٪` : '—' }}</span>
                  </td>
                  <td class="py-1.5 px-1">
                    <input v-model="m.repair_count" type="number" step="any" :class="INPUT" @focus="selectIfZero" />
                  </td>
                  <td v-for="(c, i) in DOWNTIME_COLS" :key="c.key" class="py-1.5 px-1" :class="i === 0 ? 'border-r border-slate-100' : ''">
                    <input v-model="m[c.key]" type="number" step="any" :class="INPUT" placeholder="ساعت" @focus="selectIfZero" />
                  </td>
                  <td class="py-1.5 px-1 text-center ltr-nums text-xs text-slate-500 font-medium" title="تقسیم بر ۸ ساعت">
                    {{ downtimeOf(m) ? `${downtimePctOf(m).toFixed(0)}٪` : '۰٪' }}
                  </td>
                  <td class="py-1.5 px-1 border-r border-slate-100">
                    <input v-model="m.description" type="text" :class="TEXT" placeholder="مثلاً علت توقف، سفارش خاص…" :aria-label="`توضیحات ${m.machine_name}`" />
                  </td>
                </tr>
              </tbody>
              <tfoot>
                <tr class="text-xs font-semibold text-slate-500">
                  <td class="py-2.5 pr-2 whitespace-nowrap">جمع {{ SHIFT_FA[view as Shift] }}</td>
                  <td class="py-2.5 text-center ltr-nums">{{ num(curTotals.active_shifts) }}</td>
                  <td class="py-2.5 text-center ltr-nums text-ink">{{ num(curTotals.output_units) }}</td>
                  <td v-for="c in ACTUAL_COLS" :key="c.key" class="py-2.5 text-center ltr-nums">{{ num(curTotals[c.key]) }}</td>
                  <td class="py-2.5 text-center ltr-nums text-accent-600 font-bold">{{ num(curTotals.weighted_equivalent.toFixed(2)) }}</td>
                  <td class="py-2.5 text-center ltr-nums">{{ num(curTotals.waste_kg) }}</td>
                  <td class="py-2.5 text-center ltr-nums text-slate-400">
                    {{ curTotals.weighted_equivalent ? `${((curTotals.waste_kg / curTotals.weighted_equivalent) * 100).toFixed(1)}٪` : '—' }}
                  </td>
                  <td class="py-2.5 text-center ltr-nums">{{ num(curTotals.repair_count) }}</td>
                  <td v-for="c in DOWNTIME_COLS" :key="c.key" class="py-2.5 text-center ltr-nums">{{ num(curTotals[c.key]) }}</td>
                  <td class="py-2.5 text-center ltr-nums text-slate-400">
                    {{ curTotals.active_shifts ? `${((curTotals.downtime / (curTotals.active_shifts * 8)) * 100).toFixed(0)}٪` : '—' }}
                  </td>
                  <td></td>
                </tr>
              </tfoot>
            </table>
          </div>
        </section>

        <!-- Table 2: resources & costs -->
        <section :class="CARD" data-tour="prod-costs">
          <div class="flex items-center gap-2 mb-4">
            <span :class="BADGE">۲</span>
            <h3 class="font-bold text-ink">منابع و هزینه‌ها</h3>
          </div>
          <div class="grid grid-cols-1 md:grid-cols-2 gap-x-8 gap-y-3">
            <label class="flex items-center justify-between gap-3">
              <span class="text-sm text-slate-600">نیروی انسانی (نفرروز)</span>
              <input v-model.number="cur.headcount" type="number" :class="FIELD" @focus="selectIfZero" />
            </label>
            <template v-for="c in visible(cur.costs)" :key="c.category">
              <label class="flex items-center justify-between gap-3">
                <span class="text-sm text-slate-600">{{ c.category_name }}</span>
                <MoneyInput v-model="c.amount_rial" :class="FIELD" />
              </label>
              <!-- «سایر» says what it was for -->
              <label v-if="c.category_code === 'cost-other'" class="flex items-center justify-between gap-3">
                <span class="text-sm text-slate-600">شرح هزینه‌ی سایر</span>
                <input
                  v-model="c.description"
                  type="text"
                  placeholder="مثلاً خرید قطعه، خدمات بیرونی…"
                  class="flex-1 max-w-xs bg-slate-50 focus:bg-surface text-ink border border-transparent focus:border-accent-500 rounded-lg px-3 py-1.5 text-sm outline-none transition"
                />
              </label>
            </template>
          </div>
          <div class="mt-4 pt-3 border-t border-slate-100 flex justify-between text-sm">
            <span class="text-slate-500">جمع هزینه {{ SHIFT_FA[view as Shift] }}</span>
            <span class="font-bold text-ink ltr-nums">{{ num(curTotals.cost) }} ریال</span>
          </div>
        </section>

        <div class="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <!-- Table 3: print by colour -->
          <section :class="CARD" data-tour="prod-print">
            <div class="flex items-center gap-2 mb-4">
              <span :class="BADGE">۳</span>
              <h3 class="font-bold text-ink">چاپ (متراژ به تفکیک رنگ)</h3>
            </div>
            <div class="space-y-2">
              <label v-for="c in cur.print_colors" :key="c.color_count" class="flex items-center justify-between gap-3">
                <span class="text-sm text-slate-600">{{ COLOR_FA[c.color_count] }} (متر)</span>
                <input v-model="c.length_m" type="number" step="any" :class="FIELD" placeholder="متر" @focus="selectIfZero" />
              </label>
              <label v-if="cur.print" class="flex items-center justify-between gap-3">
                <span class="text-sm text-slate-600">شیفت فعال دستگاه چاپ</span>
                <input v-model="cur.print.active_shifts" type="number" step="any" :class="FIELD" @focus="selectIfZero" />
              </label>
              <template v-if="cur.print">
                <label class="flex items-center justify-between gap-3">
                  <span class="text-sm text-slate-600 whitespace-nowrap">طرح چاپ</span>
                  <input v-model="cur.print.print_design" type="text" maxlength="200" placeholder="نام یا کد طرح" :class="[TEXT, '!w-40']" />
                </label>
                <label class="block">
                  <span class="text-sm text-slate-600">توضیحات چاپ</span>
                  <textarea v-model="cur.print.description" rows="2" placeholder="مثلاً مشتری، تغییر طرح، مشکل دستگاه…" :class="[TEXT, 'mt-1.5 resize-y']"></textarea>
                </label>
              </template>
            </div>
            <div class="mt-3 pt-3 border-t border-slate-100 flex justify-between items-center text-sm">
              <span class="text-slate-500">مجموع متراژ چاپ (متر مربع = متراژ × ۱.۰۳۵)</span>
              <span class="font-bold text-ink ltr-nums">
                {{ num(curTotals.print_sqm.toFixed(2)) }} م²
                <span class="text-xs text-slate-400 font-normal">({{ num(curTotals.print) }} متر)</span>
              </span>
            </div>
          </section>

          <!-- Table 4: roll counts -->
          <section :class="CARD" data-tour="prod-rolls">
            <div class="flex items-center gap-2 mb-4">
              <span :class="BADGE">۴</span>
              <h3 class="font-bold text-ink">تعداد رول‌ها</h3>
            </div>
            <div class="space-y-2">
              <div v-for="r in cur.rolls" :key="r.product" class="flex items-center justify-between gap-3">
                <span class="text-sm text-slate-600">
                  {{ r.product_name }}
                  <span class="text-xs text-slate-400 ltr-nums">(اجرت {{ num(r.piece_rate_rial) }})</span>
                </span>
                <div class="flex items-center gap-2">
                  <span v-if="rollSourceOf(r) === 'pos'" class="text-xs text-amber-700 bg-amber-50 px-2 py-0.5 rounded">خودکار از پوز</span>
                  <span v-else-if="rollSourceOf(r) === 'journal'" class="text-xs text-blue-700 bg-blue-50 px-2 py-0.5 rounded">خودکار از ژورنال</span>
                  <span v-else-if="rollSourceOf(r) === 'receipt'" class="text-xs text-emerald-700 bg-emerald-50 px-2 py-0.5 rounded">خودکار از رسید</span>
                  <span v-else-if="rollSourceOf(r) === 'print'" class="text-xs text-purple-700 bg-purple-50 px-2 py-0.5 rounded">خودکار از بخش ۳</span>
                  <input
                    v-if="rollSourceOf(r)"
                    :value="rollQty(cur, r)"
                    type="number"
                    readonly
                    class="w-32 bg-slate-100 text-ink rounded-lg px-3 py-1.5 text-left ltr-nums font-semibold outline-none cursor-default"
                  />
                  <input
                    v-else
                    v-model="r.quantity"
                    type="number"
                    step="any"
                    :class="[FIELD, 'w-32']"
                    @focus="selectIfZero"
                  />
                </div>
              </div>
            </div>
            <div class="mt-3 pt-3 border-t border-slate-100 flex justify-between text-sm">
              <span class="text-slate-500">درآمد اجرت (برآورد)</span>
              <span class="font-bold text-accent-600 ltr-nums">{{ num(curTotals.revenue) }} ریال</span>
            </div>
          </section>
        </div>
      </template>

      <!-- ============ Day against night, read-only ============ -->
      <template v-else>
        <section :class="CARD">
          <h3 class="font-bold text-ink mb-4">خطوط برش — روز و شب</h3>
          <div class="overflow-x-auto">
            <table class="w-full text-sm min-w-[720px]">
              <thead>
                <tr class="text-xs text-slate-400">
                  <th></th>
                  <th colspan="3" class="font-semibold pt-1 pb-1.5 border-b-2 border-slate-200">تولید (شاخص)</th>
                  <th colspan="3" class="font-semibold text-accent-600 pt-1 pb-1.5 border-b-2 border-accent-500/40 bg-accent-50/60">معادل وزنی</th>
                  <th colspan="2" class="font-semibold pt-1 pb-1.5 border-b-2 border-slate-200">خواب دستگاه (ساعت)</th>
                </tr>
                <tr class="text-slate-400 border-b border-slate-100 text-xs">
                  <th class="text-right font-medium py-2 pr-2">خط تولید</th>
                  <template v-for="g in ['index', 'weighted']" :key="g">
                    <th class="font-medium py-2 px-2 text-center" :class="g === 'weighted' ? 'bg-accent-50/60' : ''">روز</th>
                    <th class="font-medium py-2 px-2 text-center" :class="g === 'weighted' ? 'bg-accent-50/60' : ''">شب</th>
                    <th class="font-medium py-2 px-2 text-center border-l border-slate-100" :class="g === 'weighted' ? 'bg-accent-50/60' : ''">جمع</th>
                  </template>
                  <th class="font-medium py-2 px-2 text-center">روز</th>
                  <th class="font-medium py-2 px-2 text-center">شب</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="r in comparisonLines" :key="r.machine" class="border-b border-slate-50">
                  <td class="py-2.5 pr-2 font-medium text-ink whitespace-nowrap">{{ r.name }}</td>
                  <template v-for="g in (['index', 'weighted'] as const)" :key="g">
                    <td class="py-2 px-2 text-center ltr-nums text-slate-600" :class="g === 'weighted' ? 'bg-accent-50/40' : ''">{{ num(r[g][0].toFixed(2)) }}</td>
                    <td class="py-2 px-2 text-center ltr-nums text-slate-600" :class="g === 'weighted' ? 'bg-accent-50/40' : ''">{{ num(r[g][1].toFixed(2)) }}</td>
                    <td class="py-2 px-2 text-center ltr-nums font-bold text-ink border-l border-slate-100" :class="g === 'weighted' ? 'bg-accent-50/40' : ''">{{ num((r[g][0] + r[g][1]).toFixed(2)) }}</td>
                  </template>
                  <td class="py-2 px-2 text-center ltr-nums text-slate-600">{{ num(r.downtime[0]) }}</td>
                  <td class="py-2 px-2 text-center ltr-nums text-slate-600">{{ num(r.downtime[1]) }}</td>
                </tr>
              </tbody>
              <tfoot>
                <tr class="text-xs font-semibold text-slate-600">
                  <td class="py-3 pr-2">جمع کارخانه</td>
                  <td class="py-3 text-center ltr-nums">{{ num(totals.day.output_units) }}</td>
                  <td class="py-3 text-center ltr-nums">{{ num(totals.night.output_units) }}</td>
                  <td class="py-3 text-center ltr-nums font-bold text-ink border-l border-slate-100">{{ num(totals.day.output_units + totals.night.output_units) }}</td>
                  <td class="py-3 text-center ltr-nums">{{ num(totals.day.weighted_equivalent.toFixed(2)) }}</td>
                  <td class="py-3 text-center ltr-nums">{{ num(totals.night.weighted_equivalent.toFixed(2)) }}</td>
                  <td class="py-3 text-center ltr-nums font-bold text-accent-600 border-l border-slate-100">{{ num((totals.day.weighted_equivalent + totals.night.weighted_equivalent).toFixed(2)) }}</td>
                  <td class="py-3 text-center ltr-nums">{{ num(totals.day.downtime) }}</td>
                  <td class="py-3 text-center ltr-nums">{{ num(totals.night.downtime) }}</td>
                </tr>
              </tfoot>
            </table>
          </div>
        </section>

        <section :class="CARD">
          <h3 class="font-bold text-ink mb-4">منابع، چاپ و رول‌ها — روز و شب</h3>
          <div class="overflow-x-auto">
            <table class="w-full text-sm min-w-[560px]">
              <thead>
                <tr class="text-slate-400 border-b border-slate-100 text-xs">
                  <th class="text-right font-medium py-2 pr-2"></th>
                  <th class="font-medium py-2 px-2 text-center">شیفت روز</th>
                  <th class="font-medium py-2 px-2 text-center">شیفت شب</th>
                  <th class="font-medium py-2 px-2 text-center">جمع روز</th>
                  <th class="font-medium py-2 px-2 text-right w-1/4">سهم شب</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in COMPARE_ROWS" :key="row.key" class="border-b border-slate-50">
                  <td class="py-2.5 pr-2 font-medium text-ink whitespace-nowrap">{{ row.label }}</td>
                  <td class="py-2 px-2 text-center ltr-nums text-slate-600">{{ num(totals.day[row.key]) }}</td>
                  <td class="py-2 px-2 text-center ltr-nums text-slate-600">{{ num(totals.night[row.key]) }}</td>
                  <td class="py-2 px-2 text-center ltr-nums font-bold text-ink">{{ num(totals.day[row.key] + totals.night[row.key]) }}</td>
                  <td class="py-2 px-2">
                    <div class="h-1.5 rounded-full bg-amber-500/30 overflow-hidden">
                      <div
                        class="h-full bg-indigo-500 rounded-full"
                        :style="{ width: (totals.day[row.key] + totals.night[row.key]
                          ? (100 * totals.night[row.key]) / (totals.day[row.key] + totals.night[row.key]) : 0) + '%' }"
                      ></div>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </template>

      <!-- Sticky action bar: saves both shifts at once -->
      <div data-tour="entry-save" class="sticky bottom-4 z-30 bg-panel text-white rounded-card shadow-pop p-3 flex items-center justify-between gap-2">
        <span class="hidden sm:inline text-sm px-2 text-white/80">{{ submitHint() }} (هر دو شیفت با هم ذخیره می‌شوند)</span>
        <div class="flex gap-2 mr-auto">
          <button class="px-4 py-2 rounded-xl bg-white/10 hover:bg-white/20 text-sm" @click="save(false)">ذخیره پیش‌نویس</button>
          <button class="px-5 py-2 rounded-xl bg-accent-500 hover:bg-accent-600 text-sm font-medium" @click="save(true)">
            ذخیره و ارسال برای تایید
          </button>
        </div>
      </div>
    </template>
  </div>
</template>
