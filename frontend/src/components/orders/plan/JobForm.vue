<script setup lang="ts">
import { computed, reactive, ref } from "vue";
import Drawer from "@/components/admin/Drawer.vue";
import { attempt, planApi, type JobDetail, type PlanOptions, type Process, type QueueLine } from "@/api/plan";
import { faDigits } from "@/utils/jalali";
import { fa, specFa } from "../format";

/**
 * A job's own fields. New: a print job for an order row (`line`) or one no
 * order asked for. Existing: `job`. Design and colours are the press's;
 * the slitting form never shows them.
 */
const props = defineProps<{ options: PlanOptions; process: Process; job?: JobDetail | null; line?: QueueLine | null }>();
const emit = defineEmits<{ (e: "saved", job: JobDetail): void; (e: "close"): void }>();

const j = props.job;
const f = reactive({
  plan_no: j?.plan_no ?? "", title: j?.title ?? "", customer_name: j?.customer_name ?? "",
  no_order_reason: "", qty: j?.qty ?? null as number | null,
  paper: j?.paper ?? null as number | null, carton: j?.carton ?? null as number | null,
  print_design: j?.print_design ?? props.line?.print_text ?? "", color_count: j?.color_count ?? null as number | null | "",
  note: j?.note ?? "",
});
const isPrint = computed(() => props.process === "print");
const ownOrder = computed(() => !!(j?.line || props.line));
/** An order's slitting quantity is پشتیبانی's decision on the order. */
const qtyFixed = computed(() => !!j?.line && !isPrint.value);
const list = (kind: "paper" | "carton") =>
  props.options.options.filter((o) => o.kind === kind && (o.is_active || o.id === (j?.[kind] ?? null)));
const title = computed(() => j ? `ویرایش ${faDigits(j.number)}` : props.line ? `برنامه‌ی چاپ سفارش ${faDigits(props.line.order_number)}` : "برنامه‌ی بدون سفارش");

const busy = ref(false);
async function save() {
  busy.value = true;
  const body: Record<string, any> = { plan_no: f.plan_no, paper: f.paper, carton: f.carton, note: f.note };
  if (!ownOrder.value) Object.assign(body, { title: f.title, customer_name: f.customer_name });
  if (!qtyFixed.value) body.qty = f.qty;
  if (isPrint.value) Object.assign(body, { print_design: f.print_design, color_count: f.color_count || null });
  if (!j) Object.assign(body, { process: props.process, line: props.line?.line, no_order_reason: f.no_order_reason });
  const out = await attempt(() => (j ? planApi.editJob(j.id, body) : planApi.createJob(body)), "ذخیره شد");
  busy.value = false;
  if (out) emit("saved", out);
}
</script>

<template>
  <Drawer open :title="title" width="sm" :busy="busy" @close="emit('close')">
    <form id="plan-job" class="space-y-3 text-xs text-slate-500" @submit.prevent="save">
      <p v-if="line" class="text-sm text-ink">{{ specFa(line.title) }} · {{ fa(line.order_qty) }} رول · {{ line.customer_name }}</p>
      <template v-if="!ownOrder">
        <label class="lbl">شرح محصول<input v-model="f.title" required maxlength="150" class="fld" /></label>
        <label class="lbl">مشتری (اختیاری)<input v-model="f.customer_name" maxlength="200" class="fld" /></label>
        <label v-if="!j" class="lbl">چرا بدون سفارش؟<input v-model="f.no_order_reason" required maxlength="300" class="fld" placeholder="برای انبار، ادامه‌ی کار قبلی…" /></label>
      </template>
      <label v-if="!qtyFixed" class="lbl">مقدار ({{ isPrint ? "متر" : "رول" }})<input v-model.number="f.qty" type="number" min="1" required class="fld" /></label>
      <p v-else class="text-slate-400">مقدار {{ fa(j!.qty) }} رول از سفارش می‌آید و این‌جا عوض نمی‌شود.</p>
      <template v-if="isPrint">
        <label class="lbl">طرح چاپ<input v-model="f.print_design" maxlength="150" class="fld" /></label>
        <label class="lbl">تعداد رنگ<input v-model.number="f.color_count" type="number" min="1" max="8" class="fld" /></label>
      </template>
      <label class="lbl">شماره‌ی برنامه‌ی کارخانه<input v-model="f.plan_no" maxlength="24" class="fld" /></label>
      <div class="grid grid-cols-2 gap-3">
        <label class="lbl">کاغذ
          <select v-model="f.paper" class="fld">
            <option :value="null">{{ j?.order_paper ? `طبق سفارش: ${j.order_paper}` : "—" }}</option>
            <option v-for="o in list('paper')" :key="o.id" :value="o.id">{{ o.name }}</option>
          </select>
        </label>
        <label v-if="!isPrint" class="lbl">کارتن
          <select v-model="f.carton" class="fld">
            <option :value="null">{{ j?.order_carton ? `طبق سفارش: ${j.order_carton}` : "—" }}</option>
            <option v-for="o in list('carton')" :key="o.id" :value="o.id">{{ o.name }}</option>
          </select>
        </label>
      </div>
      <label class="lbl">توضیح<input v-model="f.note" maxlength="300" class="fld" /></label>
    </form>
    <template #footer>
      <button class="text-sm text-slate-500 px-3 py-2" @click="emit('close')">انصراف</button>
      <button form="plan-job" class="bg-panel text-white rounded-xl px-5 py-2 text-sm">ذخیره</button>
    </template>
  </Drawer>
</template>

<style scoped>
.lbl { @apply block space-y-1; }
.fld { @apply block w-full bg-slate-100 rounded-xl px-3 py-2 text-sm text-ink outline-none focus:ring-2 focus:ring-slate-300; }
</style>
