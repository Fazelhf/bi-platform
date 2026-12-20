<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ordersApi, type Line, type Me, type SheetSummary } from "@/api/orders";
import { useSigning } from "@/composables/useSigning";
import { SORTS, useOrderFilter } from "@/composables/useOrderFilter";
import OrderFilters from "@/components/orders/OrderFilters.vue";
import LineRow from "@/components/orders/LineRow.vue";
import OrderHead from "@/components/orders/OrderHead.vue";
import SelectAll from "@/components/orders/SelectAll.vue";
import SigningBar from "@/components/orders/SigningBar.vue";
import LineDrawer from "@/components/orders/LineDrawer.vue";
import Skeleton from "@/components/Skeleton.vue";
import EmptyState from "@/components/EmptyState.vue";
import { fa, sheetLabel } from "@/components/orders/format";

/**
 * سفارش‌ها — one page for everyone on the chain.
 *
 * Rows are grouped by the sheet they were sent on, and read like the paper
 * form, with everything needed to decide on the row itself. What is waiting
 * on *you* comes first: approve a row with its own button, or tick several
 * (or all) and approve them together.
 */
const route = useRoute();
const router = useRouter();
const me = ref<Me | null>(null);
const lines = ref<Line[]>([]);
const drafts = ref<SheetSummary[]>([]);
const loading = ref(true);
const q = ref("");
const filter = ref(String(route.query.f ?? ""));
const openId = ref<number | null>(null);

const CLOSED = ["done", "rejected", "cancelled"];
const FILTERS = [
  { key: "mine", label: "منتظر من", test: (l: Line) => !l.is_demo && l.todo.length > 0 },
  { key: "open", label: "در جریان", test: (l: Line) => !l.is_demo && !CLOSED.includes(l.stage) },
  { key: "closed", label: "تمام‌شده", test: (l: Line) => !l.is_demo && CLOSED.includes(l.stage) },
  { key: "all", label: "همه", test: (l: Line) => !l.is_demo },
  // Demo rows live here only: not in «منتظر من», not in the badge.
  { key: "demo", label: "دمو", test: (l: Line) => l.is_demo },
];
const counts = computed(() => Object.fromEntries(FILTERS.map((f) => [f.key, lines.value.filter(f.test).length])));
/** The «دمو» tab exists only while there are demo rows; once they are all deleted it goes. */
const tabs = computed(() => FILTERS.filter((f) => f.key !== "demo" || counts.value.demo > 0));

const { f: by, params, active, clear, test: passes } = useOrderFilter();
const reps = computed(() => [...new Set(lines.value.filter((l) => !l.is_demo).map((l) => l.rep))].sort((a, b) => a.localeCompare(b, "fa")));
const sort = ref(SORTS.some((s) => s.key === route.query.sort) ? String(route.query.sort) : "new");
const order = computed(() => SORTS.find((s) => s.key === sort.value)!);
// A status picked by hand is looked for among all rows, not inside one tab.
watch(() => by.stage, (s) => { if (s && filter.value !== "demo") filter.value = "all"; });

const shown = computed(() => {
  const f = FILTERS.find((x) => x.key === filter.value) ?? FILTERS[1];
  const term = q.value.trim();
  // A search looks through every real sheet, whichever tab is open.
  return lines.value.filter((l) => passes(l) && (term && f.key !== "demo" ? !l.is_demo : f.test(l)) && (!term ||
    `${l.sheet_number} ${l.customer_name} ${l.product_label} ${l.marketer_name} ${l.print_text} ${l.note}`.includes(term)))
    .sort((a, b) => order.value.by(a, b) || b.sheet - a.sheet || a.row - b.row);
});

/** Rows grouped under their sheet, newest sheet first. */
const groups = computed(() => {
  const by = new Map<number, Line[]>();
  for (const l of shown.value) {
    if (!by.has(l.sheet)) by.set(l.sheet, []);
    by.get(l.sheet)!.push(l);
  }
  return [...by.entries()].map(([id, rows]) => ({ id, number: rows[0].sheet_number, demo: rows[0].is_demo, rows }));
});

/** One flat table of rows instead of one card per sheet; remembered. */
const FLAT = "orders.flat";
const flat = ref(localStorage.getItem(FLAT) === "1");
watch(flat, (v) => localStorage.setItem(FLAT, v ? "1" : "0"));

/** Ordered by the row itself, sheets no longer hold together. */
const asTable = computed(() => flat.value || order.value.flat);

const open = computed(() => lines.value.find((l) => l.id === openId.value) ?? null);
const sign = useSigning(shown, () => load());

async function load() {
  try {
    const [m, ls, demo, ds, dds] = await Promise.all([
      ordersApi.me(), ordersApi.lines(), ordersApi.lines({ demo: "1" }),
      ordersApi.sheets({ mine: "1" }), ordersApi.sheets({ mine: "1", demo: "1" }),
    ]);
    me.value = m;
    lines.value = [...ls, ...demo];
    drafts.value = [...ds, ...dds].filter((s) => !s.number);
    if (!FILTERS.some((f) => f.key === filter.value) || (filter.value === "demo" && !counts.value.demo)) filter.value = counts.value.mine ? "mine" : "open";
  } finally {
    loading.value = false;
  }
}

watch([filter, sort, params], ([f, s, p]) =>
  router.replace({ query: { f, ...(s !== "new" ? { sort: s } : {}), ...p } }));
watch(() => counts.value.demo, (n) => { if (!n && filter.value === "demo" && !loading.value) filter.value = "mine"; });
onMounted(load);
</script>

<template>
  <div class="space-y-3 max-w-6xl">
    <!-- toolbar -->
    <div class="flex flex-wrap items-center gap-2">
      <div class="flex gap-1 bg-surface rounded-xl shadow-soft p-1 w-full lg:w-auto overflow-x-auto no-scrollbar">
        <button
          v-for="f in tabs" :key="f.key"
          class="rounded-lg px-3 py-1.5 text-sm whitespace-nowrap shrink-0"
          :class="filter === f.key ? 'bg-panel text-white' : 'text-slate-600 hover:bg-slate-100'"
          @click="filter = f.key"
        >
          {{ f.label }}
          <span v-if="counts[f.key]" class="text-xs mr-1" :class="filter === f.key ? 'text-white/70' : f.key === 'mine' ? 'text-amber-600 font-bold' : 'text-slate-400'">
            {{ fa(counts[f.key]) }}
          </span>
        </button>
      </div>
      <input v-model="q" placeholder="جستجوی مشتری، شماره یا کالا" class="bg-surface shadow-soft rounded-xl px-3 py-2 text-base lg:text-sm outline-none flex-1 min-w-[160px]" />
      <button class="bg-surface shadow-soft text-ink rounded-xl px-4 py-2 text-sm" @click="router.push({ name: 'orders-report', query: params })">گزارش</button>
      <button v-if="me?.can_create" class="bg-panel text-white rounded-xl px-4 py-2 text-sm" @click="router.push({ name: 'orders-new' })">
        برگه سفارش جدید
      </button>
    </div>

    <OrderFilters :priv="me?.sees_private" :f="by" :reps="reps" :active="active" title="فیلتر و مرتب‌سازی" @clear="clear">
      <select v-model="sort" class="sel" aria-label="مرتب‌سازی">
        <option v-for="s in SORTS" :key="s.key" :value="s.key">مرتب: {{ s.label }}</option>
      </select>
    </OrderFilters>

    <!-- drafts -->
    <div v-if="drafts.length" class="flex flex-wrap items-center gap-2 text-sm text-slate-500 px-1">
      <span>پیش‌نویس‌های شما:</span>
      <button v-for="s in drafts" :key="s.id" class="bg-surface shadow-soft rounded-lg px-2.5 py-1 hover:text-ink" @click="router.push({ name: 'orders-edit', params: { id: s.id } })">
        {{ s.customers[0] ?? "بی‌نام" }} · {{ fa(s.rolls) }} رول
      </button>
    </div>

    <div v-if="loading" class="space-y-2"><Skeleton v-for="i in 4" :key="i" class="h-24 rounded-card" /></div>

    <template v-else>
      <EmptyState
        v-if="!groups.length"
        :title="filter === 'mine' ? 'چیزی منتظر شما نیست' : 'ردیفی نیست'"
        :hint="filter === 'mine' ? 'هر سفارشی که امضای شما را لازم داشته باشد اینجا می‌آید.' : 'فیلتر دیگری را امتحان کنید.'"
      />

      <div v-else class="flex items-center justify-between -mb-1">
        <SelectAll :sign="sign" />
        <span v-if="active || q" class="text-xs text-slate-500 px-4">{{ fa(shown.length) }} ردیف</span>
        <button v-if="!order.flat" class="mr-auto px-1 text-xs text-slate-500 hover:text-ink py-1" @click="flat = !flat">{{ flat ? "به تفکیک برگه" : "همه‌ی ردیف‌ها یکجا" }}</button>
      </div>

      <section v-if="asTable && shown.length" class="bg-surface rounded-card shadow-soft overflow-hidden">
        <OrderHead :ticks="shown.some(sign.canPick)" />
        <LineRow v-for="l in shown" :key="l.id" :line="l" :sign="sign" with-sheet :selected="openId === l.id" @open="openId = l.id" @changed="load" />
      </section>
      <section v-for="(g, i) in asTable ? [] : groups" :key="g.id" class="bg-surface rounded-card shadow-soft overflow-hidden">
        <button class="w-full flex items-center gap-3 px-4 py-2 text-xs text-slate-500 bg-slate-50 hover:text-ink" @click="router.push({ name: 'orders-sheet', params: { id: g.id } })">
          <span class="font-bold text-sm" :class="g.demo ? 'text-violet-700' : 'text-ink'">{{ sheetLabel(g.number, g.demo) }}</span>
          <span class="truncate">{{ g.rows[0].created_by_name }} · {{ g.rows[0].channel_label }}</span>
          <span class="flex-1" />
          <span class="whitespace-nowrap">باز کردن برگه</span>
        </button>
        <OrderHead v-if="!i" :ticks="g.rows.some(sign.canPick)" />
        <LineRow v-for="l in g.rows" :key="l.id" :line="l" :sign="sign" :selected="openId === l.id" @open="openId = l.id" @changed="load" />
      </section>
      <SigningBar :sign="sign" />
    </template>

    <LineDrawer v-if="open" :line="open" @close="openId = null" @changed="load" />
  </div>
</template>
