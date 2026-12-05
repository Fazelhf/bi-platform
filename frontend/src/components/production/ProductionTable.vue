<script setup lang="ts">
/**
 * جدول کامل تولید — the month's figures as one table rather than a board of
 * charts: every line (or every day) with output, the three actuals, the
 * weight equivalent, waste, downtime and repairs side by side, totals at the
 * foot. The manager asked for numbers they can read across, not more tiles.
 */
import { computed, ref, watch } from "vue";
import { productionApi, type ProductionDaily } from "@/api/production";
import type { ProductionDashboard } from "@/types";
import { num } from "@/utils/format";
import { downtimePct, wastePct, weightedEquivalentOf } from "@/utils/production";

const props = defineProps<{ data: ProductionDashboard; period: number | null }>();

const tab = ref<"line" | "day">("line");
const daily = ref<ProductionDaily | null>(null);
const loadingDays = ref(false);

async function loadDays() {
  if (!props.period) return;
  loadingDays.value = true;
  try {
    daily.value = await productionApi.daily(props.period);
  } finally {
    loadingDays.value = false;
  }
}
watch(() => [tab.value, props.period], () => {
  if (tab.value === "day") loadDays();
});

const v = (x: unknown) => Number(x) || 0;
const pct = (x: number | null) => (x == null ? "—" : `${x.toFixed(1)}٪`);
const int = (x: number) => num(Math.round(x));

// ---- each line ---------------------------------------------------------------
const lines = computed(() => {
  const rows = (props.data.machines ?? [])
    .filter((m) => m.machine__kind === "cutting")
    .map((m) => {
      const j = v(m.actual_journal), p = v(m.actual_pos), r = v(m.actual_receipt);
      const brk = v(m.downtime_breakdown_hours), size = v(m.downtime_sizechange_hours), idle = v(m.downtime_nowork_hours);
      return {
        name: m.machine__name_fa,
        shifts: v(m.active_shifts),
        index: v(m.output_units),
        journal: j, pos: p, receipt: r, actual: j + p + r,
        weighted: weightedEquivalentOf({ actual_journal: j, actual_pos: p, actual_receipt: r }),
        waste: v(m.waste_kg),
        repairs: v(m.repair_count),
        brk, size, idle, down: brk + size + idle,
      };
    });
  return rows;
});
const lineTotal = computed(() => {
  const t = { shifts: 0, index: 0, journal: 0, pos: 0, receipt: 0, actual: 0, weighted: 0, waste: 0,
    repairs: 0, brk: 0, size: 0, idle: 0, down: 0 };
  for (const r of lines.value) for (const k of Object.keys(t) as (keyof typeof t)[]) t[k] += r[k];
  return t;
});
const maxIndex = computed(() => Math.max(1, ...lines.value.map((r) => r.index)));

// ---- each day ----------------------------------------------------------------
const days = computed(() => daily.value?.days ?? []);
const dayTotal = computed(() => {
  const t = { day: 0, night: 0, index: 0, journal: 0, pos: 0, receipt: 0, weighted: 0, waste: 0, shifts: 0, down: 0 };
  for (const d of days.value) {
    t.day += v(d.day_shift); t.night += v(d.night_shift); t.index += v(d.output);
    t.journal += v(d.journal); t.pos += v(d.pos); t.receipt += v(d.receipt);
    t.weighted += v(d.weighted_equivalent); t.waste += v(d.waste_kg);
    t.shifts += v(d.active_shifts); t.down += v(d.downtime);
  }
  return t;
});
const maxDay = computed(() => Math.max(1, ...days.value.map((d) => v(d.output))));
const WEEKDAY = ["شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه"];
</script>

<template>
  <section class="bg-surface rounded-card shadow-soft p-5" data-tour="prod-table">
    <div class="flex flex-wrap items-center justify-between gap-3 mb-3">
      <div>
        <h3 class="font-bold text-ink">جدول کامل تولید</h3>
        <p class="text-xs text-slate-400">همه‌ی ارقام ماه کنار هم؛ جمع در ردیف آخر</p>
      </div>
      <div class="flex rounded-xl bg-slate-100 p-0.5 text-sm">
        <button class="px-3 py-1 rounded-lg" :class="tab === 'line' ? 'bg-surface shadow-sm text-ink' : 'text-slate-500'" @click="tab = 'line'">هر خط</button>
        <button class="px-3 py-1 rounded-lg" :class="tab === 'day' ? 'bg-surface shadow-sm text-ink' : 'text-slate-500'" @click="tab = 'day'">هر روز</button>
      </div>
    </div>

    <!-- ===== Each line ===== -->
    <div v-if="tab === 'line'" class="overflow-x-auto">
      <p v-if="!lines.length" class="py-8 text-center text-sm text-slate-400">برای این ماه تولیدی ثبت نشده است.</p>
      <table v-else class="w-full text-sm min-w-[1250px]">
        <thead>
          <tr class="text-[11px] text-slate-400">
            <th rowspan="2" class="text-right font-medium py-2 px-2 border-b border-slate-100">خط</th>
            <th rowspan="2" class="font-medium px-2 border-b border-slate-100">شیفت فعال</th>
            <th rowspan="2" class="font-medium px-2 border-b border-slate-100 w-40">تولید (شاخص)</th>
            <th colspan="4" class="font-medium px-2 pt-2 bg-slate-50 rounded-t-lg">تولید واقعی</th>
            <th rowspan="2" class="font-medium px-2 border-b border-slate-100">معادل وزنی</th>
            <th colspan="2" class="font-medium px-2 pt-2">ضایعات</th>
            <th rowspan="2" class="font-medium px-2 border-b border-slate-100">تولید هر شیفت</th>
            <th rowspan="2" class="font-medium px-2 border-b border-slate-100">تعمیر</th>
            <th colspan="4" class="font-medium px-2 pt-2 bg-slate-50 rounded-t-lg">خواب دستگاه (ساعت)</th>
            <th rowspan="2" class="font-medium px-2 border-b border-slate-100">خواب ٪</th>
          </tr>
          <tr class="text-[11px] text-slate-400 border-b border-slate-100">
            <th class="font-medium px-2 py-1.5 bg-slate-50">ژورنال</th>
            <th class="font-medium px-2 bg-slate-50">پوز</th>
            <th class="font-medium px-2 bg-slate-50">رسید</th>
            <th class="font-medium px-2 bg-slate-50">جمع</th>
            <th class="font-medium px-2">کیلو</th>
            <th class="font-medium px-2">٪</th>
            <th class="font-medium px-2 bg-slate-50">خرابی</th>
            <th class="font-medium px-2 bg-slate-50">تغییر سایز</th>
            <th class="font-medium px-2 bg-slate-50">بیکاری</th>
            <th class="font-medium px-2 bg-slate-50">جمع</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="r in lines" :key="r.name" class="border-b border-slate-50 hover:bg-slate-50/60 text-center ltr-nums">
            <td class="py-2 px-2 text-right font-medium text-ink whitespace-nowrap">{{ r.name }}</td>
            <td class="px-2">{{ num(r.shifts) }}</td>
            <td class="px-2">
              <div class="flex items-center gap-2">
                <div class="flex-1 h-1.5 rounded-full bg-slate-100 overflow-hidden">
                  <div class="h-full bg-brand-500 rounded-full" :style="{ width: (100 * r.index) / maxIndex + '%' }"></div>
                </div>
                <b class="text-ink w-16 text-left">{{ int(r.index) }}</b>
              </div>
            </td>
            <td class="px-2 bg-slate-50/50">{{ int(r.journal) }}</td>
            <td class="px-2 bg-slate-50/50">{{ int(r.pos) }}</td>
            <td class="px-2 bg-slate-50/50">{{ int(r.receipt) }}</td>
            <td class="px-2 bg-slate-50/50 font-semibold text-ink">{{ int(r.actual) }}</td>
            <td class="px-2">{{ int(r.weighted) }}</td>
            <td class="px-2">{{ int(r.waste) }}</td>
            <td class="px-2" :class="wastePct(r.waste, r.weighted) > 3 ? 'text-red-600 font-semibold' : ''">
              {{ r.weighted ? pct(wastePct(r.waste, r.weighted)) : "—" }}
            </td>
            <td class="px-2">{{ r.shifts ? int(r.index / r.shifts) : "—" }}</td>
            <td class="px-2">{{ num(r.repairs) }}</td>
            <td class="px-2 bg-slate-50/50">{{ num(r.brk) }}</td>
            <td class="px-2 bg-slate-50/50">{{ num(r.size) }}</td>
            <td class="px-2 bg-slate-50/50">{{ num(r.idle) }}</td>
            <td class="px-2 bg-slate-50/50 font-semibold text-ink">{{ num(r.down) }}</td>
            <td class="px-2">{{ r.shifts ? pct(downtimePct(r.down, r.shifts)) : "—" }}</td>
          </tr>
        </tbody>
        <tfoot>
          <tr class="text-center ltr-nums font-bold text-ink bg-accent-50/60">
            <td class="py-2.5 px-2 text-right">جمع</td>
            <td class="px-2">{{ num(lineTotal.shifts) }}</td>
            <td class="px-2 text-left">{{ int(lineTotal.index) }}</td>
            <td class="px-2">{{ int(lineTotal.journal) }}</td>
            <td class="px-2">{{ int(lineTotal.pos) }}</td>
            <td class="px-2">{{ int(lineTotal.receipt) }}</td>
            <td class="px-2">{{ int(lineTotal.actual) }}</td>
            <td class="px-2">{{ int(lineTotal.weighted) }}</td>
            <td class="px-2">{{ int(lineTotal.waste) }}</td>
            <td class="px-2">{{ lineTotal.weighted ? pct(wastePct(lineTotal.waste, lineTotal.weighted)) : "—" }}</td>
            <td class="px-2">{{ lineTotal.shifts ? int(lineTotal.index / lineTotal.shifts) : "—" }}</td>
            <td class="px-2">{{ num(lineTotal.repairs) }}</td>
            <td class="px-2">{{ num(lineTotal.brk) }}</td>
            <td class="px-2">{{ num(lineTotal.size) }}</td>
            <td class="px-2">{{ num(lineTotal.idle) }}</td>
            <td class="px-2">{{ num(lineTotal.down) }}</td>
            <td class="px-2">{{ lineTotal.shifts ? pct(downtimePct(lineTotal.down, lineTotal.shifts)) : "—" }}</td>
          </tr>
        </tfoot>
      </table>
    </div>

    <!-- ===== Each day ===== -->
    <div v-else class="overflow-x-auto">
      <p v-if="loadingDays && !daily" class="py-8 text-center text-sm text-slate-400">در حال بارگذاری…</p>
      <p v-else-if="daily && !daily.daily" class="py-8 text-center text-sm text-slate-400">
        این ماه روزبه‌روز ثبت نمی‌شود؛ جدول روزانه ندارد.
      </p>
      <table v-else-if="daily" class="w-full text-sm min-w-[1100px]">
        <thead>
          <tr class="text-[11px] text-slate-400">
            <th rowspan="2" class="text-right font-medium py-2 px-2 border-b border-slate-100">روز</th>
            <th colspan="3" class="font-medium px-2 pt-2 bg-slate-50 rounded-t-lg">تولید (شاخص)</th>
            <th colspan="3" class="font-medium px-2 pt-2">تولید واقعی</th>
            <th rowspan="2" class="font-medium px-2 border-b border-slate-100">معادل وزنی</th>
            <th colspan="2" class="font-medium px-2 pt-2 bg-slate-50 rounded-t-lg">ضایعات</th>
            <th rowspan="2" class="font-medium px-2 border-b border-slate-100">شیفت فعال</th>
            <th colspan="2" class="font-medium px-2 pt-2">خواب دستگاه</th>
          </tr>
          <tr class="text-[11px] text-slate-400 border-b border-slate-100">
            <th class="font-medium px-2 py-1.5 bg-slate-50">روز</th>
            <th class="font-medium px-2 bg-slate-50">شب</th>
            <th class="font-medium px-2 bg-slate-50 w-36">جمع</th>
            <th class="font-medium px-2">ژورنال</th>
            <th class="font-medium px-2">پوز</th>
            <th class="font-medium px-2">رسید</th>
            <th class="font-medium px-2 bg-slate-50">کیلو</th>
            <th class="font-medium px-2 bg-slate-50">٪</th>
            <th class="font-medium px-2">ساعت</th>
            <th class="font-medium px-2">٪</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="d in days" :key="d.date"
            class="border-b border-slate-50 text-center ltr-nums"
            :class="!d.workday ? 'bg-slate-50/70 text-slate-400' : d.missing ? 'bg-amber-50/60' : 'hover:bg-slate-50/60'"
          >
            <td class="py-1.5 px-2 text-right whitespace-nowrap">
              <span class="font-medium" :class="d.workday ? 'text-ink' : ''">{{ num(d.day) }}</span>
              <span class="text-[11px] text-slate-400 mr-1">{{ WEEKDAY[d.weekday] ?? "" }}</span>
              <span v-if="!d.workday" class="text-[11px] mr-1">· {{ d.off || "تعطیل" }}</span>
              <span v-else-if="d.missing" class="text-[11px] text-amber-600 mr-1">· ثبت نشده</span>
            </td>
            <template v-if="d.entered">
              <td class="px-2 bg-slate-50/50">{{ int(d.day_shift) }}</td>
              <td class="px-2 bg-slate-50/50">{{ int(d.night_shift) }}</td>
              <td class="px-2 bg-slate-50/50">
                <div class="flex items-center gap-2">
                  <div class="flex-1 h-1.5 rounded-full bg-slate-100 overflow-hidden">
                    <div class="h-full bg-brand-500 rounded-full" :style="{ width: (100 * d.output) / maxDay + '%' }"></div>
                  </div>
                  <b class="text-ink w-14 text-left">{{ int(d.output) }}</b>
                </div>
              </td>
              <td class="px-2">{{ int(d.journal) }}</td>
              <td class="px-2">{{ int(d.pos) }}</td>
              <td class="px-2">{{ int(d.receipt) }}</td>
              <td class="px-2">{{ int(d.weighted_equivalent) }}</td>
              <td class="px-2 bg-slate-50/50">{{ int(d.waste_kg) }}</td>
              <td class="px-2 bg-slate-50/50" :class="d.waste_pct > 3 ? 'text-red-600 font-semibold' : ''">
                {{ d.weighted_equivalent ? pct(d.waste_pct) : "—" }}
              </td>
              <td class="px-2">{{ num(d.active_shifts) }}</td>
              <td class="px-2">{{ num(d.downtime) }}</td>
              <td class="px-2">{{ d.active_shifts ? pct(d.downtime_pct ?? 0) : "—" }}</td>
            </template>
            <td v-else colspan="13" class="px-2 text-[11px]">—</td>
          </tr>
        </tbody>
        <tfoot>
          <tr class="text-center ltr-nums font-bold text-ink bg-accent-50/60">
            <td class="py-2.5 px-2 text-right">جمع ماه</td>
            <td class="px-2">{{ int(dayTotal.day) }}</td>
            <td class="px-2">{{ int(dayTotal.night) }}</td>
            <td class="px-2 text-left">{{ int(dayTotal.index) }}</td>
            <td class="px-2">{{ int(dayTotal.journal) }}</td>
            <td class="px-2">{{ int(dayTotal.pos) }}</td>
            <td class="px-2">{{ int(dayTotal.receipt) }}</td>
            <td class="px-2">{{ int(dayTotal.weighted) }}</td>
            <td class="px-2">{{ int(dayTotal.waste) }}</td>
            <td class="px-2">{{ dayTotal.weighted ? pct(wastePct(dayTotal.waste, dayTotal.weighted)) : "—" }}</td>
            <td class="px-2">{{ num(dayTotal.shifts) }}</td>
            <td class="px-2">{{ num(dayTotal.down) }}</td>
            <td class="px-2">{{ dayTotal.shifts ? pct(downtimePct(dayTotal.down, dayTotal.shifts)) : "—" }}</td>
          </tr>
        </tfoot>
      </table>
    </div>
  </section>
</template>
