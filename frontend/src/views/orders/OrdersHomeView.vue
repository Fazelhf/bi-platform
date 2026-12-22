<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ordersApi, type Line, type Me, type SheetSummary } from "@/api/orders";
import { useAuthStore } from "@/stores/auth";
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
import { fa, isFactoryUrgent, roleTone, sheetLabel } from "@/components/orders/format";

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
const auth = useAuthStore();
const me = ref<Me | null>(null);
const factoryOnly = computed(() =>
  !!me.value?.is_factory && !auth.me?.is_superuser && !me.value.is_ceo && !me.value.is_support,
);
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

type QuickKey = "" | "wait" | "active" | "ok" | "urgent" | "sales" | "support" | "ceo" | "produce" | "ship";
const fQuick = ref<QuickKey>("");
const realLines = computed(() => lines.value.filter((l) => !l.is_demo));
const isShipping = (l: Line) =>
  l.stage === "execution" && (l.dispatches ?? []).some((d) => d.status === "ready" || d.status === "shipped");
const isProducing = (l: Line) => l.stage === "execution" && !isShipping(l);
const isFactoryActive = (l: Line) =>
  l.stage === "execution" && !l.todo.some((t) => t !== "make") && roleTone(l, me.value).key !== "ok";

const factoryStats = computed(() => {
  if (!factoryOnly.value) return null;
  const all = realLines.value;
  return {
    wait: all.filter((l) => l.todo.some((t) => t !== "make")).length,
    active: all.filter(isFactoryActive).length,
    ok: all.filter((l) => roleTone(l, me.value).key === "ok").length,
    urgent: all.filter((l) => isFactoryUrgent(l)).length,
  };
});

const stageCards = computed(() => {
  if (!me.value || factoryOnly.value) return null;
  const all = realLines.value;
  return [
    { key: "sales" as const, label: "منتظر تأیید مدیر فروش", count: all.filter((l) => l.stage === "sales").length, cls: "bg-violet-50 border-violet-300 hover:border-violet-500 text-violet-900", dot: "bg-violet-500", ring: "ring-violet-500" },
    { key: "support" as const, label: "منتظر تأیید پشتیبانی", count: all.filter((l) => l.stage === "support").length, cls: "bg-indigo-50 border-indigo-300 hover:border-indigo-500 text-indigo-900", dot: "bg-indigo-500", ring: "ring-indigo-500" },
    { key: "ceo" as const, label: "منتظر تأیید مدیرعامل", count: all.filter((l) => l.stage === "ceo").length, cls: "bg-fuchsia-50 border-fuchsia-300 hover:border-fuchsia-500 text-fuchsia-900", dot: "bg-fuchsia-500", ring: "ring-fuchsia-500" },
    { key: "produce" as const, label: "منتظر تولید / تأمین", count: all.filter(isProducing).length, cls: "bg-sky-50 border-sky-300 hover:border-sky-500 text-sky-900", dot: "bg-sky-500", ring: "ring-sky-500" },
    { key: "ship" as const, label: "منتظر ارسال / تحویل", count: all.filter(isShipping).length, cls: "bg-amber-50 border-amber-300 hover:border-amber-500 text-amber-900", dot: "bg-amber-500", ring: "ring-amber-500" },
  ];
});

function toggleQuick(k: Exclude<QuickKey, "">) {
  fQuick.value = fQuick.value === k ? "" : k;
  if (fQuick.value) filter.value = "all";
}
watch(filter, (v) => { if (v !== "all") fQuick.value = ""; });

const shown = computed(() => {
  const f = FILTERS.find((x) => x.key === filter.value) ?? FILTERS[1];
  const term = q.value.trim();
  // A search looks through every real sheet, whichever tab is open.
  return lines.value.filter((l) => {
    if (!passes(l)) return false;
    if (term && f.key !== "demo" ? l.is_demo : !f.test(l)) return false;
    if (fQuick.value) {
      if (l.is_demo) return false;
      if (fQuick.value === "wait" && !l.todo.some((t) => t !== "make")) return false;
      if (fQuick.value === "active" && !isFactoryActive(l)) return false;
      if (fQuick.value === "ok" && roleTone(l, me.value).key !== "ok") return false;
      if (fQuick.value === "urgent" && !isFactoryUrgent(l)) return false;
      if (fQuick.value === "sales" && l.stage !== "sales") return false;
      if (fQuick.value === "support" && l.stage !== "support") return false;
      if (fQuick.value === "ceo" && l.stage !== "ceo") return false;
      if (fQuick.value === "produce" && !isProducing(l)) return false;
      if (fQuick.value === "ship" && !isShipping(l)) return false;
    }
    if (term && !`${l.sheet_number} ${l.customer_name} ${l.product_label} ${l.marketer_name} ${l.print_text} ${l.note}`.includes(term)) return false;
    return true;
  }).sort((a, b) => order.value.by(a, b) || b.sheet - a.sheet || a.row - b.row);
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

/** Colour-coded row highlights; off by default. */
const COLORED = "orders.colored";
const colored = ref(localStorage.getItem(COLORED) === "1");
watch(colored, (v) => localStorage.setItem(COLORED, v ? "1" : "0"));

/** Ordered by the row itself, sheets no longer hold together. */
const asTable = computed(() => flat.value || order.value.flat);

const open = computed(() => lines.value.find((l) => l.id === openId.value) ?? null);
const sign = useSigning(shown, () => load());

const forFactory = (l: Line) =>
  // Cancelled after the factory had started: it must see that it was.
  (["execution", "done"].includes(l.stage) || (l.stage === "cancelled" && (l.jobs ?? []).some((j) => j.has_runs || j.produced))) &&
  !l.bought &&
  (l.allocation.factory + l.allocation.produce > 0 || (l.jobs ?? []).some((j) => j.process === "slitting"));

async function load() {
  try {
    const [m, ls, demo, ds, dds] = await Promise.all([
      ordersApi.me(), ordersApi.lines(), ordersApi.lines({ demo: "1" }),
      ordersApi.sheets({ mine: "1" }), ordersApi.sheets({ mine: "1", demo: "1" }),
    ]);
    me.value = m;
    const all = [...ls, ...demo];
    lines.value = factoryOnly.value ? all.filter(forFactory) : all;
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
  <div class="space-y-3 max-w-6xl" :data-factory="factoryStats ? true : undefined">
    <!-- toolbar -->
    <div class="flex flex-wrap items-center gap-2">
      <div data-tour="ord-tabs" class="flex gap-1 bg-surface rounded-xl shadow-soft p-1 w-full lg:w-auto overflow-x-auto no-scrollbar">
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
      <input v-model="q" data-tour="ord-search" placeholder="جستجوی مشتری، شماره یا کالا" class="bg-surface shadow-soft rounded-xl px-3 py-2 text-base lg:text-sm outline-none flex-1 min-w-[160px]" />
      <button data-tour="ord-report" class="bg-surface shadow-soft text-ink rounded-xl px-4 py-2 text-sm" @click="router.push({ name: 'orders-report', query: params })">گزارش</button>
      <button v-if="me?.can_create" data-tour="ord-new" class="bg-panel text-white rounded-xl px-4 py-2 text-sm" @click="router.push({ name: 'orders-new' })">
        برگه سفارش جدید
      </button>
    </div>

    <OrderFilters v-model:colored="colored" data-tour="ord-filters" :priv="me?.sees_private" :f="by" :reps="reps" :active="active" :quick-active="!!fQuick" title="فیلتر و مرتب‌سازی" @clear="clear(); fQuick = ''">
      <select v-model="sort" class="sel" aria-label="مرتب‌سازی">
        <option v-for="s in SORTS" :key="s.key" :value="s.key">مرتب: {{ s.label }}</option>
      </select>
      <template v-if="!loading && (factoryStats || stageCards)" #cards>
        <!-- factory manager 4-card status strip -->
        <div v-if="factoryStats" data-tour="ord-cards-factory" class="space-y-1.5">
          <div v-if="fQuick" class="flex items-center justify-end">
            <button type="button" class="inline-flex items-center gap-1 rounded-full bg-slate-200/80 hover:bg-slate-300/80 text-ink px-2.5 py-0.5 text-xs font-medium" @click="fQuick = ''">
              <span>حذف فیلتر</span>
              <span aria-hidden="true" class="text-sm leading-none">×</span>
            </button>
          </div>
          <div class="grid grid-cols-2 lg:grid-cols-4 gap-2.5">
            <button
              type="button"
              class="text-right rounded-2xl border-2 px-4 py-3 transition-all shadow-soft bg-amber-50 border-amber-300 hover:border-amber-500"
              :class="fQuick === 'wait' ? 'ring-2 ring-amber-500' : ''"
              @click="toggleQuick('wait')"
            >
              <div class="flex items-center justify-between">
                <span class="text-xs font-bold text-amber-800">منتظر اقدام شما</span>
                <span v-if="fQuick === 'wait'" class="w-5 h-5 rounded-full bg-amber-600 text-white text-xs flex items-center justify-center leading-none" aria-label="حذف فیلتر">×</span>
                <span v-else class="w-2.5 h-2.5 rounded-full bg-amber-500" :class="factoryStats.wait ? 'animate-pulse' : ''" />
              </div>
              <p class="text-2xl font-extrabold text-amber-900 mt-1 tabular-nums">{{ fa(factoryStats.wait) }}</p>
              <p class="text-[11px] text-amber-700/80 mt-0.5">برنامه‌ریزی یا ارسال بار</p>
            </button>

            <button
              type="button"
              class="text-right rounded-2xl border-2 px-4 py-3 transition-all shadow-soft bg-sky-50 border-sky-300 hover:border-sky-500"
              :class="fQuick === 'active' ? 'ring-2 ring-sky-500' : ''"
              @click="toggleQuick('active')"
            >
              <div class="flex items-center justify-between">
                <span class="text-xs font-bold text-sky-800">در حال تولید</span>
                <span v-if="fQuick === 'active'" class="w-5 h-5 rounded-full bg-sky-600 text-white text-xs flex items-center justify-center leading-none" aria-label="حذف فیلتر">×</span>
                <span v-else class="w-2.5 h-2.5 rounded-full bg-sky-500" />
              </div>
              <p class="text-2xl font-extrabold text-sky-900 mt-1 tabular-nums">{{ fa(factoryStats.active) }}</p>
              <p class="text-[11px] text-sky-700/80 mt-0.5">سفارش‌های فعال کارخانه</p>
            </button>

            <button
              type="button"
              class="text-right rounded-2xl border-2 px-4 py-3 transition-all shadow-soft bg-emerald-50 border-emerald-300 hover:border-emerald-500"
              :class="fQuick === 'ok' ? 'ring-2 ring-emerald-500' : ''"
              @click="toggleQuick('ok')"
            >
              <div class="flex items-center justify-between">
                <span class="text-xs font-bold text-emerald-800">تکمیل‌شده / ارسال‌شده</span>
                <span v-if="fQuick === 'ok'" class="w-5 h-5 rounded-full bg-emerald-600 text-white text-xs flex items-center justify-center leading-none" aria-label="حذف فیلتر">×</span>
                <span v-else class="w-2.5 h-2.5 rounded-full bg-emerald-500" />
              </div>
              <p class="text-2xl font-extrabold text-emerald-900 mt-1 tabular-nums">{{ fa(factoryStats.ok) }}</p>
              <p class="text-[11px] text-emerald-700/80 mt-0.5">تولید کامل، ارسال یا تحویل</p>
            </button>

            <button
              type="button"
              class="text-right rounded-2xl border-2 px-4 py-3 transition-all shadow-soft bg-rose-50 border-rose-300 hover:border-rose-500"
              :class="fQuick === 'urgent' ? 'ring-2 ring-rose-500' : ''"
              @click="toggleQuick('urgent')"
            >
              <div class="flex items-center justify-between">
                <span class="text-xs font-bold text-rose-800">فوری / تأخیری</span>
                <span v-if="fQuick === 'urgent'" class="w-5 h-5 rounded-full bg-rose-600 text-white text-xs flex items-center justify-center leading-none" aria-label="حذف فیلتر">×</span>
                <span v-else class="w-2.5 h-2.5 rounded-full bg-rose-500" />
              </div>
              <p class="text-2xl font-extrabold text-rose-900 mt-1 tabular-nums">{{ fa(factoryStats.urgent) }}</p>
              <p class="text-[11px] text-rose-700/80 mt-0.5">اولویت بالا یا موعد گذشته</p>
            </button>
          </div>
        </div>

        <!-- stage-based status strip for specialists & other managers -->
        <div v-else-if="stageCards" data-tour="ord-cards" class="space-y-1.5">
          <div v-if="fQuick" class="flex items-center justify-end">
            <button type="button" class="inline-flex items-center gap-1 rounded-full bg-slate-200/80 hover:bg-slate-300/80 text-ink px-2.5 py-0.5 text-xs font-medium" @click="fQuick = ''">
              <span>حذف فیلتر</span>
              <span aria-hidden="true" class="text-sm leading-none">×</span>
            </button>
          </div>
          <div class="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2">
            <button
              v-for="c in stageCards" :key="c.key" type="button"
              class="text-right rounded-2xl border-2 px-3.5 py-2.5 transition-all shadow-soft"
              :class="[c.cls, fQuick === c.key ? `ring-2 ${c.ring}` : '']"
              @click="toggleQuick(c.key)"
            >
              <div class="flex items-center justify-between gap-1">
                <span class="text-xs font-bold leading-snug">{{ c.label }}</span>
                <span v-if="fQuick === c.key" class="w-5 h-5 shrink-0 rounded-full bg-panel text-white text-xs flex items-center justify-center leading-none" aria-label="حذف فیلتر">×</span>
                <span v-else class="w-2.5 h-2.5 shrink-0 rounded-full" :class="c.dot" />
              </div>
              <p class="text-2xl font-extrabold mt-1 tabular-nums">{{ fa(c.count) }}</p>
            </button>
          </div>
        </div>
      </template>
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
        <LineRow v-for="l in shown" :key="l.id" :line="l" :sign="sign" :me="me" :colored="colored" with-sheet :selected="openId === l.id" @open="openId = l.id" @changed="load" />
      </section>
      <section v-for="(g, i) in asTable ? [] : groups" :key="g.id" class="bg-surface rounded-card shadow-soft overflow-hidden">
        <button
          data-tour="ord-group"
          class="w-full flex items-center gap-3 px-4 py-2 text-xs text-slate-500 hover:text-ink"
          :class="colored ? (g.rows.some((r) => r.todo.some((t) => t !== 'make')) ? 'bg-amber-50/90 border-b border-amber-200/70' : g.rows.every((r) => r.stage === 'done') ? 'bg-emerald-50/80 border-b border-emerald-200/70' : 'bg-slate-50') : 'bg-slate-50'"
          @click="router.push({ name: 'orders-sheet', params: { id: g.id } })"
        >
          <span class="font-bold text-sm" :class="g.demo ? 'text-violet-700' : 'text-ink'">{{ sheetLabel(g.number, g.demo) }}</span>
          <span class="truncate">{{ g.rows[0].created_by_name }} · {{ g.rows[0].channel_label }}</span>
          <span v-if="colored && g.rows.some((r) => r.todo.some((t) => t !== 'make'))" class="rounded-full bg-amber-500 text-white px-2 py-0.5 text-[11px] font-bold">منتظر شما</span>
          <span v-else-if="colored && g.rows.every((r) => r.stage === 'done')" class="rounded-full bg-emerald-600 text-white px-2 py-0.5 text-[11px] font-bold">تکمیل‌شده ✓</span>
          <span class="flex-1" />
          <span class="whitespace-nowrap">باز کردن برگه</span>
        </button>
        <OrderHead v-if="!i" :ticks="g.rows.some(sign.canPick)" />
        <LineRow v-for="l in g.rows" :key="l.id" :line="l" :sign="sign" :me="me" :colored="colored" :selected="openId === l.id" @open="openId = l.id" @changed="load" />
      </section>
      <SigningBar :sign="sign" />
    </template>

    <LineDrawer v-if="open" :line="open" @close="openId = null" @changed="load" />
  </div>
</template>
