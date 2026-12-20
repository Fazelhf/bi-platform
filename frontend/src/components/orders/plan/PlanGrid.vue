<script setup lang="ts">
import { computed, nextTick, reactive, ref, watch } from "vue";
import { attempt, newKey, planApi, type PlanJob, type PlanOptions, type Process, type Run } from "@/api/plan";
import { confirm } from "@/composables/useUi";
import { faDigits, todayIso } from "@/utils/jalali";
import { fa, specFa } from "../format";
import RunForm from "./RunForm.vue";
import StatusChip from "./StatusChip.vue";
import { addDays, dayLong, dayShort, daysBetween } from "./dates";

/**
 * The plan: one row per نوبت that exists, never a blank one. Under each day
 * a «+» opens the add line; a day with nothing is only that thin line.
 * «واقعی» is typed in place — Enter saves and moves down; a click on a saved
 * figure opens the job, where each entry can be put right.
 */
const props = defineProps<{ runs: Row[]; capped: boolean; options: PlanOptions; process: Process; from: string; to: string; plain: boolean; factory?: boolean }>();
const emit = defineEmits<{ (e: "open", id: number): void; (e: "changed"): void }>();

type Row = Run & { j: PlanJob };
type SortKey = "date" | "machine" | "plan_no" | "order_number" | "title" | "paper" | "start" | "actual" | "remaining" | "status";
const sort = reactive({ key: "date" as SortKey, down: false });
function sortBy(key: SortKey) {
  if (sort.key === key) sort.down = !sort.down;
  else Object.assign(sort, { key, down: false });
}
const COLS: { key: SortKey; label: string; num?: boolean }[] = [
  { key: "date", label: "روز" }, { key: "machine", label: "دستگاه و شیفت" }, { key: "plan_no", label: "برنامه" },
  { key: "title", label: "شرح" }, { key: "paper", label: "کاغذ" },
  { key: "start", label: "مقدار", num: true }, { key: "actual", label: "واقعی", num: true },
  { key: "remaining", label: "مانده", num: true }, { key: "status", label: "وضعیت" },
];
const val = (r: Row, k: SortKey): string | number => ({
  date: r.date, machine: r.machine_name + r.shift, plan_no: r.j.plan_no, order_number: r.j.order_number, title: r.j.title,
  paper: paper(r.j), start: r.start, actual: r.actual, remaining: r.remaining, status: r.j.status,
})[k];
const paper = (j: PlanJob) => j.paper_name || j.order_paper;

/** Under day headings the day is already said. */
const grouped = computed(() => sort.key === "date");
const rows = computed<Row[]>(() => {
  const all = [...props.runs];
  if (sort.key === "date") return sort.down ? all.reverse() : all;
  const sign = sort.down ? -1 : 1;
  return all.sort((a, b) => {
    const [x, y] = [val(a, sort.key), val(b, sort.key)];
    return sign * (typeof x === "number" ? x - (y as number) : String(x).localeCompare(String(y), "fa", { numeric: true }));
  });
});
/** Days with their rows; a search or a sort by another column is one flat list. */
const groups = computed<{ day: string; rows: Row[] }[]>(() => {
  if (!grouped.value) return [{ day: "", rows: rows.value }];
  const by = new Map<string, Row[]>();
  if (!props.plain && props.options.rights.edit && addDays(props.from, 7) > props.to) for (const d of daysBetween(props.from, props.to)) by.set(d, []);
  for (const r of rows.value) by.get(r.date)?.push(r) ?? by.set(r.date, [r]);
  const out = [...by].map(([day, rows]) => ({ day, rows }));
  return out.sort((a, b) => (sort.down ? -1 : 1) * a.day.localeCompare(b.day));
});

// -- add and edit
const adding = ref("");
const editing = ref<number | null>(null);
const last = (g: { rows: Row[] }) => g.rows[g.rows.length - 1] ?? rows.value[rows.value.length - 1];
function saved() { editing.value = null; emit("changed"); }

async function next(r: Row) {
  const ok = await attempt(() => planApi.act(r.job, "runs", {
    date: addDays(r.date, 1), machine: r.machine, shift: r.shift, sequence: r.sequence,
  }), "نوبت روز بعد ساخته شد");
  if (ok) emit("changed");
}
async function remove(r: Row) {
  if (!(await confirm({ message: `نوبت ${r.machine_name}، ${dayLong(r.date)} حذف شود؟`, danger: true }))) return;
  if (await attempt(() => planApi.deleteRun(r.id).then(() => true), "نوبت حذف شد")) emit("changed");
}

// -- actual, typed in the row
const typed = reactive<Record<number, number | null | "">>({});
const keys: Record<number, string> = {};
const saving = ref<number | null>(null);
watch(() => props.process, () => { adding.value = ""; editing.value = null; });
const canType = (r: Row) => !!r.j.qty && props.options.rights.record && !r.recorded && ["queued", "scheduled", "running"].includes(r.j.status);

async function record(r: Row, e?: Event) {
  const qty = typed[r.id];
  if (!qty || saving.value) return;
  const boxes = [...document.querySelectorAll<HTMLInputElement>("input[data-actual]")].map((x) => x.dataset.actual);
  const below = boxes[boxes.indexOf(String(r.id)) + 1];
  saving.value = r.id;
  // One key per typed figure: a retry after a lost reply is not a second one.
  keys[r.id] ??= newKey();
  const out = await attempt((x) => planApi.output(r.id, { qty, client_key: keys[r.id], ...x }), "تولید ثبت شد");
  saving.value = null;
  if (!out) return;
  delete typed[r.id];
  delete keys[r.id];
  emit("changed");
  if (e && below) nextTick(() => document.querySelector<HTMLInputElement>(`input[data-actual="${below}"]`)?.focus());
}
const tone: Record<string, string> = {
  scheduled: "border-r-blue-400", running: "border-r-yellow-400", done: "border-r-green-500",
  queued: "border-r-slate-200", cancelled: "border-r-slate-200",
};
const toneFactory: Record<string, string> = {
  scheduled: "border-r-sky-500 bg-sky-50/45", running: "border-r-amber-500 bg-amber-50/55",
  done: "border-r-emerald-500 bg-emerald-50/60", queued: "border-r-slate-300", cancelled: "border-r-slate-300 opacity-60",
};
const extra = (r: Row) => [
  r.j.customer_name, r.j.process === "print" && r.j.print_design && `طرح ${r.j.print_design}`,
  r.j.process === "print" && r.j.color_count && `${fa(r.j.color_count)} رنگ`, r.note,
].filter(Boolean).join(" · ");
</script>

<template>
  <div class="bg-surface rounded-card shadow-soft">
    <p v-if="capped" class="px-3 pt-3 text-xs text-amber-700">فقط هزار نوبت آخر نشان داده شده است؛ بازه یا جست‌وجو را محدودتر کنید.</p>

    <!-- table -->
    <div class="hidden md:block overflow-x-auto">
      <table class="w-full text-sm">
        <thead>
          <tr class="text-slate-500 text-xs border-b border-slate-200">
            <th v-for="c in COLS" :key="c.key" class="px-3 py-3 font-medium" :class="c.num ? 'text-left' : 'text-right'"
              :aria-sort="sort.key === c.key ? (sort.down ? 'descending' : 'ascending') : 'none'">
              <button class="hover:text-ink whitespace-nowrap" @click="sortBy(c.key)">
                {{ c.label }}<span v-if="sort.key === c.key" class="mr-0.5">{{ sort.down ? "↓" : "↑" }}</span>
              </button>
              <button v-if="c.key === 'plan_no'" class="hover:text-ink whitespace-nowrap" @click="sortBy('order_number')">
                &nbsp;/ سفارش<span v-if="sort.key === 'order_number'" class="mr-0.5">{{ sort.down ? "↓" : "↑" }}</span>
              </button>
            </th>
            <th class="w-16"><span class="sr-only">کارها</span></th>
          </tr>
        </thead>
        <tbody v-for="g in groups" :key="g.day">
          <tr v-if="g.day" class="border-t border-slate-200" :class="g.day === todayIso() ? 'bg-sky-50' : g.rows.length ? 'bg-slate-50' : ''">
            <td colspan="10" class="px-3" :class="g.rows.length ? 'py-2' : 'py-0.5'">
              <span :class="g.rows.length ? 'text-sm font-bold text-ink' : 'text-xs text-slate-400'">{{ dayLong(g.day) }}</span>
              <button v-if="options.rights.edit" class="mr-2 text-sky-700 text-xs px-2 py-1 rounded-lg hover:bg-sky-50"
                :aria-label="`افزودن نوبت برای ${dayLong(g.day)}`" @click="adding = adding === g.day ? '' : g.day">+ افزودن</button>
            </td>
          </tr>
          <tr v-if="g.day && adding === g.day"><td colspan="10" class="px-2 pb-3">
            <RunForm :options="options" :process="process" :date="g.day" :machine="last(g)?.machine" :shift="last(g)?.shift"
              @saved="saved" @close="adding = ''" />
          </td></tr>
          <template v-for="r in g.rows" :key="r.id">
            <tr class="row border-t border-slate-100 border-r-4 hover:bg-slate-50/80" :class="[factory ? toneFactory[r.j.status] : tone[r.j.status], factory && r.shift === 'night' ? 'bg-indigo-950/[0.06] dark:bg-indigo-950/50' : '']">
              <td class="px-2 py-2 whitespace-nowrap text-slate-500 text-xs"><template v-if="!grouped">{{ dayShort(r.date) }}</template></td>
              <td class="px-2 py-2 whitespace-nowrap">
                <span>{{ r.machine_name }}</span>
                <span
                  v-if="factory && r.shift === 'night'"
                  class="mt-1 w-fit flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[10px] font-bold bg-indigo-900 text-indigo-100 border border-indigo-700/60 dark:bg-indigo-500/25 dark:text-indigo-200 dark:border-indigo-400/50"
                >
                  <svg class="w-2.5 h-2.5 shrink-0" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="M6.2 1.8a6.2 6.2 0 1 0 8 8 5.2 5.2 0 0 1-8-8Z" /></svg>
                  {{ r.shift_label }}
                </span>
                <span
                  v-else-if="factory && r.shift === 'day'"
                  class="mt-1 w-fit flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[10px] font-bold bg-amber-100 text-amber-800 border border-amber-300/70 dark:bg-amber-500/20 dark:text-amber-200 dark:border-amber-400/40"
                >
                  <svg class="w-2.5 h-2.5 shrink-0" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="8" cy="8" r="2.8" /><path d="M8 1.5v1.6M8 12.9v1.6M1.5 8h1.6M12.9 8h1.6" /></svg>
                  {{ r.shift_label }}
                </span>
                <span v-else class="block text-slate-400 text-xs">{{ r.shift_label }}</span>
              </td>
              <td class="px-2 py-2 whitespace-nowrap">
                <button class="text-sky-700 font-bold hover:underline" @click="emit('open', r.job)">{{ faDigits(r.j.plan_no || r.j.number) || "بدون شماره" }}</button>
                <span v-if="r.j.order_number" class="block text-xs text-slate-500">{{ faDigits(r.j.order_number) }}</span>
              </td>
              <td class="px-2 py-2 min-w-36">
                <p class="text-ink font-medium">{{ specFa(r.j.title) }}</p>
                <p v-if="extra(r)" class="text-xs text-slate-400">{{ extra(r) }}</p>
              </td>
              <td class="px-2 py-2 text-slate-600">{{ paper(r.j) }}</td>
              <td class="px-2 py-2 text-left whitespace-nowrap">{{ r.j.qty ? fa(r.start) : "—" }}
                <span v-if="r.target_qty" class="block text-xs text-slate-400">هدف {{ fa(r.target_qty) }}</span></td>
              <td class="px-2 py-1 text-left whitespace-nowrap">
                <input v-if="canType(r)" v-model.number="typed[r.id]" :data-actual="r.id" type="number" min="1" inputmode="numeric"
                  class="w-20 bg-slate-100 rounded-lg px-2 py-1.5 text-left outline-none focus:ring-2 focus:ring-sky-300"
                  :aria-label="`تولید واقعی ${r.j.title}`" :disabled="saving === r.id" @keydown.enter.prevent="record(r, $event)" />
                <button v-if="canType(r) && typed[r.id]" class="mr-1 text-emerald-700 text-xs px-1 py-1" @click="record(r)">ثبت</button>
                <button v-if="!canType(r) && r.actual" class="font-bold text-ink hover:underline" title="دیدن و ویرایش ثبت‌ها" @click="emit('open', r.job)">{{ fa(r.actual) }}</button>
                <span v-else-if="!canType(r)" class="text-slate-300">—</span>
              </td>
              <td class="px-2 py-2 text-left whitespace-nowrap"><template v-if="r.j.qty && !r.j.unmeasured">{{ fa(r.remaining) }} <span class="text-xs text-slate-400">{{ r.j.unit }}</span></template><span v-else class="text-slate-300">—</span></td>
              <td class="px-2 py-2"><StatusChip v-if="r.j.qty" :status="r.j.status" :label="r.j.status_label" /></td>
              <td class="py-1 text-xs text-slate-500">
                <template v-if="options.rights.edit && r.j.status !== 'cancelled'">
                  <button v-if="r.remaining && r.j.status !== 'done'" class="act whitespace-nowrap" title="ادامه در روز بعد" aria-label="ادامه در روز بعد" @click="next(r)">روز بعد</button>
                  <button class="act" @click="editing = editing === r.id ? null : r.id">ویرایش</button>
                  <button v-if="!r.actual" class="act hover:text-red-600" @click="remove(r)">حذف</button>
                </template>
              </td>
            </tr>
            <tr v-if="editing === r.id"><td colspan="10" class="px-2 py-3 bg-slate-50">
              <RunForm :options="options" :process="process" :job="r.j" :run="r" @saved="saved" @close="editing = null" />
            </td></tr>
          </template>
        </tbody>
      </table>
    </div>

    <!-- phone: a card per run -->
    <div class="md:hidden p-3 space-y-2">
      <template v-for="g in groups" :key="g.day">
        <p v-if="g.day" class="flex items-center text-xs pt-1" :class="g.rows.length ? 'font-bold text-ink' : 'text-slate-400'">
          {{ dayLong(g.day) }}<span class="flex-1" />
          <button v-if="options.rights.edit" class="text-sky-700 px-3 py-1.5" @click="adding = adding === g.day ? '' : g.day">+ افزودن</button>
        </p>
        <RunForm v-if="g.day && adding === g.day" :options="options" :process="process" :date="g.day" :machine="last(g)?.machine"
          :shift="last(g)?.shift" @saved="saved" @close="adding = ''" />
        <article v-for="r in g.rows" :key="r.id" class="rounded-xl border border-slate-100 border-r-4 p-3 text-sm space-y-1.5" :class="tone[r.j.status]">
          <p class="flex items-center gap-2 text-xs text-slate-500">
            {{ r.machine_name }} · {{ r.shift_label }}<span class="flex-1" /><StatusChip v-if="r.j.qty" :status="r.j.status" :label="r.j.status_label" />
          </p>
          <button class="text-ink font-medium text-right" @click="emit('open', r.job)">{{ specFa(r.j.title) }}</button>
          <p class="text-xs text-slate-500">
            {{ faDigits(r.j.plan_no ? `برنامه ${r.j.plan_no}` : r.j.number) || "بدون شماره" }}<template v-if="r.j.order_number"> · سفارش {{ faDigits(r.j.order_number) }}</template>
            <template v-if="paper(r.j)"> · {{ paper(r.j) }}</template>
          </p>
          <p v-if="r.j.qty" class="text-xs">مقدار {{ fa(r.start) }} {{ r.j.unit }}<template v-if="!r.j.unmeasured"> · مانده <b>{{ fa(r.remaining) }}</b></template><template v-if="r.actual"> · واقعی <b>{{ fa(r.actual) }}</b></template></p>
          <div v-if="canType(r)" class="flex gap-2">
            <input v-model.number="typed[r.id]" type="number" min="1" inputmode="numeric" placeholder="تولید واقعی"
              class="flex-1 min-w-0 bg-slate-100 rounded-xl px-3 py-2 outline-none" />
            <button class="bg-emerald-600 text-white rounded-xl px-4 disabled:opacity-50" :disabled="!typed[r.id] || saving === r.id" @click="record(r)">ثبت</button>
          </div>
        </article>
      </template>
    </div>

    <p v-if="!rows.length" class="px-4 py-8 text-center text-sm text-slate-400">نوبتی با این فیلترها نیست.</p>
  </div>
</template>

<style scoped>
.row > td { @apply px-3 py-2.5; }
.act { @apply px-1.5 py-1 rounded-lg hover:bg-slate-100 hover:text-ink; }
</style>
