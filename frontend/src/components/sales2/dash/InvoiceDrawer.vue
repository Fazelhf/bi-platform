<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { sales2Api, type DashInvoiceList, type DashParams } from "@/api/sales2";
import ExcelButton from "@/components/sales2/ExcelButton.vue";
import { useMoney } from "@/composables/useMoney";
import { CHANNEL_COLOR, CHANNEL_LABEL, WEEKDAYS, faNum } from "./options";
import { invLabel, useScrollLock, type InvFilter } from "./state";

/**
 * The invoices behind whatever was clicked — a day, a product, a کارشناس —
 * in a drawer over the dashboard. Each row opens its document, its customer
 * or its کارشناس; closing (or Back) returns to the chart as it was.
 */
const props = defineProps<{ params: DashParams; inv: InvFilter; scope: string }>();
const emit = defineEmits<{ (e: "close"): void; (e: "rep", id: number): void }>();

const { money } = useMoney();
const data = ref<DashInvoiceList | null>(null);
const loading = ref(false);
const search = ref("");

const asked = computed(() => {
  const [kind, ...rest] = props.inv.split(":");
  const v = rest.join(":");
  return {
    ...props.params,
    day: kind === "day" ? v : undefined,
    weekday: kind === "wd" ? Number(v) : undefined,
    product: kind === "prod" ? v : undefined,
    category: kind === "cat" ? v : undefined,
    ...(kind === "prov" ? { province: Number(v) } : {}),
  };
});

async function load() {
  loading.value = true;
  try {
    data.value = await sales2Api.analyticsInvoices(asked.value);
  } finally {
    loading.value = false;
  }
}
watch(() => [props.inv, JSON.stringify(props.params)], load);
onMounted(load);

const rows = computed(() => {
  const s = search.value.trim();
  const all = data.value?.rows ?? [];
  return s ? all.filter((r) => r.customer.includes(s) || r.number.includes(s) || r.rep.includes(s)) : all;
});

function onKey(e: KeyboardEvent) { if (e.key === "Escape") emit("close"); }
onMounted(() => window.addEventListener("keydown", onKey));
onBeforeUnmount(() => window.removeEventListener("keydown", onKey));
useScrollLock();
</script>

<template>
  <Teleport to="body">
    <div class="fixed inset-0 z-50 flex justify-start bg-slate-900/45" @click.self="emit('close')">
      <aside class="drawer h-full w-full max-w-2xl bg-canvas shadow-2xl flex flex-col">
        <header class="p-4 sm:p-5 border-b border-slate-200 flex items-start gap-3">
          <button class="shrink-0 h-9 px-3 rounded-xl bg-surface border border-slate-200 hover:bg-slate-50 text-sm" @click="emit('close')">→ بازگشت</button>
          <div class="min-w-0 flex-1">
            <h2 class="font-extrabold text-ink truncate">{{ invLabel(inv, WEEKDAYS) }}</h2>
            <p class="text-xs text-slate-500 mt-0.5">{{ scope }}</p>
          </div>
          <ExcelButton what="invoices" :params="asked" />
        </header>

        <div class="px-4 sm:px-5 py-3 grid grid-cols-2 gap-3">
          <div class="bg-surface rounded-xl p-3 shadow-soft">
            <p class="text-[11px] text-slate-500">تعداد فاکتور</p>
            <p class="text-lg font-extrabold text-ink">{{ data ? faNum(data.count) : "…" }}</p>
          </div>
          <div class="bg-surface rounded-xl p-3 shadow-soft">
            <p class="text-[11px] text-slate-500">جمع فروش خالص</p>
            <p class="text-lg font-extrabold text-ink">{{ data ? money(data.net_rial) : "…" }}</p>
          </div>
          <input v-model="search" placeholder="جستجوی مشتری، شماره یا کارشناس…"
                 class="col-span-2 bg-surface border border-slate-200 rounded-xl px-3 py-2 text-sm" />
        </div>

        <div class="flex-1 overflow-y-auto px-4 sm:px-5 pb-5">
          <p v-if="loading && !data" class="text-sm text-slate-400 py-10 text-center">در حال بارگذاری…</p>
          <p v-else-if="!rows.length" class="text-sm text-slate-400 py-10 text-center">فاکتوری نیست.</p>
          <ul class="space-y-2" :class="loading ? 'opacity-60' : ''">
            <li v-for="r in rows" :key="r.id" class="bg-surface rounded-xl shadow-soft p-3 hover:ring-2 hover:ring-sky-200 transition">
              <div class="flex items-center justify-between gap-2">
                <router-link :to="{ name: 'sales2-customer', params: { id: r.customer_id } }" class="font-medium text-ink hover:text-sky-600 truncate">{{ r.customer }}</router-link>
                <b class="ltr-nums shrink-0">{{ money(r.net_rial) }}</b>
              </div>
              <div class="flex flex-wrap items-center gap-x-3 gap-y-1 mt-1 text-xs text-slate-500">
                <router-link :to="{ name: 'sales2-document', params: { id: r.id } }" class="text-sky-600 hover:underline ltr-nums">فاکتور {{ r.number }}</router-link>
                <span class="ltr-nums">{{ new Date(r.date).toLocaleDateString('fa-IR') }}</span>
                <button v-if="r.rep_id" class="hover:text-sky-600 hover:underline" @click="emit('rep', r.rep_id)">{{ r.rep }}</button>
                <span v-if="r.province">{{ r.province }}</span>
                <span class="inline-flex items-center gap-1"><i class="w-1.5 h-1.5 rounded-full" :style="{ background: CHANNEL_COLOR[r.channel] }" />{{ CHANNEL_LABEL[r.channel] }}</span>
              </div>
            </li>
          </ul>
          <p v-if="data && data.count > data.rows.length" class="text-xs text-slate-400 text-center mt-3">
            {{ faNum(data.rows.length) }} فاکتور آخر از {{ faNum(data.count) }} نمایش داده شده
          </p>
        </div>
      </aside>
    </div>
  </Teleport>
</template>

<style scoped>
.drawer { animation: slide .25s cubic-bezier(.2, .8, .2, 1); }
@keyframes slide { from { transform: translateX(-40px); opacity: 0; } to { transform: none; opacity: 1; } }
</style>
