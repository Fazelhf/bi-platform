<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import {
  errorText, ordersApi, type CustomerHit, type FormKind, type Item, type Me, type Options, type ProductHit,
} from "@/api/orders";
import { useAuthStore } from "@/stores/auth";
import { confirm, toast } from "@/composables/useUi";
import { useStockCheck } from "@/composables/useStockCheck";
import StockHint from "@/components/orders/StockHint.vue";
import SuggestField from "@/components/orders/SuggestField.vue";
import JalaliDateField from "@/components/JalaliDateField.vue";
import Skeleton from "@/components/Skeleton.vue";
import { fa, itemTitle, ROWS, specRest } from "@/components/orders/format";
import { PRIVATE_CHANNEL } from "@/composables/useOrderFilter";

/**
 * فرم سفارش — the paper form, row for row.
 *
 * Typing «رول ۷۹» lists the catalogue's 79 mm rolls; picking one fills size,
 * length and print, and — from the last order of the same size — grammage,
 * paper, carton and rolls per carton. Everything stays editable: the list is
 * a head start, not a cage.
 *
 * There are two paper forms: رول حرارتی, and لیبل (ribbons too), where
 * «چند ردیفه، چند تایی» takes the place of length and grammage.
 */
const route = useRoute();
const router = useRouter();
const auth = useAuthStore();

interface Row {
  id?: number;
  stage?: string;
  locked?: boolean;
  item: Item;
  product: number | null; product_label: string;
  height_mm: number | null; label_rows: number | null; labels_per_roll: number | null;
  width_mm: number | null; length_m: number | null; grammage: number | null;
  paper_type: string; print_type: string; print_text: string; carton_type: string;
  per_carton: number | null; cartons: number | null; rolls: number | null;
  rolls_manual: boolean;
  customer: number | null; customer_name: string;
  marketer: number | null; marketer_name: string;
  settlement: string; priority: string; due_date: string; note: string;
  more: boolean;
}

const editId = computed(() => (route.params.id ? Number(route.params.id) : null));
const me = ref<Me | null>(null);
const opts = ref<Options | null>(null);
const loading = ref(true);
const saving = ref(false);
const error = ref("");
const invalid = ref<Record<number, Record<string, boolean>>>({});
const sheetNumber = ref("");

/** Asked first on a new sheet; null until answered. */
const kind = ref<FormKind | null>(null);
const isLabel = computed(() => kind.value === "label");
function choose(k: FormKind) {
  kind.value = k;
  form.rows = [];
  addRow();
}
const searchProducts = (q: string) => ordersApi.products(q, kind.value ?? "roll");

const form = reactive({ channel: "", note: "", is_demo: false, rows: [] as Row[] });

function blank(): Row {
  const last = form.rows[form.rows.length - 1];
  // Someone who does not sell (مدیر پشتیبانی) enters for a کارشناس, and picks who.
  const self = opts.value?.marketers.find((m) => m.id === auth.me?.id);
  return {
    item: isLabel.value ? "label" : "roll", height_mm: null, label_rows: isLabel.value ? 1 : null, labels_per_roll: null,
    product: null, product_label: "", width_mm: null, length_m: null, grammage: null,
    paper_type: isLabel.value ? "حرارتی" : "", print_type: "ساده", print_text: "", carton_type: "",
    per_carton: null, cartons: null, rolls: null, rolls_manual: false,
    // A sheet usually goes out for one marketer and often one customer:
    // carry them down so the second row is mostly done.
    customer: last?.customer ?? null, customer_name: last?.customer_name ?? "",
    marketer: last?.marketer ?? self?.id ?? null,
    marketer_name: last?.marketer_name ?? self?.name ?? "",
    settlement: last?.settlement ?? "", priority: "normal", due_date: "", note: "", more: false,
  };
}

function addRow() {
  form.rows.push(blank());
}

function copyRow(i: number) {
  const r = form.rows[i];
  form.rows.splice(i + 1, 0, { ...r, id: undefined, stage: undefined, locked: false });
}

function removeRow(i: number) {
  form.rows.splice(i, 1);
  if (!form.rows.length) addRow();
}

/** What this same product last went out with; nothing is guessed when it never has. */
function pickProduct(r: Row, p: ProductHit) {
  r.product = p.id;
  r.product_label = p.label;
  r.width_mm = p.width_mm;
  r.length_m = p.length_m;
  r.print_type = p.print_type || r.print_type;
  if (p.item) {
    r.item = p.item;
    r.height_mm = p.height_mm ?? null;
    r.label_rows = p.label_rows ?? (p.item === "label" ? 1 : null);
    r.labels_per_roll = p.labels_per_roll ?? null;
    r.paper_type = p.paper_type || r.paper_type;
  } else {
    r.grammage = p.last?.grammage ?? null;
    r.paper_type = p.last?.paper_type ?? "";
    r.carton_type = p.last?.carton_type ?? "";
  }
  r.per_carton = p.last?.per_carton ?? null;
  if (!r.rolls_manual) r.rolls = null;
  recompute(r);
}

/** Label ↔ ribbon: drop what the other one has no column for. */
function setItem(r: Row, item: Item) {
  r.item = item;
  r.product = null;
  r.paper_type = opts.value?.label_presets[item as "label" | "ribbon"]?.[item === "label" ? 1 : 0] ?? "";
  if (item === "ribbon") { r.height_mm = r.label_rows = r.labels_per_roll = null; r.print_type = ""; }
  else { r.length_m = null; r.label_rows = 1; r.print_type = "ساده"; }
}

function pickCustomer(r: Row, c: CustomerHit) {
  r.customer = c.id;
  r.customer_name = c.name;
  if (!r.settlement && c.payment_terms) r.settlement = c.payment_terms;
}

function recompute(r: Row) {
  if (!r.rolls_manual && r.per_carton && r.cartons) r.rolls = r.per_carton * r.cartons;
}

function onRolls(r: Row, v: string) {
  r.rolls = v === "" ? null : Number(v);
  r.rolls_manual = true;
}

/** Is this very item in stock? Asked as the row is filled. */
const { stores: stockStores, answers: stockOf } = useStockCheck(() => (kind.value ? {
  rows: form.rows.map((r) => (r.locked ? {} : {
    item: r.item, product_label: r.product_label, width_mm: r.width_mm, length_m: r.length_m, height_mm: r.height_mm,
    label_rows: r.label_rows, labels_per_roll: r.labels_per_roll, grammage: r.grammage, paper_type: r.paper_type,
    print_type: r.print_type, print_text: r.print_text,
  })),
} : null));

/** Rows still to be sent; with none (مدیر سامانه correcting a sent sheet) there is only «ذخیره». */
const unsent = computed(() => form.rows.filter((r) => isUnsent(r)).length);
const isUnsent = (r: Row) => !r.stage || r.stage === "draft" || r.stage === "revision";
const totalRolls = computed(() => form.rows.reduce((s, r) => s + (Number(r.rolls) || 0), 0));

/**
 * A seller's own channel is already chosen; they may enter a sheet for
 * another one (it then goes to that channel's مدیر فروش). For someone
 * outside sales it follows the first row's بازاریاب until they pick.
 */
const channelPicked = ref(false);
watch(
  () => form.rows.find((r) => r.marketer)?.marketer,
  (id) => {
    if (!me.value || me.value.channel || sheetNumber.value || channelPicked.value) return;
    const mk = opts.value?.marketers.find((m) => m.id === id);
    if (mk?.channels.length === 1) form.channel = mk.channels[0];
  },
);

const channels = computed(() => {
  const list = me.value?.channels ?? [];
  // An old sheet may sit in a channel that is no longer offered.
  return !form.channel || list.some((c) => c.value === form.channel) ? list : [...list, { value: form.channel, label: form.channel.toUpperCase() }];
});

const chain = computed(() => {
  // The channel's own مدیر فروش, not the person typing the sheet in.
  const mgr = me.value?.sales_managers?.[form.channel] ?? me.value?.sales_manager;
  const self = mgr && mgr.id === auth.me?.id;
  if (form.channel === PRIVATE_CHANNEL) return ["مدیر پشتیبانی", "مدیرعامل"];
  return [
    self ? "شما (مدیر فروش)" : mgr ? mgr.name : "مدیر فروش",
    "مدیر پشتیبانی", "مدیرعامل",
  ];
});


async function load() {
  loading.value = true;
  try {
    [me.value, opts.value] = await Promise.all([ordersApi.me(), ordersApi.options()]);
    form.channel = me.value.channels[0]?.value ?? "team";
    // مدیر پشتیبانی files «فروش نمابر مهر»; another channel only if she picks it.
    if (me.value.is_support && !auth.me?.is_superuser && me.value.channels.some((c) => c.value === PRIVATE_CHANNEL)) {
      form.channel = PRIVATE_CHANNEL;
      channelPicked.value = true;
    }
    if (editId.value) {
      const s = await ordersApi.sheet(editId.value);
      sheetNumber.value = s.number;
      kind.value = s.form;
      channelPicked.value = true;
      form.is_demo = s.is_demo;
      form.channel = s.channel;
      form.note = s.note;
      form.rows = s.lines.map((l) => ({
        id: l.id, stage: l.stage, locked: !l.editable,
        item: l.item, height_mm: l.height_mm, label_rows: l.label_rows, labels_per_roll: l.labels_per_roll,
        product: l.product, product_label: l.product_label, width_mm: l.width_mm,
        length_m: l.length_m, grammage: l.grammage, paper_type: l.paper_type,
        print_type: l.print_type, print_text: l.print_text, carton_type: l.carton_type,
        per_carton: l.per_carton, cartons: l.cartons, rolls: l.rolls,
        rolls_manual: !!l.rolls && l.rolls !== (l.per_carton ?? 0) * (l.cartons ?? 0),
        customer: l.customer, customer_name: l.customer_name, marketer: l.marketer,
        marketer_name: l.marketer_name, settlement: l.settlement, priority: l.priority,
        due_date: l.due_date ?? "", note: l.note, more: !!(l.note || l.due_date || l.print_text),
      }));
    }
    if (kind.value && !form.rows.length) addRow();
  } catch (e) {
    error.value = errorText(e);
  } finally {
    loading.value = false;
  }
}

function payload(submit: boolean) {
  return {
    form: kind.value, channel: form.channel, note: form.note, is_demo: form.is_demo, submit,
    lines: form.rows.filter((r) => !r.locked).map((r) => ({
      id: r.id, item: r.item, height_mm: r.height_mm, label_rows: r.label_rows, labels_per_roll: r.labels_per_roll,
      product: r.product, product_label: r.product_label,
      width_mm: r.width_mm, length_m: r.length_m, grammage: r.grammage,
      paper_type: r.paper_type, print_type: r.print_type, print_text: r.print_text,
      carton_type: r.carton_type, per_carton: r.per_carton, cartons: r.cartons,
      rolls: r.rolls ?? 0, customer: r.customer, customer_name: r.customer_name,
      marketer: r.marketer, marketer_name: r.marketer_name, settlement: r.settlement,
      priority: r.priority, due_date: r.due_date || null, note: r.note,
    })).concat(form.rows.filter((r) => r.locked).map((r) => ({ id: r.id } as any))),
  };
}

function check(): boolean {
  const bad: Record<number, Record<string, boolean>> = {};
  form.rows.forEach((r, i) => {
    if (r.locked) return;
    const b: Record<string, boolean> = {};
    if (!r.product_label && !(r.width_mm && (r.length_m || r.height_mm))) b.product = true;
    if (!r.rolls) b.rolls = true;
    if (!r.customer_name) b.customer = true;
    if (Object.keys(b).length) bad[i] = b;
  });
  invalid.value = bad;
  return !Object.keys(bad).length;
}

async function save(submit: boolean) {
  error.value = "";
  if (submit && !check()) {
    error.value = "ردیف‌های قرمز کامل نیستند: کالا، تعداد رول و خریدار لازم است.";
    return;
  }
  if (submit && !(await confirm({
    title: "ارسال برای تأیید",
    message: `${fa(unsent.value)} ردیف، ${fa(form.rows.reduce((n, r) => n + (isUnsent(r) ? Number(r.rolls) || 0 : 0), 0))} رول برای امضای ${chain.value[0]} فرستاده می‌شود.${form.is_demo ? " این برگه دمو است: شماره‌ی جدا می‌گیرد و اعلانی نمی‌رود." : ""}`,
    okText: "ارسال",
  }))) return;
  saving.value = true;
  try {
    const s = editId.value
      ? await ordersApi.updateSheet(editId.value, payload(submit))
      : await ordersApi.createSheet(payload(submit));
    toast.success(submit ? `برگه ${s.number} برای تأیید رفت` : sheetNumber.value ? "تغییرات ذخیره شد" : "پیش‌نویس ذخیره شد");
    router.replace({ name: "orders-sheet", params: { id: s.id } });
  } catch (e) {
    error.value = errorText(e);
  } finally {
    saving.value = false;
  }
}

onMounted(load);
</script>

<template>
  <div class="space-y-3 max-w-6xl">
    <!-- header -->
    <div class="bg-surface rounded-card shadow-soft px-4 py-3 flex flex-wrap items-center gap-x-5 gap-y-2">
      <button class="text-sm text-slate-500 hover:text-ink" @click="router.back()">بازگشت</button>
      <h2 class="font-bold text-ink">
        {{ editId ? (sheetNumber ? `اصلاح برگه ${sheetNumber}` : "پیش‌نویس سفارش") : "برگه سفارش جدید" }}
        <span v-if="kind" class="font-normal text-sm text-slate-500">{{ isLabel ? "لیبل و ریبون" : "رول حرارتی" }}</span>
      </h2>
      <label v-if="me && kind" data-tour="of-channel" class="flex items-center gap-2 text-sm text-slate-500">
        کانال
        <select v-model="form.channel" class="bg-slate-100 rounded-lg px-2.5 py-1.5 text-base lg:text-sm text-ink outline-none" :disabled="!!sheetNumber && !auth.me?.is_superuser" @change="channelPicked = true">
          <option v-for="c in channels" :key="c.value" :value="c.value">{{ c.label }}</option>
        </select>
      </label>
      <label v-if="kind && !sheetNumber" data-tour="of-demo" class="flex items-center gap-1.5 text-sm cursor-pointer select-none"
             :class="form.is_demo ? 'text-violet-700' : 'text-slate-500'"
             title="برای آزمایش: شماره‌ی جدا، بدون اعلان و کارتابل؛ فقط مدیر سامانه حذفش می‌کند">
        <input v-model="form.is_demo" type="checkbox" class="accent-violet-600" /> دمو (آزمایشی)
      </label>
      <span class="flex-1" />
      <span v-if="kind" data-tour="of-chain" class="text-xs text-slate-400">
        امضا: <span v-for="(c, i) in chain" :key="i"><span class="text-slate-600">{{ c }}</span><span v-if="i < chain.length - 1"> ← </span></span>
      </span>
    </div>

    <div v-if="loading" class="space-y-2"><Skeleton v-for="i in 2" :key="i" class="h-24 rounded-card" /></div>

    <div v-else-if="!kind" data-tour="of-kind" class="bg-surface rounded-card shadow-soft px-4 py-5 space-y-3">
      <p v-if="error" class="text-red-600 text-sm">{{ error }}</p>
      <p class="text-sm text-slate-600">چه سفارشی ثبت می‌کنید؟</p>
      <div class="flex flex-wrap gap-2">
        <button class="bg-panel text-white rounded-xl px-6 py-2.5 text-sm" @click="choose('roll')">رول حرارتی</button>
        <button class="bg-panel text-white rounded-xl px-6 py-2.5 text-sm" @click="choose('label')">لیبل و ریبون</button>
      </div>
    </div>

    <template v-else>
      <p v-if="error" class="bg-red-50 text-red-600 text-sm rounded-xl px-3 py-2 whitespace-pre-line">{{ error }}</p>

      <datalist id="ord-paper"><option v-for="v in opts?.presets.paper_type" :key="v" :value="v" /></datalist>
      <datalist id="ord-label"><option v-for="v in opts?.label_presets.label" :key="v" :value="v" /></datalist>
      <datalist id="ord-ribbon"><option v-for="v in opts?.label_presets.ribbon" :key="v" :value="v" /></datalist>
      <datalist id="ord-print"><option v-for="v in opts?.presets.print_type" :key="v" :value="v" /></datalist>
      <datalist id="ord-carton"><option v-for="v in opts?.presets.carton_type" :key="v" :value="v" /></datalist>
      <datalist id="ord-settle"><option v-for="v in opts?.presets.settlement" :key="v" :value="v" /></datalist>
      <datalist id="ord-gram"><option v-for="v in opts?.grammages" :key="v" :value="v" /></datalist>

      <!-- the paper form -->
      <div class="bg-surface rounded-card shadow-soft">
        <div class="hidden lg:grid cols gap-2 px-3 py-2 text-xs text-slate-400 bg-slate-50 rounded-t-card">
          <span>ردیف</span><span>کالا</span><span>تعداد کارتن</span><span>در هر کارتن</span><span>تعداد رول</span>
          <span>خریدار</span><span>بازاریاب</span><span>تسویه</span><span />
        </div>

        <div v-for="(r, i) in form.rows" :key="i" class="border-t border-slate-100" :class="r.locked ? 'opacity-50 pointer-events-none' : ''">
          <!-- phone: row heading with its actions -->
          <div class="lg:hidden flex items-center gap-4 px-3 pt-3 text-sm">
            <span class="font-bold text-ink">ردیف {{ fa(i + 1) }}</span>
            <span class="flex-1" />
            <button type="button" class="text-slate-500 py-1" @click="copyRow(i)">کپی</button>
            <button v-if="isUnsent(r)" type="button" class="text-red-500 py-1" @click="removeRow(i)">حذف</button>
          </div>
          <div data-tour="of-row" class="grid cols gap-x-2 gap-y-2.5 px-3 py-2 items-start">
            <span class="hidden lg:block text-sm text-slate-400 pt-2">{{ fa(i + 1) }}</span>

            <div class="min-w-0 col-span-2 lg:col-span-1">
              <span class="mlbl">کالا</span>
              <SuggestField
                v-model="r.product_label" :search="searchProducts" :linked="!!r.product"
                :invalid="invalid[i]?.product" :placeholder="isLabel ? 'مثلاً ۵۷ ۴۰ یا ریبون' : 'مثلاً ۷۹ ۲۴۰'"
                @pick="(p: ProductHit) => pickProduct(r, p)" @typed="r.product = null"
              >
                <template #default="{ item }">
                  <span class="flex items-center gap-2">
                    <span class="text-ink font-medium">{{ itemTitle(item) }}</span>
                    <span class="text-xs text-slate-400">{{ isLabel ? specRest(item) : "" }}</span>
                    <span class="flex-1" />
                    <span v-if="item.last?.per_carton" class="text-[11px] text-emerald-700">آخرین سفارش: {{ fa(item.last.per_carton) }} در کارتن</span>
                  </span>
                </template>
              </SuggestField>
            </div>

            <label class="block"><span class="mlbl">تعداد کارتن</span><input v-model.number="r.cartons" type="number" inputmode="numeric" class="fld" placeholder="—" @input="recompute(r)" /></label>
            <label class="block"><span class="mlbl">در هر کارتن</span><input v-model.number="r.per_carton" type="number" inputmode="numeric" class="fld" placeholder="—" @input="recompute(r)" /></label>
            <div class="col-span-2 lg:col-span-1">
              <span class="mlbl">تعداد رول</span>
              <input
                :value="r.rolls ?? ''" type="number" inputmode="numeric" class="fld font-bold"
                :class="invalid[i]?.rolls ? 'ring-2 ring-red-300' : ''"
                @input="onRolls(r, ($event.target as HTMLInputElement).value)"
              />
              <button v-if="r.rolls_manual && r.per_carton && r.cartons" type="button" class="text-[11px] text-sky-600 mt-1" @click="r.rolls_manual = false; recompute(r)">
                = {{ fa(r.per_carton * r.cartons) }}
              </button>
            </div>

            <div class="min-w-0 col-span-2 lg:col-span-1">
            <span class="mlbl">خریدار</span>
            <SuggestField
              v-model="r.customer_name" :search="ordersApi.customers" :linked="!!r.customer"
              :invalid="invalid[i]?.customer" placeholder="نام مشتری"
              @pick="(c: CustomerHit) => pickCustomer(r, c)" @typed="r.customer = null"
            >
              <template #default="{ item }">
                <span class="block text-ink">{{ item.name }}</span>
                <span class="block text-[11px] text-slate-400">{{ [item.city, item.owner_name].filter(Boolean).join(" · ") }}</span>
              </template>
            </SuggestField>
            </div>

            <label class="block"><span class="mlbl">بازاریاب</span>
            <select
              v-model="r.marketer" class="fld"
              @change="r.marketer_name = opts?.marketers.find((m) => m.id === r.marketer)?.name ?? ''"
            >
              <option :value="null">—</option>
              <option v-for="m in opts?.marketers" :key="m.id" :value="m.id">{{ m.name }}</option>
            </select>
            </label>
            <label class="block"><span class="mlbl">تسویه</span><input v-model="r.settlement" list="ord-settle" class="fld" placeholder="نقد / چک…" /></label>

            <div class="hidden lg:flex flex-col items-center gap-1 pt-1.5 text-slate-400">
              <button type="button" class="hover:text-ink text-xs" title="کپی ردیف" @click="copyRow(i)">کپی</button>
              <button v-if="isUnsent(r)" type="button" class="hover:text-red-600 text-xs" title="حذف ردیف" @click="removeRow(i)">حذف</button>
            </div>
          </div>

          <!-- spec: always open, so nobody misses it -->
          <div data-tour="of-spec" class="mx-3 mb-3 lg:mr-[40px] rounded-xl bg-slate-50 p-3 grid grid-cols-2 md:grid-cols-6 gap-2">
            <template v-if="isLabel">
              <label class="lbl">نوع
                <select :value="r.item" class="fld bg-surface" @change="setItem(r, ($event.target as HTMLSelectElement).value as Item)">
                  <option value="label">لیبل</option><option value="ribbon">ریبون</option>
                </select>
              </label>
              <label class="lbl">عرض (میلی‌متر)<input v-model.number="r.width_mm" type="number" inputmode="numeric" class="fld bg-surface" /></label>
              <template v-if="r.item === 'label'">
                <label class="lbl">ارتفاع (میلی‌متر)<input v-model.number="r.height_mm" type="number" inputmode="numeric" class="fld bg-surface" /></label>
                <label class="lbl">چند ردیفه
                  <select v-model="r.label_rows" class="fld bg-surface">
                    <option v-for="n in 6" :key="n" :value="n">{{ ROWS[n] }} ردیفه</option>
                  </select>
                </label>
                <label class="lbl">تعداد لیبل در رول<input v-model.number="r.labels_per_roll" type="number" inputmode="numeric" class="fld bg-surface" placeholder="۷۵۰" /></label>
                <label class="lbl">نوع کاغذ<input v-model="r.paper_type" list="ord-label" class="fld bg-surface" /></label>
                <label class="lbl">نوع چاپ<input v-model="r.print_type" list="ord-print" class="fld bg-surface" /></label>
              </template>
              <template v-else>
                <label class="lbl">متراژ<input v-model.number="r.length_m" type="number" inputmode="numeric" class="fld bg-surface" placeholder="۳۰۰" /></label>
                <label class="lbl">جنس<input v-model="r.paper_type" list="ord-ribbon" class="fld bg-surface" /></label>
              </template>
            </template>
            <template v-else>
            <label class="lbl">سایز<input v-model.number="r.width_mm" type="number" inputmode="numeric" class="fld bg-surface" /></label>
            <label class="lbl">متراژ<input v-model.number="r.length_m" type="number" class="fld bg-surface" /></label>
            <label class="lbl">گرماژ<input v-model.number="r.grammage" type="number" list="ord-gram" class="fld bg-surface" /></label>
            <label class="lbl">نوع کاغذ<input v-model="r.paper_type" list="ord-paper" class="fld bg-surface" /></label>
            <label class="lbl">نوع چاپ<input v-model="r.print_type" list="ord-print" class="fld bg-surface" /></label>
            </template>
            <label class="lbl">نوع کارتن<input v-model="r.carton_type" list="ord-carton" class="fld bg-surface" /></label>
            <label v-if="r.item !== 'ribbon'" class="lbl md:col-span-2">متن یا آرم چاپ<input v-model="r.print_text" class="fld bg-surface" placeholder="بانک رفاه" /></label>
            <label class="lbl">اولویت
              <select v-model="r.priority" class="fld bg-surface">
                <option v-for="p in opts?.priorities" :key="p.value" :value="p.value">{{ p.label }}</option>
              </select>
            </label>
            <label class="lbl">تحویل تا<JalaliDateField v-model="r.due_date" /></label>
            <label class="lbl md:col-span-2">توضیحات<input v-model="r.note" class="fld bg-surface" placeholder="بانک صادرات فارس" /></label>
            <StockHint v-if="!r.locked" class="col-span-full" :answer="stockOf[i]" :stores="stockStores" :rolls="r.rolls" />
          </div>
        </div>

        <button data-tour="of-add" class="w-full text-right px-4 py-2.5 border-t border-slate-100 text-sm text-sky-700 hover:bg-slate-50" @click="addRow">+ افزودن ردیف</button>
      </div>

      <input v-model="form.note" placeholder="یادداشت برگه (اختیاری)" class="sm:hidden fld bg-surface shadow-soft" />
      <!-- footer: above the phone tab bar (bottom-4 is the app's convention) -->
      <div data-tour="of-foot" class="bg-surface rounded-card shadow-soft p-3 flex flex-wrap items-center gap-x-3 gap-y-2 sticky bottom-4">
        <input v-model="form.note" placeholder="یادداشت برگه (اختیاری)" class="hidden sm:block fld sm:flex-1 sm:min-w-[200px]" />
        <span class="w-full sm:w-auto text-sm text-slate-500">{{ fa(form.rows.length) }} ردیف · <b class="text-ink">{{ fa(totalRolls) }}</b> رول</span>
        <button class="flex-1 sm:flex-none px-4 py-2.5 sm:py-2 text-sm text-slate-600 bg-slate-100 sm:bg-transparent hover:bg-slate-100 rounded-xl" :disabled="saving" @click="save(false)">{{ sheetNumber ? "ذخیره تغییرات" : "ذخیره پیش‌نویس" }}</button>
        <button v-if="unsent" class="flex-1 sm:flex-none bg-panel text-white rounded-xl px-5 py-2.5 sm:py-2 text-sm disabled:opacity-50" :disabled="saving" @click="save(true)">
          {{ saving ? "در حال ارسال…" : "ارسال برای امضا" }}
        </button>
      </div>
    </template>
  </div>
</template>

<style scoped>
/* Phone: two columns with captions. Desktop: the paper form's one line. */
.cols { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
@media (min-width: 1024px) {
  .cols { grid-template-columns: 28px minmax(0, 2.2fr) 78px 78px 92px minmax(0, 1.5fr) minmax(0, 1fr) minmax(0, 0.9fr) 32px; }
}
/* 16px on phones, so iOS does not zoom into a field on focus. */
.fld { @apply w-full bg-slate-100 rounded-lg px-2.5 py-2 lg:py-1.5 text-base lg:text-sm text-ink outline-none focus:ring-2 focus:ring-slate-300; }
.mlbl { @apply block text-xs text-slate-500 mb-1 lg:hidden; }
.lbl { @apply flex flex-col gap-1 text-xs text-slate-500; }
</style>
