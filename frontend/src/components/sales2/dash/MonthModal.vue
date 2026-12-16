<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { sales2Api, type DashChannel, type DashData, type DashParams, type DashRep } from "@/api/sales2";
import { useMoney } from "@/composables/useMoney";
import { useUiStore } from "@/stores/ui";
import ExcelButton from "@/components/sales2/ExcelButton.vue";
import CustomersTable, { type CustRow } from "./CustomersTable.vue";
import DashChart from "./DashChart.vue";
import KpiTile from "./KpiTile.vue";
import ProductsPanel from "./ProductsPanel.vue";
import { CHANNEL_COLOR, CHANNEL_LABEL, WEEKDAYS, dailyOption, faNum, faPct, gaugeOption, type Fmt } from "./options";
import { useScrollLock } from "./state";

/**
 * کارنامه‌ی ماه — one month, opened from any chart that names it. The sister
 * of RepModal: that card is one person over a range, this is one month over
 * everybody. ← / → step through the months.
 */
const props = defineProps<{
  month: string;
  months: { jy: number; jm: number; label: string }[];
  data: DashData | null;
  loading: boolean;
  failed: boolean;
  params: DashParams;
  provinceName?: string;
}>();
const emit = defineEmits<{
  (e: "close"): void; (e: "retry"): void;
  (e: "update:month", m: string): void;
  /** Leave the card and set the whole dashboard to this month. */
  (e: "whole", m: string): void;
  (e: "detail", metric: string, rep?: number | null): void;
  (e: "inv", f: string): void; (e: "rep", id: number): void; (e: "channel", c: DashChannel): void;
}>();

const { money, toUnit, compact } = useMoney();
const ui = useUiStore();
const fmt: Fmt = { toUnit, compact };
const d = computed(() => props.data);
const k = computed(() => props.data?.kpis);
const p = computed(() => props.data?.kpis_prev);

// ---- stepping through the months ---------------------------------------------
const ymOf = (m: { jy: number; jm: number }) => `${m.jy}-${String(m.jm).padStart(2, "0")}`;
const idx = computed(() => props.months.findIndex((m) => ymOf(m) === props.month));
const label = computed(() => props.months[idx.value]?.label ?? props.data?.range.label ?? "");
const running = computed(() => idx.value >= 0 && idx.value === props.months.length - 1);
function step(n: number) {
  const m = props.months[idx.value + n];
  if (idx.value >= 0 && m) emit("update:month", ymOf(m));
}

// ---- customers -----------------------------------------------------------------
const customers = ref<CustRow[] | null>(null);
let seq = 0;
async function loadCustomers() {
  const my = ++seq;
  customers.value = null;
  try {
    const r = await sales2Api.analyticsDetail({ ...props.params, metric: "customers" });
    if (my === seq) customers.value = (r.tables[0]?.rows ?? []) as CustRow[];
  } catch { /* the card stands without its customers table */ }
}
watch(() => JSON.stringify(props.params), loadCustomers);
onMounted(loadCustomers);

function onKey(e: KeyboardEvent) {
  // A drawer or a کارشناس's card opened over this one takes the keys.
  if (document.querySelector(".drawer, .rep-overlay")) return;
  if ((e.target as HTMLElement | null)?.matches?.("input, select")) return;
  if (e.key === "Escape") emit("close");
  // RTL: the left arrow goes forward.
  if (e.key === "ArrowLeft") step(1);
  if (e.key === "ArrowRight") step(-1);
}
onMounted(() => window.addEventListener("keydown", onKey));
onBeforeUnmount(() => window.removeEventListener("keydown", onKey));
useScrollLock();

// ---- what is shown -------------------------------------------------------------
const opts = computed(() => {
  void ui.chartTheme;
  if (!d.value) return null;
  return { daily: dailyOption(d.value.daily, fmt), gauge: gaugeOption(d.value.kpis.target_pct, "تحقق تارگت") };
});
const spark = (key: "net_rial" | "invoices" | "active_customers") => d.value?.trend.map((t) => t[key]) ?? [];
const reps = computed(() => d.value?.reps ?? []);
const maxNet = computed(() => Math.max(1, ...reps.value.map((r) => r.net_rial)));
const growth = (r: DashRep) => (r.prev_net_rial ? Math.round(((r.net_rial - r.prev_net_rial) / r.prev_net_rial) * 100) : null);
const provinces = computed(() => (d.value?.provinces ?? []).filter((r) => r.net_rial > 0).slice(0, 6));
const best = computed(() => {
  const days = (d.value?.daily ?? []).filter((x) => x.net_rial > 0);
  return days.length ? days.reduce((a, b) => (b.net_rial > a.net_rial ? b : a)) : null;
});
</script>

<template>
  <Teleport to="body">
    <!-- Under a کارشناس's card and the drawers (z-50), which open from here. -->
    <div class="fixed inset-0 z-[45] flex items-start justify-center overflow-y-auto overscroll-contain bg-slate-900/55 month-overlay p-2 sm:p-6" @click.self="emit('close')">
      <div class="month-pop w-full max-w-6xl bg-canvas rounded-3xl shadow-2xl p-4 sm:p-6 space-y-4">
        <div class="flex flex-wrap items-center gap-3">
          <div class="min-w-0 flex-1">
            <h2 class="text-lg font-extrabold text-ink truncate">کارنامه‌ی {{ label }}</h2>
            <p class="text-xs text-slate-500">
              {{ [CHANNEL_LABEL[params.channel], provinceName, running ? "ماه جاری، تا امروز" : "", d ? `مقایسه با ${d.previous.label}` : ""].filter(Boolean).join(" · ") }}
            </p>
          </div>
          <div class="flex items-center gap-1">
            <ExcelButton class="ml-1" what="dashboard" :params="{ ...params }" />
            <button class="h-9 px-3 rounded-xl bg-surface border border-slate-200 hover:bg-slate-50 text-xs text-slate-600 ml-1" @click="emit('whole', month)">کل داشبورد برای این ماه</button>
            <button class="w-9 h-9 rounded-xl bg-surface border border-slate-200 hover:bg-slate-50 disabled:opacity-40" title="ماه قبل" :disabled="idx <= 0" @click="step(-1)">→</button>
            <button class="w-9 h-9 rounded-xl bg-surface border border-slate-200 hover:bg-slate-50 disabled:opacity-40" title="ماه بعد" :disabled="idx < 0 || running" @click="step(1)">←</button>
            <button class="w-9 h-9 rounded-xl bg-surface border border-slate-200 hover:bg-red-50 hover:text-red-600 mr-1" title="بستن" @click="emit('close')">✕</button>
          </div>
        </div>

        <div v-if="failed && !loading" class="h-60 flex flex-col items-center justify-center gap-3 text-sm text-slate-500">
          کارنامه بارگذاری نشد.
          <button class="px-4 py-1.5 rounded-xl bg-surface border border-slate-200 hover:bg-slate-50 text-ink" @click="emit('retry')">دوباره</button>
        </div>
        <div v-else-if="!d" class="h-96 flex items-center justify-center text-sm text-slate-400">در حال بارگذاری…</div>

        <div v-else-if="k && p && opts" class="space-y-4 transition-opacity" :class="loading ? 'opacity-50' : ''">
          <div class="grid grid-cols-2 lg:grid-cols-6 gap-3">
            <KpiTile action @click="emit('detail', 'invoices')" label="فروش خالص" :value="k.net_rial" :prev="p.net_rial" :format="(n) => money(n)" :spark="spark('net_rial')" accent="#3b6fed" />
            <KpiTile action @click="emit('detail', 'invoices')" label="تعداد فاکتور" :value="k.invoices" :prev="p.invoices" :format="(n) => faNum(Math.round(n))" :spark="spark('invoices')" accent="#8b5cf6" />
            <KpiTile action @click="emit('detail', 'customers')" label="مشتری فعال" :value="k.active_customers" :prev="p.active_customers" :format="(n) => faNum(Math.round(n))" :sub="`${faNum(k.new_customers)} مشتری جدید`" :spark="spark('active_customers')" accent="#ec4899" />
            <KpiTile action @click="emit('detail', 'invoices')" label="میانگین هر فاکتور" :value="k.avg_invoice_rial" :prev="p.avg_invoice_rial" :format="(n) => money(n)" accent="#14b8a6" />
            <KpiTile action @click="emit('detail', 'collection')" label="وصول در ماه" :value="k.collected_rial" :prev="p.collected_rial" :format="(n) => money(n)" :sub="`نرخ وصول ${faPct(k.collection_pct)}`" accent="#10b981" />
            <KpiTile action @click="emit('detail', 'receivables')" label="مانده مطالبات" :value="k.receivable_rial" :prev="p.receivable_rial" lower-is-better :format="(n) => money(n)" sub="تا پایان ماه" accent="#f59e0b" />
          </div>

          <div class="grid grid-cols-1 lg:grid-cols-3 gap-4">
            <DashChart class="lg:col-span-2" title="فروش روز به روز" hint="کلیک روی روز: فاکتورها" :option="opts.daily" :height="260"
                       @pick="(e) => d!.daily[e.dataIndex] && emit('inv', `day:${d!.daily[e.dataIndex].date}`)" />
            <DashChart title="تحقق تارگت" :note="k.target_rial ? `${money(k.net_rial)} از ${money(k.target_rial)}` : ''" :option="opts.gauge" whole :height="260" hint="کلیک: جزئیات"
                       :empty-text="k.target_rial ? null : 'برای این ماه تارگتی تعریف نشده'" @pick="emit('detail', 'target')" />
          </div>

          <div class="grid grid-cols-1 lg:grid-cols-3 gap-4">
            <section class="bg-surface rounded-card shadow-soft p-4 lg:col-span-2 min-w-0">
              <h3 class="text-sm font-bold text-ink mb-2">کارشناس‌ها در این ماه
                <span class="text-xs font-normal text-slate-400">— روی هر نام بزنید تا کارنامه‌اش در همین ماه باز شود</span></h3>
              <div class="overflow-x-auto">
                <table class="w-full text-xs whitespace-nowrap">
                  <thead>
                    <tr class="text-slate-400 border-b border-slate-100">
                      <th class="text-right font-medium py-1.5">کارشناس</th>
                      <th class="text-left font-medium py-1.5 px-2">فروش</th>
                      <th class="text-left font-medium py-1.5 px-2">تحقق تارگت</th>
                      <th class="text-left font-medium py-1.5 px-2">فاکتور</th>
                      <th class="text-left font-medium py-1.5 px-2">مشتری</th>
                      <th class="text-left font-medium py-1.5 px-2">جدید</th>
                      <th class="text-left font-medium py-1.5 px-2">وصول</th>
                      <th class="text-left font-medium py-1.5">رشد</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="r in reps" :key="r.id ?? -1" class="border-b border-slate-50 group" :class="r.id != null ? 'cursor-pointer hover:bg-sky-50/50' : ''"
                        @click="r.id != null && emit('rep', r.id)">
                      <td class="py-1.5 pl-2">
                        <span class="font-medium text-ink" :class="r.id != null ? 'group-hover:text-sky-700' : ''">{{ r.name }}</span>
                        <div class="mt-1 h-1 w-32 rounded-full bg-slate-100"><div class="h-1 rounded-full bg-sky-500" :style="{ width: Math.max(0, (r.net_rial / maxNet) * 100) + '%' }" /></div>
                      </td>
                      <td class="py-1.5 px-2 text-left font-semibold text-ink">{{ money(r.net_rial) }} <span class="text-[10px] font-normal text-slate-400">{{ faPct(r.share_pct) }}</span></td>
                      <td class="py-1.5 px-2 text-left" :class="r.target_pct == null ? 'text-slate-300' : r.target_pct >= 100 ? 'text-emerald-600 font-bold' : r.target_pct < 60 ? 'text-red-500' : ''">{{ faPct(r.target_pct) }}</td>
                      <td class="py-1.5 px-2 text-left">{{ faNum(r.invoices) }}</td>
                      <td class="py-1.5 px-2 text-left">{{ faNum(r.active_customers) }}</td>
                      <td class="py-1.5 px-2 text-left">{{ faNum(r.new_customers) }}</td>
                      <td class="py-1.5 px-2 text-left">{{ money(r.collected_rial) }}</td>
                      <td class="py-1.5 text-left" :class="growth(r) == null ? 'text-slate-300' : growth(r)! >= 0 ? 'text-emerald-600' : 'text-red-500'">
                        {{ growth(r) == null ? "—" : `${growth(r)! >= 0 ? "▲" : "▼"} ${faPct(Math.abs(growth(r)!))}` }}</td>
                    </tr>
                    <tr v-if="!reps.length"><td colspan="8" class="py-6 text-center text-slate-400">در این ماه فروشی ثبت نشده</td></tr>
                  </tbody>
                </table>
              </div>
            </section>

            <section class="bg-surface rounded-card shadow-soft p-4 space-y-2 text-sm">
              <h3 class="text-sm font-bold text-ink mb-1">خلاصه‌ی ماه</h3>
              <div v-if="best" class="flex justify-between gap-2"><span class="text-slate-500">بهترین روز</span>
                <button class="text-sky-700 hover:underline text-left" @click="emit('inv', `day:${best.date}`)">{{ WEEKDAYS[best.weekday] }} {{ faNum(best.jd) }} · {{ money(best.net_rial) }}</button></div>
              <div class="flex justify-between"><span class="text-slate-500">تعداد رول</span><b class="ltr-nums">{{ faNum(Math.round(d.rolls.quantity)) }}</b></div>
              <div class="flex justify-between"><span class="text-slate-500">میانگین قیمت هر رول</span><b class="ltr-nums">{{ d.rolls.avg_price_rial ? money(d.rolls.avg_price_rial) : "—" }}</b></div>
              <div class="flex justify-between"><span class="text-slate-500">مرجوعی</span><b class="ltr-nums">{{ money(k.returns_rial) }}</b></div>
              <div class="flex justify-between"><span class="text-slate-500">حاشیه سود</span><b class="ltr-nums">{{ k.margin_pct == null ? "بدون داده‌ی بها" : faPct(k.margin_pct) }}</b></div>
              <div class="flex justify-between"><span class="text-slate-500">تماس ثبت‌شده در CRM</span><b class="ltr-nums">{{ faNum(k.calls) }}</b></div>
              <div class="flex justify-between gap-2"><span class="text-slate-500">فروش {{ d.previous.label }}</span><b class="ltr-nums">{{ money(p.net_rial) }}</b></div>
              <div v-if="d.channels" class="pt-2 mt-1 border-t border-slate-100">
                <p class="text-xs text-slate-500 mb-1">سهم کانال‌ها</p>
                <button v-for="c in d.channels" :key="c.key" class="w-full flex items-center gap-2 text-xs py-0.5 hover:text-sky-700" :title="money(c.net_rial)" @click="emit('channel', c.key)">
                  <span class="w-20 truncate text-right">{{ c.label }}</span>
                  <span class="flex-1 h-1.5 rounded-full bg-slate-100"><span class="block h-1.5 rounded-full" :style="{ width: (c.share_pct ?? 0) + '%', background: CHANNEL_COLOR[c.key] }" /></span>
                  <span class="w-10 text-left text-slate-500">{{ faPct(Math.round(c.share_pct ?? 0)) }}</span>
                </button>
              </div>
              <div v-if="provinces.length" class="pt-2 mt-1 border-t border-slate-100">
                <p class="text-xs text-slate-500 mb-1">فروش در استان‌ها</p>
                <div v-for="r in provinces" :key="r.name" class="flex items-center gap-2 text-xs py-0.5" :title="money(r.net_rial)">
                  <span class="w-20 truncate text-ink">{{ r.name }}</span>
                  <div class="flex-1 h-1.5 rounded-full bg-slate-100"><div class="h-1.5 rounded-full bg-indigo-400" :style="{ width: Math.max(3, r.share_pct ?? 0) + '%' }" /></div>
                  <span class="w-10 text-left text-slate-500">{{ faPct(Math.round(r.share_pct ?? 0)) }}</span>
                </div>
              </div>
            </section>
          </div>

          <CustomersTable v-if="customers" title="مشتریان این ماه" :rows="customers" />
          <ProductsPanel :products="d.products" @inv="(f) => emit('inv', f)" />
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.month-overlay { will-change: scroll-position; contain: layout paint; }
.month-pop { animation: pop .28s cubic-bezier(.2, .9, .3, 1.2); }
@keyframes pop { from { opacity: 0; transform: translateY(16px) scale(.97); } to { opacity: 1; transform: none; } }
</style>
