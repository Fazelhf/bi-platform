<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import {
  sales2Api, type LedgerBookFilter, type LedgerReport, type LedgerRow,
} from "@/api/sales2";
import JalaliDateField from "@/components/JalaliDateField.vue";
import Skeleton from "@/components/Skeleton.vue";
import EmptyState from "@/components/EmptyState.vue";
import { apiError } from "@/components/crm/formError";
import { prompt, toast } from "@/composables/useUi";
import { faDigits, isoToJalali, todayIso } from "@/utils/jalali";
import LedgerImportPanel from "./LedgerImportPanel.vue";
import { useAuthStore } from "@/stores/auth";
import LedgerAccountPanel from "./LedgerAccountPanel.vue";
import LedgerHistoryPanel from "./LedgerHistoryPanel.vue";
import {
  MIN_STEPS, NO_FILTERS, activeCount, marketerOf, applyFilters, financeDiff, loadView, saveView, sortRows, totalsOf,
  type LedgerFilters, type SortDir, type SortKey,
} from "./ledgerView";

/**
 * مطالبات طبق دفتر آرپا — «گزارش وصولی», computed instead of typed.
 *
 * Each book's «بدهکاران تجاری» export from آرپا is brought in whole; every
 * دریافت settles the فاکتور its description names, and what is left of each
 * فاکتور is put in the column of its month. «رسمی» (دفتر اصلی / پیشگامان)
 * and «غیر رسمی» (رول مارکت) are separate books; «هر دو» adds them.
 *
 * Looking: every column sorts on a click; the filter bar narrows by side,
 * size, age, finance's report, marketer, CRM link and account 001, and the
 * totals follow what is on screen. The view is remembered on this browser.
 *
 * Changing — imports, the ignore list, اصلاح حسابدار, deleting — is for
 * finance and the system admin only (`can_manage`), on مالی › مطالبات; each
 * change can be undone for 72 hours from «تاریخچه و بازگردانی».
 *
 * `readonly` is فروش ۲'s list behind its charts: no changing at all, opened
 * on the `preset` the chart clicked, with a way back.
 */
const props = defineProps<{
  readonly?: boolean;
  preset?: {
    title: string; book?: LedgerBookFilter; filters?: Partial<LedgerFilters>;
    sortKey?: SortKey; sortDir?: SortDir; asOf?: string; months?: number; ignored?: boolean;
  };
}>();
const emit = defineEmits<{ (e: "back"): void }>();
const FA = new Intl.NumberFormat("fa-IR");
const fa = (v: number | string | null | undefined) => FA.format(Math.round(Number(v ?? 0)));
const blank = (v: number | string | null | undefined) => (Number(v ?? 0) ? fa(v) : "");
/** A balance as آرپا prints it: the amount, and «بد» (بدهکار) or «بس» (بستانکار). */
const bal = (v: number | string | null | undefined) => {
  const n = Math.round(Number(v ?? 0));
  return n ? `${FA.format(Math.abs(n))} ${n > 0 ? "بد" : "بس"}` : "۰";
};
const balBlank = (v: number | string | null | undefined) => (Number(v ?? 0) ? bal(v) : "");
/** A tile figure: in میلیارد once it is that large; the exact amount goes in the tooltip. */
const short = (v: number | string | null | undefined, signed = false) => {
  const n = Math.round(Number(v ?? 0));
  const side = signed && n ? (n > 0 ? " بد" : " بس") : "";
  const a = signed ? Math.abs(n) : n;
  if (Math.abs(a) < 1e9) return FA.format(a) + side;
  return new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 1 }).format(a / 1e9) + " میلیارد" + side;
};
const jd = (iso: string | null | undefined) => {
  const j = iso ? isoToJalali(iso) : null;
  return j ? faDigits(`${j.jy}/${String(j.jm).padStart(2, "0")}/${String(j.jd).padStart(2, "0")}`) : "—";
};

const BOOKS: { key: LedgerBookFilter; label: string }[] = [
  { key: "main", label: "رسمی (دفتر اصلی)" },
  { key: "second", label: "غیر رسمی (رول مارکت)" },
  { key: "all", label: "هر دو" },
];

// ---- what the server is asked for ------------------------------------------
const saved = props.readonly ? {} : loadView();
const book = ref<LedgerBookFilter>(props.preset?.book ?? "main");
const asOf = ref(props.preset?.asOf ?? todayIso());
const months = ref(props.preset?.months ?? saved.months ?? 11);
const q = ref("");
const onlyOpen = ref(true);
/** The ignore list itself, to bring a party back. */
const showIgnored = ref(!!props.preset?.ignored);
const data = ref<LedgerReport | null>(null);
const loading = ref(true);
const error = ref("");
const panel = ref<"" | "import" | "history">("");
const selected = ref<LedgerRow | null>(null);
const exporting = ref(false);
const canManage = computed(() => !props.readonly && !!data.value?.can_manage);
// Linking a party to its CRM customer: مالی › مطالبات, by the system admin only.
const auth = useAuthStore();
const canLink = computed(() => !props.readonly && auth.isSystemAdmin);
// Bumped on every reload, so an open history list picks up what was just done.
const stamp = ref(0);

async function load() {
  loading.value = true;
  error.value = "";
  try {
    const first = data.value === null;
    data.value = await sales2Api.ledgerReceivables({
      book: book.value, as_of: asOf.value, months: months.value, q: q.value.trim(), open: onlyOpen.value ? 1 : "",
      ignored: showIgnored.value ? 1 : "",
    });
    stamp.value++;
    // Nothing brought in yet: the import is the only thing to do.
    if (first && canManage.value && !data.value.sources.some((s) => s.imported_at)) panel.value = "import";
  } catch (e) {
    error.value = apiError(e);
  } finally {
    loading.value = false;
  }
}

let timer: ReturnType<typeof setTimeout> | undefined;
watch(q, () => { clearTimeout(timer); timer = setTimeout(load, 300); });
watch([book, asOf, months, onlyOpen, showIgnored], () => { selected.value = null; load(); });
onMounted(load);

// ---- how it is looked at -----------------------------------------------------
const filters = ref<LedgerFilters>({ ...NO_FILTERS, ...(saved.filters ?? {}), ...(props.preset?.filters ?? {}) });
const sortKey = ref<SortKey>(props.preset?.sortKey ?? saved.sortKey ?? "balance");
const sortDir = ref<SortDir>(props.preset?.sortDir ?? saved.sortDir ?? "desc");
const showFilters = ref(!props.readonly && activeCount(filters.value) > 0);
watch([filters, sortKey, sortDir, months], () => props.readonly || saveView({
  filters: filters.value, sortKey: sortKey.value, sortDir: sortDir.value, months: months.value,
}), { deep: true });

const marketers = computed(() => {
  const set = new Set((data.value?.rows ?? []).map(marketerOf).filter(Boolean));
  return [...set].sort((a, b) => a.localeCompare(b, "fa"));
});
const rows = computed(() => {
  if (!data.value) return [];
  const kept = applyFilters(data.value.rows, filters.value, data.value.columns, data.value.finance_as_of);
  return sortRows(kept, sortKey.value, sortDir.value);
});
const totals = computed(() => totalsOf(rows.value, data.value?.columns ?? []));
const nActive = computed(() => activeCount(filters.value));

function sortBy(key: SortKey) {
  if (sortKey.value === key) {
    sortDir.value = sortDir.value === "desc" ? "asc" : "desc";
  } else {
    sortKey.value = key;
    // Names and codes read best A→Z; amounts and dates biggest/newest first.
    sortDir.value = key === "name" || key === "code" ? "asc" : "desc";
  }
}
const arrow = (key: SortKey) => (sortKey.value === key ? (sortDir.value === "desc" ? "▼" : "▲") : "");

function resetFilters() {
  filters.value = { ...NO_FILTERS };
}

/** Quick views: one click sets the filters and the order that answer a question. */
const ALL_PRESETS: { label: string; hint: string; apply: () => void; admin?: boolean }[] = [
  {
    label: "بدهکاران بزرگ", hint: "بدهکار، بیش از ۱ میلیارد، بزرگ‌ترین اول",
    apply: () => { filters.value = { ...NO_FILTERS, side: "debit", min: 1e9 }; sortKey.value = "balance"; sortDir.value = "desc"; },
  },
  {
    label: "معوق بیش از سه ماه", hint: "مانده‌ای قدیمی‌تر از سه ماه اخیر دارند",
    apply: () => { filters.value = { ...NO_FILTERS, age: "old" }; sortKey.value = "oldest_open"; sortDir.value = "asc"; },
  },
  {
    label: "اختلاف با حسابداری", hint: "مانده‌ی آرپا با گزارش وصولی حسابداری نمی‌خواند",
    apply: () => { filters.value = { ...NO_FILTERS, finance: "diff" }; sortKey.value = "diff"; sortDir.value = "desc"; },
  },
  {
    label: "در گزارش حسابداری نیست", hint: "بدهکارند ولی حسابداری نیاورده",
    apply: () => { filters.value = { ...NO_FILTERS, finance: "missing" }; sortKey.value = "balance"; sortDir.value = "desc"; },
  },
  {
    admin: true, label: "بدون مشتری CRM", hint: "بدهکارند ولی به مشتری‌ای در CRM وصل نیستند — در داشبورد و پرونده‌ی مشتری دیده نمی‌شوند",
    apply: () => { filters.value = { ...NO_FILTERS, side: "debit", crm: "unlinked" }; sortKey.value = "balance"; sortDir.value = "desc"; },
  },
  {
    admin: true, label: "اتصال مشکوک", hint: "به مشتری‌ای در CRM وصل‌اند که نامش با نام آرپا نمی‌خواند",
    apply: () => { filters.value = { ...NO_FILTERS, crm: "doubt" }; sortKey.value = "balance"; sortDir.value = "desc"; },
  },
  {
    label: "اصلاح‌شده‌ها", hint: "حساب‌هایی که حسابداری بیرون از آرپا کم یا زیادشان کرده",
    apply: () => { filters.value = { ...NO_FILTERS, adjusted: true }; sortKey.value = "balance"; sortDir.value = "desc"; },
  },
  {
    label: "پیش‌دریافت‌ها", hint: "بستانکار: بیش از بدهی پرداخت کرده‌اند",
    apply: () => { filters.value = { ...NO_FILTERS, side: "credit" }; sortKey.value = "balance"; sortDir.value = "asc"; },
  },
];
const PRESETS = computed(() => ALL_PRESETS.filter((p) => !p.admin || canLink.value));

async function exportXlsx() {
  exporting.value = true;
  try {
    const blob = await sales2Api.ledgerExport({ book: book.value, as_of: asOf.value, months: months.value });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    const j = isoToJalali(asOf.value);
    a.download = `گزارش وصولی ${BOOKS.find((b) => b.key === book.value)?.label} ${j ? `${j.jy}${String(j.jm).padStart(2, "0")}${String(j.jd).padStart(2, "0")}` : ""}.xlsx`;
    a.click();
    URL.revokeObjectURL(url);
  } catch (e) {
    error.value = apiError(e);
  } finally {
    exporting.value = false;
  }
}

const tiles = computed(() => {
  const d = data.value;
  if (!d) return [];
  const t = totals.value;
  type Tile = {
    label: string; value: string; cls: string; sub?: string; hint?: string; active?: boolean; toggle?: () => void;
  };
  const out: Tile[] = [
    {
      label: showIgnored.value ? "مانده‌ی کنار گذاشته‌ها" : "مانده مطالبات", value: short(t.balance, true),
      cls: "text-ink", hint: `${bal(t.balance)} ریال`, sub: `${FA.format(rows.value.length)} طرف حساب`,
    },
    { label: "بیش از سه ماه", value: short(t.old), cls: "text-red-600", hint: `${fa(t.old)} ریال — ماه‌های قبل و هر ستونی پیش از سه ماه اخیر`, sub: "ریال" },
    { label: "پیش دریافت", value: short(t.prepayment), cls: "text-emerald-600", hint: `${fa(t.prepayment)} ریال`, sub: "ریال" },
  ];
  if (d.finance_as_of) {
    const active = filters.value.finance === "missing";
    out.push({
      label: "در گزارش حسابداری نیست", value: `${FA.format(d.counts.not_in_finance)} حساب`,
      cls: d.counts.not_in_finance ? "text-amber-600" : "text-slate-400", sub: `گزارش ${jd(d.finance_as_of)}`,
      hint: `بدهکارند ولی در گزارش وصولی ${jd(d.finance_as_of)} نیامده‌اند (آن گزارش بستانکار ندارد) — بزنید تا فقط همین‌ها بیایند`,
      active, toggle: () => { filters.value = { ...filters.value, finance: active ? "all" : "missing" }; showIgnored.value = false; },
    });
  }
  out.push({
    label: "کنار گذاشته", value: `${FA.format(d.ignored.count)} حساب`, sub: short(d.ignored.balance, true),
    cls: "text-slate-500", hint: `${bal(d.ignored.balance)} ریال — شرکت‌های گروه، اپکس، … بزنید تا فهرستشان بیاید`,
    active: showIgnored.value, toggle: () => { showIgnored.value = !showIgnored.value; },
  });
  return out;
});

/* Several rows at once: tick them, then set aside (or bring back) together. */
const picked = ref<Set<number>>(new Set());
watch(data, () => { picked.value = new Set(); });
const pickedRows = computed(() => rows.value.filter((r) => picked.value.has(r.id)));
const allPicked = computed(() => rows.value.length > 0 && rows.value.every((r) => picked.value.has(r.id)));
function togglePick(r: LedgerRow) {
  const s = new Set(picked.value);
  if (s.has(r.id)) s.delete(r.id); else s.add(r.id);
  picked.value = s;
}
function togglePickAll() {
  picked.value = allPicked.value ? new Set() : new Set(rows.value.map((r) => r.id));
}

/**
 * In the report: set aside the balance as it stands now — if آرپا moves the
 * account on later, the difference comes back here. In the set-aside list:
 * bring back.
 */
async function setAside(list: LedgerRow[]) {
  if (!list.length) return;
  const restore = showIgnored.value;
  const who = list.length === 1 ? `«${list[0].name}»` : `${FA.format(list.length)} حساب`;
  let note = "";
  if (!restore) {
    const sum = list.reduce((s, r) => s + Number(r.prior_balance || 0), 0);
    const why = await prompt({
      title: `کنار گذاشتن ${who}`,
      message: `مانده‌ی فعلی (${bal(sum)}) کنار گذاشته می‌شود. اگر بعداً گردش تازه‌ای بخورد، همان گردش با این توضیح به فهرست برمی‌گردد. چرا مطالبه نیست؟ (اختیاری — مثلاً «شرکت گروه»)`,
      placeholder: "دلیل",
    });
    if (why === null) return;
    note = why.trim();
  }
  try {
    await sales2Api.ledgerIgnore(list.flatMap((x) => x.accounts), !restore, note);
    toast.success(restore ? `${who} به مطالبات برگشت` : `${who} کنار گذاشته شد`);
    if (selected.value && list.some((x) => x.id === selected.value!.id)) selected.value = null;
    load();
  } catch (e) {
    error.value = apiError(e);
  }
}

async function editReason(r: LedgerRow) {
  const why = await prompt({ title: `چرا «${r.name}» کنار گذاشته شده؟`, value: r.ignored_note, placeholder: "دلیل" });
  if (why === null || why.trim() === r.ignored_note) return;
  try {
    await Promise.all(r.accounts.map((id) => sales2Api.saveLedgerAccount(id, { ignored_note: why.trim() })));
    toast.success("توضیح به‌روز شد");
    load();
  } catch (e) {
    error.value = apiError(e);
  }
}

function pick(r: LedgerRow) {
  selected.value = selected.value?.id === r.id ? null : r;
  if (selected.value) requestAnimationFrame(() => document.getElementById("ledger-panel")?.scrollIntoView({ behavior: "smooth", block: "start" }));
}

const SELECT = "bg-slate-100 rounded-lg px-2 py-1.5 text-xs text-ink";
</script>

<template>
  <div class="space-y-4">
    <!-- Behind a chart: what was clicked, and the way back -->
    <div v-if="readonly && preset" class="flex items-center gap-3">
      <button
        class="rounded-xl px-3 py-2 text-sm bg-slate-100 text-slate-700 hover:bg-slate-200 flex items-center gap-1"
        @click="emit('back')"
      >→ بازگشت به نمودارها</button>
      <h2 class="font-bold text-ink">{{ preset.title }}</h2>
    </div>
    <!-- What the figures stand on: each book's آرپا file and finance's sheet -->
    <header class="flex flex-wrap items-end gap-x-6 gap-y-2 px-1">
      <p class="text-xs text-slate-500">از دفتر آرپا؛ هر دریافت با فاکتوری که در شرحش آمده تسویه می‌شود و باقی با قدیمی‌ترین فاکتور باز.</p>
      <span class="flex-1" />
      <div v-if="data" class="flex flex-wrap gap-2 text-xs">
        <span
          v-for="s in data.sources" :key="s.book"
          class="rounded-lg px-2.5 py-1"
          :class="s.imported_at ? 'bg-slate-100 text-slate-600' : 'bg-amber-50 text-amber-700'"
          :title="s.file"
        >
          {{ s.label }}:
          <template v-if="s.imported_at">تا {{ jd(s.last_date) }} · {{ FA.format(s.accounts) }} حساب</template>
          <template v-else>وارد نشده</template>
        </span>
        <span v-if="data.finance_as_of" class="rounded-lg px-2.5 py-1 bg-sky-50 text-sky-700">
          گزارش حسابداری: {{ jd(data.finance_as_of) }}
        </span>
      </div>
    </header>

    <!-- Book · date · actions -->
    <div class="bg-surface rounded-card shadow-soft p-3 flex flex-wrap items-center gap-2">
      <div class="flex rounded-xl bg-slate-100 p-1">
        <button
          v-for="b in BOOKS" :key="b.key"
          class="rounded-lg px-3 py-1.5 text-sm transition"
          :class="book === b.key ? 'bg-surface shadow-sm text-ink font-medium' : 'text-slate-500'"
          @click="book = b.key"
        >{{ b.label }}</button>
      </div>
      <div class="flex items-center gap-2 text-sm text-slate-500">
        منتهی به
        <JalaliDateField v-model="asOf" class="w-40" />
      </div>
      <label class="flex items-center gap-1 text-sm text-slate-500">
        ستون ماه
        <select v-model.number="months" class="bg-slate-100 rounded-lg px-2 py-1.5 text-sm text-ink">
          <option v-for="n in [6, 11, 12, 18, 24]" :key="n" :value="n">{{ FA.format(n) }}</option>
        </select>
      </label>
      <span class="flex-1" />
      <button
        v-if="canManage" class="rounded-xl px-3 py-2 text-sm"
        :class="panel === 'import' ? 'bg-sky-100 text-sky-800' : 'bg-slate-100 text-slate-700'"
        @click="panel = panel === 'import' ? '' : 'import'"
      >ورود فایل‌ها</button>
      <button
        v-if="!readonly" class="rounded-xl px-3 py-2 text-sm"
        :class="panel === 'history' ? 'bg-sky-100 text-sky-800' : 'bg-slate-100 text-slate-700'"
        title="ورود فایل، کنار گذاشتن، حذف — هر کدام تا ۷۲ ساعت برگشت‌پذیر"
        @click="panel = panel === 'history' ? '' : 'history'"
      >↺ تاریخچه و بازگردانی</button>
      <button class="rounded-xl px-4 py-2 text-sm bg-panel text-white" :disabled="exporting" @click="exportXlsx">
        {{ exporting ? "در حال ساخت…" : "خروجی اکسل" }}
      </button>
    </div>

    <LedgerImportPanel v-if="panel === 'import' && canManage" @imported="load" />
    <LedgerHistoryPanel v-if="panel === 'history'" :key="stamp" @close="panel = ''" @changed="load" />

    <div class="grid grid-cols-2 lg:grid-cols-5 gap-3">
      <component
        :is="t.toggle ? 'button' : 'div'" v-for="t in tiles" :key="t.label" :title="t.hint"
        class="bg-surface rounded-card shadow-soft p-4 text-right transition"
        :class="[t.toggle ? 'hover:shadow-md cursor-pointer' : '', t.active ? 'ring-2 ring-sky-400' : '']"
        @click="t.toggle?.()"
      >
        <p class="text-xs text-slate-500 flex items-center gap-1">
          {{ t.label }}
          <span v-if="t.toggle" class="text-[10px] text-sky-600">{{ t.active ? "✓ فیلتر" : "فیلتر" }}</span>
        </p>
        <p class="text-lg font-bold ltr-nums mt-1 whitespace-nowrap" :class="t.cls">{{ t.value }}</p>
        <p v-if="t.sub" class="text-[11px] text-slate-400 mt-0.5">{{ t.sub }}</p>
      </component>
    </div>
    <p v-if="showIgnored" class="bg-slate-100 text-slate-600 text-xs rounded-xl px-3 py-2">
      فهرست کنار گذاشته‌ها: این حساب‌ها مطالبه نیستند و در جمع و خروجی گزارش وصولی نمی‌آیند (در برگه‌ی «کنار گذاشته» اکسل هستند).
      مبلغی که هر حساب در روز کنار گذاشتن داشت اینجا می‌ماند؛ گردش تازه‌ی بعد از آن خودش به فهرست مطالبات برمی‌گردد.
      <template v-if="canManage">با «برگردان» کامل برمی‌گردند؛ روی توضیح بزنید تا عوضش کنید.</template>
    </p>

    <!-- Search · quick views · filters -->
    <div class="bg-surface rounded-card shadow-soft p-3 space-y-3">
      <div class="flex flex-wrap items-center gap-2">
        <input
          v-model="q" placeholder="نام طرف حساب یا کد تفصیل…"
          class="bg-slate-100 rounded-xl px-3 py-2 text-sm text-ink outline-none flex-1 min-w-[200px]"
        />
        <label class="flex items-center gap-2 text-sm text-slate-600">
          <input v-model="onlyOpen" type="checkbox" /> فقط مانده‌دار
        </label>
        <button
          class="rounded-xl px-3 py-2 text-sm flex items-center gap-1"
          :class="showFilters || nActive ? 'bg-sky-100 text-sky-800' : 'bg-slate-100 text-slate-700'"
          @click="showFilters = !showFilters"
        >
          ⚲ فیلترها
          <span v-if="nActive" class="rounded-full bg-sky-600 text-white text-[10px] px-1.5">{{ FA.format(nActive) }}</span>
        </button>
        <button v-if="nActive" class="text-xs text-slate-500 hover:text-red-600" @click="resetFilters">پاک کردن فیلترها ✕</button>
      </div>

      <div class="flex flex-wrap gap-1.5">
        <span class="text-xs text-slate-400 self-center ml-1">نمای سریع:</span>
        <button
          v-for="p in PRESETS" :key="p.label" :title="p.hint"
          class="rounded-full border border-slate-200 px-3 py-1 text-xs text-slate-600 hover:border-sky-400 hover:text-sky-700"
          @click="p.apply()"
        >{{ p.label }}</button>
      </div>

      <div v-if="showFilters" class="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-8 gap-2 border-t border-slate-100 pt-3">
        <label class="space-y-1">
          <span class="block text-[11px] text-slate-500">نوع مانده</span>
          <select v-model="filters.side" :class="SELECT" class="w-full">
            <option value="all">همه</option>
            <option value="debit">بدهکار (بد)</option>
            <option value="credit">بستانکار (بس)</option>
          </select>
        </label>
        <label class="space-y-1">
          <span class="block text-[11px] text-slate-500">حداقل مانده</span>
          <select v-model.number="filters.min" :class="SELECT" class="w-full">
            <option v-for="m in MIN_STEPS" :key="m" :value="m">{{ m ? `${short(m)} ریال` : "بدون حد" }}</option>
          </select>
        </label>
        <label class="space-y-1">
          <span class="block text-[11px] text-slate-500">قدمت بدهی</span>
          <select v-model="filters.age" :class="SELECT" class="w-full">
            <option value="all">همه</option>
            <option value="before">دارای «ماه‌های قبل»</option>
            <option value="old">بیش از سه ماه</option>
            <option value="recent">فقط سه ماه اخیر</option>
          </select>
        </label>
        <label class="space-y-1">
          <span class="block text-[11px] text-slate-500">با گزارش حسابداری</span>
          <select v-model="filters.finance" :class="SELECT" class="w-full" :disabled="!data?.finance_as_of">
            <option value="all">همه</option>
            <option value="same">برابر</option>
            <option value="diff">اختلاف‌دار</option>
            <option value="missing">در گزارش نیست</option>
          </select>
        </label>
        <label class="space-y-1">
          <span class="block text-[11px] text-slate-500">بازاریاب</span>
          <select v-model="filters.marketer" :class="SELECT" class="w-full">
            <option value="">همه</option>
            <option value="—">بدون بازاریاب</option>
            <option v-for="m in marketers" :key="m" :value="m">{{ m }}</option>
          </select>
        </label>
        <label class="space-y-1">
          <span class="block text-[11px] text-slate-500">مشتری CRM</span>
          <select v-model="filters.crm" :class="SELECT" class="w-full">
            <option value="all">همه</option>
            <option value="linked">وصل به مشتری</option>
            <option value="unlinked">مشتری CRM نیست</option>
            <option v-if="canLink" value="doubt">اتصال مشکوک (نام‌ها نمی‌خوانند)</option>
          </select>
        </label>
        <label class="space-y-1">
          <span class="block text-[11px] text-slate-500">اصلاح حسابدار</span>
          <span class="flex items-center gap-2 bg-slate-100 rounded-lg px-2 py-1.5 text-xs text-ink">
            <input v-model="filters.adjusted" type="checkbox" /> فقط اصلاح‌شده
          </span>
        </label>
        <label class="space-y-1">
          <span class="block text-[11px] text-slate-500">حساب ۰۰۱ دفتر اصلی</span>
          <span class="flex items-center gap-2 bg-slate-100 rounded-lg px-2 py-1.5 text-xs text-ink">
            <input v-model="filters.only001" type="checkbox" /> فقط دارای ۰۰۱
          </span>
        </label>
      </div>

      <p class="text-xs text-slate-400">
        {{ FA.format(rows.length) }} از {{ FA.format(data?.rows.length ?? 0) }} طرف حساب · مبالغ به ریال ·
        برای مرتب‌سازی روی عنوان ستون بزنید · برای ریز فاکتورها و دریافت‌ها روی ردیف
      </p>
    </div>

    <LedgerAccountPanel
      v-if="selected" id="ledger-panel" :key="selected.id + book + asOf"
      :accounts="selected.accounts" :customer="selected.customer" :as-of="asOf" :can-manage="canManage" :can-link="canLink"
      @close="selected = null" @changed="load"
    />

    <p v-if="error" class="bg-red-50 text-red-600 text-sm rounded-xl px-3 py-2">{{ error }}</p>
    <div v-if="loading && !data" class="space-y-2"><Skeleton v-for="i in 6" :key="i" class="h-10 rounded-xl" /></div>
    <EmptyState
      v-else-if="data && !data.rows.length"
      :title="showIgnored ? 'کسی کنار گذاشته نشده' : 'هنوز دفتری وارد نشده'"
      :hint="showIgnored ? '' : 'از هر دفتر آرپا گزارش «بدهکاران تجاری» را خروجی بگیرید و از «ورود فایل‌ها» بدهید؛ گزارش وصولی حسابداری هم توضیحات و بازاریاب را می‌آورد.'"
    />
    <EmptyState
      v-else-if="data && !rows.length"
      title="با این فیلترها چیزی نماند"
      hint="یکی از فیلترها را بردارید یا «پاک کردن فیلترها» را بزنید."
    />

    <div v-else-if="data" class="bg-surface rounded-card shadow-soft overflow-auto max-h-[75vh]" :class="loading ? 'opacity-60' : ''">
      <table class="w-full text-xs whitespace-nowrap">
        <thead class="sticky top-0 z-20">
          <tr class="text-slate-500 bg-slate-50 select-none">
            <th class="text-center font-medium px-2 py-3 sticky right-0 bg-slate-50 z-10">
              <input
                v-if="canManage" type="checkbox" class="align-middle accent-sky-600" :checked="allPicked"
                :title="allPicked ? 'برداشتن انتخاب' : 'انتخاب همه‌ی ردیف‌های این فهرست'" @change="togglePickAll"
              />
              <template v-else>ردیف</template>
            </th>
            <th class="text-center font-medium px-2 cursor-pointer hover:text-ink" @click="sortBy('code')">کد تفصیل {{ arrow("code") }}</th>
            <th class="text-right font-medium px-2 sticky right-8 bg-slate-50 z-10 min-w-[180px] cursor-pointer hover:text-ink" @click="sortBy('name')">
              نام طرف حساب {{ arrow("name") }}
            </th>
            <th class="text-center font-medium px-2 cursor-pointer hover:text-ink" title="قدیمی‌ترین فاکتور باز" @click="sortBy('oldest_open')">
              تاریخ {{ arrow("oldest_open") }}
            </th>
            <th
              v-for="(c, k) in data.columns" :key="c.key"
              class="text-center font-medium px-2 cursor-pointer hover:text-ink"
              :class="k === 0 ? 'text-red-600' : k < data.columns.length - 3 ? 'text-amber-700' : ''"
              @click="sortBy(`b:${c.key}`)"
            >{{ c.label }} {{ arrow(`b:${c.key}`) }}</th>
            <th class="text-center font-medium px-2 cursor-pointer hover:text-ink" @click="sortBy('prepayment')">پیش دریافت {{ arrow("prepayment") }}</th>
            <th class="text-center font-medium px-2 text-ink cursor-pointer" @click="sortBy('balance')">مانده (بد / بس) {{ arrow("balance") }}</th>
            <template v-if="book === 'all'">
              <th class="text-center font-medium px-2">رسمی</th>
              <th class="text-center font-medium px-2">غیر رسمی</th>
            </template>
            <th class="text-center font-medium px-2">آرپا</th>
            <th class="text-center font-medium px-2" title="کم یا زیادی که حسابداری بیرون از آرپا ثبت کرده">اصلاح</th>
            <th class="text-center font-medium px-2 cursor-pointer hover:text-ink" @click="sortBy('manual')">گزارش حسابداری {{ arrow("manual") }}</th>
            <th class="text-center font-medium px-2 cursor-pointer hover:text-ink" @click="sortBy('diff')">اختلاف {{ arrow("diff") }}</th>
            <th class="text-right font-medium px-2">توضیحات</th>
            <th class="text-center font-medium px-2">بازاریاب</th>
            <th class="text-center font-medium px-2 cursor-pointer hover:text-ink" @click="sortBy('last_date')">آخرین ردیف {{ arrow("last_date") }}</th>
            <th v-if="canManage" class="px-2" />
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="(r, i) in rows" :key="r.id"
            class="border-t border-slate-100 hover:bg-slate-50 cursor-pointer"
            :class="selected?.id === r.id ? 'bg-sky-50' : ''"
            @click="pick(r)"
          >
            <td class="px-2 py-2 text-slate-400 sticky right-0 bg-surface whitespace-nowrap" @click.stop>
              <label v-if="canManage" class="flex items-center gap-1 cursor-pointer">
                <input type="checkbox" class="accent-sky-600" :checked="picked.has(r.id)" @change="togglePick(r)" />
                <span class="text-[11px]">{{ FA.format(i + 1) }}</span>
              </label>
              <template v-else>{{ FA.format(i + 1) }}</template>
            </td>
            <td class="px-2 text-center ltr-nums text-slate-500">{{ r.code ? faDigits(r.code) : "" }}</td>
            <td class="px-2 sticky right-8 bg-surface font-medium text-ink max-w-[240px] truncate" :title="r.ignored_note ? `${r.name} — ${r.ignored_note}` : r.name">
              {{ r.name }}
              <span v-if="canLink && !r.customer && r.has_ledger" class="mr-1 text-[10px] rounded bg-amber-50 text-amber-700 px-1 font-normal"
                    title="به مشتری‌ای در CRM وصل نیست؛ برای اتصال، ردیف را باز کنید">بدون CRM</span>
              <span v-else-if="canLink && r.link_doubt" class="mr-1 text-[10px] rounded bg-red-50 text-red-600 px-1 font-normal"
                    :title="`در CRM به «${r.customer_name}» وصل است؛ نام‌ها نمی‌خوانند`">CRM: {{ r.customer_name }}؟</span>
              <span
                v-if="r.account_codes.includes('12/008/001')" class="mr-1 text-[10px] rounded bg-slate-100 text-slate-500 px-1 font-normal"
                title="مانده‌ای در حساب ۱۲/۰۰۸/۰۰۱ (بدهکاران تجاری) دفتر اصلی دارد"
              >۰۰۱</span>
              <span
                v-if="r.ignored && !showIgnored && r.set_aside !== null"
                class="block text-[11px] text-amber-700 font-normal whitespace-normal"
                :title="r.ignored_note"
              >برگشته: قبلاً {{ bal(r.prior_balance) }} داشت؛ {{ bal(r.set_aside) }} کنار گذاشته شده<template v-if="r.set_aside_at"> ({{ jd(r.set_aside_at.slice(0, 10)) }})</template><template v-if="r.ignored_note"> — {{ r.ignored_note }}</template></span>
              <button
                v-else-if="showIgnored" type="button"
                class="block text-[11px] font-normal text-right whitespace-normal"
                :class="canManage ? 'text-slate-500 hover:text-sky-700' : 'text-slate-400 cursor-default'"
                :title="canManage ? 'تغییر توضیح' : ''" @click.stop="canManage && editReason(r)"
              >{{ r.ignored_note || (canManage ? "+ توضیح" : "") }}<template v-if="r.set_aside_at"> · {{ jd(r.set_aside_at.slice(0, 10)) }}</template><template v-if="Number(r.prior_balance) !== Number(r.balance)"> · امروز {{ bal(r.prior_balance) }}</template></button>
            </td>
            <td class="px-2 text-center ltr-nums text-slate-500">{{ r.oldest_open ? jd(r.oldest_open) : "" }}</td>
            <td
              v-for="(c, k) in data.columns" :key="c.key" class="px-2 text-center ltr-nums"
              :class="Number(r.buckets[c.key]) ? (k === 0 ? 'text-red-600 bg-red-50/60' : k < data.columns.length - 3 ? 'text-amber-700 bg-amber-50/50' : 'text-slate-700') : ''"
            >{{ blank(r.buckets[c.key]) }}</td>
            <td class="px-2 text-center ltr-nums text-emerald-600">{{ blank(r.prepayment) }}</td>
            <td class="px-2 text-center ltr-nums font-bold" :class="Number(r.balance) > 0 ? 'text-ink' : 'text-emerald-600'">{{ bal(r.balance) }}</td>
            <template v-if="book === 'all'">
              <td class="px-2 text-center ltr-nums text-slate-600">{{ balBlank(r.by_book.main) }}</td>
              <td class="px-2 text-center ltr-nums text-slate-600">{{ balBlank(r.by_book.second) }}</td>
            </template>
            <td class="px-2">
              <span v-if="!r.has_ledger" class="text-amber-600">دفتر وارد نشده</span>
              <span v-else-if="r.reconciled" class="text-emerald-600" title="مانده‌ی محاسبه‌شده با مانده‌ی آرپا یکی است">✓</span>
              <span v-else class="text-red-600" :title="r.issues.map((x) => x.message).join('\n')">✗ ناهماهنگ</span>
            </td>
            <td class="px-2 text-center ltr-nums">
              <span
                v-if="Number(r.adjustment)" class="rounded px-1.5"
                :class="Number(r.adjustment) < 0 ? 'text-emerald-700 bg-emerald-50' : 'text-amber-700 bg-amber-50'"
                :title="r.adjustments.map((x) => `${jd(x.date)}: ${fa(x.amount)} — ${x.reason}`).join('\n')"
              >{{ Number(r.adjustment) < 0 ? "−" : "+" }}{{ fa(Math.abs(Number(r.adjustment))) }}</span>
            </td>
            <td class="px-2 text-center ltr-nums">
              <span v-if="r.manual_balance !== null" class="text-slate-500">{{ bal(r.manual_balance) }}</span>
              <span v-else-if="data.finance_as_of && Number(r.balance) > 0" class="text-amber-600 bg-amber-50 rounded px-1.5">نیست</span>
            </td>
            <td class="px-2 text-center ltr-nums">
              <span
                v-if="financeDiff(r)" class="rounded px-1.5"
                :class="financeDiff(r)! > 0 ? 'text-red-600 bg-red-50' : 'text-emerald-700 bg-emerald-50'"
              >{{ fa(financeDiff(r)) }}</span>
              <span v-else-if="financeDiff(r) === 0" class="text-emerald-600">=</span>
            </td>
            <td class="px-2 text-slate-500 max-w-[200px] truncate" :title="r.note">{{ r.note }}</td>
            <td class="px-2 text-slate-500">{{ r.marketer }}</td>
            <td class="px-2 text-center ltr-nums text-slate-400">{{ r.last_date ? jd(r.last_date) : "" }}</td>
            <td v-if="canManage" class="px-2">
              <button
                class="text-[11px] rounded-lg px-2 py-1 whitespace-nowrap"
                :class="showIgnored ? 'bg-sky-50 text-sky-700' : 'bg-slate-100 text-slate-500 hover:text-red-600'"
                :title="showIgnored ? 'کامل به مطالبات برگردد' : 'مانده‌ی فعلی مطالبه نیست (شرکت گروه، اپکس، …): کنار برود'"
                @click.stop="setAside([r])"
              >{{ showIgnored ? "برگردان" : "کنار بگذار" }}</button>
            </td>
          </tr>
        </tbody>
        <tfoot class="sticky bottom-0 z-20">
          <tr class="border-t-2 border-slate-200 bg-slate-50 font-bold text-ink">
            <td class="px-2 py-2.5 sticky right-0 bg-slate-50" />
            <td />
            <td class="px-2 sticky right-8 bg-slate-50">
              مجموع <span v-if="nActive" class="text-[10px] font-normal text-sky-700">(با فیلتر)</span>
            </td>
            <td />
            <td v-for="c in data.columns" :key="c.key" class="px-2 text-center ltr-nums">{{ blank(totals.buckets[c.key]) }}</td>
            <td class="px-2 text-center ltr-nums text-emerald-600">{{ blank(totals.prepayment) }}</td>
            <td class="px-2 text-center ltr-nums">{{ bal(totals.balance) }}</td>
            <template v-if="book === 'all'">
              <td class="px-2 text-center ltr-nums">{{ balBlank(totals.main) }}</td>
              <td class="px-2 text-center ltr-nums">{{ balBlank(totals.second) }}</td>
            </template>
            <td />
            <td />
            <td class="px-2 text-center ltr-nums text-slate-500">{{ blank(totals.manual) }}</td>
            <td :colspan="canManage ? 5 : 4" />
          </tr>
        </tfoot>
      </table>
    </div>
    <!-- Floats over the page, so ticking rows never moves the table. -->
    <div
      v-if="canManage && pickedRows.length"
      class="fixed bottom-4 left-1/2 -translate-x-1/2 z-40 flex flex-wrap items-center gap-3 rounded-xl bg-panel text-white px-4 py-2.5 text-sm shadow-lg w-[min(720px,calc(100vw-2rem))]"
    >
      <span class="font-medium">{{ FA.format(pickedRows.length) }} حساب انتخاب شده</span>
      <span class="ltr-nums text-white/70 text-xs">
        مانده {{ bal(pickedRows.reduce((s, r) => s + Number(r.balance || 0), 0)) }}
      </span>
      <span class="flex-1" />
      <button
        class="rounded-lg px-3 py-1.5 text-xs font-medium"
        :class="showIgnored ? 'bg-sky-500 hover:bg-sky-400' : 'bg-red-500 hover:bg-red-400'"
        @click="setAside(pickedRows)"
      >{{ showIgnored ? "برگرداندن انتخاب‌شده‌ها" : "کنار گذاشتن انتخاب‌شده‌ها" }}</button>
      <button class="rounded-lg px-3 py-1.5 text-xs bg-white/10 hover:bg-white/20" @click="picked = new Set()">لغو انتخاب</button>
    </div>
  </div>
</template>
