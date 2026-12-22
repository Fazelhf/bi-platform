<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { errorText, ordersApi, type Line } from "@/api/orders";
import { attempt, newKey } from "@/api/plan";
import { isTehranAsk, type Signing } from "@/composables/useSigning";
import { prompt, toast } from "@/composables/useUi";
import { todayIso } from "@/utils/jalali";
import JalaliDateField from "@/components/JalaliDateField.vue";
import StockHint from "./StockHint.vue";
import { fa } from "./format";

/**
 * The one thing this row asks of this person, and nothing else. Anything
 * rarer — sending in parts, moving a date, changing the quantity — is in the
 * panel a click on the row opens.
 */
const props = defineProps<{ line: Line; sign?: Signing }>();
const emit = defineEmits<{ (e: "changed"): void; (e: "open"): void }>();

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

async function sendBack(action: "reject" | "revision") {
  const note = await prompt({
    title: action === "reject" ? "رد ردیف" : "برگشت برای اصلاح",
    message: action === "reject" ? "دلیل رد:" : "چه چیزی اصلاح شود؟",
  });
  if (note?.trim()) await run(() => ordersApi.decide([{ line: props.line.id, action, note }]), action === "reject" ? "رد شد" : "برای اصلاح برگشت");
}

const tehran = computed({
  get: () => props.sign?.tehran[props.line.id] ?? null,
  set: (v) => { props.sign!.tehran[props.line.id] = v; },
});
const given = (n: number) => tehran.value !== null && tehran.value !== "" && Number(tehran.value) === n;

/** First thing waiting; the next one shows once this is answered. */
const kind = computed(() => props.line.todo[0] ?? null);
const job = computed(() => (props.line.jobs ?? []).find((j) => j.process === "slitting" && !["done", "cancelled"].includes(j.status)) ?? null);
const left = computed(() => (job.value ? Math.max(job.value.qty - job.value.produced, 0) : 0));
const load = computed(() => (props.line.dispatches ?? []).find((d) => d.status === "ready"
  && (kind.value === "release" ? d.release === "waiting" : d.release === "ok") && d.can.includes(kind.value as any)) ?? null);

const f = reactive({ stock: 0, date: "", made: 0, madeOn: todayIso() });
/** Only when the row itself moved on: another row's save must not wipe what is typed here. */
watch(() => {
  const j = job.value;
  return [props.line.id, j?.id, j?.status, j?.qty, j?.produced, j?.planned_date].join();
}, () => Object.assign(f, { stock: 0, date: "", made: left.value, madeOn: todayIso() }), { immediate: true });
/** انبار کارخانه's own figure, until someone types over it. */
watch(() => props.sign?.suggest[props.line.id], (n) => {
  if (n && !f.stock && !props.line.bought && kind.value === "supply") f.stock = Math.min(n, left.value);
}, { immediate: true });
const shared = computed(() => {
  const a = props.sign?.stock.answers[props.line.id], n = props.sign?.suggest[props.line.id];
  return !!a && n !== undefined && isTehranAsk(props.line) && n < Math.min(a.tehran, props.line.rolls);
});
const rest = computed(() => Math.max(left.value - (Number(f.stock) || 0), 0));

let madeKey = newKey();
async function recordMade() {
  busy.value = true;
  const body = { qty: Number(f.made), date: f.madeOn, client_key: madeKey };
  if (await attempt((x) => ordersApi.produced(props.line.id, { ...body, ...x }), props.line.bought ? "رسید ثبت شد" : "تولید ثبت شد")) {
    madeKey = newKey();
    emit("changed");
  }
  busy.value = false;
}

/** Promised for another day: the panel asks which day it really left. */
function ship() {
  const d = load.value!;
  if (d.planned_on && d.planned_on !== todayIso()) return emit("open");
  return run(() => ordersApi.dispatchAction(d.id, "ship", { date: todayIso(), qty: d.qty }), "ارسال ثبت شد");
}

async function hold() {
  const note = await prompt({ title: "فعلاً ارسال نشود", message: "دلیل:" });
  if (note !== null) await run(() => ordersApi.dispatchAction(load.value!.id, "release", { ok: false, note }), "نگه داشته شد");
}
</script>

<template>
  <div v-if="kind" :data-tour="`ord-act-${kind}${kind === 'supply' && line.bought ? '-bought' : ''}`" class="flex flex-wrap items-center gap-2 text-sm">
    <template v-if="kind === 'sign'">
      <template v-if="isTehranAsk(line) && sign">
        <span class="text-slate-500">انبار تهران:</span>
        <button class="btn" :class="given(0) ? 'bg-panel text-white' : 'bg-slate-100 text-ink'" @click="tehran = 0">ندارد</button>
        <button class="btn" :class="given(line.rolls) ? 'bg-panel text-white' : 'bg-slate-100 text-ink'" @click="tehran = line.rolls">دارد</button>
        <input v-model="tehran" type="number" inputmode="numeric" min="0" :max="line.rolls" class="inp w-20" placeholder="تعداد" aria-label="موجودی انبار تهران" />
      </template>
      <span class="whitespace-nowrap">
        <button v-if="sign" class="btn bg-emerald-600 text-white ml-1" :disabled="busy || sign.busy || !sign.answered(line)"
          :title="sign.answered(line) ? '' : 'اول موجودی انبار تهران را مشخص کنید'" @click="sign.send([line])">تأیید</button>
        <button class="lnk" :disabled="busy" @click="sendBack('revision')">برگشت</button>
        <button class="lnk" :disabled="busy" @click="sendBack('reject')">رد</button>
      </span>
    </template>

    <button v-else-if="kind === 'revise'" class="btn bg-panel text-white" @click="emit('open')">دیدن دلیل و اصلاح</button>

    <template v-else-if="kind === 'supply'">
      <span class="text-slate-500">{{ fa(left) }} رول{{ line.bought ? "، می‌رسد تا" : "؛ موجود در انبار" }}</span>
      <input v-if="!line.bought" v-model.number="f.stock" type="number" inputmode="numeric" min="0" :max="left" class="inp w-20" aria-label="موجودی انبار کارخانه" />
      <!-- When rolls are made is said on برنامه تولید, by giving them a نوبت. -->
      <template v-if="rest && !line.on_plan">
        <span v-if="!line.bought" class="text-slate-500">بقیه تا</span>
        <div class="w-36"><JalaliDateField v-model="f.date" :placeholder="line.bought ? 'اگر معلوم است' : undefined" /></div>
      </template>
      <template v-if="line.on_plan">
        <button class="btn bg-slate-100 text-ink" :disabled="busy || !f.stock" @click="run(() => ordersApi.supply(line.id, { stock: Number(f.stock) }), rest ? 'موجودی ثبت شد؛ بقیه را در برنامه تولید بگذارید' : 'ثبت شد')">ثبت موجودی</button>
        <router-link v-if="job && rest" class="btn bg-emerald-600 text-white" :to="{ name: 'orders-production', query: { job: job.id, plan: 1 } }">گذاشتن در برنامه تولید</router-link>
      </template>
      <button v-else class="btn bg-emerald-600 text-white" :disabled="busy || (!line.bought && !!rest && !f.date)"
        @click="run(() => ordersApi.supply(line.id, { stock: Number(f.stock) || 0, date: (rest && f.date) || undefined }), line.bought ? 'سفارش ثبت شد؛ وقتی رسید همین‌جا بزنید «رسید»' : 'ثبت شد')">{{ line.bought ? "سفارش گذاشتم" : "ثبت" }}</button>
      <button v-if="line.bought" class="lnk" @click="emit('open')">موجود داریم</button>
    </template>

    <!-- Bought in (or a demo): what the factory makes is recorded on برنامه تولید. -->
    <template v-else-if="kind === 'make'">
      <span class="text-slate-500">{{ line.bought ? "رسیده:" : "تولید شده:" }}</span>
      <input v-model.number="f.made" type="number" inputmode="numeric" min="1" :max="left" class="inp w-20" :aria-label="line.bought ? 'تعداد رسیده' : 'تعداد تولیدشده'" />
      <div class="w-36"><JalaliDateField v-model="f.madeOn" :clearable="false" /></div>
      <button class="btn bg-emerald-600 text-white" :disabled="busy || !f.made"
        @click="recordMade">{{ !line.bought ? "ثبت تولید" : f.made && Number(f.made) < left ? "این بخش رسید" : "تأمین شد، رسید" }}</button>
    </template>

    <template v-else-if="kind === 'shortage'">
      <span class="text-orange-700">{{ fa(line.shortage) }} رول کسری</span>
      <button class="btn bg-panel text-white" @click="emit('open')">تصمیم بگیرید</button>
    </template>

    <template v-else-if="load && kind === 'release'">
      <span class="text-slate-600">{{ fa(load.qty) }} رول آماده است</span>
      <button class="btn bg-emerald-600 text-white" :disabled="busy" @click="run(() => ordersApi.dispatchAction(load!.id, 'release', { ok: true }), 'تأیید ارسال ثبت شد')">ارسال شود</button>
      <button class="lnk" :disabled="busy" @click="hold">فعلاً نه</button>
    </template>

    <template v-else-if="load && kind === 'ship'">
      <button class="btn bg-sky-600 text-white" :disabled="busy" @click="ship">{{ fa(load.qty) }} رول ارسال شد</button>
      <button class="lnk" @click="emit('open')">زمان و راننده</button>
    </template>
    <StockHint v-if="sign && (kind === 'supply' || (kind === 'sign' && isTehranAsk(line)))" class="w-full"
      :answer="sign.stock.answers[line.id]" :stores="sign.stock.stores" :rolls="line.rolls" :shared="shared" />
  </div>
</template>

<style scoped>
.btn { @apply rounded-lg px-3 py-2 lg:py-1.5 whitespace-nowrap disabled:opacity-40; }
.lnk { @apply px-1.5 py-2 lg:py-1.5 text-slate-500 hover:text-ink whitespace-nowrap; }
.inp { @apply bg-surface rounded-lg px-2.5 py-2 lg:py-1.5 text-base lg:text-sm text-ink outline-none border border-slate-200 focus:ring-2 focus:ring-slate-300; }
</style>
