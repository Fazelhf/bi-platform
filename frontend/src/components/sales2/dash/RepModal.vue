<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { sales2Api, type DashChannel, type DashData, type DashRep, type DashTrend } from "@/api/sales2";
import { useMoney } from "@/composables/useMoney";
import { useUiStore } from "@/stores/ui";
import ExcelButton from "@/components/sales2/ExcelButton.vue";
import DashChart from "./DashChart.vue";
import KpiTile from "./KpiTile.vue";
import ProductsPanel from "./ProductsPanel.vue";
import CustomersTable, { type CustRow } from "./CustomersTable.vue";
import { useScrollLock } from "./state";
import {
  faNum, faPct, gaugeOption, trendOption, type Fmt,
} from "./options";

/**
 * One کارشناس, opened from any chart that names them. Everything on the page
 * is re-asked of the server narrowed to this person, so the popup is the same
 * dashboard seen from one seat. ← / → step through the ranking.
 */
const props = defineProps<{
  channel: DashChannel;
  from: string;
  to: string;
  reps: DashRep[];
  repId: number;
}>();
const emit = defineEmits<{
  (e: "close"): void; (e: "update:repId", id: number): void;
  /** A section's detail for this کارشناس, a list of invoices, a month. */
  (e: "detail", metric: string): void; (e: "inv", f: string): void; (e: "month", label: string, trend: DashTrend[]): void;
}>();

const { money, toUnit, compact } = useMoney();
const ui = useUiStore();
const fmt: Fmt = { toUnit, compact };
const d = ref<DashData | null>(null);
const loading = ref(false);
const failed = ref(false);
const customers = ref<CustRow[]>([]);
const provinces = computed(() => (d.value?.provinces ?? []).filter((r) => r.net_rial > 0).slice(0, 6));

const idx = computed(() => props.reps.findIndex((r) => r.id === props.repId));
const row = computed(() => props.reps[idx.value]);
const step = (k: number) => {
  const n = props.reps.length;
  const next = props.reps[(idx.value + k + n) % n];
  if (next?.id != null) emit("update:repId", next.id);
};

async function load() {
  loading.value = true;
  failed.value = false;
  try {
    const q = { channel: props.channel, from: props.from, to: props.to, rep: props.repId };
    const [rep, cs] = await Promise.all([sales2Api.analytics(q), sales2Api.analyticsDetail({ ...q, metric: "customers" })]);
    d.value = rep;
    customers.value = (cs.tables[0]?.rows ?? []) as CustRow[];
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
watch(() => [props.repId, props.from, props.to], load);
onMounted(load);

function onKey(e: KeyboardEvent) {
  // A drawer opened over the card takes Escape and the arrows for itself.
  if (document.querySelector(".drawer")) return;
  if (e.key === "Escape") emit("close");
  // RTL: the left arrow goes forward.
  if (e.key === "ArrowLeft") step(1);
  if (e.key === "ArrowRight") step(-1);
}
onMounted(() => window.addEventListener("keydown", onKey));
onBeforeUnmount(() => window.removeEventListener("keydown", onKey));
useScrollLock();

const opts = computed(() => {
  void ui.chartTheme;
  if (!d.value) return null;
  return {
    trend: trendOption(d.value.trend, "single", fmt),
    gauge: gaugeOption(d.value.kpis.target_pct, "تحقق تارگت"),
  };
});
const k = computed(() => d.value?.kpis);
const p = computed(() => d.value?.kpis_prev);
const spark = (key: "net_rial" | "invoices" | "active_customers") => d.value?.trend.map((t) => t[key]) ?? [];
const initials = computed(() => (row.value?.name ?? "").split(" ").map((w) => w[0]).slice(0, 2).join(""));
</script>

<template>
  <Teleport to="body">
    <div class="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto overscroll-contain bg-slate-900/55 rep-overlay p-2 sm:p-6" @click.self="emit('close')">
      <div class="rep-pop w-full max-w-6xl bg-canvas rounded-3xl shadow-2xl p-4 sm:p-6 space-y-4">
        <!-- Header -->
        <div class="flex items-center gap-3">
          <div class="w-12 h-12 shrink-0 rounded-2xl bg-gradient-to-br from-sky-500 to-indigo-600 text-white flex items-center justify-center text-lg font-bold">
            {{ initials }}
          </div>
          <div class="min-w-0 flex-1">
            <h2 class="text-lg font-extrabold text-ink truncate">{{ row?.name }}</h2>
            <p class="text-xs text-slate-500">
              رتبه {{ faNum(idx + 1) }} از {{ faNum(reps.length) }} · سهم {{ faPct(row?.share_pct) }} از فروش · {{ d?.range.label }}
            </p>
          </div>
          <div class="flex items-center gap-1">
            <ExcelButton class="ml-1" what="dashboard" :params="{ channel, from, to, rep: repId }" />
            <button class="w-9 h-9 rounded-xl bg-surface border border-slate-200 hover:bg-slate-50" title="قبلی" @click="step(-1)">→</button>
            <button class="w-9 h-9 rounded-xl bg-surface border border-slate-200 hover:bg-slate-50" title="بعدی" @click="step(1)">←</button>
            <button class="w-9 h-9 rounded-xl bg-surface border border-slate-200 hover:bg-red-50 hover:text-red-600 mr-1" title="بستن" @click="emit('close')">✕</button>
          </div>
        </div>

        <div v-if="failed && !loading" class="h-60 flex flex-col items-center justify-center gap-3 text-sm text-slate-500">
          کارنامه بارگذاری نشد.
          <button class="px-4 py-1.5 rounded-xl bg-surface border border-slate-200 hover:bg-slate-50 text-ink" @click="load">دوباره</button>
        </div>
        <div v-else-if="loading && !d" class="h-96 flex items-center justify-center text-sm text-slate-400">در حال بارگذاری…</div>

        <template v-if="d && k && p && opts">
          <div class="grid grid-cols-2 lg:grid-cols-6 gap-3" :class="loading ? 'opacity-60' : ''">
            <KpiTile action @click="emit('detail', 'invoices')" label="فروش خالص" :value="k.net_rial" :prev="p.net_rial" :format="(n) => money(n)" :spark="spark('net_rial')" accent="#3b6fed" />
            <KpiTile action @click="emit('detail', 'invoices')" label="تعداد فاکتور" :value="k.invoices" :prev="p.invoices" :format="(n) => faNum(Math.round(n))" :spark="spark('invoices')" accent="#8b5cf6" />
            <KpiTile action @click="emit('detail', 'customers')" label="مشتری فعال" :value="k.active_customers" :prev="p.active_customers" :format="(n) => faNum(Math.round(n))" :sub="`${faNum(k.new_customers)} مشتری جدید`" :spark="spark('active_customers')" accent="#ec4899" />
            <KpiTile action @click="emit('detail', 'invoices')" label="میانگین هر فاکتور" :value="k.avg_invoice_rial" :prev="p.avg_invoice_rial" :format="(n) => money(n)" accent="#14b8a6" />
            <KpiTile action @click="emit('detail', 'collection')" label="وصول در دوره" :value="k.collected_rial" :prev="p.collected_rial" :format="(n) => money(n)" :sub="`نرخ وصول ${faPct(k.collection_pct)}`" accent="#10b981" />
            <KpiTile action @click="emit('detail', 'receivables')" label="مانده مطالبات" :value="k.receivable_rial" :prev="p.receivable_rial" lower-is-better :format="(n) => money(n)" accent="#f59e0b" />
          </div>

          <div class="grid grid-cols-1 lg:grid-cols-3 gap-4">
            <DashChart class="lg:col-span-2" title="روند ماهانه" hint="کلیک روی ماه: کارنامه‌اش در همان ماه" note="فروش هر ماه، تارگت و مشتری جدید" :option="opts.trend" :height="260" @pick="(e) => emit('month', e.name, d!.trend)" />
            <DashChart title="تحقق تارگت" :note="k.target_rial ? `تارگت دوره: ${money(k.target_rial)}` : 'برای این دوره تارگتی تعریف نشده'" :option="opts.gauge" whole :height="260" hint="کلیک: ماه به ماه" @pick="emit('detail', 'target')" />
          </div>

          <!-- this person's customers, every one of them -->
          <CustomersTable :title="`مشتریان ${row?.name ?? ''}`" :rows="customers" />

          <ProductsPanel :products="d.products" @inv="(f) => emit('inv', f)" />

          <div class="grid grid-cols-1 lg:grid-cols-3 gap-4">
            <section class="bg-surface rounded-card shadow-soft p-4 lg:col-span-2 min-w-0">
              <h3 class="text-sm font-bold text-ink mb-2 flex justify-between">آخرین فاکتورها
                <button class="text-xs font-normal text-sky-600 hover:underline" @click="emit('detail', 'invoices')">همه‌ی فاکتورها ←</button></h3>
              <div class="overflow-x-auto">
                <table class="w-full text-sm">
                  <thead><tr class="text-xs text-slate-400 text-right"><th class="py-1 font-normal">شماره</th><th class="font-normal">تاریخ</th><th class="font-normal">مشتری</th><th class="font-normal text-left">مبلغ</th></tr></thead>
                  <tbody class="divide-y divide-slate-100">
                    <tr v-for="i in d.recent_invoices" :key="i.id" class="hover:bg-slate-50">
                      <td class="py-1.5"><router-link :to="{ name: 'sales2-document', params: { id: i.id } }" class="text-sky-600 ltr-nums">{{ i.number }}</router-link></td>
                      <td class="text-xs text-slate-500 ltr-nums">{{ new Date(i.date).toLocaleDateString('fa-IR') }}</td>
                      <td class="truncate max-w-[14rem]">{{ i.customer }}</td>
                      <td class="text-left ltr-nums font-medium">{{ money(i.net_rial) }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </section>
            <section class="bg-surface rounded-card shadow-soft p-4 space-y-2 text-sm">
              <h3 class="text-sm font-bold text-ink mb-1">کارنامه</h3>
              <div class="flex justify-between"><span class="text-slate-500">تعداد رول</span><b class="ltr-nums">{{ faNum(row?.rolls) }}</b></div>
              <div class="flex justify-between"><span class="text-slate-500">میانگین قیمت هر رول</span><b class="ltr-nums">{{ row?.roll_price_rial ? money(row.roll_price_rial) : "—" }}</b></div>
              <div class="flex justify-between"><span class="text-slate-500">تماس ثبت‌شده در CRM</span><b class="ltr-nums">{{ faNum(k.calls) }}</b></div>
              <div class="flex justify-between"><span class="text-slate-500">نرخ تماس موفق</span><b class="ltr-nums">{{ faPct(k.call_success_pct) }}</b></div>
              <div class="flex justify-between"><span class="text-slate-500">مرجوعی</span><b class="ltr-nums">{{ money(k.returns_rial) }}</b></div>
              <div class="flex justify-between"><span class="text-slate-500">حاشیه سود</span><b class="ltr-nums">{{ k.margin_pct == null ? "بدون داده‌ی بها" : faPct(k.margin_pct) }}</b></div>
              <div class="flex justify-between"><span class="text-slate-500">فروش {{ d.previous.label }}</span><b class="ltr-nums">{{ money(p.net_rial) }}</b></div>
              <div v-if="provinces.length" class="pt-2 mt-1 border-t border-slate-100">
                <p class="text-xs text-slate-500 mb-1">فروش در استان‌ها</p>
                <div v-for="r in provinces" :key="r.name" class="flex items-center gap-2 text-xs py-0.5">
                  <span class="w-20 truncate text-ink">{{ r.name }}</span>
                  <div class="flex-1 h-1.5 rounded-full bg-slate-100"><div class="h-1.5 rounded-full bg-indigo-400" :style="{ width: Math.max(3, r.share_pct ?? 0) + '%' }" /></div>
                  <span class="w-10 text-left text-slate-500">{{ faPct(Math.round(r.share_pct ?? 0)) }}</span>
                </div>
              </div>
            </section>
          </div>
        </template>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
/* No backdrop blur: re-blurring the chart-heavy page behind on every scroll
   frame made the card stutter and jump. Its own layer keeps scrolling smooth. */
.rep-overlay { will-change: scroll-position; contain: layout paint; }
.rep-pop { animation: pop .28s cubic-bezier(.2, .9, .3, 1.2); transform: translateZ(0); }
@keyframes pop { from { opacity: 0; transform: translateY(16px) scale(.97); } to { opacity: 1; transform: none; } }
</style>
