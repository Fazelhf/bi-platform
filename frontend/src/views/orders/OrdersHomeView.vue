<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { errorText, ordersApi, type Line, type Me, type SheetSummary } from "@/api/orders";
import { confirm, toast } from "@/composables/useUi";
import LineRow from "@/components/orders/LineRow.vue";
import LineDrawer from "@/components/orders/LineDrawer.vue";
import Skeleton from "@/components/Skeleton.vue";
import EmptyState from "@/components/EmptyState.vue";
import { fa, sheetLabel } from "@/components/orders/format";

/**
 * سفارش‌ها — one page for everyone on the chain.
 *
 * Rows are grouped by the sheet they were sent on, and read like the paper
 * form. What is waiting on *you* comes first and is pre-selected; one click
 * on a row opens everything about it beside the list.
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

const FILTERS = [
  { key: "mine", label: "منتظر من", test: (l: Line) => !l.is_demo && (!!l.my_role || (l.stage === "revision" && l.editable)) },
  { key: "review", label: "در جریان تأیید", test: (l: Line) => !l.is_demo && ["sales", "support", "ceo"].includes(l.stage) },
  { key: "execution", label: "تولید و ارسال", test: (l: Line) => !l.is_demo && l.stage === "execution" },
  { key: "done", label: "تحویل‌شده", test: (l: Line) => !l.is_demo && l.stage === "done" },
  { key: "closed", label: "برگشتی، رد، لغو", test: (l: Line) => !l.is_demo && ["revision", "rejected", "cancelled"].includes(l.stage) },
  { key: "all", label: "همه", test: (l: Line) => !l.is_demo },
  // Demo rows live here only: not in «منتظر من», not in the badge.
  { key: "demo", label: "دمو", test: (l: Line) => l.is_demo },
];
const counts = computed(() => Object.fromEntries(FILTERS.map((f) => [f.key, lines.value.filter(f.test).length])));
/** The «دمو» tab exists only while there are demo rows; once they are all deleted it goes. */
const tabs = computed(() => FILTERS.filter((f) => f.key !== "demo" || counts.value.demo > 0));

const shown = computed(() => {
  const f = FILTERS.find((x) => x.key === filter.value) ?? FILTERS[FILTERS.length - 1];
  const term = q.value.trim();
  return lines.value.filter((l) => f.test(l) && (!term ||
    `${l.sheet_number} ${l.customer_name} ${l.product_label} ${l.marketer_name} ${l.print_text} ${l.note}`.includes(term)));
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

const open = computed(() => lines.value.find((l) => l.id === openId.value) ?? null);
const signable = computed(() => shown.value.filter((l) => l.my_role && l.stage !== "support"));

async function load() {
  try {
    const [m, ls, demo, ds, dds] = await Promise.all([
      ordersApi.me(), ordersApi.lines(), ordersApi.lines({ demo: "1" }),
      ordersApi.sheets({ mine: "1" }), ordersApi.sheets({ mine: "1", demo: "1" }),
    ]);
    me.value = m;
    lines.value = [...ls, ...demo];
    drafts.value = [...ds, ...dds].filter((s) => !s.number);
    if (!filter.value || (filter.value === "demo" && !counts.value.demo)) filter.value = counts.value.mine ? "mine" : "review";
  } finally {
    loading.value = false;
  }
}

async function signAll() {
  if (!(await confirm({ title: "تأیید یکجا", message: `${fa(signable.value.length)} ردیف به نام شما امضا می‌شود.`, okText: "تأیید همه" }))) return;
  try {
    await ordersApi.decide(signable.value.map((l) => ({ line: l.id, action: "approve" as const })));
    toast.success("امضا شد");
    await load();
  } catch (e) {
    toast.error(errorText(e));
  }
}

watch(filter, (f) => router.replace({ query: { ...route.query, f } }));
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
      <button v-if="me?.can_create" class="bg-panel text-white rounded-xl px-4 py-2 text-sm" @click="router.push({ name: 'orders-new' })">
        برگه سفارش جدید
      </button>
    </div>

    <!-- drafts -->
    <div v-if="drafts.length" class="flex flex-wrap items-center gap-2 text-sm text-slate-500 px-1">
      <span>پیش‌نویس‌های شما:</span>
      <button v-for="s in drafts" :key="s.id" class="bg-surface shadow-soft rounded-lg px-2.5 py-1 hover:text-ink" @click="router.push({ name: 'orders-edit', params: { id: s.id } })">
        {{ s.customers[0] ?? "بی‌نام" }} · {{ fa(s.rolls) }} رول
      </button>
    </div>

    <div v-if="loading" class="space-y-2"><Skeleton v-for="i in 4" :key="i" class="h-24 rounded-card" /></div>

    <template v-else>
      <div v-if="filter === 'mine' && signable.length > 1" class="flex flex-wrap items-center gap-3 bg-amber-50 rounded-xl px-4 py-2.5 text-sm text-amber-900">
        <span>{{ fa(signable.length) }} ردیف منتظر امضای شماست. برای دیدن جزئیات روی هر ردیف بزنید، یا همه را یکجا تأیید کنید.</span>
        <span class="flex-1" />
        <button class="bg-emerald-600 text-white rounded-lg px-3 py-1.5" @click="signAll">تأیید همه</button>
      </div>

      <EmptyState
        v-if="!groups.length"
        :title="filter === 'mine' ? 'چیزی منتظر شما نیست' : 'ردیفی نیست'"
        :hint="filter === 'mine' ? 'هر سفارشی که امضای شما را لازم داشته باشد اینجا می‌آید.' : 'فیلتر دیگری را امتحان کنید.'"
      />

      <section v-for="g in groups" :key="g.id" class="bg-surface rounded-card shadow-soft overflow-hidden">
        <button class="w-full flex items-center gap-3 px-4 py-2 text-xs text-slate-500 bg-slate-50 hover:text-ink" @click="router.push({ name: 'orders-sheet', params: { id: g.id } })">
          <span class="font-bold text-sm" :class="g.demo ? 'text-violet-700' : 'text-ink'">{{ sheetLabel(g.number, g.demo) }}</span>
          <span>{{ g.number }}</span>
          <span class="flex-1" />
          <span>باز کردن برگه</span>
        </button>
        <LineRow v-for="l in g.rows" :key="l.id" :line="l" :selected="openId === l.id" @open="openId = l.id" />
      </section>
    </template>

    <LineDrawer v-if="open" :line="open" @close="openId = null" @changed="load" />
  </div>
</template>
