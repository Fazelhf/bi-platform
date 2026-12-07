<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { drillInto, type DrillResult, type WidgetConfig } from "@/api/dashboards";
import { MONTH_NAMES, toGregorian } from "@/utils/jalali";
import { byUnit } from "./format";
import ArpaPersonPanel from "@/components/sales/ArpaPersonPanel.vue";
import { useAuthStore } from "@/stores/auth";

/**
 * The rows behind one bar.
 *
 * A drawer rather than a page: the question «این عدد از کجا آمده؟» is asked
 * *while* reading the board, and answering it by navigating away means coming
 * back to a page that has re-fetched and re-laid-out itself. It also re-runs
 * the widget's own spec on the server, so the rows here always add up to the
 * bar that was clicked.
 *
 * Read by managers, not by whoever keyed the data in, so it is a summary
 * first and a table second: totals on top, what every row shares (the
 * salesperson, the channel, «تاییدشده») said once instead of in every row,
 * columns that are zero throughout left out, a zero said as «بدون فروش»,
 * and period codes («1405.09.1.02») written as the day they are.
 */
const props = defineProps<{
  config: WidgetConfig;
  dataKey: string;
  label: string;
  title: string;
  period: number | null;
}>();

const emit = defineEmits<{ (e: "close"): void }>();

/**
 * A salesperson's bar on a sales chart: the same person آرپا's invoices name
 * as «بازاریاب», so the drawer can also show who they sold to and whether
 * each day entered matches the invoices (ArpaPersonPanel). That view opens
 * first; the entered rows stay one tab away.
 */
// The bar's key is the person's name (the board groups by label); the
// server resolves it, refusing a name two people share.
// Under test, so only for accounts it was opened for in «دسترسی‌ها» — an
// explicit true, not hasModule's «no setting = open».
const auth = useAuthStore();
const arpaEmployee = computed(() => {
  if (auth.me?.modules?.arpa_check !== true) return null;
  const c = props.config;
  if (c.dataset !== "sales" || c.dimension !== "employee") return null;
  return String(props.dataKey ?? "").trim() || null;
});
const arpaChannel = computed(() => {
  const f = (props.config.filters ?? []).find((x) => x.dim === "channel" && x.op === "eq");
  return typeof f?.value === "string" ? f.value : "team";
});
const pane = ref<"arpa" | "rows">(arpaEmployee.value ? "arpa" : "rows");
watch(arpaEmployee, (id) => { pane.value = id ? "arpa" : "rows"; });

const result = ref<DrillResult | null>(null);
const loading = ref(true);
const error = ref("");

watch(
  () => [props.dataKey, props.config, props.period],
  async () => {
    loading.value = true;
    error.value = "";
    try {
      result.value = await drillInto(props.config, props.dataKey, props.period);
    } catch (e: any) {
      result.value = null;
      error.value = e?.response?.data?.detail || "جزئیات خوانده نشد.";
    } finally {
      loading.value = false;
    }
  },
  { immediate: true, deep: true },
);

type Col = DrillResult["columns"][number];
const fa = (n: number) => n.toLocaleString("fa-IR");
const WEEKDAYS = ["یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه"];

/** «1405.09.1.02» → «یکشنبه ۲ آذر»; «1405.09.2» → «هفته‌ی ۲ آذر»; «1405.09» → «آذر ۱۴۰۵». */
function periodLabel(v: unknown): string | null {
  const m = /^(\d{4})\.(\d{1,2})(?:\.(\d))?(?:\.(\d{1,2}))?$/.exec(String(v ?? "").trim());
  if (!m) return null;
  const [jy, jm] = [Number(m[1]), Number(m[2])];
  const month = MONTH_NAMES[jm - 1];
  if (!month) return null;
  if (m[4]) {
    const jd = Number(m[4]);
    const day = WEEKDAYS[toGregorian({ jy, jm, jd }).getDay()];
    return `${day} ${fa(jd)} ${month}`;
  }
  if (m[3]) return `هفته‌ی ${fa(Number(m[3]))} ${month}`;
  return `${month} ${fa(jy)}`;
}

const num = (v: unknown) => (typeof v === "number" ? v : Number(v) || 0);

const view = computed(() => {
  const r = result.value;
  if (!r || !r.rows.length) return null;
  const textCols = r.columns.filter((c) => !c.unit);
  const numCols = r.columns.filter((c) => c.unit);
  // Same value on every row: said once, in the header.
  const shared: { label: string; value: string }[] = [];
  const varying: Col[] = [];
  for (const c of textCols) {
    const values = new Set(r.rows.map((row) => String(row[c.key] ?? "")));
    if (r.rows.length > 1 && values.size === 1) {
      const v = [...values][0];
      if (v) shared.push({ label: c.label, value: periodLabel(v) ?? v });
    } else varying.push(c);
  }
  const live = numCols.filter((c) => r.rows.some((row) => num(row[c.key]) !== 0));
  const hidden = numCols.filter((c) => !live.includes(c)).map((c) => c.label);
  // The figure the bar was about: the first column that has numbers.
  const main = live[0] ?? null;
  // Four cards at most: past that the summary is a second table.
  const totals = live.slice(0, 4).map((c) => ({ col: c, sum: r.rows.reduce((s, row) => s + num(row[c.key]), 0) }));
  const withMain = main ? r.rows.filter((row) => num(row[main.key]) !== 0).length : 0;
  const max = main ? Math.max(...r.rows.map((row) => Math.abs(num(row[main.key]))), 1) : 1;
  const isPeriod = (c: Col) => r.rows.some((row) => periodLabel(row[c.key]) !== null);
  return { shared, varying, live, hidden, main, totals, withMain, max, isPeriod };
});

/** «فروش ریالی» → «فروش»: what a zero in it means, in words. */
const zeroWord = computed(() => {
  const l = view.value?.main?.label ?? "";
  if (l.includes("فروش")) return "بدون فروش";
  if (l.includes("وصول") || l.includes("دریافت")) return "بدون وصول";
  if (l.includes("تولید")) return "بدون تولید";
  return "ثبت نشده";
});

function text(row: Record<string, unknown>, c: Col): string {
  const v = row[c.key];
  if (v === null || v === "" || v === undefined) return "—";
  return periodLabel(v) ?? String(v);
}

function money(v: unknown, unit: string): string {
  return byUnit(num(v), unit);
}

const rowNoun = computed(() =>
  view.value?.varying.some((c) => view.value!.isPeriod(c)) ? "روز" : "ردیف",
);
</script>

<template>
  <Teleport to="body">
    <div class="fixed inset-0 z-[72] flex" dir="rtl">
      <div class="flex-1 bg-black/40" @click="emit('close')"></div>

      <aside class="w-full max-w-3xl bg-surface shadow-pop flex flex-col h-full">
        <header class="px-5 pt-4 pb-3 border-b border-slate-100 shrink-0">
          <div class="flex items-start justify-between gap-3">
            <div class="min-w-0">
              <p class="text-xs text-slate-400">جزئیات {{ title }}</p>
              <h2 class="text-lg font-bold text-ink truncate mt-0.5">{{ label }}</h2>
            </div>
            <button class="text-slate-400 hover:text-ink text-2xl leading-none px-1" aria-label="بستن"
                    @click="emit('close')">×</button>
          </div>
          <div v-if="arpaEmployee && period" class="flex gap-1 mt-3">
            <button class="px-3 py-1.5 rounded-xl text-xs"
                    :class="pane === 'arpa' ? 'bg-panel text-white' : 'bg-surface border border-slate-200 hover:bg-slate-50'"
                    @click="pane = 'arpa'">مشتری‌ها و تطبیق با آرپا</button>
            <button class="px-3 py-1.5 rounded-xl text-xs"
                    :class="pane === 'rows' ? 'bg-panel text-white' : 'bg-surface border border-slate-200 hover:bg-slate-50'"
                    @click="pane = 'rows'">ردیف‌های ثبت‌شده</button>
          </div>
          <div v-if="pane === 'rows' && view?.shared.length" class="flex flex-wrap gap-1.5 mt-2.5">
            <span v-for="s in view.shared" :key="s.label"
                  class="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px]">
              <span class="text-slate-400">{{ s.label }}:</span>
              <span class="text-slate-700 font-medium">{{ s.value }}</span>
            </span>
          </div>
        </header>

        <div class="flex-1 overflow-auto">
          <ArpaPersonPanel
            v-if="pane === 'arpa' && arpaEmployee && period"
            :employee="arpaEmployee" :period="period" :channel="arpaChannel"
          />
          <div v-else-if="loading" class="p-5 space-y-2">
            <div class="grid grid-cols-3 gap-3 mb-4">
              <div v-for="i in 3" :key="i" class="h-16 bg-slate-100 rounded-xl animate-pulse"></div>
            </div>
            <div v-for="i in 6" :key="i" class="h-8 bg-slate-100 rounded animate-pulse"></div>
          </div>

          <p v-else-if="error" class="p-6 text-sm text-red-500">{{ error }}</p>

          <p v-else-if="!view" class="p-6 text-sm text-slate-400">
            ردیفی پشت این عدد ثبت نشده است.
          </p>

          <template v-else>
            <!-- What it adds up to -->
            <section class="px-5 pt-4 grid gap-3" :class="view.totals.length + 1 >= 3 ? 'grid-cols-2 sm:grid-cols-3' : 'grid-cols-2'">
              <div v-for="(t, k) in view.totals" :key="t.col.key"
                   class="rounded-xl border px-3.5 py-2.5"
                   :class="k === 0 ? 'border-brand-200 bg-brand-50/60' : 'border-slate-100 bg-slate-50/60'">
                <p class="text-[11px] text-slate-500">جمع {{ t.col.label }}</p>
                <p class="text-base font-bold mt-0.5" :class="k === 0 ? 'text-brand-700' : 'text-ink'">
                  {{ money(t.sum, t.col.unit) }}
                </p>
              </div>
              <div v-if="view.main" class="rounded-xl border border-slate-100 bg-slate-50/60 px-3.5 py-2.5">
                <p class="text-[11px] text-slate-500">{{ rowNoun }}های دارای {{ view.main.label }}</p>
                <p class="text-base font-bold text-ink mt-0.5">
                  {{ fa(view.withMain) }} <span class="text-xs font-normal text-slate-400">از {{ fa(result!.rows.length) }} {{ rowNoun }}</span>
                </p>
              </div>
            </section>

            <!-- Row by row -->
            <table class="w-full text-sm mt-4">
              <thead class="sticky top-0 bg-surface shadow-[0_1px_0_rgba(0,0,0,0.06)] z-10">
                <tr class="text-[11px] text-slate-400">
                  <th v-for="c in view.varying" :key="c.key" class="text-right font-medium px-5 py-2 whitespace-nowrap">
                    {{ view.isPeriod(c) ? "تاریخ" : c.label }}
                  </th>
                  <th v-for="c in view.live" :key="c.key" class="text-right font-medium px-3 py-2 whitespace-nowrap">
                    {{ c.label }}
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(row, i) in result!.rows" :key="i"
                    class="border-t border-slate-100 hover:bg-slate-50/60 transition-colors">
                  <td v-for="c in view.varying" :key="c.key"
                      class="px-5 py-2.5 whitespace-nowrap text-slate-700 font-medium max-w-[220px] truncate"
                      :title="text(row, c)">{{ text(row, c) }}</td>
                  <td v-for="(c, k) in view.live" :key="c.key" class="px-3 py-2.5 whitespace-nowrap">
                    <template v-if="num(row[c.key]) === 0">
                      <span v-if="c === view.main"
                            class="inline-block rounded-full bg-slate-100 text-slate-400 text-[11px] px-2 py-0.5">
                        {{ zeroWord }}
                      </span>
                      <span v-else class="text-slate-300">—</span>
                    </template>
                    <div v-else-if="k === 0" class="flex items-center gap-2 min-w-[150px]">
                      <span class="font-semibold text-ink">{{ money(row[c.key], c.unit) }}</span>
                      <span class="flex-1 h-1.5 rounded-full bg-slate-100 overflow-hidden">
                        <span class="block h-full rounded-full bg-brand-500"
                              :style="{ width: (Math.abs(num(row[c.key])) / view.max) * 100 + '%' }"></span>
                      </span>
                    </div>
                    <span v-else class="text-slate-700">{{ money(row[c.key], c.unit) }}</span>
                  </td>
                </tr>
              </tbody>
            </table>
          </template>
        </div>

        <footer v-if="pane === 'rows' && result && view" class="px-5 py-2.5 border-t border-slate-100 text-[11px] text-slate-400 shrink-0 leading-5">
          {{ fa(result.rows.length) }} {{ rowNoun }}<span v-if="result.total > result.rows.length"> از {{ fa(result.total) }}</span>
          <span v-if="view.hidden.length"> · {{ view.hidden.join("، ") }} در این بازه عددی نداشت و نمایش داده نشد.</span>
          <span v-if="result.truncated"> — برای دیدن همه، ویجت را از نوع «جدول» بسازید.</span>
        </footer>
      </aside>
    </div>
  </Teleport>
</template>
