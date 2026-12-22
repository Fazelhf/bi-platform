<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { planApi, type Dashboard, type Process } from "@/api/plan";
import { errorText } from "@/api/orders";
import { toast } from "@/composables/useUi";
import JalaliDateField from "@/components/JalaliDateField.vue";
import Skeleton from "@/components/Skeleton.vue";
import SeriesChart from "@/components/charts/SeriesChart.vue";
import { faDigits, todayIso } from "@/utils/jalali";
import { fa } from "../format";
import { addDays, dayShort } from "./dates";

/** One process at a time, so rolls and metres are never one figure. */
const props = defineProps<{ process: Process }>();
const from = ref(addDays(todayIso(), -29));
const to = ref(todayIso());
const by = ref("day");
const d = ref<Dashboard | null>(null);
let turn = 0;
watch([() => props.process, from, to, by], async () => {
  const mine = ++turn;
  try {
    const got = await planApi.dashboard({ process: props.process, from: from.value, to: to.value, by: by.value });
    if (mine === turn) d.value = got;
  } catch (e) {
    if (mine === turn) toast.error(errorText(e));
  }
}, { immediate: true });

const tiles = computed(() => {
  const k = d.value!.kpi, u = d.value!.unit;
  return [
    { label: "برنامه‌های بازه", value: fa(k.jobs) },
    { label: "منتظر برنامه‌ریزی", value: fa(k.waiting), hint: "همین حالا" },
    { label: "برنامه‌ریزی شده", value: fa(k.scheduled) },
    { label: "در حال تولید", value: fa(k.running) },
    { label: "تکمیل شده", value: fa(k.done) },
    { label: "مقدار برنامه", value: fa(k.planned), hint: u },
    { label: "تولید واقعی", value: fa(k.produced), hint: `${u} · ${fa(k.made_in_range)} در همین بازه` },
    { label: "مانده", value: fa(k.remaining), hint: u },
    { label: "درصد تحقق", value: k.fulfilment_pct === null ? "—" : `${faDigits(k.fulfilment_pct)}٪`, hint: "اضافه‌تولید حساب نمی‌شود" },
  ];
});
type Bar = Dashboard["times"][number];
const series = (rows: Bar[]) => [
  { name: "هدف نوبت‌ها", values: rows.map((r) => r.target) },
  { name: "واقعی همان نوبت‌ها", values: rows.map((r) => r.on_target) },
  { name: "کل تولید", values: rows.map((r) => r.actual) },
];
const pct = (r: Bar) => (r.target ? `${fa(Math.round((r.on_target / r.target) * 100))}٪` : "—");
const WORD: Record<string, string> = { day: "روز", week: "هفته", month: "ماه" };
</script>

<template>
  <div class="space-y-3">
    <div data-tour="pd-range" class="bg-surface rounded-card shadow-soft p-3 flex flex-wrap items-end gap-2 text-xs text-slate-500">
      <label class="space-y-1 w-40"><span class="block">از</span><JalaliDateField v-model="from" :clearable="false" /></label>
      <label class="space-y-1 w-40"><span class="block">تا</span><JalaliDateField v-model="to" :clearable="false" /></label>
      <div class="flex bg-slate-100 rounded-xl p-1 text-sm" role="group" aria-label="تفکیک">
        <button
          v-for="(l, k) in WORD" :key="k" class="px-3 py-1 rounded-lg" :class="by === k ? 'bg-surface text-ink shadow-soft' : ''"
          :aria-pressed="by === k" @click="by = k"
        >{{ l }}</button>
      </div>
    </div>

    <div v-if="!d" class="grid grid-cols-2 lg:grid-cols-5 gap-3"><Skeleton v-for="i in 9" :key="i" class="h-20 rounded-card" /></div>
    <template v-else>
      <div data-tour="pd-tiles" class="grid grid-cols-2 lg:grid-cols-5 gap-3">
        <div v-for="t in tiles" :key="t.label" class="bg-surface rounded-card shadow-soft p-3">
          <p class="text-xs text-slate-500">{{ t.label }}</p>
          <p class="text-xl font-bold text-ink mt-1">{{ t.value }}</p>
          <p v-if="t.hint" class="text-xs text-slate-400">{{ t.hint }}</p>
        </div>
      </div>
      <div class="grid lg:grid-cols-2 gap-3">
        <SeriesChart :title="`برنامه و واقعی به تفکیک ${WORD[d.by]} (${d.unit})`" :categories="d.times.map((t) => faDigits(t.label))" :series="series(d.times)" />
        <SeriesChart :title="`برنامه و واقعی به تفکیک دستگاه (${d.unit})`" :categories="d.machines.map((m) => m.label)" :series="series(d.machines)" />
      </div>
      <p v-if="d.untargeted" class="text-xs text-slate-500">{{ fa(d.untargeted) }} نوبت هدف ندارد؛ تولیدش فقط در «کل تولید» آمده است.</p>

      <div class="grid lg:grid-cols-2 gap-3 items-start">
        <div v-for="t in [{ name: WORD[d.by], rows: d.times }, { name: 'دستگاه', rows: d.machines }]" :key="t.name" class="card">
          <table>
            <thead><tr><th>{{ t.name }}</th><th>هدف</th><th>واقعی هدف‌دار</th><th>تحقق هدف</th><th>کل تولید</th></tr></thead>
            <tbody>
              <tr v-for="r in t.rows" :key="r.label">
                <td>{{ faDigits(r.label) }}</td><td>{{ fa(r.target) }}</td><td>{{ fa(r.on_target) }}</td><td>{{ pct(r) }}</td><td>{{ fa(r.actual) }}</td>
              </tr>
              <tr v-if="!t.rows.length"><td colspan="5" class="text-center text-slate-400">در این بازه چیزی ثبت نشده است.</td></tr>
            </tbody>
          </table>
        </div>
      </div>

      <div v-if="d.differences.length" data-tour="pd-diff" class="card">
        <h3 class="text-sm font-bold text-ink px-2 pb-1">اختلاف با فرم روزانه‌ی تولید</h3>
        <p class="text-xs text-slate-500 px-2 pb-2">هیچ‌کدام دیگری را عوض نمی‌کند؛ عدد اشتباه را در جای خودش اصلاح کنید.</p>
        <table>
          <thead><tr><th>روز</th><th>دستگاه</th><th>شیفت</th><th>فرم روزانه</th><th>این برنامه</th><th>اختلاف برنامه با فرم</th></tr></thead>
          <tbody>
            <tr v-for="(x, i) in d.differences" :key="i">
              <td>{{ dayShort(x.date) }}</td><td>{{ x.machine }}</td><td>{{ x.shift }}</td><td>{{ fa(x.form) }}</td><td>{{ fa(x.plan) }}</td>
              <td>{{ fa(Math.abs(x.plan - x.form)) }} {{ x.plan > x.form ? "بیشتر" : "کمتر" }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </div>
</template>

<style scoped>
.card { @apply bg-surface rounded-card shadow-soft p-3 overflow-x-auto; }
table { @apply w-full text-xs text-slate-600; }
th { @apply text-right font-medium text-slate-400 px-2 py-1.5 whitespace-nowrap; }
td { @apply px-2 py-1.5 border-t border-slate-100 whitespace-nowrap; }
</style>
