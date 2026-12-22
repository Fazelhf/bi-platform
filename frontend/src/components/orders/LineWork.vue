<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { errorText, ordersApi, type Dispatch, type Line } from "@/api/orders";
import { attempt, newKey } from "@/api/plan";
import { PRIVATE_CHANNEL } from "@/composables/useOrderFilter";
import { isTehranAsk } from "@/composables/useSigning";
import { prompt, toast } from "@/composables/useUi";
import { jalaliLabel, todayIso } from "@/utils/jalali";
import JalaliDateField from "@/components/JalaliDateField.vue";
import { useStockCheck } from "@/composables/useStockCheck";
import PartsList from "./PartsList.vue";
import StockHint from "./StockHint.vue";
import { fa } from "./format";

/**
 * Where the row's rolls are, part by part, with the next button beside each
 * part for whoever it belongs to. Everyone else reads the same lines without
 * the buttons — the salesperson follows every step here.
 */
const props = defineProps<{
  line: Line;
}>();
const emit = defineEmits<{ (e: "changed"): void }>();

const busy = ref(false);
async function run(work: () => Promise<unknown>, done: string) {
  busy.value = true;
  try {
    await work();
    toast.success(done);
    emit("changed");
  } catch (e) {
    toast.error(errorText(e));
  } finally {
    busy.value = false;
  }
}

// -- signature -------------------------------------------------------------
const total = computed(() => props.line.rolls);
const asksTehran = computed(() => isTehranAsk(props.line));
const tehran = ref<number | null | "">(null);
watch(() => props.line.id, () => { tehran.value = null; });
const tehranGiven = computed(() => tehran.value !== null && tehran.value !== "");

const { stores, answers } = useStockCheck(() => ({
  lines: !props.line.is_demo && (asksTehran.value || props.line.todo.includes("supply")) ? [props.line.id] : [],
}));
const answer = computed(() => answers.value[props.line.id]);
watch(answer, (a) => {
  if (a?.ready && a.level !== "similar" && asksTehran.value && !tehranGiven.value && stores.value.includes("tehran")) {
    tehran.value = Math.min(a.tehran, total.value);
  }
});

function approve() {
  return run(() => ordersApi.decide([{
    line: props.line.id, action: "approve",
    allocation: asksTehran.value ? { tehran: Number(tehran.value) } : undefined,
  }]), "تأیید شد");
}
async function sendBack(action: "reject" | "revision") {
  const note = await prompt({
    title: action === "reject" ? "رد ردیف" : "برگشت برای اصلاح",
    message: action === "reject" ? "دلیل رد:" : "چه چیزی اصلاح شود؟",
  });
  if (!note?.trim()) return;
  await run(() => ordersApi.decide([{ line: props.line.id, action, note }]), action === "reject" ? "رد شد" : "برای اصلاح برگشت");
}

// -- the factory, or پشتیبانی for what is bought in --------------------------------------------------------------
const job = computed(() => (props.line.jobs ?? []).find((j) => j.process === "slitting" && !["done", "cancelled"].includes(j.status)) ?? null);
const left = computed(() => (job.value ? Math.max(job.value.qty - job.value.produced, 0) : 0));
const works = computed(() => props.line.can_make && props.line.stage === "execution" && !!job.value);
const replan = ref(false);
const f = reactive({ stock: 0, date: "", made: 0, madeOn: todayIso() });
/** Only when the row itself moved on, so a refresh does not wipe what is typed. */
watch(() => {
  const j = job.value;
  return [props.line.id, j?.id, j?.status, j?.qty, j?.produced, j?.planned_date].join();
}, () => {
  Object.assign(f, { stock: 0, date: job.value?.planned_date ?? "", made: left.value, madeOn: todayIso() });
  replan.value = false;
}, { immediate: true });
/** What is on the plan has its day there, and is moved there. */
const canReplan = computed(() => works.value && !props.line.on_plan);
const asksSupply = computed(() => works.value && (replan.value || (props.line.on_plan
  ? props.line.todo.includes("supply") : job.value!.status === "queued")));
const toMake = computed(() => Math.max(left.value - (Number(f.stock) || 0), 0));

let madeKey = newKey();
async function recordMade() {
  busy.value = true;
  const body = { qty: Number(f.made), date: f.madeOn, client_key: madeKey };
  if (await attempt((x) => ordersApi.produced(props.line.id, { ...body, ...x }),
    `${props.line.bought ? "رسید" : "تولید"} ثبت شد${props.line.channel === PRIVATE_CHANNEL ? "" : "؛ از مدیر فروش برای ارسال پرسیده شد"}`)) {
    madeKey = newKey();
    emit("changed");
  }
  busy.value = false;
}
// -- کسری: make it again, send it from a warehouse, or let it go ---------------
const decides = computed(() => props.line.can_decide && props.line.shortage > 0);
const short = reactive({ qty: 0, source: "factory" });
watch(() => props.line, (l) => { short.qty = l.shortage; if (l.bought) short.source = "tehran"; }, { immediate: true });
async function decideShortage(action: "produce" | "stock" | "waive") {
  let note = "";
  if (action === "waive") {
    note = (await prompt({ title: `${fa(short.qty)} رول تحویل نمی‌شود`, message: "دلیل (با مشتری هماهنگ شده؟):" })) ?? "";
    if (!note.trim()) return;
  }
  await run(() => ordersApi.shortage(props.line.id, { action, qty: Number(short.qty), source: short.source, note }), "تصمیم ثبت شد");
}

// -- loads -------------------------------------------------------------------
const loads = computed(() => (props.line.dispatches ?? [])
  .filter((d) => d.status !== "cancelled")
  .slice().reverse());
const forms = reactive<Record<string, { date: string; delivered: string; qty: number; carrier: string }>>({});
/** Per load and status, so a load that moved on starts from its own dates. */
const form = (d: Dispatch) => (forms[d.id + d.status] ??= {
  date: d.shipped_on ?? d.planned_on ?? todayIso(), delivered: d.delivered_on ?? todayIso(), qty: d.qty, carrier: d.carrier,
});
const fixing = ref<number | null>(null);
async function saveSent(d: Dispatch) {
  const { date, delivered, carrier } = form(d);
  await act(d, "edit", { shipped_on: date, carrier, ...(d.status === "delivered" ? { delivered_on: delivered } : {}) }, "اصلاح شد");
  fixing.value = null;
}

function loadText(d: Dispatch): string {
  if (d.status === "delivered") return `تحویل شد${d.delivered_on ? ` · ${jalaliLabel(d.delivered_on)}` : ""}`;
  if (d.status === "shipped") return `ارسال شد${d.shipped_on ? ` · ${jalaliLabel(d.shipped_on)}` : ""}${d.carrier ? ` · ${d.carrier}` : ""}`;
  if (d.release === "waiting") return "آماده است؛ منتظر تأیید مدیر فروش";
  if (d.release === "held") return `مدیر فروش فعلاً نگه داشته${d.hold_note ? `: ${d.hold_note}` : ""}`;
  return d.planned_on ? `ارسال در ${jalaliLabel(d.planned_on)}` : "ارسال تأیید شد؛ منتظر بارگیری";
}
const TONE: Record<string, string> = { waiting: "text-amber-700", held: "text-orange-700", ok: "text-sky-700" };
const loadTone = (d: Dispatch) => (d.status === "delivered" ? "text-emerald-700" : d.status === "shipped" ? "text-sky-700" : TONE[d.release]);

const act = (d: Dispatch, action: string, body: any, done: string) => run(() => ordersApi.dispatchAction(d.id, action, body), done);
async function hold(d: Dispatch) {
  const note = await prompt({ title: "فعلاً ارسال نشود", message: "دلیل را بنویسید تا کارشناس بداند:" });
  if (note === null) return;
  await act(d, "release", { ok: false, note }, "نگه داشته شد");
}

const shown = computed(() => props.line.todo.includes("sign") || (props.line.stage === "execution" && !!job.value) || loads.value.length > 0 || props.line.shortage > 0);
</script>

<template>
  <div v-if="shown" class="text-sm space-y-2">
    <!-- signature -->
    <div v-if="line.todo.includes('sign')" class="flex flex-wrap items-center gap-2">
      <template v-if="asksTehran">
        <span class="text-slate-600">انبار تهران چند رول دارد؟</span>
        <span class="inline-flex rounded-lg border border-slate-200 overflow-hidden">
          <button class="seg" :class="tehranGiven && Number(tehran) === 0 ? 'bg-panel text-white' : ''" @click="tehran = 0">ندارد</button>
          <button class="seg border-r border-slate-200" :class="tehranGiven && Number(tehran) === total ? 'bg-panel text-white' : ''" @click="tehran = total">همه ({{ fa(total) }})</button>
        </span>
        <input v-model="tehran" type="number" inputmode="numeric" min="0" :max="total" class="inp w-24" placeholder="تعداد" aria-label="موجودی انبار تهران" />
        <span v-if="tehranGiven && Number(tehran) < total" class="text-xs text-slate-500">{{ fa(total - Number(tehran)) }} رول {{ line.bought ? "را شما تأمین می‌کنید" : "با کارخانه" }}</span>
      </template>
      <span class="inline-flex gap-2">
        <button class="btn bg-emerald-600 text-white" :disabled="busy || (asksTehran && !tehranGiven)" @click="approve">تأیید</button>
        <button class="btn bg-slate-100 text-orange-700" :disabled="busy" @click="sendBack('revision')">برگشت</button>
        <button class="btn bg-slate-100 text-red-600" :disabled="busy" @click="sendBack('reject')">رد</button>
      </span>
      <StockHint v-if="asksTehran" class="w-full" :answer="answer" :stores="stores" :rolls="total" />
    </div>

    <template v-if="!line.todo.includes('sign')">
      <!-- factory, or پشتیبانی for a label or a ribbon -->
      <div v-if="job && line.stage === 'execution'" class="part">
        <div class="w-full space-y-1 py-1">
          <p v-if="job.status === 'queued'" class="text-slate-600">
            <b class="text-ink">{{ fa(left) }} رول</b>
            <span class="text-amber-700"> — {{ works ? (line.bought ? "از تأمین‌کننده سفارش بگذارید" : line.on_plan ? "اگر در انبار دارید ثبت کنید؛ بقیه را در برنامه تولید بگذارید" : "چند رول در انبار دارید و بقیه کی تولید می‌شود؟") : line.bought ? "پشتیبانی هنوز سفارش نداده" : "منتظر برنامه‌ریزی کارخانه" }}</span>
          </p>
          <PartsList v-else :line="line" class="!text-sm !leading-6" />
          <StockHint v-if="works && asksSupply" :answer="answer" :stores="stores" :rolls="left" />
        </div>
        <div v-if="asksSupply" class="part-do">
          <label class="lbl w-28">{{ line.bought ? "الان داریم" : "در انبار داریم" }}<input v-model.number="f.stock" type="number" inputmode="numeric" min="0" :max="left" class="inp" /></label>
          <label v-if="toMake && !line.on_plan" class="lbl w-40">{{ fa(toMake) }} رول {{ line.bought ? "می‌رسد تا" : "تولید تا" }}<JalaliDateField v-model="f.date" :placeholder="line.bought ? 'اگر معلوم است' : undefined" /></label>
          <button v-if="line.on_plan" class="btn bg-slate-100 text-ink" :disabled="busy || !f.stock"
            @click="run(() => ordersApi.supply(line.id, { stock: Number(f.stock) }), toMake ? 'موجودی ثبت شد؛ بقیه را در برنامه تولید بگذارید' : 'ثبت شد')">ثبت موجودی</button>
          <button v-else class="btn bg-emerald-600 text-white" :disabled="busy || (!line.bought && !!toMake && !f.date)"
            @click="run(() => ordersApi.supply(line.id, { stock: Number(f.stock) || 0, date: (toMake && f.date) || undefined }), 'ثبت شد')">{{ line.bought && toMake ? (replan ? "ثبت موعد" : "سفارش گذاشتم") : "ثبت" }}</button>
          <button v-if="f.stock !== left" class="btn text-sky-700" @click="f.stock = left">{{ line.bought ? "همه را داریم" : "همه در انبار هست" }}</button>
          <button v-if="replan" class="btn text-slate-500" @click="replan = false">انصراف</button>
          <router-link v-if="line.on_plan && toMake" class="btn bg-emerald-600 text-white" :to="{ name: 'orders-production', query: { job: job.id, plan: 1 } }">گذاشتن {{ fa(toMake) }} رول در برنامه تولید</router-link>
        </div>
        <div v-else-if="works" class="part-do">
          <template v-if="!line.on_plan && left">
            <label class="lbl w-28">{{ line.bought ? "تعداد رسیده" : "تولید شده" }}<input v-model.number="f.made" type="number" inputmode="numeric" min="1" :max="left" class="inp" /></label>
            <label class="lbl w-40">{{ line.bought ? "تاریخ رسیدن" : "تاریخ تولید" }}<JalaliDateField v-model="f.madeOn" :clearable="false" /></label>
            <button class="btn bg-emerald-600 text-white" :disabled="busy || !f.made" @click="recordMade">{{ !line.bought ? "ثبت تولید" : f.made && Number(f.made) < left ? "این بخش رسید" : "تأمین شد، رسید" }}</button>
          </template>
          <!-- Made, moved and finished in one place only. -->
          <router-link v-if="line.on_plan" class="btn bg-slate-100 text-ink" :to="{ name: 'orders-production', query: { job: job.id } }">ثبت تولید در برنامه تولید</router-link>
          <button v-if="canReplan" class="btn text-sky-700" @click="replan = true">{{ line.bought ? "تغییر موعد یا موجودی" : "تغییر قول یا موجودی" }}</button>
        </div>
      </div>

      <!-- closed short -->
      <div v-if="line.shortage || line.qty_waived" class="part !border-orange-300">
        <p class="part-head">
          <template v-if="line.shortage"><b class="text-orange-800">{{ fa(line.shortage) }} رول کسری</b><span v-if="!decides" class="text-orange-700"> — منتظر تصمیم پشتیبانی</span></template>
          <span v-if="line.qty_waived" class="text-slate-500"> {{ fa(line.qty_waived) }} رول با تصمیم پشتیبانی تحویل نمی‌شود</span>
        </p>
        <div v-if="decides" class="part-do">
          <label class="lbl w-24">تعداد<input v-model.number="short.qty" type="number" inputmode="numeric" min="1" :max="line.shortage" class="inp" /></label>
          <button class="btn bg-slate-100 text-ink" :disabled="busy || !short.qty" @click="decideShortage('produce')">{{ line.bought ? "دوباره تأمین شود" : "دوباره تولید شود" }}</button>
          <label class="lbl w-28">انبار
            <select v-model="short.source" class="inp"><option v-if="!line.bought" value="factory">کارخانه</option><option value="tehran">تهران</option></select>
          </label>
          <button class="btn bg-slate-100 text-ink" :disabled="busy || !short.qty" @click="decideShortage('stock')">از انبار برود</button>
          <button class="btn bg-slate-100 text-red-600" :disabled="busy || !short.qty" @click="decideShortage('waive')">تحویل نشود</button>
        </div>
      </div>

      <!-- loads -->
      <div v-for="d in loads" :key="d.id" class="part">
        <p class="part-head">
          <b class="text-ink">{{ fa(d.qty) }} رول</b> {{ d.source_label }}{{ d.from_production ? (line.bought ? " (تأمین‌شده) " : " (تولیدشده) ") : " " }}<span :class="loadTone(d)">— {{ loadText(d) }}</span>
        </p>
        <div v-if="d.can.includes('release')" class="part-do">
          <button class="btn bg-emerald-600 text-white" :disabled="busy" @click="act(d, 'release', { ok: true }, 'تأیید ارسال ثبت شد')">ارسال شود</button>
          <button v-if="d.release === 'waiting'" class="btn bg-slate-100 text-orange-700" :disabled="busy" @click="hold(d)">فعلاً نه</button>
        </div>
        <div v-if="d.can.includes('ship')" class="part-do">
          <label class="lbl w-24" title="کمتر از کل بزنید تا بقیه پارت جدا بماند">تعداد<input v-model.number="form(d).qty" type="number" inputmode="numeric" min="1" :max="d.qty" class="inp" /></label>
          <label class="lbl w-40">تاریخ ارسال<JalaliDateField v-model="form(d).date" :clearable="false" /></label>
          <button class="btn bg-slate-100 text-ink" :disabled="busy" @click="act(d, 'plan', { date: form(d).date, qty: form(d).qty }, 'زمان ارسال اعلام شد')">اعلام زمان</button>
          <label class="lbl w-44">راننده / بارنامه<input v-model="form(d).carrier" class="inp" placeholder="اختیاری" /></label>
          <button class="btn bg-sky-600 text-white" :disabled="busy" @click="act(d, 'ship', { date: form(d).date, qty: form(d).qty, carrier: form(d).carrier }, `ارسال در ${jalaliLabel(form(d).date)} ثبت شد`)">ارسال شد</button>
        </div>
        <button v-if="d.can.includes('undo')" class="btn text-slate-500" :disabled="busy" @click="act(d, 'undo', {}, 'یک مرحله برگشت')">برگشت به مرحله قبل</button>
        <div v-if="d.can.includes('deliver') || d.can.includes('edit')" class="part-do">
          <template v-if="fixing === d.id">
            <label class="lbl w-40">تاریخ ارسال<JalaliDateField v-model="form(d).date" :clearable="false" /></label>
            <label v-if="d.status === 'delivered'" class="lbl w-40">تاریخ تحویل<JalaliDateField v-model="form(d).delivered" :clearable="false" /></label>
            <label class="lbl w-44">راننده / بارنامه<input v-model="form(d).carrier" class="inp" placeholder="اختیاری" /></label>
            <button class="btn bg-panel text-white" :disabled="busy" @click="saveSent(d)">ذخیره</button>
            <button class="btn text-slate-500" @click="fixing = null">انصراف</button>
          </template>
          <template v-else>
            <template v-if="d.can.includes('deliver')">
              <label class="lbl w-40">تاریخ تحویل<JalaliDateField v-model="form(d).delivered" :clearable="false" /></label>
              <button class="btn bg-emerald-50 text-emerald-700" :disabled="busy" @click="act(d, 'deliver', { date: form(d).delivered }, 'تحویل ثبت شد')">به مشتری تحویل شد</button>
            </template>
            <button v-if="d.can.includes('edit')" class="btn text-sky-700" @click="fixing = d.id">ویرایش تاریخ و راننده</button>
          </template>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.part { @apply flex flex-wrap items-end gap-x-4 gap-y-2 border-r-2 border-slate-200 pr-3; }
.part-head { @apply text-slate-600 py-1.5; }
.part-do { @apply flex flex-wrap items-end gap-2; }
.btn { @apply rounded-lg px-3 py-2 lg:py-1.5 whitespace-nowrap disabled:opacity-40; }
.seg { @apply px-3 py-2 lg:py-1.5 text-ink whitespace-nowrap; }
.lbl { @apply flex flex-col gap-1 text-xs text-slate-500; }
.inp { @apply w-full bg-surface rounded-lg px-2.5 py-2 lg:py-1.5 text-base lg:text-sm text-ink outline-none border border-slate-200 focus:ring-2 focus:ring-slate-300; }
.inp.w-24 { width: 6rem; }
</style>
