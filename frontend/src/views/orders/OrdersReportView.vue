<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { errorText, ordersApi, type Report } from "@/api/orders";
import { useOrderFilter } from "@/composables/useOrderFilter";
import { toast } from "@/composables/useUi";
import { faDigits, jalaliLabel } from "@/utils/jalali";
import OrderFilters from "@/components/orders/OrderFilters.vue";
import Skeleton from "@/components/Skeleton.vue";
import { fa, sheetLabel } from "@/components/orders/format";

/**
 * گزارش سفارش‌ها: by کارشناس, by وضعیت, what came back and why, and the
 * whole log. Every number opens its own rows on the list; the Excel holds
 * all of it, with each row's full form.
 */
const router = useRouter();
const { f, params, active, clear } = useOrderFilter(true);
const data = ref<Report | null>(null);
const error = ref("");
const busy = ref(false);
const TABS = [
  { key: "reps", label: "کارشناسان" }, { key: "stages", label: "وضعیت" },
  { key: "back", label: "برگشتی و ردشده" }, { key: "events", label: "اتفاقات" },
] as const;
const tab = ref<(typeof TABS)[number]["key"]>("reps");

/** `to`: the list filter that shows the rows behind the number. */
type Col = { key: "rows" | "rolls" | "open" | "done" | "back" | "returns" | "rejected" | "cancelled"; label: string; to?: Record<string, string>; list?: string };
const COLS: Col[] = [
  { key: "rows", label: "ردیف", to: {} },
  { key: "rolls", label: "رول" },
  { key: "open", label: "در جریان", to: {}, list: "open" },
  { key: "done", label: "تحویل شد", to: { stage: "done" } },
  { key: "back", label: "برگشتی یا ردشده", to: { stage: "back" } },
  { key: "returns", label: "دفعات برگشت" },
  { key: "rejected", label: "رد شد", to: { stage: "rejected" } },
  { key: "cancelled", label: "لغو شد", to: { stage: "cancelled" } },
];

let turn = 0;
watch(params, async (p) => {
  const mine = ++turn;
  error.value = "";
  try {
    const r = await ordersApi.report(p);
    if (mine === turn) data.value = r;
  } catch (e) {
    if (mine === turn) error.value = errorText(e);
  }
}, { immediate: true });

const log = computed(() => (tab.value === "back" ? data.value?.back : data.value?.events) ?? []);

function showRows(extra: Record<string, string>, list = "all") {
  router.push({ name: "orders-home", query: { ...params.value, ...extra, f: list } });
}

async function excel() {
  busy.value = true;
  try {
    const url = URL.createObjectURL(await ordersApi.reportExcel(params.value));
    const a = document.createElement("a");
    a.href = url;
    a.download = "گزارش سفارش‌ها.xlsx";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch {
    toast.error("خروجی اکسل ساخته نشد.");
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div class="space-y-3 max-w-6xl">
    <div class="bg-surface rounded-card shadow-soft px-4 py-3 flex flex-wrap items-center gap-x-5 gap-y-2">
      <button class="text-sm text-slate-500 hover:text-ink" @click="router.push({ name: 'orders-home', query: params })">بازگشت</button>
      <h2 class="font-bold text-ink">گزارش سفارش‌ها</h2>
      <span v-if="data" class="text-sm text-slate-500">{{ fa(data.rows) }} ردیف · {{ fa(data.rolls) }} رول</span>
      <span class="flex-1" />
      <button data-tour="or-excel" class="bg-panel text-white rounded-xl px-4 py-2 text-sm disabled:opacity-50" :disabled="busy || !data?.rows" @click="excel">{{ busy ? "در حال ساخت…" : "خروجی اکسل" }}</button>
    </div>

    <OrderFilters data-tour="or-filters" :priv="data?.sees_private" :f="f" :reps="data?.rep_names ?? []" :active="active" @clear="clear" />

    <div data-tour="or-tabs" class="flex gap-1 bg-surface rounded-xl shadow-soft p-1 w-full lg:w-fit overflow-x-auto no-scrollbar">
      <button v-for="t in TABS" :key="t.key" class="rounded-lg px-3 py-1.5 text-sm whitespace-nowrap" :class="tab === t.key ? 'bg-panel text-white' : 'text-slate-600 hover:bg-slate-100'" @click="tab = t.key">
        {{ t.label }}<span v-if="t.key === 'back' && data?.back.length" class="text-xs mr-1 opacity-70">{{ fa(data.back.length) }}</span>
      </button>
    </div>

    <p v-if="error" class="bg-red-50 text-red-600 text-sm rounded-xl px-3 py-2">{{ error }}</p>
    <Skeleton v-else-if="!data" class="h-40 rounded-card" />
    <p v-else-if="!data.rows" class="bg-surface rounded-card shadow-soft px-4 py-6 text-sm text-slate-500">با این فیلتر ردیفی نیست.</p>

    <div v-else data-tour="or-table" class="bg-surface rounded-card shadow-soft overflow-x-auto text-sm">
      <table v-if="tab === 'reps'" class="rep">
        <thead><tr><th>کارشناس</th><th v-for="c in COLS" :key="c.key">{{ c.label }}</th><th title="میانگین، از ارسال تا امضای مدیرعامل">روز تا امضا</th></tr></thead>
        <tbody>
          <tr v-for="r in data.reps" :key="r.rep">
            <td class="text-ink font-medium whitespace-nowrap">{{ r.rep }}</td>
            <td v-for="c in COLS" :key="c.key">
              <button v-if="c.to && r[c.key]" class="num" @click="showRows({ rep: r.rep, ...c.to }, c.list)">{{ fa(r[c.key]) }}</button>
              <span v-else :class="r[c.key] ? '' : 'text-slate-300'">{{ fa(r[c.key]) }}</span>
            </td>
            <td>{{ r.days_to_sign === null ? "—" : faDigits(String(r.days_to_sign).replace(".", "٫")) }}</td>
          </tr>
        </tbody>
      </table>

      <table v-else-if="tab === 'stages'" class="rep">
        <thead><tr><th>وضعیت</th><th>ردیف</th><th>رول</th></tr></thead>
        <tbody>
          <tr v-for="s in data.stages" :key="s.stage">
            <td class="text-ink">{{ s.label }}</td>
            <td><button class="num" @click="showRows({ stage: s.stage })">{{ fa(s.rows) }}</button></td>
            <td>{{ fa(s.rolls) }}</td>
          </tr>
        </tbody>
        <tbody>
          <tr><th>کانال</th><th>ردیف</th><th>رول</th></tr>
          <tr v-for="c in data.channels" :key="c.channel">
            <td class="text-ink">{{ c.label }}</td>
            <td><button class="num" @click="showRows({ channel: c.channel })">{{ fa(c.rows) }}</button></td>
            <td>{{ fa(c.rolls) }}</td>
          </tr>
        </tbody>
      </table>

      <template v-else>
        <p v-if="!log.length" class="px-4 py-6 text-slate-500">موردی نیست.</p>
        <button v-for="e in log" :key="e.id" class="log" @click="router.push({ name: 'orders-sheet', params: { id: e.sheet } })">
          <span class="text-xs text-slate-400 lg:pt-0.5">{{ jalaliLabel(e.at, true) }}</span>
          <span>
            <b class="font-medium" :class="e.action === 'rejected' ? 'text-red-600' : e.action === 'revision' ? 'text-orange-600' : 'text-ink'">{{ e.action_label }}</b>
            <span class="text-slate-500"> · {{ e.actor || "سامانه" }}{{ e.as_role ? `، ${e.as_role}` : "" }}</span>
          </span>
          <span class="text-slate-600">
            {{ sheetLabel(e.sheet_number) }} ردیف {{ fa(e.row) }} · {{ e.customer_name }}
            <span v-if="e.note" class="block text-xs text-slate-500">{{ faDigits(e.note) }}</span>
          </span>
          <span class="text-xs text-slate-400 lg:pt-0.5">{{ e.rep }} · الان: {{ e.stage_label }}</span>
        </button>
        <p v-if="tab === 'events' && data.event_count > data.events.length" class="px-4 py-3 border-t border-slate-100 text-xs text-slate-500">
          {{ fa(data.events.length) }} اتفاق آخر از {{ fa(data.event_count) }}؛ همه در خروجی اکسل هست.
        </p>
      </template>
    </div>
  </div>
</template>

<style scoped>
.rep { @apply w-full; }
.rep th { @apply text-xs text-slate-400 font-normal text-right px-4 py-2.5 bg-slate-50 whitespace-nowrap; }
.rep td { @apply px-4 py-2.5 border-t border-slate-100 text-slate-600; }
.num { @apply text-sky-700 hover:underline font-medium; }
.log { @apply w-full text-right px-4 py-2.5 border-t first:border-t-0 border-slate-100 hover:bg-slate-50 grid gap-x-4 gap-y-0.5 lg:grid-cols-[150px_minmax(0,1.3fr)_minmax(0,1.6fr)_minmax(0,1fr)]; }
</style>
