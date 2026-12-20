<script setup lang="ts">
import { computed, ref } from "vue";
import { attempt, machinesOf, planApi, type PlanJob, type PlanOptions, type Process, type Run } from "@/api/plan";
import { faDigits, todayIso } from "@/utils/jalali";
import { fa, specFa } from "../format";
import RunForm from "./RunForm.vue";
import { dayParts, daysBetween } from "./dates";

/**
 * The plan the way the factory's own sheet lays it out: days down, lines
 * across, شب under روز. A tile is one نوبت; its colour is its job's status.
 * Point at a tile and the job's other نوبت‌ها light up; drag it to move it.
 */
export type Row = Run & { j: PlanJob };
const props = defineProps<{ rows: Row[]; options: PlanOptions; process: Process; from: string; to: string; machine: string; shift: string; factory?: boolean }>();
const emit = defineEmits<{ (e: "open", job: number, run: number): void; (e: "changed"): void }>();

const allLines = ref(false);
const lines = computed(() => {
  const all = machinesOf(props.options, props.process);
  if (props.machine) return all.filter((m) => String(m.id) === props.machine);
  const here = new Set(props.rows.map((r) => r.machine));
  // A line that was never planned would only take the others' width.
  const some = !allLines.value && all.some((m) => m.used);
  return all.filter((m) => here.has(m.id) || (m.is_active && (m.used || !some)));
});
const hidden = computed(() => props.machine ? [] : machinesOf(props.options, props.process)
  .filter((m) => m.is_active && !lines.value.includes(m)));

const cells = computed(() => {
  const by = new Map<string, Row[]>();
  for (const r of props.rows) {
    const k = `${r.date}|${r.shift}|${r.machine}`;
    by.get(k)?.push(r) ?? by.set(k, [r]);
  }
  return by;
});
const at = (day: string, shift: string, machine: number) => cells.value.get(`${day}|${shift}|${machine}`) ?? [];
const days = computed(() => daysBetween(props.from, props.to).map((day) => {
  const night = props.rows.some((r) => r.date === day && r.shift === "night");
  const light = props.rows.some((r) => r.date === day && r.shift === "day");
  const shifts = props.shift ? [props.shift] : night && light ? ["day", "night"] : night ? ["night"] : ["day"];
  return { day, ...dayParts(day), shifts, empty: !night && !light };
}));
const shiftLabel = (s: string) => props.options.shifts.find((x) => x.value === s)?.label ?? s;

// -- tiles
const lit = ref<number | null>(null);
const TONE: Record<string, string> = {
  queued: "bg-slate-100 border-slate-300",
  scheduled: "bg-blue-50 border-blue-400",
  running: "bg-yellow-50 border-yellow-400",
  done: "bg-green-50 border-green-500",
  cancelled: "bg-slate-100 border-slate-300 opacity-60",
};
const TONE_FACTORY: Record<string, string> = {
  queued: "bg-slate-100 border-slate-400",
  scheduled: "bg-sky-100/90 border-sky-500 text-sky-900",
  running: "bg-amber-100/95 border-amber-500 text-amber-900",
  done: "bg-emerald-100/90 border-emerald-500 text-emerald-900",
  cancelled: "bg-slate-100 border-slate-300 opacity-55",
};
/** A line of the sheet with no quantity («خالی», «خرابی») is a remark, not work. */
const tone = (r: Row) => r.j.qty ? (props.factory ? TONE_FACTORY[r.j.status] : TONE[r.j.status]) : "bg-transparent border-dashed border-slate-300";
const number = (j: PlanJob) => faDigits(j.plan_no || j.order_number || j.number);
const about = (r: Row) => faDigits([
  specFa(r.j.title), r.j.customer_name, r.j.qty && `${fa(r.j.qty)} ${r.j.unit}`, r.j.status_label,
  r.actual && `تولید این نوبت ${fa(r.actual)}`, r.note || r.j.note,
].filter(Boolean).join(" · "));
const pct = (j: PlanJob) => Math.min(100, Math.round((j.produced / j.qty) * 100));

// -- adding, in the cell that was clicked
const adding = ref<{ day: string; shift: string; machine: number } | null>(null);
const open = (day: string, shift: string, machine: number) => {
  const same = adding.value && adding.value.day === day && adding.value.shift === shift && adding.value.machine === machine;
  adding.value = same ? null : { day, shift, machine };
};

// -- moving
const held = ref<Row | null>(null);
const over = ref("");
const movable = (r: Row) => props.options.rights.edit && r.j.status !== "cancelled";
async function drop(day: string, shift: string, machine: number) {
  const r = held.value;
  held.value = null;
  over.value = "";
  if (!r || (r.date === day && r.shift === shift && r.machine === machine)) return;
  if (await attempt(() => planApi.editRun(r.id, { date: day, shift, machine, seen_at: r.updated_at }), "نوبت جابه‌جا شد")) emit("changed");
}
</script>

<template>
  <div class="bg-surface rounded-card shadow-soft overflow-auto max-h-[calc(100vh-190px)] min-h-72">
    <table class="w-full table-fixed border-collapse text-sm" :style="{ minWidth: `${110 + lines.length * 190}px` }">
      <colgroup><col style="width: 72px" /><col style="width: 38px" /><col v-for="m in lines" :key="m.id" /></colgroup>
      <thead class="sticky top-0 z-10 bg-surface shadow-[0_1px_0] shadow-slate-200">
        <tr class="text-ink">
          <th colspan="2" class="py-3" />
          <th v-for="m in lines" :key="m.id" class="py-3 px-2 font-bold border-r border-slate-100">{{ m.name }}</th>
        </tr>
      </thead>
      <tbody v-for="d in days" :key="d.day" class="border-t border-slate-200" :class="d.day === todayIso() ? 'bg-sky-50/50' : ''">
        <template v-for="(s, i) in d.shifts" :key="s">
          <tr :class="[
            i ? (factory ? 'border-t border-indigo-200/70 dark:border-indigo-500/30' : 'border-t border-dashed border-slate-100') : '',
            factory && !d.empty ? (s === 'night' ? 'bg-indigo-950/[0.07] dark:bg-indigo-950/60' : 'bg-amber-50/35 dark:bg-amber-500/[0.04]') : '',
          ]">
            <th v-if="!i" :rowspan="d.shifts.length" scope="rowgroup" class="align-top text-center font-normal px-1" :class="d.empty ? 'py-1.5' : 'py-3'">
              <template v-if="d.empty"><span class="text-xs text-slate-400">{{ d.weekday }} {{ d.date }}</span></template>
              <template v-else>
                <span class="block text-xl font-bold leading-tight" :class="d.day === todayIso() ? 'text-sky-700' : 'text-ink'">{{ d.date }}</span>
                <span class="block text-xs text-slate-500">{{ d.weekday }}</span>
                <span v-if="factory && d.day === todayIso()" class="inline-block mt-0.5 rounded-full bg-sky-600 text-white px-1.5 py-0.2 text-[10px] font-bold">امروز</span>
              </template>
            </th>
            <td
              class="align-top text-center text-xs text-slate-400"
              :class="[
                d.empty ? 'py-2' : 'pt-3.5',
                factory && !d.empty ? (s === 'night' ? 'border-r-4 border-r-indigo-500 dark:border-r-indigo-400' : 'border-r-4 border-r-amber-400/80 dark:border-r-amber-400/70') : '',
              ]"
            >
              <template v-if="!d.empty">
                <span
                  v-if="factory && s === 'night'"
                  class="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[10px] font-bold whitespace-nowrap bg-indigo-900 text-indigo-100 border border-indigo-700/60 dark:bg-indigo-500/25 dark:text-indigo-200 dark:border-indigo-400/50"
                >
                  <svg class="w-3 h-3 shrink-0" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M6.2 1.8a6.2 6.2 0 1 0 8 8 5.2 5.2 0 0 1-8-8Z" /></svg>
                  {{ shiftLabel(s) }}
                </span>
                <span
                  v-else-if="factory && s === 'day'"
                  class="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[10px] font-bold whitespace-nowrap bg-amber-100 text-amber-800 border border-amber-300/70 dark:bg-amber-500/20 dark:text-amber-200 dark:border-amber-400/40"
                >
                  <svg class="w-3 h-3 shrink-0" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="8" cy="8" r="2.8" /><path d="M8 1.5v1.6M8 12.9v1.6M1.5 8h1.6M12.9 8h1.6M3.4 3.4l1.1 1.1M11.5 11.5l1.1 1.1M12.6 3.4l-1.1 1.1M4.5 11.5l-1.1 1.1" /></svg>
                  {{ shiftLabel(s) }}
                </span>
                <span v-else>{{ shiftLabel(s) }}</span>
              </template>
            </td>
            <td
              v-for="m in lines" :key="m.id" class="cell group align-top border-r border-slate-100 px-1.5"
              :class="[d.empty ? 'py-0.5' : 'py-1.5', over === `${d.day}${s}${m.id}` ? 'bg-sky-100' : '']"
              @dragover.prevent="held && (over = `${d.day}${s}${m.id}`)" @dragleave="over = ''" @drop.prevent="drop(d.day, s, m.id)"
            >
              <button
                v-for="r in at(d.day, s, m.id)" :key="r.id" type="button" :title="about(r)" :draggable="movable(r)"
                class="tile" :class="[tone(r), lit === r.job ? 'ring-2 ring-sky-400' : '']"
                @click="emit('open', r.job, r.id)" @mouseenter="lit = r.job" @mouseleave="lit = null" @focus="lit = r.job" @blur="lit = null"
                @dragstart="held = r" @dragend="held = null; over = ''"
              >
                <span class="flex items-baseline gap-1.5">
                  <b class="text-ink text-[15px] min-w-0">{{ specFa(r.j.title) }}</b>
                  <span v-if="factory && r.j.priority !== 'normal'" class="rounded bg-rose-600 text-white px-1 text-[10px] font-bold shrink-0">فوری</span>
                  <span class="flex-1" />
                  <span class="text-xs text-slate-500 tabular-nums whitespace-nowrap">{{ number(r.j) }}</span>
                </span>
                <span v-if="r.j.qty" class="flex items-baseline gap-1 text-slate-600">
                  <span class="tabular-nums">{{ fa(r.j.qty) }}</span><span class="text-xs text-slate-400">{{ r.j.unit }}</span>
                  <span class="flex-1" />
                  <span v-if="r.actual" class="text-xs text-ink">واقعی <b>{{ fa(r.actual) }}</b></span>
                  <svg v-if="r.j.status === 'done'" class="w-3.5 h-3.5 text-green-600 self-center" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2.5" aria-label="تولید شد"><path d="M3 8.5l3.5 3.5L13 4.5" /></svg>
                </span>
                <span v-if="r.j.customer_name" class="block truncate text-xs text-slate-500">{{ r.j.customer_name }}</span>
                <span v-if="r.j.produced && r.j.status !== 'done'" class="block h-1 rounded bg-slate-200 mt-1"><span class="block h-1 rounded bg-yellow-500" :style="{ width: `${pct(r.j)}%` }" /></span>
              </button>
              <button
                v-if="options.rights.edit && m.is_active" type="button" class="add" :class="d.empty ? 'py-0.5' : 'py-1'"
                :aria-label="`افزودن نوبت، ${d.weekday} ${d.date}، ${m.name}، ${shiftLabel(s)}`" @click="open(d.day, s, m.id)"
              >+</button>
            </td>
          </tr>
          <tr v-if="adding?.day === d.day && adding.shift === s">
            <td :colspan="lines.length + 2" class="p-3 bg-slate-50">
              <RunForm
                :key="`${adding.day}${adding.shift}${adding.machine}`" :options="options" :process="process"
                :date="adding.day" :shift="adding.shift" :machine="adding.machine" @saved="emit('changed')" @close="adding = null"
              />
            </td>
          </tr>
        </template>
      </tbody>
    </table>
    <p v-if="hidden.length || allLines" class="px-4 py-2.5 border-t border-slate-100 text-xs text-slate-500">
      <template v-if="hidden.length">{{ hidden.map((m) => m.name).join("، ") }} تا حالا نوبت نداشته است.</template>
      <button class="text-sky-700 px-2 py-1" @click="allLines = !allLines">{{ allLines ? "فقط دستگاه‌های دارای نوبت" : "نشان بده" }}</button>
    </p>
  </div>
</template>

<style scoped>
.tile { @apply block w-full text-right rounded-lg border-r-[3px] px-2.5 py-1.5 mb-1 cursor-pointer transition-shadow hover:shadow-md outline-none; }
.add { @apply block w-full rounded-lg text-slate-400 text-sm leading-none opacity-0 group-hover:opacity-100 focus:opacity-100 hover:bg-slate-100 hover:text-ink; }
@media (hover: none) { .add { opacity: 1; } }
</style>
