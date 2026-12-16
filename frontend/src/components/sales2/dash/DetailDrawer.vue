<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { sales2Api, type DashDetail, type DashParams } from "@/api/sales2";
import ExcelButton from "@/components/sales2/ExcelButton.vue";
import { useMoney } from "@/composables/useMoney";
import { faNum, faPct } from "./options";
import { useScrollLock } from "./state";

/**
 * The detail of one section, opened from its chart: click «مشتری جدید» for a
 * کارشناس and get those customers; «وصول» and get the receipts and the open
 * invoices; «تماس» and get the calls. Every name links on — customer page,
 * document — and Back comes straight back here.
 */
const props = defineProps<{ params: DashParams; metric: string; scope: string; repName?: string }>();
const emit = defineEmits<{ (e: "close"): void; (e: "card"): void }>();

const { money } = useMoney();
const d = ref<DashDetail | null>(null);
const loading = ref(false);
const search = ref("");
const sort = ref<{ t: number; key: string; dir: 1 | -1 } | null>(null);

async function load() {
  loading.value = true;
  try {
    d.value = await sales2Api.analyticsDetail({ ...props.params, metric: props.metric });
  } finally {
    loading.value = false;
  }
}
watch(() => [props.metric, JSON.stringify(props.params)], load);
onMounted(load);

function cell(v: any, kind: string) {
  if (v == null || v === "") return "—";
  if (kind === "money") return money(v);
  if (kind === "num") return faNum(v);
  if (kind === "pct") return faPct(v);
  if (kind === "date") return new Date(v).toLocaleDateString("fa-IR");
  return String(v);
}
function rowsOf(ti: number) {
  const t = d.value!.tables[ti];
  const s = search.value.trim();
  let rows = s ? t.rows.filter((r) => Object.values(r).some((v) => typeof v === "string" && v.includes(s))) : t.rows;
  if (sort.value && sort.value.t === ti) {
    const { key, dir } = sort.value;
    rows = [...rows].sort((a, b) => {
      const x = a[key], y = b[key];
      return (typeof x === "number" && typeof y === "number" ? x - y : String(x ?? "").localeCompare(String(y ?? ""), "fa")) * dir;
    });
  }
  return rows;
}
function sortBy(t: number, key: string) {
  sort.value = sort.value?.t === t && sort.value.key === key ? { t, key, dir: sort.value.dir === 1 ? -1 : 1 } : { t, key, dir: -1 };
}
const total = computed(() => d.value?.tables.reduce((n, t) => n + t.rows.length, 0) ?? 0);

function onKey(e: KeyboardEvent) { if (e.key === "Escape") emit("close"); }
onMounted(() => window.addEventListener("keydown", onKey));
onBeforeUnmount(() => window.removeEventListener("keydown", onKey));
useScrollLock();
</script>

<template>
  <Teleport to="body">
    <div class="fixed inset-0 z-50 flex justify-start bg-slate-900/45" @click.self="emit('close')">
      <aside class="drawer h-full w-full max-w-5xl bg-canvas shadow-2xl flex flex-col">
        <header class="p-4 sm:p-5 border-b border-slate-200 flex items-start gap-3">
          <button class="shrink-0 h-9 px-3 rounded-xl bg-surface border border-slate-200 hover:bg-slate-50 text-sm" @click="emit('close')">→ بازگشت</button>
          <div class="min-w-0 flex-1">
            <h2 class="font-extrabold text-ink truncate">{{ d?.title ?? "…" }}<template v-if="repName"> · {{ repName }}</template></h2>
            <p class="text-xs text-slate-500 mt-0.5">{{ scope }}</p>
          </div>
          <ExcelButton what="detail" :params="{ ...params, metric }" />
          <button v-if="repName" class="shrink-0 h-9 px-3 rounded-xl bg-panel text-white text-xs hover:opacity-90" @click="emit('card')">کارنامه‌ی کامل کارشناس</button>
        </header>

        <div v-if="d" class="px-4 sm:px-5 py-3 grid gap-3" :class="(['grid-cols-1', 'grid-cols-1', 'grid-cols-2', 'grid-cols-3'] as const)[Math.min(3, d.summary.length)]">
          <div v-for="s in d.summary" :key="s.label" class="bg-surface rounded-xl p-3 shadow-soft min-w-0">
            <p class="text-[11px] text-slate-500 truncate">{{ s.label }}</p>
            <p class="text-lg font-extrabold text-ink truncate">{{ cell(s.value, s.kind) }}</p>
          </div>
        </div>
        <div v-if="total > 8" class="px-4 sm:px-5 pb-2">
          <input v-model="search" placeholder="جستجو…" class="w-full bg-surface border border-slate-200 rounded-xl px-3 py-2 text-sm" />
        </div>

        <div class="flex-1 overflow-y-auto px-4 sm:px-5 pb-6 space-y-4" :class="loading ? 'opacity-60' : ''">
          <p v-if="loading && !d" class="text-sm text-slate-400 py-10 text-center">در حال بارگذاری…</p>
          <section v-for="(t, ti) in d?.tables ?? []" :key="ti" class="bg-surface rounded-xl shadow-soft overflow-hidden">
            <h3 v-if="t.title" class="text-sm font-bold text-ink px-3 pt-3">{{ t.title }} <span class="text-xs font-normal text-slate-400">({{ faNum(t.rows.length) }})</span></h3>
            <p v-if="!t.rows.length" class="text-sm text-slate-400 p-6 text-center">موردی نیست.</p>
            <div v-else class="overflow-x-auto">
              <table class="w-full text-sm whitespace-nowrap">
                <thead>
                  <tr class="text-xs text-slate-400 border-b border-slate-100">
                    <th v-for="c in t.columns" :key="c.key" class="px-3 py-2 font-normal cursor-pointer select-none hover:text-ink"
                        :class="['money', 'num', 'pct'].includes(c.kind) ? 'text-left' : 'text-right'" @click="sortBy(ti, c.key)">
                      {{ c.label }}<template v-if="sort?.t === ti && sort.key === c.key">{{ sort.dir === 1 ? " ▴" : " ▾" }}</template>
                    </th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-slate-100">
                  <tr v-for="(r, ri) in rowsOf(ti)" :key="ri" class="hover:bg-sky-50/60">
                    <td v-for="c in t.columns" :key="c.key" class="px-3 py-2"
                        :class="[['money', 'num', 'pct'].includes(c.kind) ? 'text-left ltr-nums' : '', c.key === 'note' ? 'whitespace-normal min-w-[12rem] text-xs text-slate-500' : '']">
                      <router-link v-if="c.kind === 'customer' && r.customer_id" :to="{ name: 'sales2-customer', params: { id: r.customer_id } }"
                                   class="text-ink hover:text-sky-600 hover:underline">{{ r[c.key] }}</router-link>
                      <router-link v-else-if="c.kind === 'doc' && r.doc_id" :to="{ name: 'sales2-document', params: { id: r.doc_id } }"
                                   class="text-sky-600 hover:underline ltr-nums">{{ r[c.key] }}</router-link>
                      <span v-else-if="c.key === 'overdue'" :class="r.overdue > 30 ? 'text-red-500 font-bold' : r.overdue ? 'text-amber-600' : 'text-slate-300'">{{ r.overdue ? faNum(r.overdue) : "—" }}</span>
                      <span v-else-if="c.kind === 'pct'" :class="r[c.key] >= 100 ? 'text-emerald-600 font-bold' : r[c.key] != null && r[c.key] < 60 ? 'text-red-500' : ''">{{ cell(r[c.key], c.kind) }}</span>
                      <span v-else-if="c.key === 'gap_rial'" :class="r.gap_rial >= 0 ? 'text-emerald-600' : 'text-red-500'">{{ cell(r[c.key], c.kind) }}</span>
                      <template v-else>{{ cell(r[c.key], c.kind) }}</template>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>
        </div>
      </aside>
    </div>
  </Teleport>
</template>

<style scoped>
.drawer { animation: slide .25s cubic-bezier(.2, .8, .2, 1); }
@keyframes slide { from { transform: translateX(-40px); opacity: 0; } to { transform: none; opacity: 1; } }
</style>
