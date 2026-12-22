<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { errorText, ordersApi, type Me } from "@/api/orders";
import { machinesOf, planApi, type Grid, type PlanOptions, type Process, type Queue, type QueueLine } from "@/api/plan";
import { toast } from "@/composables/useUi";
import { fa } from "@/components/orders/format";
import { todayIso } from "@/utils/jalali";
import Skeleton from "@/components/Skeleton.vue";
import JobDrawer from "@/components/orders/plan/JobDrawer.vue";
import JobForm from "@/components/orders/plan/JobForm.vue";
import PlanBoard, { type Row } from "@/components/orders/plan/PlanBoard.vue";
import PlanDashboard from "@/components/orders/plan/PlanDashboard.vue";
import PlanGrid from "@/components/orders/plan/PlanGrid.vue";
import PlanQueue from "@/components/orders/plan/PlanQueue.vue";
import PlanSettings from "@/components/orders/plan/PlanSettings.vue";
import { addDays, monthOf, saturdayOf, spanLabel } from "@/components/orders/plan/dates";

/**
 * برنامه تولید: what waits to be planned beside what is planned. برش and چاپ
 * are the same page over two processes — rolls in one, metres in the other.
 */
const route = useRoute();
const router = useRouter();
const process = ref<Process>(route.query.process === "print" ? "print" : "slitting");
const tab = ref<"plan" | "dashboard" | "settings">("plan");
const me = ref<Me | null>(null);
const isFactory = computed(() => !!me.value?.is_factory);
const options = ref<PlanOptions | null>(null);
const queue = ref<Queue | null>(null);
const grid = ref<Grid | null>(null);
const opened = ref<{ id: number; planning: boolean; run?: number } | null>(null);
const creating = ref<{ line: QueueLine | null } | null>(null);

const f = reactive({ machine: "", shift: "", status: "", q: "" });
const span = ref<"week" | "month">("week");
const day = ref(todayIso());
const range = computed<[string, string]>(() => {
  if (span.value === "month") return monthOf(day.value);
  const sat = saturdayOf(day.value);
  return [sat, addDays(sat, 6)];
});
const move = (n: number) => { day.value = addDays(range.value[n < 0 ? 0 : 1], n); };
const view = ref<"board" | "list">("board");
/** Found rows can be months apart, so a search always reads as a list. */
const asList = computed(() => view.value === "list" || !!f.q.trim());
const machines = computed(() => machinesOf(options.value, process.value));
const filtered = computed(() => !!(f.machine || f.shift || f.status || f.q.trim()));
const STATUSES = [
  { value: "scheduled", label: "برنامه‌ریزی شده", dot: "bg-blue-400" }, { value: "running", label: "در حال تولید", dot: "bg-yellow-400" },
  { value: "done", label: "تولید شد", dot: "bg-green-500" }, { value: "cancelled", label: "لغو شده", dot: "bg-slate-300" },
];
const rows = computed<Row[]>(() => (grid.value?.runs ?? []).map((r) => ({ ...r, j: grid.value!.jobs[r.job] })).filter((r) => r.j));
const shown = computed(() => f.status ? rows.value.filter((r) => r.j.status === f.status && r.j.qty) : rows.value);
/** The colours' key and the status filter in one. Remarks without a quantity are not counted. */
const tallies = computed(() => STATUSES
  .map((s) => ({ ...s, n: rows.value.filter((r) => r.j.status === s.value && r.j.qty).length }))
  .filter((s) => s.n || s.value === f.status));

// The waiting orders: shown while there are some, unless closed by hand.
const asked = ref<boolean | null>(null);
const waiting = computed(() => queue.value ? queue.value.new.length + queue.value.orders.length + queue.value.short.length : 0);
const side = computed(() => asked.value ?? waiting.value > 0);

let turn = 0;
async function load() {
  const mine = ++turn;
  const params: Record<string, string> = { process: process.value };
  // Looking for a number means wherever it is, not only this week.
  if (f.q.trim()) params.q = f.q.trim();
  else [params.from, params.to] = range.value;
  if (f.machine) params.machines = f.machine;
  if (f.shift) params.shift = f.shift;
  try {
    const [g, q] = await Promise.all([planApi.runs(params), planApi.queue(process.value)]);
    if (mine === turn) [grid.value, queue.value] = [g, q];
  } catch (e) {
    if (mine === turn) toast.error(errorText(e));
  }
}
async function loadOptions() {
  try {
    const [o, m] = await Promise.all([planApi.options(), ordersApi.me().catch(() => null)]);
    options.value = o;
    me.value = m;
  } catch (e) { toast.error(errorText(e)); }
}
let wait = 0;
watch(() => f.q, () => { clearTimeout(wait); wait = window.setTimeout(load, 300); });
watch(() => [...range.value, f.machine, f.shift].join(), load);
watch(process, (p) => {
  grid.value = queue.value = null;
  opened.value = null;
  router.replace({ query: p === "print" ? { process: p } : {} });
  if (f.machine) f.machine = "";
  else load();
});
onMounted(() => {
  loadOptions();
  load();
  // Opened from an order's row: that job, ready to be recorded.
  const job = Number(route.query.job);
  if (job) opened.value = { id: job, planning: route.query.plan === "1" };
});

const printPlan = () => window.open(router.resolve({
  name: "orders-plan-print",
  query: { process: process.value, from: range.value[0], to: range.value[1], machines: f.machine || undefined, shift: f.shift || undefined },
}).href, "_blank");
const TABS = computed(() => [
  { key: "plan" as const, label: "برنامه" }, { key: "dashboard" as const, label: "داشبورد" },
  ...(options.value?.rights.manage ? [{ key: "settings" as const, label: "تنظیمات" }] : []),
]);
const PROCESSES = [{ key: "slitting", label: "برش" }, { key: "print", label: "چاپ" }] as const;
</script>

<template>
  <div class="space-y-3">
    <div class="flex flex-wrap items-center gap-3 text-sm">
      <div data-tour="pp-process" class="flex bg-slate-100 rounded-xl p-1" role="group" aria-label="فرایند">
        <button
          v-for="p in PROCESSES" :key="p.key" class="px-4 py-1.5 rounded-lg" :aria-pressed="process === p.key"
          :class="process === p.key ? 'bg-surface text-ink font-bold shadow-soft' : 'text-slate-500'" @click="process = p.key"
        >{{ p.label }}</button>
      </div>
      <div data-tour="pp-tabs" class="flex gap-1">
        <button
          v-for="t in TABS" :key="t.key" class="px-3 py-1.5 rounded-xl"
          :class="tab === t.key ? 'bg-panel text-white' : 'text-slate-500 hover:text-ink'" @click="tab = t.key"
        >{{ t.label }}</button>
      </div>
      <span class="flex-1" />
      <template v-if="tab === 'plan'">
        <button v-if="options?.rights.manage" data-tour="pp-free" class="text-sky-700 px-2 py-1.5" @click="creating = { line: null }">برنامه‌ی بدون سفارش</button>
        <button data-tour="pp-print" class="bg-slate-100 text-ink rounded-xl px-4 py-1.5" @click="printPlan">نسخه‌ی کاغذی</button>
      </template>
    </div>

    <PlanDashboard v-if="tab === 'dashboard'" :process="process" />
    <PlanSettings v-else-if="tab === 'settings' && options" :options="options" @changed="loadOptions" />

    <template v-else>
      <div class="flex flex-wrap items-center gap-2 text-sm">
        <template v-if="!f.q.trim()">
          <div data-tour="pp-range" class="flex items-center bg-surface rounded-xl shadow-soft">
            <button class="px-3 py-2 text-lg leading-none text-slate-500 hover:text-ink" :aria-label="span === 'week' ? 'هفته قبل' : 'ماه قبل'" @click="move(-1)">›</button>
            <h2 class="min-w-40 text-center font-bold text-ink">{{ spanLabel(range[0], range[1]) }}</h2>
            <button class="px-3 py-2 text-lg leading-none text-slate-500 hover:text-ink" :aria-label="span === 'week' ? 'هفته بعد' : 'ماه بعد'" @click="move(1)">‹</button>
          </div>
          <button class="text-sky-700 px-2 py-2" @click="day = todayIso()">امروز</button>
          <div class="seg" role="group" aria-label="بازه">
            <button :aria-pressed="span === 'week'" @click="span = 'week'">هفته</button>
            <button :aria-pressed="span === 'month'" @click="span = 'month'">ماه</button>
          </div>
          <div class="max-md:hidden"><div data-tour="pp-view" class="seg" role="group" aria-label="نما">
            <button :aria-pressed="view === 'board'" @click="view = 'board'">جدول</button>
            <button :aria-pressed="view === 'list'" @click="view = 'list'">فهرست</button>
          </div></div>
        </template>
        <span class="flex-1" />
        <input v-model="f.q" data-tour="pp-search" type="search" class="fld w-full sm:w-52" placeholder="شماره، اندازه یا مشتری" aria-label="جست‌وجو" />
        <select v-model="f.machine" class="fld" aria-label="دستگاه">
          <option value="">همه‌ی دستگاه‌ها</option>
          <option v-for="m in machines" :key="m.id" :value="String(m.id)">{{ m.name }}</option>
        </select>
        <select v-model="f.shift" class="fld" aria-label="شیفت">
          <option value="">روز و شب</option>
          <option v-for="s in options?.shifts" :key="s.value" :value="s.value">{{ s.label }}</option>
        </select>
      </div>

      <div v-if="!grid || !queue || !options" class="space-y-2"><Skeleton v-for="i in 5" :key="i" class="h-14 rounded-card" /></div>
      <template v-else>
        <div v-if="isFactory" data-tour="pp-cards" class="space-y-1.5">
          <div v-if="filtered" class="flex items-center justify-end text-xs">
            <button type="button" class="inline-flex items-center gap-1 rounded-full bg-slate-200/80 hover:bg-slate-300/80 text-ink px-2.5 py-0.5 font-medium"
              @click="Object.assign(f, { machine: '', shift: '', status: '', q: '' })">
              <span>حذف فیلتر</span>
              <span aria-hidden="true" class="text-sm leading-none">×</span>
            </button>
          </div>
          <div class="grid grid-cols-2 lg:grid-cols-4 gap-2.5">
            <button
              type="button"
              class="text-right rounded-2xl border-2 px-4 py-2.5 transition-all shadow-soft bg-violet-50 border-violet-300 hover:border-violet-500"
              :class="side ? 'ring-2 ring-violet-500' : ''"
              @click="asked = !side"
            >
              <div class="flex items-center justify-between">
                <span class="text-xs font-bold text-violet-900">منتظر برنامه‌ریزی</span>
                <span class="w-2.5 h-2.5 rounded-full bg-violet-500" :class="waiting ? 'animate-pulse' : ''" />
              </div>
              <p class="text-xl font-extrabold text-violet-900 mt-1 tabular-nums">
                {{ fa(waiting) }}
                <span v-if="queue.rest.length" class="text-xs font-medium text-amber-700 mr-1">· {{ fa(queue.rest.length) }} مانده‌دار</span>
              </p>
            </button>

            <button
              type="button"
              class="text-right rounded-2xl border-2 px-4 py-2.5 transition-all shadow-soft bg-sky-50 border-sky-300 hover:border-sky-500"
              :class="f.status === 'scheduled' ? 'ring-2 ring-sky-500' : ''"
              @click="f.status = f.status === 'scheduled' ? '' : 'scheduled'"
            >
              <div class="flex items-center justify-between">
                <span class="text-xs font-bold text-sky-800">برنامه‌ریزی شده</span>
                <span v-if="f.status === 'scheduled'" class="w-5 h-5 rounded-full bg-sky-600 text-white text-xs flex items-center justify-center leading-none" aria-label="حذف فیلتر">×</span>
                <span v-else class="w-2.5 h-2.5 rounded-full bg-sky-500" />
              </div>
              <p class="text-xl font-extrabold text-sky-900 mt-1 tabular-nums">{{ fa(rows.filter((r) => r.j.status === 'scheduled' && r.j.qty).length) }}</p>
            </button>

            <button
              type="button"
              class="text-right rounded-2xl border-2 px-4 py-2.5 transition-all shadow-soft bg-amber-50 border-amber-300 hover:border-amber-500"
              :class="f.status === 'running' ? 'ring-2 ring-amber-500' : ''"
              @click="f.status = f.status === 'running' ? '' : 'running'"
            >
              <div class="flex items-center justify-between">
                <span class="text-xs font-bold text-amber-900">در حال تولید</span>
                <span v-if="f.status === 'running'" class="w-5 h-5 rounded-full bg-amber-600 text-white text-xs flex items-center justify-center leading-none" aria-label="حذف فیلتر">×</span>
                <span v-else class="w-2.5 h-2.5 rounded-full bg-amber-500" />
              </div>
              <p class="text-xl font-extrabold text-amber-900 mt-1 tabular-nums">{{ fa(rows.filter((r) => r.j.status === 'running' && r.j.qty).length) }}</p>
            </button>

            <button
              type="button"
              class="text-right rounded-2xl border-2 px-4 py-2.5 transition-all shadow-soft bg-emerald-50 border-emerald-300 hover:border-emerald-500"
              :class="f.status === 'done' ? 'ring-2 ring-emerald-500' : ''"
              @click="f.status = f.status === 'done' ? '' : 'done'"
            >
              <div class="flex items-center justify-between">
                <span class="text-xs font-bold text-emerald-800">تولید شد ✓</span>
                <span v-if="f.status === 'done'" class="w-5 h-5 rounded-full bg-emerald-600 text-white text-xs flex items-center justify-center leading-none" aria-label="حذف فیلتر">×</span>
                <span v-else class="w-2.5 h-2.5 rounded-full bg-emerald-500" />
              </div>
              <p class="text-xl font-extrabold text-emerald-900 mt-1 tabular-nums">{{ fa(rows.filter((r) => r.j.status === 'done' && r.j.qty).length) }}</p>
            </button>
          </div>
        </div>
        <div v-else data-tour="pp-tallies" class="flex flex-wrap items-center gap-1 text-xs text-slate-600">
          <button
            v-for="s in tallies" :key="s.value" class="flex items-center gap-1.5 rounded-full px-3 py-1.5 hover:bg-surface"
            :class="f.status === s.value ? 'bg-surface shadow-soft text-ink font-bold' : ''" :aria-pressed="f.status === s.value"
            @click="f.status = f.status === s.value ? '' : s.value"
          ><span class="w-2.5 h-2.5 rounded-full" :class="s.dot" />{{ s.label }} <b>{{ fa(s.n) }}</b></button>
          <button v-if="filtered" class="text-sky-700 px-2 py-1.5" @click="Object.assign(f, { machine: '', shift: '', status: '', q: '' })">پاک کردن فیلترها</button>
          <span class="flex-1" />
          <button class="rounded-full px-3 py-1.5 hover:bg-surface" :class="side ? 'bg-surface shadow-soft text-ink' : ''" :aria-pressed="side" @click="asked = !side">
            منتظر برنامه‌ریزی <b>{{ fa(waiting) }}</b><template v-if="queue.rest.length"> · مانده‌دار <b>{{ fa(queue.rest.length) }}</b></template>
          </button>
        </div>
        <div class="grid gap-3 items-start" :class="side ? 'xl:grid-cols-[260px_minmax(0,1fr)]' : ''">
          <PlanQueue
            v-if="side" data-tour="pp-queue" :queue="queue" :process="process" :rights="options.rights" :factory="isFactory"
            @open="(id) => (opened = { id, planning: false })" @plan="(id) => (opened = { id, planning: true })"
            @print-job="(line) => (creating = { line })" @order="(id) => router.push({ name: 'orders-sheet', params: { id } })"
          />
          <div class="min-w-0">
            <PlanBoard
              v-if="!asList" data-tour="pp-board" class="max-md:hidden" :rows="shown" :options="options" :process="process" :from="range[0]" :to="range[1]"
              :machine="f.machine" :shift="f.shift" :factory="isFactory" @open="(id, run) => (opened = { id, run, planning: false })" @changed="load"
            />
            <PlanGrid
              data-tour="pp-list"
              :class="asList ? '' : 'md:hidden'" :runs="shown" :capped="grid.capped" :options="options" :process="process"
              :from="range[0]" :to="range[1]" :plain="filtered" :factory="isFactory" @open="(id) => (opened = { id, planning: false })" @changed="load"
            />
          </div>
        </div>
      </template>
    </template>

    <JobDrawer
      v-if="opened && options" :id="opened.id" :key="opened.id" :planning="opened.planning" :run="opened.run" :options="options"
      @changed="load" @close="opened = null"
    />
    <JobForm
      v-if="creating && options" :options="options" :process="process" :line="creating.line"
      @saved="(j) => { creating = null; opened = { id: j.id, planning: true }; load(); }" @close="creating = null"
    />
  </div>
</template>

<style scoped>
.seg { @apply flex bg-slate-100 rounded-xl p-1; }
.seg button { @apply px-3 py-1 rounded-lg text-slate-500; }
.seg button[aria-pressed="true"] { @apply bg-surface text-ink font-bold shadow-soft; }
.fld { @apply bg-surface rounded-xl px-3 py-2 text-sm text-ink outline-none focus:ring-2 focus:ring-slate-300; }
</style>
