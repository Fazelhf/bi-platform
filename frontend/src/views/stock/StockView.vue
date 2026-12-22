<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from "vue";
import { errorText } from "@/api/orders";
import { STORES, stockApi, storeLabel, type Attention, type Home, type Kind, type Move, type StockItem, type StockOptions, type Store } from "@/api/stock";
import { confirm, toast } from "@/composables/useUi";
import { useAuthStore } from "@/stores/auth";
import { faDigits } from "@/utils/jalali";
import { fa } from "@/components/orders/format";
import AccessSwitch from "@/components/admin/AccessSwitch.vue";
import ExcelImport from "@/components/ExcelImport.vue";
import JalaliDateField from "@/components/JalaliDateField.vue";
import Skeleton from "@/components/Skeleton.vue";
import AttentionList from "@/components/stock/AttentionList.vue";
import ItemDrawer from "@/components/stock/ItemDrawer.vue";
import MovesList from "@/components/stock/MovesList.vue";
import ReceiveForm from "@/components/stock/ReceiveForm.vue";

/**
 * انبار. A size is the shelf («۷۹×۳۵»); under it every kind of that size —
 * grammage, paper, colour — with what is free in each store.
 */
type Tab = "stock" | "attention" | "moves";
const tab = ref<Tab>("stock");
const home = ref<Home | null>(null);
const options = ref<StockOptions | null>(null);
const attention = ref<Attention[] | null>(null);
const opened = ref<number | null>(null);
const receiving = ref<{ item: StockItem | null; store?: Store } | null>(null);
const drawer = ref<InstanceType<typeof ItemDrawer> | null>(null);

const canWrite = computed(() => !!home.value && (home.value.rights.tehran || home.value.rights.factory));
const started = computed(() => Object.fromEntries((home.value?.stores ?? []).map((s) => [s.code, !!s.live_at])) as Record<Store, boolean>);
const pending = computed(() => (home.value?.stores ?? []).filter((s) => !s.live_at));

async function load() {
  try {
    home.value = await stockApi.home();
    if (!home.value.on) return;
    if (tab.value === "attention") attention.value = await stockApi.attention();
    if (tab.value === "moves") await loadMoves();
  } catch (e) { toast.error(errorText(e)); }
}
async function loadOptions() { if (home.value?.on) options.value = await stockApi.options().catch(() => null); }
onMounted(async () => { await load(); await loadOptions(); });
watch(tab, load);
async function changed() { await Promise.all([load(), loadOptions(), drawer.value?.load()]); }

/** The whole module, on or off: off, no order, production or load touches it. */
const auth = useAuthStore();
const turning = ref(false);
async function turn(on: boolean) {
  if (!(await confirm(on ? {
    title: "روشن کردن انبار",
    message: "انبار برای پشتیبانی و کارخانه باز می‌شود. موجودی هر انبار بعد از شمارش اولیه و «شروع انبار» به سفارش‌ها وصل می‌شود.",
    okText: "روشن شود",
  } : {
    title: "خاموش کردن انبار",
    message: "انبار از منوی همه برداشته می‌شود و دیگر به سفارش، تولید و ارسال کاری ندارد. موجودی ثبت‌شده پاک نمی‌شود و با روشن کردن دوباره برمی‌گردد.",
    okText: "خاموش شود",
  }))) return;
  turning.value = true;
  try {
    await stockApi.turn(on);
    toast.success(on ? "انبار روشن شد" : "انبار خاموش شد");
    opened.value = receiving.value = null;
    tab.value = "stock";
    await Promise.all([load(), auth.fetchMe()]);
    await loadOptions();
  } catch (e) { toast.error(errorText(e)); }
  finally { turning.value = false; }
}

async function start(store: Store) {
  if (!(await confirm({
    title: `شروع ${storeLabel(store)}`,
    message: "از این لحظه هر سفارش، تولید و ارسال، موجودی این انبار را خودش کم و زیاد می‌کند. اگر بعد از شمارش چیزی ارسال یا وارد شده، اول آن را در موجودی اصلاح کنید.",
    okText: "شمارش کامل است، شروع شود",
  }))) return;
  try { await stockApi.start(store); toast.success(`${storeLabel(store)} شروع شد`); await load(); }
  catch (e) { toast.error(errorText(e)); }
}

// -- stock -------------------------------------------------------------------
const f = reactive({ store: "" as Store | "", kind: "" as Kind | "", q: "", empty: false });
const KINDS = [["", "همه"], ["roll", "رول"], ["label", "لیبل"], ["ribbon", "ریبون"]] as const;
const KIND_LABEL: Record<Kind, string> = { roll: "رول", label: "لیبل", ribbon: "ریبون" };
const latin = (s: string) => s.replace(/[۰-۹]/g, (d) => String("۰۱۲۳۴۵۶۷۸۹".indexOf(d))).replace(/ي/g, "ی").replace(/ك/g, "ک").toLowerCase();
const shownStores = computed(() => STORES.filter((s) => !f.store || s.code === f.store));

const items = computed(() => {
  const words = latin(f.q).split(/[\s×x*-]+/).filter(Boolean);
  return (home.value?.items ?? []).filter((i) => {
    if (f.kind && i.kind !== f.kind) return false;
    if (!f.empty && !shownStores.value.some((s) => i[s.code].on_hand || i[s.code].held || i[s.code].low)) return false;
    const text = latin([i.title, i.note, ...i.lots.flatMap((l) => [l.carton_type, l.origin])].join(" "));
    return words.every((w) => text.includes(w));
  });
});
const size = (i: StockItem) => (i.width_mm ? `${KIND_LABEL[i.kind]} ${i.width_mm}×${i.kind === "label" ? i.height_mm : i.length_m}` : i.name);
/** What tells this one from the others of its size. */
const variant = (i: StockItem) => i.title.split(" · ").slice(1);
const groups = computed(() => {
  const out: { title: string; items: StockItem[]; free: Record<Store, number> }[] = [];
  for (const i of items.value) {
    const title = size(i);
    let g = out.find((x) => x.title === title);
    if (!g) out.push(g = { title, items: [], free: { tehran: 0, factory: 0 } });
    g.items.push(i);
    for (const s of STORES) g.free[s.code] += i[s.code].free;
  }
  return out.sort((a, b) => Number(a.items[0].kind !== "roll") - Number(b.items[0].kind !== "roll")
    || (a.items[0].width_mm ?? 0) - (b.items[0].width_mm ?? 0)
    || ((a.items[0].length_m ?? a.items[0].height_mm ?? 0) - (b.items[0].length_m ?? b.items[0].height_mm ?? 0)));
});
const sum = (s: Store, k: "on_hand" | "held" | "free") => items.value.reduce((n, i) => n + i[s][k], 0);
const cartons = (i: StockItem) => [...new Set(i.lots.filter((l) => (!f.store || l.store === f.store) && l.on_hand && l.carton_type).map((l) => l.carton_type))].join("، ");

// -- moves -------------------------------------------------------------------
const m = reactive({ store: "", kind: "", from: "", to: "" });
const moves = ref<Move[] | null>(null);
const kinds = ref<{ value: string; label: string }[]>([]);
const more = ref(false);
async function loadMoves(next = false) {
  const params: Record<string, string> = Object.fromEntries(Object.entries(m).filter(([, v]) => v));
  if (next && moves.value?.length) params.before = String(moves.value[moves.value.length - 1].id);
  try {
    const r = await stockApi.moves(params);
    moves.value = next ? [...(moves.value ?? []), ...r.moves] : r.moves;
    more.value = r.more;
    kinds.value = r.kinds;
  } catch (e) { toast.error(errorText(e)); }
}
watch(m, () => loadMoves());

const TABS = computed(() => [
  { key: "stock" as const, label: "موجودی", n: 0 },
  { key: "attention" as const, label: "نیاز به رسیدگی", n: home.value?.attention ?? 0 },
  { key: "moves" as const, label: "گردش", n: 0 },
]);
</script>

<template>
  <div v-if="home && !home.on" class="max-w-6xl">
    <div class="bg-surface rounded-card shadow-soft px-5 py-10 text-center text-sm">
      <h2 class="font-bold text-ink text-base">انبار خاموش است</h2>
      <p class="text-slate-500 leading-7 mt-1">روی سفارش، تولید و ارسال هیچ اثری ندارد{{ home.can_switch ? " و همکاران آن را در منو نمی‌بینند." : "." }}</p>
      <button v-if="home.can_switch" class="bg-panel text-white rounded-xl px-5 py-2.5 mt-4 disabled:opacity-50" :disabled="turning" @click="turn(true)">
        {{ turning ? "در حال روشن شدن…" : "روشن کردن انبار" }}</button>
    </div>
  </div>
  <div v-else class="space-y-3 max-w-6xl">
    <div class="flex flex-wrap items-center gap-2 text-sm">
      <div class="seg" role="group" aria-label="بخش‌های انبار">
        <button v-for="t in TABS" :key="t.key" :aria-pressed="tab === t.key" @click="tab = t.key">{{ t.label }}
          <span v-if="t.n" class="inline-block min-w-5 rounded-full bg-red-500 text-white text-xs px-1.5 mr-1">{{ fa(t.n) }}</span></button>
      </div>
      <span class="flex-1" />
      <span v-if="home?.can_switch" class="flex items-center gap-2 text-slate-500">انبار روشن است
        <AccessSwitch :on="true" label="انبار" :disabled="turning" @toggle="turn(false)" /></span>
      <template v-if="canWrite">
        <ExcelImport import-key="stock-count" label="شمارش از اکسل" @done="changed" />
        <button class="bg-panel text-white rounded-xl px-4 py-2" @click="receiving = { item: null, store: f.store || undefined }">ورود کالا</button>
      </template>
    </div>

    <div v-for="s in pending" :key="s.code" class="bg-amber-50 text-amber-900 rounded-card px-4 py-3 text-sm flex flex-wrap items-center gap-x-4 gap-y-2">
      <p class="flex-1 min-w-[240px] leading-6">
        <b>{{ s.label }} هنوز شروع نشده.</b>
        {{ s.counted ? "اگر موجودی اولیه کامل است، شروعش کنید تا سفارش‌ها و تولید خودشان آن را کم و زیاد کنند." : "اول موجودی الان را وارد کنید؛ یکی‌یکی با «ورود کالا» یا یک‌جا از اکسل." }}
      </p>
      <button v-if="home?.rights[s.code] && s.counted" class="bg-amber-900 text-white rounded-xl px-4 py-2" @click="start(s.code)">شروع {{ s.label }}</button>
    </div>

    <template v-if="tab === 'stock'">
      <div class="flex flex-wrap items-center gap-2 text-sm">
        <div class="seg" role="group" aria-label="انبار">
          <button :aria-pressed="!f.store" @click="f.store = ''">هر دو انبار</button>
          <button v-for="s in STORES" :key="s.code" :aria-pressed="f.store === s.code" @click="f.store = s.code">{{ s.short }}</button>
        </div>
        <div class="seg" role="group" aria-label="نوع کالا">
          <button v-for="k in KINDS" :key="k[0]" :aria-pressed="f.kind === k[0]" @click="f.kind = k[0]">{{ k[1] }}</button>
        </div>
        <input v-model="f.q" type="search" class="fld flex-1 min-w-[180px]" placeholder="جستجو: ۷۹ ۳۵ کانارکس هانسول" aria-label="جستجوی کالا" />
      </div>

      <div v-if="!home" class="space-y-2"><Skeleton v-for="i in 6" :key="i" class="h-14 rounded-card" /></div>
      <p v-else-if="!groups.length" class="bg-surface rounded-card shadow-soft px-4 py-10 text-center text-sm text-slate-500">
        {{ f.q || f.kind || f.store ? "با این جستجو کالایی در انبار نیست." : "هنوز کالایی در انبار ثبت نشده است." }}
      </p>
      <div v-else class="bg-surface rounded-card shadow-soft text-sm overflow-hidden">
        <div class="cols text-xs text-slate-500 bg-slate-50 px-4 py-2.5" :class="f.store ? 'one' : ''">
          <span>کالا</span><span class="hidden lg:block">کارتن</span>
          <span v-for="s in shownStores" :key="s.code" class="text-left">{{ f.store ? "آزاد" : s.short }}<b class="block text-ink text-sm">{{ fa(sum(s.code, "free")) }}</b></span>
        </div>
        <section v-for="g in groups" :key="g.title" class="border-t border-slate-200">
          <!-- A size with one kind in it needs no heading of its own. -->
          <h3 v-if="g.items.length > 1" class="cols px-4 py-2 bg-slate-50/60 font-bold text-ink" :class="f.store ? 'one' : ''">
            <span>{{ faDigits(g.title) }}</span><span class="hidden lg:block" />
            <span v-for="s in shownStores" :key="s.code" class="text-left tabular-nums">{{ fa(g.free[s.code]) }}</span>
          </h3>
          <button v-for="i in g.items" :key="i.id" class="cols w-full text-right px-4 py-2.5 hover:bg-slate-50 items-start" :class="[f.store ? 'one' : '', g.items.length > 1 ? 'border-t border-slate-100' : '']" @click="opened = i.id">
            <span class="min-w-0">
              <b v-if="g.items.length === 1" class="inline-block text-ink ml-2">{{ faDigits(g.title) }}</b>
              <span class="text-ink">{{ faDigits(variant(i).join(" · ")) || "ساده" }}</span>
              <span class="block lg:hidden text-xs text-slate-500 mt-0.5">{{ faDigits(cartons(i)) }}</span>
            </span>
            <span class="hidden lg:block text-slate-500 truncate">{{ faDigits(cartons(i)) }}</span>
            <span v-for="s in shownStores" :key="s.code" class="text-left tabular-nums">
              <b :class="i[s.code].free < 0 || i[s.code].low ? 'text-red-600' : i[s.code].free ? 'text-ink' : 'text-slate-300 font-normal'">{{ fa(i[s.code].free) }}</b>
              <span v-if="i[s.code].held" class="block text-xs text-amber-700">{{ fa(i[s.code].held) }} رزرو</span>
            </span>
          </button>
        </section>
      </div>
      <p class="text-xs text-slate-500 px-1">عددها رول آزاد است: موجودی منهای رزرو سفارش‌ها.</p>
    </template>

    <template v-else-if="tab === 'attention'">
      <Skeleton v-if="!attention || !home" class="h-32 rounded-card" />
      <AttentionList v-else :rows="attention" :rights="home.rights" @open="(id) => (opened = id)" @changed="changed" />
    </template>

    <template v-else>
      <div class="flex flex-wrap items-center gap-2 text-sm">
        <select v-model="m.store" class="fld" aria-label="انبار"><option value="">هر دو انبار</option><option v-for="s in STORES" :key="s.code" :value="s.code">{{ s.label }}</option></select>
        <select v-model="m.kind" class="fld" aria-label="نوع گردش"><option value="">همه‌ی گردش‌ها</option><option v-for="k in kinds" :key="k.value" :value="k.value">{{ k.label }}</option></select>
        <div class="w-36"><JalaliDateField v-model="m.from" placeholder="از تاریخ" /></div>
        <div class="w-36"><JalaliDateField v-model="m.to" placeholder="تا تاریخ" /></div>
      </div>
      <Skeleton v-if="!moves" class="h-32 rounded-card" />
      <div v-else class="bg-surface rounded-card shadow-soft px-4 py-1">
        <p v-if="!moves.length" class="py-10 text-center text-sm text-slate-500">گردشی ثبت نشده است.</p>
        <MovesList v-else :moves="moves" @open="(id) => (opened = id)" />
        <button v-if="more" class="w-full py-3 text-sm text-sky-700 border-t border-slate-100" @click="loadMoves(true)">قدیمی‌ترها</button>
      </div>
    </template>

    <ItemDrawer v-if="opened" :id="opened" ref="drawer" :started="started" @close="opened = null" @changed="load"
      @receive="(store) => (receiving = { item: home?.items.find((i) => i.id === opened) ?? null, store })" />
    <ReceiveForm v-if="receiving && home" :rights="home.rights" :options="options" :started="started" :item="receiving.item" :store="receiving.store"
      @close="receiving = null" @saved="changed" />
  </div>
</template>

<style scoped>
.seg { @apply flex bg-slate-100 rounded-xl p-1; }
.seg button { @apply px-3 py-1 rounded-lg text-slate-500 whitespace-nowrap; }
.seg button[aria-pressed="true"] { @apply bg-surface text-ink font-bold shadow-soft; }
.fld { @apply bg-surface rounded-xl px-3 py-2 text-base lg:text-sm text-ink outline-none focus:ring-2 focus:ring-slate-300; }
.cols { display: grid; gap: 0 0.75rem; grid-template-columns: minmax(0, 1fr) 72px 72px; }
.cols.one { grid-template-columns: minmax(0, 1fr) 90px; }
@media (min-width: 1024px) {
  .cols { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) 110px 110px; }
  .cols.one { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) 110px; }
}
</style>
