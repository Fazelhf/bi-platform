<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { salesApi, type ArpaCheck, type ArpaDayStatus } from "@/api/sales";
import { faDigits, isoToJalali, MONTH_NAMES, toGregorian } from "@/utils/jalali";
import { num, rial } from "@/utils/format";

/**
 * One salesperson, as آرپا has them.
 *
 * Two questions, answered from the invoices themselves:
 *   • «به چه مشتری‌ای چقدر فروخته؟» — the period's customers, biggest first.
 *   • «آنچه ثبت شده با آرپا یکی است؟» — every day (or week) that has
 *     something on either side, the entered figure beside the invoices, and
 *     the invoices themselves one click away.
 *
 * Amounts are on the basis the channel's sheet is entered in: «مبلغ فروش»
 * (VAT excluded) for همکار, «مبلغ برگه» (VAT included) for بانکی and B2B —
 * the server says which in `with_vat`. Exact Rial
 * figures, not «۱٫۲ میلیارد», wherever two numbers are being compared — a
 * rounded figure would hide exactly the difference this is here to show.
 */
const props = defineProps<{ employee: number | string; period: number; channel: string }>();

const data = ref<ArpaCheck | null>(null);
const loading = ref(true);
const error = ref("");
const tab = ref<"customers" | "days">("customers");
const open = ref<Set<number>>(new Set());
const onlyProblems = ref(false);

watch(
  () => [props.employee, props.period, props.channel],
  async () => {
    loading.value = true;
    error.value = "";
    open.value = new Set();
    try {
      data.value = await salesApi.arpaCheck(props.employee, props.period, props.channel);
    } catch (e: any) {
      data.value = null;
      error.value = e?.response?.data?.detail || "اطلاعات آرپا خوانده نشد.";
    } finally {
      loading.value = false;
    }
  },
  { immediate: true },
);

const n = (v: unknown) => Number(v ?? 0);
const exact = (v: unknown) => num(n(v));
const fa = (v: number) => v.toLocaleString("fa-IR");
const WEEKDAYS = ["یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه"];

function dayLabel(iso: string, kind = "day"): string {
  const j = isoToJalali(iso);
  if (!j) return iso;
  if (kind === "week") return `هفته‌ی ${fa(j.jd)} ${MONTH_NAMES[j.jm - 1]}`;
  return `${WEEKDAYS[toGregorian(j).getDay()]} ${fa(j.jd)} ${MONTH_NAMES[j.jm - 1]}`;
}
function shortDate(iso: string): string {
  const j = isoToJalali(iso);
  return j ? `${fa(j.jd)} ${MONTH_NAMES[j.jm - 1]}` : iso;
}

const STATUS: Record<ArpaDayStatus, { text: string; cls: string; icon: string }> = {
  match: { text: "یکی است", cls: "bg-emerald-50 text-emerald-700 border-emerald-200", icon: "✓" },
  diff: { text: "مغایرت", cls: "bg-red-50 text-red-700 border-red-200", icon: "≠" },
  no_invoice: { text: "فاکتوری در آرپا نیست", cls: "bg-amber-50 text-amber-800 border-amber-200", icon: "!" },
  not_entered: { text: "در آرپا هست، ثبت نشده", cls: "bg-amber-50 text-amber-800 border-amber-200", icon: "!" },
};

const days = computed(() =>
  (data.value?.days ?? []).filter((d) => !onlyProblems.value || d.status !== "match"),
);
const problems = computed(() => (data.value?.days ?? []).filter((d) => d.status !== "match").length);
const maxCustomer = computed(() => Math.max(1, ...(data.value?.customers ?? []).map((c) => Math.abs(n(c.amount)))));
const share = (v: unknown) => {
  const total = n(data.value?.totals.arpa);
  return total ? Math.round((n(v) / total) * 1000) / 10 : 0;
};
const basis = computed(() =>
  data.value?.with_vat
    ? { short: "با مالیات", long: "«مبلغ برگه» آرپا است: پس از تخفیف و با مالیات و عوارض" }
    : { short: "بدون مالیات", long: "«مبلغ فروش» آرپا است: پس از تخفیف و بدون مالیات" },
);

function toggle(id: number) {
  const s = new Set(open.value);
  s.has(id) ? s.delete(id) : s.add(id);
  open.value = s;
}
</script>

<template>
  <div class="text-sm">
    <div v-if="loading" class="p-5 space-y-2">
      <div class="grid grid-cols-3 gap-3 mb-4">
        <div v-for="i in 3" :key="i" class="h-16 bg-slate-100 rounded-xl animate-pulse"></div>
      </div>
      <div v-for="i in 6" :key="i" class="h-8 bg-slate-100 rounded animate-pulse"></div>
    </div>

    <p v-else-if="error" class="p-6 text-red-500">{{ error }}</p>

    <template v-else-if="data">
      <!-- What it adds up to -->
      <section class="px-5 pt-4 grid grid-cols-2 sm:grid-cols-4 gap-3" data-tour="arpa-totals">
        <div class="rounded-xl border border-brand-200 bg-brand-50/60 px-3.5 py-2.5">
          <p class="text-[11px] text-slate-500">فروش طبق آرپا ({{ basis.short }})</p>
          <p class="text-base font-bold text-brand-700 mt-0.5">{{ rial(n(data.totals.arpa)) }}</p>
          <p class="text-[10px] text-slate-400 ltr-nums mt-0.5">{{ exact(data.totals.arpa) }} ریال</p>
        </div>
        <div class="rounded-xl border border-slate-100 bg-slate-50/60 px-3.5 py-2.5">
          <p class="text-[11px] text-slate-500">ثبت‌شده در سامانه</p>
          <p class="text-base font-bold text-ink mt-0.5">{{ rial(n(data.totals.entered)) }}</p>
          <p class="text-[10px] text-slate-400 ltr-nums mt-0.5">{{ exact(data.totals.entered) }} ریال</p>
        </div>
        <div class="rounded-xl border px-3.5 py-2.5"
             :class="data.totals.agree ? 'border-emerald-200 bg-emerald-50/60' : 'border-red-200 bg-red-50/60'">
          <p class="text-[11px] text-slate-500">اختلاف (ثبت‌شده − آرپا)</p>
          <p class="text-base font-bold mt-0.5" :class="data.totals.agree ? 'text-emerald-700' : 'text-red-700'">
            {{ data.totals.agree ? "یکی است ✓" : rial(n(data.totals.diff)) }}
          </p>
          <p v-if="!data.totals.agree" class="text-[10px] text-slate-400 ltr-nums mt-0.5">{{ exact(data.totals.diff) }} ریال</p>
        </div>
        <div class="rounded-xl border border-slate-100 bg-slate-50/60 px-3.5 py-2.5">
          <p class="text-[11px] text-slate-500">مشتری / فاکتور</p>
          <p class="text-base font-bold text-ink mt-0.5">
            {{ fa(data.totals.customers) }} <span class="text-xs font-normal text-slate-400">مشتری</span>
            · {{ fa(data.totals.invoices) }} <span class="text-xs font-normal text-slate-400">فاکتور</span>
          </p>
          <p v-if="data.totals.returns" class="text-[10px] text-slate-400 mt-0.5">{{ fa(data.totals.returns) }} مرجوعی (کسر شده)</p>
        </div>
      </section>

      <!-- Tabs -->
      <div class="px-5 mt-4 flex items-center gap-1.5 flex-wrap">
        <button class="px-3 py-1.5 rounded-xl text-xs"
                :class="tab === 'customers' ? 'bg-panel text-white' : 'bg-surface border border-slate-200 hover:bg-slate-50'"
                @click="tab = 'customers'">فروش به هر مشتری</button>
        <button class="px-3 py-1.5 rounded-xl text-xs inline-flex items-center gap-1.5"
                :class="tab === 'days' ? 'bg-panel text-white' : 'bg-surface border border-slate-200 hover:bg-slate-50'"
                @click="tab = 'days'">
          تطبیق روزبه‌روز با آرپا
          <span v-if="problems" class="rounded-full bg-red-500 text-white text-[10px] px-1.5 leading-4">{{ fa(problems) }}</span>
          <span v-else-if="data.days.length" class="text-emerald-500">✓</span>
        </button>
      </div>

      <!-- ===== By customer ===== -->
      <template v-if="tab === 'customers'">
        <p v-if="!data.customers.length" class="p-6 text-slate-400">
          در این دوره فاکتور فروشی در آرپا به نام این کارشناس نیست.
        </p>
        <table v-else class="w-full mt-3">
          <thead class="sticky top-0 bg-surface shadow-[0_1px_0_rgba(0,0,0,0.06)] z-10">
            <tr class="text-[11px] text-slate-400">
              <th class="text-right font-medium px-5 py-2">مشتری</th>
              <th class="text-right font-medium px-3 py-2">فاکتور</th>
              <th class="text-right font-medium px-3 py-2">مبلغ فروش ({{ basis.short }})</th>
              <th class="text-right font-medium px-3 py-2">سهم</th>
              <th class="text-right font-medium px-3 py-2">آخرین فاکتور</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="c in data.customers" :key="c.key" class="border-t border-slate-100 hover:bg-slate-50/60">
              <td class="px-5 py-2.5 text-slate-700 font-medium max-w-[240px] truncate" :title="c.name">
                {{ c.name }}
                <span v-if="!c.customer_id" class="text-[10px] text-amber-600 font-normal" title="این طرف حساب آرپا هنوز به مشتری CRM وصل نشده">(وصل‌نشده به CRM)</span>
              </td>
              <td class="px-3 py-2.5 whitespace-nowrap text-slate-600">
                {{ fa(c.invoices) }}<span v-if="c.returns" class="text-[11px] text-red-500"> − {{ fa(c.returns) }} مرجوعی</span>
              </td>
              <td class="px-3 py-2.5 whitespace-nowrap">
                <div class="flex items-center gap-2 min-w-[170px]">
                  <span class="font-semibold text-ink ltr-nums" :title="exact(c.amount) + ' ریال'">{{ rial(n(c.amount)) }}</span>
                  <span class="flex-1 h-1.5 rounded-full bg-slate-100 overflow-hidden">
                    <span class="block h-full rounded-full bg-brand-500"
                          :style="{ width: (Math.abs(n(c.amount)) / maxCustomer) * 100 + '%' }"></span>
                  </span>
                </div>
              </td>
              <td class="px-3 py-2.5 whitespace-nowrap text-slate-500">{{ fa(share(c.amount)) }}٪</td>
              <td class="px-3 py-2.5 whitespace-nowrap text-slate-500">{{ shortDate(c.last) }}</td>
            </tr>
          </tbody>
        </table>
      </template>

      <!-- ===== Day by day ===== -->
      <template v-else>
        <div class="px-5 mt-3 flex items-center gap-3 flex-wrap text-[11px] text-slate-500">
          <span v-for="(s, k) in STATUS" :key="k" class="inline-flex items-center gap-1">
            <span class="rounded-full border px-1.5" :class="s.cls">{{ s.icon }}</span>
            {{ s.text }} <b class="text-slate-700">{{ fa(data.counts[k] ?? 0) }}</b>
          </span>
          <label class="mr-auto inline-flex items-center gap-1.5 cursor-pointer">
            <input v-model="onlyProblems" type="checkbox" class="rounded accent-brand-600" /> فقط روزهای دارای مغایرت
          </label>
        </div>

        <p v-if="!days.length" class="p-6 text-slate-400">
          {{ data.days.length ? "همه‌ی روزها با آرپا یکی است ✓" : "در این دوره نه فروشی ثبت شده و نه فاکتوری در آرپا هست." }}
        </p>
        <table v-else class="w-full mt-3">
          <thead class="sticky top-0 bg-surface shadow-[0_1px_0_rgba(0,0,0,0.06)] z-10">
            <tr class="text-[11px] text-slate-400">
              <th class="text-right font-medium px-5 py-2">{{ data.grain === "week" ? "هفته" : "روز" }}</th>
              <th class="text-right font-medium px-3 py-2">ثبت‌شده</th>
              <th class="text-right font-medium px-3 py-2">آرپا</th>
              <th class="text-right font-medium px-3 py-2">اختلاف</th>
              <th class="text-right font-medium px-3 py-2">وضعیت</th>
            </tr>
          </thead>
          <tbody>
            <template v-for="d in days" :key="d.period_id">
              <tr class="border-t border-slate-100 hover:bg-slate-50/60 cursor-pointer" @click="toggle(d.period_id)">
                <td class="px-5 py-2.5 whitespace-nowrap text-slate-700 font-medium">
                  <span class="text-slate-300 inline-block w-3">{{ open.has(d.period_id) ? "▾" : "◂" }}</span>
                  {{ dayLabel(d.date, d.kind) }}
                  <span v-if="!d.approved && n(d.entered)" class="text-[10px] text-amber-600 font-normal">(تأییدنشده)</span>
                </td>
                <td class="px-3 py-2.5 whitespace-nowrap ltr-nums text-ink">{{ n(d.entered) ? exact(d.entered) : "—" }}</td>
                <td class="px-3 py-2.5 whitespace-nowrap ltr-nums text-ink">{{ n(d.arpa) ? exact(d.arpa) : "—" }}</td>
                <td class="px-3 py-2.5 whitespace-nowrap ltr-nums"
                    :class="d.status === 'match' ? 'text-slate-300' : 'text-red-600 font-semibold'">
                  {{ d.status === "match" && !n(d.diff) ? "—" : exact(d.diff) }}
                </td>
                <td class="px-3 py-2.5 whitespace-nowrap">
                  <span class="inline-flex items-center gap-1 rounded-full border text-[11px] px-2 py-0.5" :class="STATUS[d.status].cls">
                    {{ STATUS[d.status].icon }} {{ STATUS[d.status].text }}
                  </span>
                </td>
              </tr>
              <tr v-if="open.has(d.period_id)" class="bg-slate-50/70">
                <td colspan="5" class="px-5 py-2.5">
                  <p v-if="!d.invoices.length" class="text-xs text-slate-400">
                    در آرپا فاکتوری با بازاریاب این کارشناس در این {{ data.grain === "week" ? "هفته" : "روز" }} نیست —
                    فاکتور ممکن است روز دیگری صادر شده یا بازاریابش کس دیگری ثبت شده باشد.
                  </p>
                  <table v-else class="w-full text-xs">
                    <tr v-for="i in d.invoices" :key="i.number + i.date + i.book" class="border-b border-slate-100 last:border-0">
                      <td class="py-1.5 text-slate-500 whitespace-nowrap">فاکتور {{ faDigits(i.number) }}</td>
                      <td v-if="data.grain === 'week'" class="py-1.5 text-slate-500 whitespace-nowrap">{{ shortDate(i.date) }}</td>
                      <td class="py-1.5 text-slate-700 max-w-[260px] truncate" :title="i.customer">{{ i.customer }}</td>
                      <td class="py-1.5 ltr-nums text-ink whitespace-nowrap" :class="i.kind === 'return' ? 'text-red-600' : ''">
                        {{ exact(i.amount) }}<span v-if="i.kind === 'return'"> (مرجوعی)</span>
                      </td>
                      <td class="py-1.5 whitespace-nowrap">
                        <span v-if="i.maybe_duplicate" class="rounded-full bg-amber-100 text-amber-800 text-[10px] px-2 py-0.5"
                              title="فاکتور دیگری با همین مشتری، همین مبلغ و همین روز هست — تکراری است یا دو سفارش جدا؟">
                          احتمال تکرار
                        </span>
                        <span v-if="i.book !== 'main'" class="text-[10px] text-slate-400 mr-1">دفتر {{ i.book }}</span>
                      </td>
                    </tr>
                  </table>
                </td>
              </tr>
            </template>
          </tbody>
        </table>
      </template>

      <footer class="px-5 py-3 mt-2 border-t border-slate-100 text-[11px] text-slate-400 leading-5">
        مبلغ‌ها {{ basis.long }}؛ مرجوعی‌ها کسر شده‌اند.
        فروش سوری/مشکوک و فاکتورهای فی‌مابین حساب نشده‌اند.
        اختلاف تا {{ fa(data.tolerance_pct) }}٪ گرد کردن حساب می‌شود و «یکی است» نشان داده می‌شود.
      </footer>
    </template>
  </div>
</template>
