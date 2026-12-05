<script setup lang="ts">
import { onMounted, ref } from "vue";
import { sales2Api, type ReceivableSources } from "@/api/sales2";
import Skeleton from "@/components/Skeleton.vue";
import { apiError } from "@/components/crm/formError";
import { MONTH_NAMES } from "@/utils/jalali";

/**
 * منشأ مطالبات — the «اسناد فروش ۲» total taken apart: every piece that adds
 * to it or takes from it, where it came from (آرپا دفتر اصلی / دوم, مانده‌ی
 * اول دوره, ثبت در فروش ۲) and how many records make it up; then, per month
 * of فاکتور, how much آرپا marks as settled; then the three مطالبات figures
 * the system prints, side by side.
 */
const FA = new Intl.NumberFormat("fa-IR");
const fa = (v: number | string | null | undefined) => FA.format(Math.round(Number(v ?? 0)));
const pct = (a: string, b: string) => (Number(b) > 0 ? Math.round((Number(a) / Number(b)) * 100) : 0);

const data = ref<ReceivableSources | null>(null);
const error = ref("");
const open = ref(true);

onMounted(async () => {
  try {
    data.value = await sales2Api.receivableSources();
  } catch (e) {
    error.value = apiError(e);
  }
});
</script>

<template>
  <section class="bg-surface rounded-card shadow-soft">
    <button class="w-full flex items-center justify-between px-4 py-3 text-right" @click="open = !open">
      <span class="font-bold text-ink">منشأ مطالبات — این عدد از کجا آمده؟</span>
      <span class="text-xs text-slate-400">{{ open ? "بستن ▲" : "باز کردن ▼" }}</span>
    </button>

    <div v-if="open" class="px-4 pb-4 space-y-5">
      <p v-if="error" class="bg-red-50 text-red-600 text-sm rounded-xl px-3 py-2">{{ error }}</p>
      <Skeleton v-else-if="!data" class="h-40 rounded-xl" />

      <template v-else>
        <!-- 1. The total as a sum of its pieces -->
        <div class="overflow-x-auto">
          <table class="w-full text-sm min-w-[760px]">
            <thead>
              <tr class="text-xs text-slate-400 bg-slate-50">
                <th class="w-8"></th>
                <th class="text-right font-medium px-3 py-2">جزء</th>
                <th class="text-right font-medium px-3">منبع داده</th>
                <th class="text-right font-medium px-3">تعداد</th>
                <th class="text-right font-medium px-3">مبلغ (ریال)</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="l in data.lines" :key="l.key" class="border-t border-slate-100 align-top">
                <td class="text-center font-bold" :class="l.sign > 0 ? 'text-red-600' : 'text-emerald-600'">
                  {{ l.sign > 0 ? "+" : "−" }}
                </td>
                <td class="px-3 py-2">
                  <p class="text-ink">{{ l.label }}</p>
                  <p v-if="l.note" class="text-[11px] text-amber-700 mt-0.5">{{ l.note }}</p>
                </td>
                <td class="px-3 py-2 text-slate-600">{{ l.origin }}</td>
                <td class="px-3 ltr-nums text-slate-600">{{ FA.format(l.count) }}</td>
                <td class="px-3 ltr-nums font-medium" :class="l.sign > 0 ? 'text-ink' : 'text-emerald-700'">
                  {{ fa(l.amount) }}
                </td>
              </tr>
              <tr class="border-t-2 border-slate-300 bg-slate-50">
                <td></td>
                <td class="px-3 py-2 font-bold text-ink" colspan="3">= پرداخت‌نشده — همه‌ی مشتریان، بستانکارها هم (با تیک «فقط مشتریان بدهکار» جدول کمی بیشتر نشان می‌دهد)</td>
                <td class="px-3 ltr-nums font-bold text-red-600">{{ fa(data.unpaid) }}</td>
              </tr>
            </tbody>
          </table>
          <p class="text-xs text-slate-500 mt-2">
            از {{ FA.format(data.counts.customers_invoiced) }} مشتری که فاکتور دارند،
            <b class="text-red-600">{{ FA.format(data.counts.customers_without_any_payment) }}</b>
            مشتری هیچ تسویه یا دریافتی ندارند — کل فاکتورشان مطالبه حساب می‌شود.
          </p>
        </div>

        <!-- 2. Per month of فاکتور: billed vs marked settled -->
        <div>
          <h3 class="text-sm font-bold text-ink mb-1">تسویه به تفکیک ماه فاکتور</h3>
          <p class="text-xs text-slate-500 mb-2">
            «تسویه‌شده» عددی است که آرپا روی خود برگه‌ی فاکتور می‌زند. ماهی که درصدش ناگهان پایین می‌افتد معمولاً
            یعنی حسابداری دریافت‌ها را هنوز به فاکتور گره نزده — نه این‌که مشتری پول نداده.
          </p>
          <div class="overflow-x-auto">
            <table class="w-full text-sm min-w-[640px]">
              <thead>
                <tr class="text-xs text-slate-400 bg-slate-50">
                  <th class="text-right font-medium px-3 py-2">ماه</th>
                  <th class="text-right font-medium px-3">فاکتور</th>
                  <th class="text-right font-medium px-3">تسویه‌نشده</th>
                  <th class="text-right font-medium px-3">مبلغ فاکتور</th>
                  <th class="text-right font-medium px-3">تسویه‌شده</th>
                  <th class="text-right font-medium px-3 w-48">درصد تسویه</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="m in data.by_month" :key="`${m.year}-${m.month}`" class="border-t border-slate-100">
                  <td class="px-3 py-2 text-ink">{{ MONTH_NAMES[m.month - 1] }} {{ FA.format(m.year).replace(/٬/g, "") }}</td>
                  <td class="px-3 ltr-nums">{{ FA.format(m.count) }}</td>
                  <td class="px-3 ltr-nums text-red-600">{{ FA.format(m.unsettled_count) }}</td>
                  <td class="px-3 ltr-nums">{{ fa(m.invoiced) }}</td>
                  <td class="px-3 ltr-nums text-emerald-700">{{ fa(m.settled) }}</td>
                  <td class="px-3">
                    <div class="flex items-center gap-2">
                      <div class="flex-1 h-1.5 rounded-full bg-red-200 overflow-hidden">
                        <div class="h-full bg-emerald-500" :style="{ width: `${pct(m.settled, m.invoiced)}%` }" />
                      </div>
                      <span class="ltr-nums text-xs w-10"
                            :class="pct(m.settled, m.invoiced) < 30 ? 'text-red-600 font-bold' : 'text-slate-600'">
                        {{ FA.format(pct(m.settled, m.invoiced)) }}٪
                      </span>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <!-- 3. The three مطالبات figures the system prints -->
        <div>
          <h3 class="text-sm font-bold text-ink mb-2">سه عدد «مطالبات» در سیستم</h3>
          <div class="grid md:grid-cols-3 gap-3">
            <div v-for="c in data.compare" :key="c.key" class="rounded-xl border border-slate-200 p-3">
              <p class="text-xs text-slate-500">{{ c.label }}</p>
              <p class="text-lg font-bold ltr-nums text-ink mt-1">{{ fa(c.amount) }}</p>
              <p class="text-[11px] text-slate-500 mt-1">{{ c.note }}</p>
            </div>
          </div>
        </div>
      </template>
    </div>
  </section>
</template>
