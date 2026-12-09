<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { JOB_CLASS, errorText, ordersApi, type Job, type Me, type Options } from "@/api/orders";
import { prompt, toast } from "@/composables/useUi";
import { num } from "@/utils/format";
import { WEEKDAY_NAMES, faDigits, isoToJalali, jalaliLabel, todayIso } from "@/utils/jalali";
import JalaliDateField from "@/components/JalaliDateField.vue";
import Skeleton from "@/components/Skeleton.vue";

/**
 * برنامه‌ریزی تولید.
 *
 * Every row the CEO signed with a «تولید» share arrives here as a دستور
 * تولید in the queue. The factory gives it a line and a day; the week grid
 * shows each line's load per day, so an overloaded برش ۲ is visible before
 * it happens. Output is recorded as it comes off the line (partial is
 * normal); closing the job puts the rolls in the dispatch queue.
 */
const router = useRouter();
const jobs = ref<Job[]>([]);
const opts = ref<Options | null>(null);
const me = ref<Me | null>(null);
const loading = ref(true);
const selected = ref<Job | null>(null);
const err = ref("");
const busy = ref(false);

function iso(d: Date): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}
function saturdayOf(d: Date): Date {
  const x = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  x.setDate(x.getDate() - ((x.getDay() + 1) % 7));
  return x;
}
const weekStart = ref(saturdayOf(new Date()));
const days = computed(() => Array.from({ length: 7 }, (_, i) => {
  const d = new Date(weekStart.value);
  d.setDate(d.getDate() + i);
  const j = isoToJalali(iso(d))!;
  return { iso: iso(d), label: `${WEEKDAY_NAMES[i]} ${faDigits(j.jd)}/${faDigits(j.jm)}`, today: iso(d) === todayIso() };
}));
function shiftWeek(n: number) {
  const d = new Date(weekStart.value);
  d.setDate(d.getDate() + 7 * n);
  weekStart.value = d;
}

const canPlan = computed(() => !!me.value?.is_factory);
const queue = computed(() => jobs.value.filter((j) => j.status === "queued" || (j.status !== "done" && j.status !== "cancelled" && !j.planned_date))
  .sort((a, b) => prio(b) - prio(a) || a.id - b.id));
const overdue = computed(() => jobs.value.filter((j) =>
  ["scheduled", "running"].includes(j.status) && j.planned_date && j.planned_date < days.value[0].iso));
const running = computed(() => jobs.value.filter((j) => j.status === "running"));

function prio(j: Job): number {
  return ({ critical: 2, urgent: 1 } as Record<string, number>)[j.line?.priority ?? ""] ?? 0;
}

function cell(machine: number | null, day: string): Job[] {
  return jobs.value.filter((j) => j.machine === machine && j.planned_date === day && j.status !== "cancelled")
    .sort((a, b) => a.sequence - b.sequence || a.id - b.id);
}
function load_(machine: number | null, day: string): number {
  return cell(machine, day).reduce((s, j) => s + j.qty, 0);
}
const unassignedDays = computed(() => days.value.some((d) => cell(null, d.iso).length));

async function load() {
  try {
    jobs.value = await ordersApi.jobs({ from: iso(new Date(weekStart.value.getTime() - 30 * 86400000)) });
    if (selected.value) selected.value = jobs.value.find((j) => j.id === selected.value!.id) ?? null;
  } finally {
    loading.value = false;
  }
}

// -- the selected job's panel -------------------------------------------------
const plan = reactive({ machine: null as number | null, planned_date: "", sequence: 0, note: "" });
const out = reactive({ qty: null as number | null, date: todayIso(), shift: "", note: "" });

function select(j: Job) {
  selected.value = j;
  err.value = "";
  Object.assign(plan, { machine: j.machine, planned_date: j.planned_date ?? days.value[0].iso, sequence: j.sequence, note: j.note });
  Object.assign(out, { qty: null, date: todayIso(), shift: "", note: "" });
}

async function act(action: string, body: any = {}) {
  if (!selected.value) return;
  err.value = "";
  busy.value = true;
  try {
    selected.value = await ordersApi.jobAction(selected.value.id, action, body);
    toast.success("ثبت شد");
    await load();
  } catch (e) {
    err.value = errorText(e);
  } finally {
    busy.value = false;
  }
}

async function cancelJob() {
  const note = await prompt({ title: "لغو دستور تولید", message: "دلیل:" });
  if (note) act("cancel", { note });
}

onMounted(async () => {
  [opts.value, me.value] = await Promise.all([ordersApi.options(), ordersApi.me()]);
  await load();
});
</script>

<template>
  <div class="space-y-3">
    <div v-if="loading" class="space-y-2"><Skeleton v-for="i in 4" :key="i" class="h-24 rounded-card" /></div>

    <template v-else>
      <!-- selected job -->
      <div v-if="selected" class="bg-surface rounded-card shadow-soft p-3 space-y-3 ring-1 ring-sky-200">
        <div class="flex flex-wrap items-center gap-3 text-sm">
          <span class="font-bold text-ink ltr-nums">{{ selected.number }}</span>
          <span class="rounded-full px-2 py-0.5 text-xs" :class="JOB_CLASS[selected.status]">{{ selected.status_label }}</span>
          <span class="text-ink ltr-nums">{{ selected.line?.spec }}</span>
          <span class="ltr-nums">{{ num(selected.produced) }} / {{ num(selected.qty) }} رول</span>
          <span class="text-slate-500">{{ selected.line?.customer_name }}</span>
          <span v-if="selected.line?.carton_type" class="text-slate-500 text-xs">
            {{ selected.line.carton_type }}<template v-if="selected.line.per_carton"> · {{ num(selected.line.per_carton) }} در کارتن</template>
          </span>
          <span v-if="selected.line?.print_text" class="text-violet-700 text-xs">چاپ: {{ selected.line.print_text }}</span>
          <span v-if="selected.line?.due_date" class="text-xs text-red-600">تحویل تا {{ jalaliLabel(selected.line.due_date) }}</span>
          <span class="flex-1" />
          <button class="text-xs text-sky-600" @click="router.push({ name: 'orders-sheet', params: { id: selected.line!.sheet } })">برگه سفارش</button>
          <button class="text-slate-400 hover:text-ink text-xl leading-none" @click="selected = null">×</button>
        </div>

        <div v-if="canPlan && ['queued', 'scheduled', 'running'].includes(selected.status)" class="grid md:grid-cols-2 gap-3">
          <div class="flex flex-wrap items-end gap-2 text-xs text-slate-500">
            <label class="space-y-1"><span class="block">خط تولید</span>
              <select v-model="plan.machine" class="fld w-28">
                <option :value="null">—</option>
                <option v-for="m in opts?.machines" :key="m.id" :value="m.id">{{ m.name }}</option>
              </select>
            </label>
            <label class="space-y-1 w-40"><span class="block">روز</span><JalaliDateField v-model="plan.planned_date" /></label>
            <label class="space-y-1"><span class="block">نوبت</span><input v-model.number="plan.sequence" type="number" class="fld w-16 ltr-nums" /></label>
            <button class="bg-sky-600 text-white rounded-xl px-3 py-1.5 text-sm" :disabled="busy" @click="act('schedule', { ...plan })">ثبت برنامه</button>
            <button v-if="selected.status !== 'running'" class="bg-slate-100 rounded-xl px-3 py-1.5 text-sm text-ink" :disabled="busy" @click="act('start')">شروع تولید</button>
          </div>
          <div class="flex flex-wrap items-end gap-2 text-xs text-slate-500">
            <label class="space-y-1"><span class="block">تولید شد (رول)</span><input v-model.number="out.qty" type="number" class="fld w-24 ltr-nums" /></label>
            <label class="space-y-1 w-36"><span class="block">تاریخ</span><JalaliDateField v-model="out.date" :clearable="false" /></label>
            <label class="space-y-1"><span class="block">شیفت</span>
              <select v-model="out.shift" class="fld w-20"><option value="">—</option><option>صبح</option><option>عصر</option><option>شب</option></select>
            </label>
            <button class="bg-violet-600 text-white rounded-xl px-3 py-1.5 text-sm" :disabled="busy" @click="act('output', { ...out })">ثبت تولید</button>
            <button v-if="selected.produced" class="bg-emerald-600 text-white rounded-xl px-3 py-1.5 text-sm" :disabled="busy" @click="act('finish')">پایان و آماده ارسال</button>
            <button class="text-red-500 px-2 py-1.5 text-sm" @click="cancelJob">لغو</button>
          </div>
        </div>
        <p v-if="err" class="text-xs text-red-600">{{ err }}</p>
        <div v-if="selected.outputs.length" class="flex flex-wrap gap-2 text-[11px] text-slate-500">
          <span v-for="o in selected.outputs" :key="o.id" class="bg-slate-50 rounded px-2 py-0.5 ltr-nums">
            {{ jalaliLabel(o.date) }}{{ o.shift ? ` · ${o.shift}` : "" }}: {{ num(o.qty) }} رول · {{ o.by }}
          </span>
        </div>
      </div>

      <div class="grid lg:grid-cols-[280px_1fr] gap-3 items-start">
        <!-- queue -->
        <div class="bg-surface rounded-card shadow-soft p-3 space-y-2">
          <h3 class="text-sm font-bold text-ink">در صف برنامه‌ریزی <span class="text-slate-400 font-normal ltr-nums">{{ num(queue.length) }}</span></h3>
          <p v-if="!queue.length" class="text-xs text-slate-400">دستوری منتظر نیست.</p>
          <button
            v-for="j in queue" :key="j.id"
            class="w-full text-right rounded-xl border p-2 text-xs space-y-0.5 hover:bg-slate-50"
            :class="selected?.id === j.id ? 'border-sky-400' : 'border-slate-100'" @click="select(j)"
          >
            <p class="flex items-center gap-2">
              <span class="ltr-nums text-slate-500">{{ j.number }}</span>
              <span v-if="j.line?.priority !== 'normal'" class="bg-red-50 text-red-600 rounded px-1">{{ j.line?.priority_label }}</span>
              <span class="flex-1" />
              <span class="font-bold text-ink ltr-nums">{{ num(j.qty) }}</span>
            </p>
            <p class="text-ink ltr-nums">{{ j.line?.spec }}</p>
            <p class="text-slate-400">{{ j.line?.customer_name }}<template v-if="j.line?.due_date"> · تا {{ jalaliLabel(j.line.due_date) }}</template></p>
          </button>
          <template v-if="overdue.length">
            <h3 class="text-sm font-bold text-red-600 pt-2">از روز برنامه گذشته</h3>
            <button v-for="j in overdue" :key="j.id" class="w-full text-right rounded-xl border border-red-100 p-2 text-xs hover:bg-red-50" @click="select(j)">
              <span class="ltr-nums">{{ j.number }}</span> · {{ j.machine_name }} · {{ jalaliLabel(j.planned_date!) }}
              <span class="ltr-nums"> · {{ num(j.produced) }}/{{ num(j.qty) }}</span>
            </button>
          </template>
        </div>

        <!-- week grid -->
        <div class="bg-surface rounded-card shadow-soft overflow-hidden">
          <div class="p-3 flex items-center gap-2 text-sm">
            <button class="bg-slate-100 rounded-lg px-2 py-1" @click="shiftWeek(-1)">هفته قبل</button>
            <button class="bg-slate-100 rounded-lg px-2 py-1" @click="weekStart = saturdayOf(new Date())">این هفته</button>
            <button class="bg-slate-100 rounded-lg px-2 py-1" @click="shiftWeek(1)">هفته بعد</button>
            <span class="text-slate-500">{{ jalaliLabel(days[0].iso) }} تا {{ jalaliLabel(days[6].iso) }}</span>
            <span class="flex-1" />
            <span v-if="running.length" class="text-xs text-violet-700">{{ num(running.length) }} دستور در حال تولید</span>
          </div>
          <div class="overflow-x-auto">
            <table class="w-full text-xs min-w-[900px] table-fixed">
              <thead>
                <tr class="bg-slate-50 text-slate-500">
                  <th class="w-20 px-2 py-2 text-right font-medium">خط</th>
                  <th v-for="d in days" :key="d.iso" class="px-2 py-2 text-right font-medium" :class="d.today ? 'text-sky-700' : ''">{{ d.label }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="m in [...(opts?.machines ?? []), ...(unassignedDays ? [{ id: null, name: 'بدون خط' }] : [])]" :key="String(m.id)" class="border-t border-slate-100 align-top">
                  <td class="px-2 py-2 font-medium text-ink">{{ m.name }}</td>
                  <td v-for="d in days" :key="d.iso" class="px-1 py-1" :class="d.today ? 'bg-sky-50/40' : ''">
                    <button
                      v-for="j in cell(m.id as any, d.iso)" :key="j.id"
                      class="w-full text-right rounded-lg px-1.5 py-1 mb-1 leading-tight"
                      :class="[JOB_CLASS[j.status], selected?.id === j.id ? 'ring-2 ring-sky-400' : '']" @click="select(j)"
                    >
                      <span class="block ltr-nums font-medium">{{ j.line?.spec }}</span>
                      <span class="block ltr-nums">{{ num(j.produced) }}/{{ num(j.qty) }} · {{ j.line?.customer_name }}</span>
                    </button>
                    <p v-if="load_(m.id as any, d.iso)" class="text-[10px] text-slate-400 ltr-nums px-1">جمع {{ num(load_(m.id as any, d.iso)) }}</p>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.fld { @apply bg-slate-100 rounded-lg px-2 py-1.5 text-sm text-ink outline-none focus:ring-2 focus:ring-slate-300; }
</style>
