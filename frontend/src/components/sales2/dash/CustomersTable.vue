<script lang="ts">
export interface CustRow {
  customer_id: number; customer: string; province: string; net_rial: number; invoices: number;
  first: string | null; last: string; is_new: string; avg_rial: number; share_pct: number; receivable_rial: number;
}
</script>

<script setup lang="ts">
import { computed, ref } from "vue";
import { useRouter } from "vue-router";
import { useMoney } from "@/composables/useMoney";
import { faNum, faPct } from "./options";

/** Who bought in a range — the same table on a کارشناس's card and a month's. */
const props = defineProps<{ title: string; rows: CustRow[] }>();
const router = useRouter();
const { money } = useMoney();

const custQ = ref("");
const custAll = ref(false);
const custSort = ref<"net_rial" | "last" | "receivable_rial" | "invoices">("net_rial");
const custRows = computed(() => {
  const t = custQ.value.trim();
  const r = t ? props.rows.filter((c) => c.customer.includes(t) || c.province.includes(t)) : props.rows;
  const k = custSort.value;
  return [...r].sort((a, b) => (k === "last" ? b.last.localeCompare(a.last) : Number(b[k]) - Number(a[k])));
});
const custTop = computed(() => Math.max(1, ...props.rows.map((c) => c.net_rial)));
const custNew = computed(() => props.rows.filter((c) => c.is_new === "جدید").length);
const custOwed = computed(() => props.rows.reduce((s, c) => s + c.receivable_rial, 0));
const faDate = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString("fa-IR", { day: "numeric", month: "short" }) : "—");
const openCustomer = (id: number) => router.push({ name: "sales2-customer", params: { id } });
</script>

<template>
  <section class="bg-surface rounded-card shadow-soft p-4 min-w-0">
    <div class="flex flex-wrap items-center justify-between gap-2 mb-3">
      <div>
        <h3 class="text-sm font-bold text-ink">{{ title }}</h3>
        <p class="text-[11px] text-slate-400 mt-0.5">
          {{ faNum(rows.length) }} مشتری · {{ faNum(custNew) }} جدید · مانده بدهی همه {{ money(custOwed) }} · روی هر مشتری بزنید تا صفحه‌اش باز شود
        </p>
      </div>
      <div class="flex items-center gap-2">
        <select v-model="custSort" class="bg-canvas border border-slate-200 rounded-lg px-2 py-1 text-xs">
          <option value="net_rial">بیشترین خرید</option>
          <option value="last">تازه‌ترین خرید</option>
          <option value="receivable_rial">بیشترین بدهی</option>
          <option value="invoices">بیشترین فاکتور</option>
        </select>
        <input v-model="custQ" placeholder="جستجوی مشتری یا استان" class="bg-canvas border border-slate-200 rounded-lg px-2 py-1 text-xs w-44" />
      </div>
    </div>
    <div class="overflow-x-auto">
      <table class="w-full text-xs">
        <thead>
          <tr class="text-slate-400 border-b border-slate-100">
            <th class="text-right font-medium py-1.5">مشتری</th>
            <th class="text-right font-medium py-1.5 hidden md:table-cell">استان</th>
            <th class="text-right font-medium py-1.5 hidden md:table-cell">اولین / آخرین خرید</th>
            <th class="text-left font-medium py-1.5">فاکتور</th>
            <th class="text-left font-medium py-1.5 w-44">خرید در این بازه</th>
            <th class="text-left font-medium py-1.5">مانده بدهی</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="c in custAll ? custRows : custRows.slice(0, 15)" :key="c.customer_id" class="border-b border-slate-50 hover:bg-sky-50/50 cursor-pointer group" @click="openCustomer(c.customer_id)">
            <td class="py-1.5">
              <span class="font-medium text-ink group-hover:text-sky-700">{{ c.customer }}</span>
              <span v-if="c.is_new === 'جدید'" class="mr-1.5 rounded px-1.5 py-px text-[10px] bg-emerald-50 text-emerald-700" title="اولین خریدش در همین بازه بوده">جدید</span>
            </td>
            <td class="py-1.5 text-slate-600 hidden md:table-cell">{{ c.province || "—" }}</td>
            <td class="py-1.5 text-slate-500 hidden md:table-cell whitespace-nowrap">{{ faDate(c.first) }} / {{ faDate(c.last) }}</td>
            <td class="py-1.5 text-left text-slate-600">{{ faNum(c.invoices) }}</td>
            <td class="py-1.5 text-left">
              <p class="font-semibold text-ink whitespace-nowrap">{{ money(c.net_rial) }} <span class="text-[10px] font-normal text-slate-400">{{ faPct(c.share_pct) }}</span></p>
              <div class="mt-1 h-1 rounded-full bg-slate-100"><div class="h-1 rounded-full bg-sky-500" :style="{ width: Math.max(3, (c.net_rial / custTop) * 100) + '%' }" /></div>
            </td>
            <td class="py-1.5 text-left whitespace-nowrap" :class="c.receivable_rial > 0 ? 'text-amber-700 font-medium' : 'text-slate-300'">{{ c.receivable_rial > 0 ? money(c.receivable_rial) : "تسویه" }}</td>
          </tr>
          <tr v-if="!custRows.length"><td colspan="6" class="py-6 text-center text-slate-400">مشتری‌ای پیدا نشد</td></tr>
        </tbody>
      </table>
    </div>
    <button v-if="custRows.length > 15" class="mt-2 text-xs text-sky-700 hover:underline" @click="custAll = !custAll">
      {{ custAll ? "فقط ۱۵ مشتری اول" : `نمایش همه‌ی ${faNum(custRows.length)} مشتری` }}
    </button>
  </section>
</template>
