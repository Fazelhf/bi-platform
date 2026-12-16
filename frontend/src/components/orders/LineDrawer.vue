<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { errorText, ordersApi, type Dispatch, type Line, type Me } from "@/api/orders";
import { attempt, newKey, planApi } from "@/api/plan";
import { prompt, toast } from "@/composables/useUi";
import { faDigits, jalaliLabel, todayIso } from "@/utils/jalali";
import JalaliDateField from "@/components/JalaliDateField.vue";
import StageSteps from "./StageSteps.vue";
import { fa, sizeText, specRest, statusText, statusTone } from "./format";

/**
 * Everything about one row, in a panel beside the list: what it is, where
 * it is, your signature if it is waiting on you, the dispatch date and
 * loads for پشتیبانی, and the full trail of who did what.
 */
const props = defineProps<{ line: Line }>();
const emit = defineEmits<{ (e: "close"): void; (e: "changed"): void }>();
const router = useRouter();
const me = ref<Me | null>(null);
const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") emit("close"); };
onMounted(async () => {
  window.addEventListener("keydown", onKey);
  me.value = await ordersApi.me();
});
onBeforeUnmount(() => window.removeEventListener("keydown", onKey));

const busy = ref(false);
const err = ref("");
const d = reactive({ note: "", per_carton: 0 as number | null, cartons: 0 as number | null, rolls: 0, factory: 0, tehran: 0, produce: 0 });

watch(() => props.line, (l) => {
  const a = l.allocation;
  const decided = a.factory + a.tehran + a.produce > 0;
  Object.assign(d, {
    note: "", per_carton: l.per_carton, cartons: l.cartons, rolls: l.rolls,
    factory: a.factory, tehran: a.tehran, produce: decided ? a.produce : l.rolls,
  });
  err.value = "";
}, { immediate: true });

const isSupport = computed(() => props.line.stage === "support" && !!props.line.my_role);
const allocTotal = computed(() => (+d.factory || 0) + (+d.tehran || 0) + (+d.produce || 0));

function onQty() {
  if (d.per_carton && d.cartons) d.rolls = d.per_carton * d.cartons;
  rest();
}
function rest() {
  if (isSupport.value) d.produce = Math.max(+d.rolls - (+d.factory || 0) - (+d.tehran || 0), 0);
}

async function sign(action: "approve" | "reject" | "revision") {
  err.value = "";
  if (action !== "approve" && !d.note.trim()) {
    err.value = action === "reject" ? "دلیل رد را بنویسید." : "بنویسید چه چیزی اصلاح شود.";
    return;
  }
  if (action === "approve" && isSupport.value && allocTotal.value !== +d.rolls) {
    err.value = `جمع انبار و تولید (${fa(allocTotal.value)}) با تعداد سفارش (${fa(d.rolls)}) برابر نیست.`;
    return;
  }
  const edits: Record<string, any> = {};
  if (d.per_carton !== props.line.per_carton) edits.per_carton = d.per_carton;
  if (d.cartons !== props.line.cartons) edits.cartons = d.cartons;
  if (+d.rolls !== props.line.rolls) edits.rolls = +d.rolls;
  busy.value = true;
  try {
    await ordersApi.decide([{
      line: props.line.id, action, note: d.note,
      edits: Object.keys(edits).length ? edits : undefined,
      allocation: isSupport.value ? { factory: +d.factory, tehran: +d.tehran, produce: +d.produce } : undefined,
    }]);
    toast.success(action === "approve" ? "امضا شد" : action === "reject" ? "رد شد" : "برای اصلاح برگشت");
    emit("changed");
  } catch (e) {
    err.value = errorText(e);
  } finally {
    busy.value = false;
  }
}

// -- production (کارخانه): «تولید شد» on the row, no برنامه تولید needed ---------
const canMake = computed(() => !!me.value?.rights.record);
const openJob = computed(() => (props.line.jobs ?? []).find((j) => j.process === "slitting" && !["done", "cancelled"].includes(j.status)) ?? null);
let madeKey = newKey();
const made = reactive({ qty: 0, date: todayIso(), note: "" });
watch(openJob, (j) => { made.qty = j ? Math.max(j.qty - j.produced, 0) : 0; }, { immediate: true });
async function recordMade() {
  if (!openJob.value) return;
  busy.value = true;
  const out = await attempt((x) => ordersApi.produced(props.line.id,
    { qty: +made.qty, date: made.date, note: made.note, client_key: madeKey, ...x }),
  "تولید ثبت شد و برای ارسال به پشتیبانی رفت");
  busy.value = false;
  if (!out) return;
  made.note = "";
  madeKey = newKey();
  emit("changed");
}
/** The job stays open until someone says it is over. */
async function finishJob() {
  const j = openJob.value!;
  const left = Math.max(j.qty - j.produced, 0);
  let note = "";
  if (left) {
    note = (await prompt({ title: `پایان تولید با ${fa(left)} رول کمتر`, message: "کسری برای تصمیم به پشتیبانی می‌رود. دلیل:" })) ?? "";
    if (!note) return;
  }
  busy.value = true;
  if (await attempt(() => planApi.act(j.id, "finish", { note, confirm: true }), "تولید تمام شد")) emit("changed");
  busy.value = false;
}

// -- shortage (پشتیبانی): make it again, send it from a warehouse, or let it go
const canDecide = computed(() => !!me.value?.rights.shortage && props.line.shortage > 0);
const short = reactive({ qty: 0, source: "factory" });
watch(() => props.line.shortage, (n) => { short.qty = n; }, { immediate: true });
async function decideShortage(action: "produce" | "stock" | "waive") {
  let note = "";
  if (action === "waive") {
    note = (await prompt({ title: `${fa(short.qty)} رول تحویل نمی‌شود`, message: "دلیل (با مشتری هماهنگ شده؟):" })) ?? "";
    if (!note) return;
  }
  busy.value = true;
  if (await attempt(() => ordersApi.shortage(props.line.id, { action, qty: +short.qty, source: short.source, note }), "تصمیم ثبت شد")) emit("changed");
  busy.value = false;
}

// -- dispatch (پشتیبانی): when, and in which parts ------------------------------
const canShip = computed(() => !!me.value?.is_dispatcher);
const ship = reactive<Record<number, { date: string; qty: number; part: number; carrier: string }>>({});
function form(x: Dispatch) {
  return (ship[x.id] ??= { date: x.planned_on ?? todayIso(), qty: x.qty, part: x.qty, carrier: "" });
}
async function dispatchAct(x: Dispatch, action: "plan" | "ship" | "deliver") {
  const f = form(x);
  busy.value = true;
  err.value = "";
  try {
    await ordersApi.dispatchAction(x.id, action,
      action === "plan" ? { date: f.date, qty: f.part } : action === "ship" ? { date: todayIso(), qty: f.qty, carrier: f.carrier } : { date: todayIso() });
    toast.success(action === "plan" ? (f.part < x.qty ? "زمان این پارت اعلام شد؛ باقی جدا ماند" : "زمان ارسال اعلام شد") : action === "ship" ? "ارسال ثبت شد" : "تحویل ثبت شد");
    emit("changed");
  } catch (e) {
    err.value = errorText(e);
  } finally {
    busy.value = false;
  }
}

async function cancelLine() {
  const note = await prompt({ title: `لغو ردیف ${fa(props.line.row)}`, message: "دلیل لغو:" });
  if (note === null) return;
  try {
    await ordersApi.cancelLine(props.line.id, note);
    toast.success("ردیف لغو شد");
    emit("changed");
  } catch (e) {
    toast.error(errorText(e));
  }
}

const ROLE_WORD: Record<string, string> = { factory: "انبار کارخانه", tehran: "انبار تهران", produce: "تولید" };
const allocText = computed(() => Object.entries(props.line.allocation)
  .filter(([, v]) => v > 0).map(([k, v]) => `${fa(v)} ${ROLE_WORD[k]}`).join("، "));

const FIELD: Record<string, string> = {
  rolls: "تعداد رول", cartons: "تعداد کارتن", per_carton: "در کارتن", customer_name: "خریدار",
  width_mm: "سایز", length_m: "متراژ", grammage: "گرماژ", print_type: "نوع چاپ", settlement: "تسویه",
};
function changeText(ch: Record<string, any>): string {
  if (ch.allocation) {
    return Object.entries(ch.allocation as Record<string, number>).filter(([, v]) => v > 0)
      .map(([k, v]) => `${fa(v)} ${ROLE_WORD[k]}`).join("، ");
  }
  return Object.entries(ch).filter(([k]) => FIELD[k])
    .map(([k, [a, b]]) => `${FIELD[k]} ${typeof a === "number" ? fa(a) : a ?? "—"} ← ${typeof b === "number" ? fa(b) : b ?? "—"}`).join("، ");
}
const DOT: Record<string, string> = {
  approved: "bg-emerald-500", delivered: "bg-emerald-500", produced: "bg-emerald-500",
  rejected: "bg-red-500", cancelled: "bg-slate-400", revision: "bg-orange-500", planned: "bg-sky-500",
};
</script>

<template>
  <Teleport to="body">
    <div class="fixed inset-0 z-[60] bg-black/20" dir="rtl" @click.self="emit('close')">
      <aside class="absolute inset-y-0 right-0 w-full sm:max-w-[480px] bg-surface shadow-pop flex flex-col">
        <!-- header -->
        <header class="px-5 pt-4 pb-3 border-b border-slate-100 space-y-3">
          <div class="flex items-start gap-3">
            <div class="flex-1 min-w-0">
              <p class="text-xs text-slate-400">{{ line.sheet_number || "پیش‌نویس" }} · ردیف {{ fa(line.row) }}</p>
              <p class="text-lg font-bold text-ink mt-0.5">
                رول {{ sizeText(line) || line.product_label }}
                <span class="text-slate-400 font-normal text-base">· {{ fa(line.rolls) }} رول</span>
              </p>
              <p class="text-sm text-slate-500">{{ specRest(line) }}</p>
            </div>
            <button class="-m-2 w-10 h-10 grid place-items-center rounded-full bg-slate-100 text-slate-500 hover:text-ink text-xl leading-none" aria-label="بستن" @click="emit('close')">×</button>
          </div>
          <StageSteps :line="line" labels />
          <p class="text-sm font-medium" :class="statusTone(line)">
            {{ line.my_role ? "منتظر امضای شما" : statusText(line) }}
            <span v-if="line.waiting_for.length && !line.my_role" class="text-slate-400 font-normal">— {{ line.waiting_for.join("، ") }}</span>
          </p>
        </header>

        <div class="flex-1 overflow-y-auto px-5 py-4 space-y-5 text-sm">
          <!-- signature -->
          <section v-if="line.my_role" class="rounded-xl bg-amber-50 p-3 space-y-3">
            <p class="font-medium text-amber-900">امضا به‌عنوان {{ line.my_role }}</p>
            <div class="grid grid-cols-3 gap-2">
              <label class="lbl">در کارتن<input v-model.number="d.per_carton" type="number" class="inp" @input="onQty" /></label>
              <label class="lbl">تعداد کارتن<input v-model.number="d.cartons" type="number" class="inp" @input="onQty" /></label>
              <label class="lbl">تعداد رول<input v-model.number="d.rolls" type="number" class="inp font-bold" @input="rest" /></label>
            </div>
            <div v-if="isSupport" class="space-y-1.5">
              <p class="text-xs text-amber-900">از کجا تأمین شود؟</p>
              <div class="grid grid-cols-3 gap-2">
                <label class="lbl">انبار کارخانه<input v-model.number="d.factory" type="number" class="inp" @input="rest" /></label>
                <label class="lbl">انبار تهران<input v-model.number="d.tehran" type="number" class="inp" @input="rest" /></label>
                <label class="lbl">تولید<input v-model.number="d.produce" type="number" class="inp" /></label>
              </div>
              <p class="text-xs" :class="allocTotal === +d.rolls ? 'text-emerald-700' : 'text-red-600'">
                جمع {{ fa(allocTotal) }} از {{ fa(d.rolls) }} رول
              </p>
            </div>
            <input v-model="d.note" class="inp w-full" placeholder="یادداشت — برای رد یا برگشت لازم است" />
            <div class="flex gap-2">
              <button class="flex-1 bg-emerald-600 text-white rounded-xl py-2 disabled:opacity-50" :disabled="busy" @click="sign('approve')">تأیید و امضا</button>
              <button class="bg-surface text-orange-700 rounded-xl px-3 py-2" :disabled="busy" @click="sign('revision')">برگشت</button>
              <button class="bg-surface text-red-600 rounded-xl px-3 py-2" :disabled="busy" @click="sign('reject')">رد</button>
            </div>
          </section>
          <p v-if="err" class="text-xs text-red-600 whitespace-pre-line">{{ err }}</p>

          <!-- facts -->
          <dl class="grid grid-cols-[96px_1fr] gap-y-1.5">
            <dt class="text-slate-400">خریدار</dt><dd class="text-ink">{{ line.customer_name }}</dd>
            <dt class="text-slate-400">بازاریاب</dt><dd>{{ line.marketer_name || "—" }}</dd>
            <dt class="text-slate-400">بسته‌بندی</dt>
            <dd>{{ line.carton_type || "—" }}<template v-if="line.cartons"> · {{ fa(line.cartons) }} کارتن {{ fa(line.per_carton) }}تایی</template></dd>
            <dt class="text-slate-400">تسویه</dt><dd>{{ line.settlement || "—" }}</dd>
            <template v-if="line.priority !== 'normal'"><dt class="text-slate-400">اولویت</dt><dd class="text-red-600">{{ line.priority_label }}</dd></template>
            <template v-if="line.due_date"><dt class="text-slate-400">تحویل تا</dt><dd>{{ jalaliLabel(line.due_date) }}</dd></template>
            <template v-if="allocText"><dt class="text-slate-400">تأمین</dt><dd>{{ allocText }}</dd></template>
            <template v-if="line.note"><dt class="text-slate-400">توضیحات</dt><dd>{{ line.note }}</dd></template>
          </dl>

          <!-- production -->
          <section v-if="line.jobs?.length" class="space-y-2">
            <h4 class="text-xs text-slate-400">تولید</h4>
            <div v-for="j in line.jobs" :key="j.id" class="rounded-xl border border-slate-100 p-3">
              <div class="flex items-center gap-2">
                <span class="font-medium text-ink">{{ j.process === "print" ? "چاپ: " : "" }}{{ j.status_label }}</span>
                <span class="flex-1" />
                <span class="text-slate-500">{{ fa(j.produced) }} از {{ fa(j.qty) }} {{ j.process === "print" ? "متر" : "رول" }}</span>
              </div>
              <div class="h-1.5 bg-slate-100 rounded-full mt-2 overflow-hidden">
                <div class="h-full bg-emerald-500" :style="{ width: `${Math.min(100, (j.produced / (j.qty || 1)) * 100)}%` }" />
              </div>
              <p v-if="j.machine_name || j.planned_date" class="text-xs text-slate-400 mt-1.5">
                {{ j.machine_name }}<template v-if="j.planned_date"> · {{ jalaliLabel(j.planned_date) }}</template>
              </p>
            </div>
            <!-- کارخانه records what it made; it goes to پشتیبانی to ship. -->
            <div v-if="canMake && openJob" class="rounded-xl bg-emerald-50/60 p-3 space-y-2">
              <div class="flex items-end gap-2">
                <label class="lbl w-24">تولید شد<input v-model.number="made.qty" type="number" min="1" class="inp" /></label>
                <label class="lbl flex-1">تاریخ<JalaliDateField v-model="made.date" :clearable="false" /></label>
              </div>
              <div class="flex items-end gap-2">
                <label class="lbl flex-1">توضیح<input v-model="made.note" class="inp" placeholder="اختیاری" /></label>
                <button class="bg-emerald-600 text-white rounded-xl px-3 py-2" :disabled="busy || !made.qty" @click="recordMade">ثبت تولید</button>
              </div>
              <p class="text-[11px] text-slate-500">
                مانده‌ی تولید: {{ fa(Math.max(openJob.qty - openJob.produced, 0)) }} رول · ثبت که شود، همان مقدار برای ارسال به پشتیبانی می‌رود.
              </p>
              <button v-if="me?.rights.manage && openJob.produced" class="text-emerald-700 text-xs font-medium py-1" :disabled="busy" @click="finishJob">پایان تولید این ردیف</button>
            </div>
          </section>

          <!-- closed short -->
          <section v-if="line.shortage || line.qty_waived" class="rounded-xl bg-orange-50 p-3 space-y-2">
            <p v-if="line.shortage" class="font-medium text-orange-800">کسری تولید: {{ fa(line.shortage) }} رول</p>
            <p v-if="line.qty_waived" class="text-xs text-orange-800">{{ fa(line.qty_waived) }} رول با تصمیم پشتیبانی تحویل نمی‌شود.</p>
            <template v-if="canDecide">
              <div class="flex items-end gap-2">
                <label class="lbl w-28">چند رول<input v-model.number="short.qty" type="number" min="1" :max="line.shortage" class="inp" /></label>
                <label class="lbl flex-1">انبار
                  <select v-model="short.source" class="inp"><option value="factory">کارخانه</option><option value="tehran">تهران</option></select>
                </label>
              </div>
              <div class="flex flex-wrap gap-2">
                <button class="bg-surface text-ink rounded-xl px-3 py-2" :disabled="busy" @click="decideShortage('produce')">دوباره تولید شود</button>
                <button class="bg-surface text-ink rounded-xl px-3 py-2" :disabled="busy" @click="decideShortage('stock')">از انبار برود</button>
                <button class="bg-surface text-red-600 rounded-xl px-3 py-2" :disabled="busy" @click="decideShortage('waive')">تحویل نشود</button>
              </div>
            </template>
            <p v-else-if="line.shortage" class="text-xs text-orange-800">منتظر تصمیم پشتیبانی.</p>
          </section>

          <!-- dispatch -->
          <section v-if="line.dispatches?.length" class="space-y-2">
            <h4 class="text-xs text-slate-400">ارسال</h4>
            <div v-for="x in line.dispatches.filter((y) => y.status !== 'cancelled')" :key="x.id" class="rounded-xl border border-slate-100 p-3 space-y-2">
              <div class="flex items-center gap-2">
                <span class="font-medium text-ink">{{ fa(x.qty) }} رول</span>
                <span class="text-slate-500">از {{ x.source_label }}{{ x.from_production ? " (تولیدشده)" : "" }}</span>
                <span class="flex-1" />
                <span :class="x.status === 'delivered' ? 'text-emerald-700' : x.status === 'shipped' ? 'text-sky-700' : 'text-amber-700'">
                  {{ x.status === "ready" && x.planned_on ? `ارسال ${jalaliLabel(x.planned_on)}` : x.status_label }}
                </span>
              </div>
              <p v-if="x.shipped_on || x.carrier" class="text-xs text-slate-400">
                <template v-if="x.shipped_on">ارسال {{ jalaliLabel(x.shipped_on) }}</template>
                <template v-if="x.carrier"> · {{ x.carrier }}</template>
                <template v-if="x.delivered_on"> · تحویل {{ jalaliLabel(x.delivered_on) }}</template>
              </p>
              <div v-if="canShip && x.status === 'ready'" class="space-y-2 pt-1">
                <div class="flex items-end gap-2">
                  <label class="lbl w-24" title="کمتر از کل بزنید تا بقیه پارت جدا با زمان خودش بماند">این پارت<input v-model.number="form(x).part" type="number" min="1" :max="x.qty" class="inp" /></label>
                  <label class="lbl flex-1">زمان ارسال<JalaliDateField v-model="form(x).date" :clearable="false" /></label>
                  <button class="bg-slate-100 rounded-xl px-3 py-2 text-ink" :disabled="busy" @click="dispatchAct(x, 'plan')">اعلام زمان</button>
                </div>
                <div class="flex items-end gap-2">
                  <label class="lbl w-24">مقدار<input v-model.number="form(x).qty" type="number" class="inp" /></label>
                  <label class="lbl flex-1">بارنامه / راننده<input v-model="form(x).carrier" class="inp" /></label>
                  <button class="bg-sky-600 text-white rounded-xl px-3 py-2" :disabled="busy" @click="dispatchAct(x, 'ship')">ارسال شد</button>
                </div>
              </div>
              <button v-if="x.status === 'shipped' && canShip" class="w-full bg-emerald-50 text-emerald-700 rounded-xl py-2" :disabled="busy" @click="dispatchAct(x, 'deliver')">
                تحویل مشتری شد
              </button>
            </div>
          </section>

          <!-- trail -->
          <section v-if="line.events?.length" class="space-y-2">
            <h4 class="text-xs text-slate-400">تاریخچه</h4>
            <ol class="border-r-2 border-slate-100 pr-4 space-y-3">
              <li v-for="e in [...line.events].reverse()" :key="e.id" class="relative">
                <span class="absolute -right-[21px] top-1.5 w-2.5 h-2.5 rounded-full" :class="DOT[e.action] ?? 'bg-slate-300'" />
                <p class="text-ink">
                  {{ e.action_label }}<span v-if="e.as_role" class="text-slate-500"> · {{ e.as_role }}</span>
                </p>
                <p class="text-xs text-slate-400">{{ e.actor }} · {{ jalaliLabel(e.at, true) }}</p>
                <p v-if="Object.keys(e.changes || {}).length" class="text-xs text-sky-700">{{ changeText(e.changes) }}</p>
                <p v-if="e.note" class="text-xs text-slate-600">{{ faDigits(e.note) }}</p>
              </li>
            </ol>
          </section>
        </div>

        <footer class="px-5 py-3 border-t border-slate-100 flex gap-3 text-sm">
          <button class="text-sky-700" @click="router.push({ name: 'orders-sheet', params: { id: line.sheet } }); emit('close')">برگه‌ی کامل</button>
          <button v-if="line.editable" class="text-sky-700" @click="router.push({ name: 'orders-edit', params: { id: line.sheet } }); emit('close')">اصلاح و ارسال دوباره</button>
          <span class="flex-1" />
          <button v-if="line.can_cancel" class="text-red-500" @click="cancelLine">لغو این ردیف</button>
        </footer>
      </aside>
    </div>
  </Teleport>
</template>

<style scoped>
.lbl { @apply flex flex-col gap-1 text-xs text-slate-500; }
.inp { @apply w-full bg-surface rounded-lg px-2.5 py-2 text-base lg:text-sm text-ink outline-none border border-slate-200 focus:ring-2 focus:ring-slate-300; }
</style>
