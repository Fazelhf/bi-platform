<script setup lang="ts">
import { computed, ref } from "vue";
import Skeleton from "@/components/Skeleton.vue";
import { errorText } from "@/api/orders";
import { stockApi, storeLabel, type Attention, type Offer, type Rights } from "@/api/stock";
import { prompt, toast } from "@/composables/useUi";
import { faDigits, jalaliLabel } from "@/utils/jalali";
import { fa } from "@/components/orders/format";

/** What the books cannot settle by themselves, each with the one thing that settles it. */
const props = defineProps<{ rows: Attention[]; rights: Rights }>();
const emit = defineEmits<{ (e: "open", item: number): void; (e: "changed"): void }>();

type Load = Extract<Attention, { dispatch: number }>;
const GROUPS = [
  { type: "gone", title: "ارسال شده، ولی معلوم نیست از کدام پارت", hint: "تا مشخص نشود، موجودی بیشتر از واقعیت است." },
  { type: "ready", title: "آماده ارسال، ولی به این تعداد در انبار ثبت نشده", hint: "یا از پارت دیگری می‌رود، یا ورودی‌ای ثبت نشده است." },
  { type: "negative", title: "موجودی منفی یا بیشتر از موجودی رزرو شده", hint: "این پارت را بشمارید." },
  { type: "low", title: "کمتر از حداقل موجودی", hint: "" },
] as const;
const groups = computed(() => GROUPS.map((g) => ({ ...g, rows: props.rows.filter((r) => r.type === g.type) })).filter((g) => g.rows.length));

const picking = ref<number | null>(null);
const offers = ref<Offer[] | null>(null);
const qty = ref<Record<number, number | null>>({});
const busy = ref(false);
const sum = computed(() => Object.values(qty.value).reduce<number>((n, v) => n + (Number(v) || 0), 0));
const most = (r: Load) => (r.type === "gone" ? r.short : r.qty);

async function pick(r: Load) {
  if (picking.value === r.dispatch) { picking.value = null; return; }
  picking.value = r.dispatch;
  offers.value = null;
  try {
    offers.value = await stockApi.offers(r.dispatch);
    qty.value = Object.fromEntries(offers.value.map((o) => [o.id, r.type === "ready" && o.picked ? o.picked : null]));
  } catch (e) { toast.error(errorText(e)); picking.value = null; }
}
async function run(work: () => Promise<unknown>) {
  busy.value = true;
  try { await work(); toast.success("ثبت شد"); picking.value = null; emit("changed"); }
  catch (e) { toast.error(faDigits(errorText(e))); } finally { busy.value = false; }
}
const assign = (r: Load) => run(() => stockApi.assign(r.dispatch, Object.entries(qty.value)
  .filter(([, v]) => Number(v) > 0).map(([lot, v]) => ({ lot: Number(lot), qty: Number(v) }))));
async function settle(r: Load) {
  const note = await prompt({ title: "از موجودی کم نشود", message: `${fa(r.short)} رول از هیچ پارتی کم نمی‌شود. چرا؟`, placeholder: "در شمارش حساب شده بود" });
  if (note?.trim()) await run(() => stockApi.settle(r.dispatch, note));
}
</script>

<template>
  <p v-if="!rows.length" class="bg-surface rounded-card shadow-soft px-4 py-10 text-center text-sm text-slate-500">همه‌چیز مرتب است؛ چیزی منتظر رسیدگی نیست.</p>
  <div v-else class="space-y-3">
    <section v-for="g in groups" :key="g.type" class="bg-surface rounded-card shadow-soft text-sm">
      <header class="px-4 py-3"><h3 class="font-bold text-ink">{{ g.title }} ({{ fa(g.rows.length) }})</h3><p v-if="g.hint" class="text-xs text-slate-500 mt-0.5">{{ g.hint }}</p></header>
      <div v-for="(r, i) in g.rows" :key="i" class="border-t border-slate-100 px-4 py-3 space-y-3">
        <template v-if="'dispatch' in r">
          <div class="flex flex-wrap items-center gap-x-4 gap-y-1">
            <b class="text-ink">{{ faDigits(r.title) }}</b>
            <span class="text-red-600">{{ fa(r.short) }} از {{ fa(r.qty) }} رول بدون پارت</span>
            <span class="text-slate-500">{{ storeLabel(r.store) }}<template v-if="r.shipped_on"> · {{ jalaliLabel(r.shipped_on) }}</template></span>
            <router-link v-if="r.order.sheet" class="text-sky-700" :to="{ name: 'orders-sheet', params: { id: r.order.sheet } }">{{ faDigits(r.order.text) }}</router-link>
            <span v-else>{{ r.order.text }}</span>
            <span>{{ r.order.customer }}</span>
            <span class="flex-1" />
            <template v-if="rights[r.store]">
              <button class="btn" :class="picking === r.dispatch ? 'bg-panel text-white' : 'bg-slate-100 text-ink'" @click="pick(r)">انتخاب پارت</button>
              <button v-if="r.type === 'gone'" class="btn text-slate-500" :disabled="busy" @click="settle(r)">از موجودی کم نشود</button>
            </template>
          </div>
          <div v-if="picking === r.dispatch" class="bg-slate-50 rounded-xl p-3 space-y-2">
            <Skeleton v-if="!offers" class="h-12" />
            <p v-else-if="!offers.length" class="text-slate-500">از این عرض چیزی آزاد نیست. اول ورودی آن را در «ورود کالا» ثبت کنید.</p>
            <template v-else>
              <label v-for="o in offers" :key="o.id" class="flex flex-wrap items-center gap-x-3 gap-y-1">
                <input v-model.number="qty[o.id]" type="number" inputmode="numeric" min="0" :max="Math.min(o.free, most(r))" class="fld" :aria-label="`تعداد از ${o.title}`" />
                <span class="text-slate-500">از {{ fa(o.free) }}</span>
                <span class="text-ink">{{ faDigits(o.title) }}</span>
                <span class="text-slate-500">{{ faDigits(o.carton_type) }}</span>
                <span v-if="o.level === 'same'" class="text-emerald-700">همان کالا</span>
                <span v-else class="text-amber-700">{{ faDigits(o.diff.join("، ")) || "کالای دیگر" }}</span>
              </label>
              <div class="flex items-center gap-3 pt-1">
                <button class="btn bg-emerald-600 text-white" :disabled="busy || !sum || sum > most(r)" @click="assign(r)">ثبت {{ fa(sum) }} رول</button>
                <span v-if="sum > most(r)" class="text-red-600">بیشتر از {{ fa(most(r)) }} رول است</span>
              </div>
            </template>
          </div>
        </template>
        <button v-else class="w-full flex flex-wrap items-center gap-x-4 gap-y-1 text-right" @click="emit('open', r.item)">
          <b class="text-ink">{{ faDigits(r.title) }}</b><span class="text-slate-500">{{ storeLabel(r.store) }}</span>
          <span v-if="r.type === 'low'" class="text-red-600">{{ fa(r.free) }} آزاد، حداقل {{ fa(r.min) }}</span>
          <span v-else-if="r.type === 'negative'" class="text-red-600">موجودی {{ fa(r.on_hand) }}<template v-if="r.held">، رزرو {{ fa(r.held) }}</template></span>
        </button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.btn { @apply rounded-lg px-3 py-1.5 whitespace-nowrap disabled:opacity-40; }
.fld { @apply w-24 bg-surface border border-slate-200 rounded-lg px-2.5 py-1.5 text-base lg:text-sm text-ink outline-none focus:ring-2 focus:ring-slate-300; }
</style>
