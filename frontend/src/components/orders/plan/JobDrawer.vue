<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { useRouter } from "vue-router";
import Drawer from "@/components/admin/Drawer.vue";
import JalaliDateField from "@/components/JalaliDateField.vue";
import Skeleton from "@/components/Skeleton.vue";
import { attempt, newKey, planApi, type JobDetail, type PlanOptions, type Run } from "@/api/plan";
import { errorText } from "@/api/orders";
import { confirm, prompt, toast } from "@/composables/useUi";
import { faDigits, jalaliLabel, todayIso } from "@/utils/jalali";
import { fa, specFa } from "../format";
import JobForm from "./JobForm.vue";
import RunForm from "./RunForm.vue";
import StatusChip from "./StatusChip.vue";
import { dayShort } from "./dates";

/** One job: what it is, its runs, what was made and by whom, and its end. */
const props = defineProps<{ id: number; options: PlanOptions; planning?: boolean; run?: number }>();
const emit = defineEmits<{ (e: "close"): void; (e: "changed"): void }>();
const router = useRouter();
const job = ref<JobDetail | null>(null);
const adding = ref(!!props.planning);
const editing = ref(false);
const editRun = ref<number | null>(null);
const busy = ref(false);

watch(() => props.id, async (id) => {
  job.value = null;
  try { job.value = await planApi.job(id); } catch (e) { toast.error(errorText(e)); emit("close"); }
}, { immediate: true });

const rights = computed(() => props.options.rights);
const open = computed(() => ["queued", "scheduled", "running"].includes(job.value?.status ?? ""));
/** Closed is not locked: what was typed wrong can still be put right. */
const canEdit = computed(() => rights.value.edit && job.value?.status !== "cancelled");
/** The day the factory already promised on the order row. Never «امروز» by
 *  itself: it was saved unnoticed over a promise of another day. */
const firstDay = computed(() => (!job.value?.runs.length && job.value?.promised) || "");
const lastRun = computed(() => job.value?.runs[job.value.runs.length - 1]);
const runText = (id: number | null) => {
  const r = job.value?.runs.find((x) => x.id === id);
  return r ? `${r.machine_name} · ${r.shift_label}` : "بدون نوبت";
};

async function act(send: (x: { confirm?: boolean }) => Promise<JobDetail>, done = "ثبت شد"): Promise<boolean> {
  busy.value = true;
  const out = await attempt(send, done);
  busy.value = false;
  if (!out) return false;
  job.value = out;
  emit("changed");
  return true;
}
function replaced(j: JobDetail) {
  // What is recorded next belongs to the نوبت just added.
  const added = j.runs.find((r) => !job.value?.runs.some((x) => x.id === r.id));
  if (added) made.run = added.id;
  job.value = j;
  adding.value = editing.value = false;
  editRun.value = null;
  emit("changed");
}

// -- output: on a run, or on a day of its own
const made = reactive({ run: null as number | null, qty: null as number | null | "", date: todayIso(), shift: "day", note: "" });
let key = newKey();
watch(job, (j) => {
  if (j && !j.runs.some((r) => r.id === made.run)) made.run = (j.runs.find((r) => r.id === props.run)
    ?? j.runs.find((r) => !r.recorded) ?? j.runs[j.runs.length - 1])?.id ?? null;
});
async function record() {
  const { run, qty, note } = made;
  const body = { qty, note, client_key: key };
  const ok = await act((x) => run ? planApi.output(run, { ...body, ...x })
    : planApi.act(props.id, "output", { ...body, date: made.date, shift: made.shift, ...x }), "تولید ثبت شد");
  if (ok) { Object.assign(made, { qty: null, note: "" }); key = newKey(); }
}
/** An entry being put right. */
const fix = reactive({ id: null as number | null, run: null as number | null, qty: 0, date: "", shift: "day", note: "" });
function openFix(o: JobDetail["outputs"][number]) {
  Object.assign(fix, {
    id: fix.id === o.id ? null : o.id, run: o.run, qty: o.qty, date: o.date, note: o.note,
    shift: props.options.shifts.find((s) => s.label === o.shift)?.value ?? "day",
  });
}
async function saveFix() {
  const { id, run, qty, date, shift, note } = fix;
  if (await act((x) => planApi.editOutput(id!, { run, qty, note, ...(run ? {} : { date, shift }), ...x }), "اصلاح شد")) fix.id = null;
}
async function removeRun(r: Run) {
  if (!(await confirm({ message: `نوبت ${r.machine_name}، ${dayShort(r.date)} حذف شود؟`, danger: true }))) return;
  if (!(await attempt(() => planApi.deleteRun(r.id).then(() => true), "نوبت حذف شد"))) return;
  emit("changed");
  try { job.value = await planApi.job(props.id); } catch (e) { toast.error(errorText(e)); }
}
async function voidOut(id: number, qty: number) {
  const note = await prompt({ title: `ابطال ثبت ${fa(qty)} ${job.value!.unit}`, message: "دلیل ابطال:" });
  if (note) act(() => planApi.voidOutput(id, note), "ثبت باطل شد");
}

async function finish() {
  const j = job.value!;
  let note = "";
  if (j.remaining) {
    note = (await prompt({
      title: `پایان با ${fa(j.remaining)} ${j.unit} کمتر`,
      message: j.line && j.process === "slitting" ? "کسری برای تصمیم به پشتیبانی می‌رود. دلیل:" : "دلیل:",
    })) ?? "";
    if (!note) return;
  }
  // The shortfall was confirmed above, with its reason.
  act(() => planApi.act(j.id, "finish", { note, confirm: true }), "برنامه تمام شد");
}
async function withReason(action: "reopen" | "cancel", title: string) {
  const note = await prompt({ title, message: "دلیل:" });
  if (note) act(() => planApi.act(props.id, action, { note }));
}
async function remove() {
  if (!(await confirm({ message: "این برنامه و نوبت‌هایش حذف شود؟", danger: true }))) return;
  if (await attempt(() => planApi.deleteJob(props.id).then(() => true), "برنامه حذف شد")) { emit("changed"); emit("close"); }
}
</script>

<template>
  <Drawer
    open width="lg" :busy="busy" :title="job ? specFa(job.title) : 'برنامه'"
    :subtitle="job ? faDigits([job.plan_no && `برنامه ${job.plan_no}`, job.number, job.customer_name].filter(Boolean).join(' · ')) : ''"
    @close="emit('close')"
  >
    <div v-if="!job" class="space-y-3"><Skeleton v-for="i in 4" :key="i" class="h-16" /></div>
    <div v-else class="space-y-5 text-sm">
      <section class="flex flex-wrap items-center gap-x-6 gap-y-2">
        <StatusChip :status="job.status" :label="job.status_label" />
        <span>برنامه <b class="text-ink">{{ fa(job.qty) }}</b></span>
        <span v-if="job.unmeasured" class="text-slate-500">در اکسل OK خورده؛ مقدار واقعی ندارد</span>
        <template v-else>
          <span>تولید <b class="text-ink">{{ fa(job.produced) }}</b></span>
          <span>مانده <b class="text-ink">{{ fa(job.remaining) }}</b> {{ job.unit }}</span>
        </template>
        <span v-if="job.over" class="text-amber-700">{{ fa(job.over) }} بیشتر از برنامه</span>
      </section>
      <p v-if="open && job.print_open" class="text-xs text-amber-700">چاپ این سفارش هنوز تمام نشده است.</p>
      <p v-if="job.same_plan_no.length" class="text-xs text-amber-700">
        همین شماره‌ی برنامه روی کار دیگری هم هست: {{ faDigits(job.same_plan_no.join("، ")) }}
      </p>

      <section>
        <dl class="grid grid-cols-[110px_1fr] gap-y-1.5 text-slate-600">
          <template v-if="job.order_number">
            <dt>سفارش</dt>
            <dd><button class="text-sky-700" @click="router.push({ name: 'orders-sheet', params: { id: job.sheet! } })">{{ faDigits(job.order_number) }} · ردیف {{ fa(job.row) }}</button></dd>
          </template>
          <template v-else><dt>{{ job.from_excel ? "منبع" : "بدون سفارش" }}</dt><dd>{{ job.no_order_reason }}</dd></template>
          <dt>کاغذ</dt><dd>{{ job.paper_name || job.order_paper || "—" }}</dd>
          <template v-if="job.process === 'slitting'">
            <dt>کارتن</dt>
            <dd>{{ job.carton_name || job.order_carton || "—" }}<template v-if="job.per_carton"> · {{ fa(job.per_carton) }}تایی</template></dd>
            <template v-if="job.print_text"><dt>چاپ</dt><dd>{{ job.print_text }}</dd></template>
          </template>
          <template v-else>
            <dt>طرح</dt><dd>{{ job.print_design || "—" }}</dd>
            <dt>تعداد رنگ</dt><dd>{{ fa(job.color_count) || "—" }}</dd>
          </template>
          <template v-if="job.promised"><dt>قول کارخانه تا</dt><dd>{{ jalaliLabel(job.promised) }}</dd></template>
          <template v-if="job.due_date"><dt>تحویل تا</dt><dd>{{ jalaliLabel(job.due_date) }}</dd></template>
          <template v-if="job.note"><dt>توضیح</dt><dd>{{ job.note }}</dd></template>
          <template v-if="job.finish_reason"><dt>دلیل پایان با کسری</dt><dd>{{ job.finish_reason }}</dd></template>
          <template v-if="job.cancel_reason"><dt>دلیل لغو</dt><dd>{{ job.cancel_reason }}</dd></template>
        </dl>
        <button v-if="canEdit" class="text-sky-700 text-xs py-2" @click="editing = true">ویرایش مشخصات</button>
      </section>

      <section class="space-y-2">
        <h3>نوبت‌ها</h3>
        <div v-if="job.runs.length" class="overflow-x-auto">
          <table class="w-full text-xs">
            <thead>
              <tr class="text-slate-400 text-right">
                <th>روز</th><th>دستگاه</th><th>شیفت</th><th class="text-left">شروع</th><th class="text-left">هدف</th>
                <th class="text-left">واقعی</th><th class="text-left">مانده</th><th />
              </tr>
            </thead>
            <tbody>
              <template v-for="r in job.runs" :key="r.id">
              <tr class="border-t border-slate-100">
                <td>{{ dayShort(r.date) }}</td><td>{{ r.machine_name }}</td><td>{{ r.shift_label }}</td>
                <td class="text-left">{{ fa(r.start) }}</td><td class="text-left">{{ fa(r.target_qty) || "—" }}</td>
                <td class="text-left font-bold">{{ r.actual ? fa(r.actual) : "—" }}</td><td class="text-left">{{ job.unmeasured ? "—" : fa(r.remaining) }}</td>
                <td class="text-left">
                  <template v-if="canEdit">
                    <button class="text-sky-700 px-1.5 py-1" @click="editRun = editRun === r.id ? null : r.id">ویرایش</button>
                    <button v-if="!r.actual" class="text-slate-500 hover:text-red-600 px-1.5 py-1" @click="removeRun(r)">حذف</button>
                  </template>
                </td>
              </tr>
              <tr v-if="editRun === r.id"><td colspan="8" class="bg-slate-50 !whitespace-normal">
                <RunForm :options="options" :process="job.process" :job="job" :run="r" @saved="replaced" @close="editRun = null" />
              </td></tr>
              </template>
            </tbody>
          </table>
        </div>
        <p v-else class="text-xs text-slate-400">هنوز نوبتی ندارد.</p>
        <p v-if="job.outside_runs" class="text-xs text-slate-500">{{ fa(job.outside_runs) }} {{ job.unit }} بدون نوبت ثبت شده و در جمع تولید هست.</p>
        <template v-if="open && rights.edit">
          <RunForm
            v-if="adding" :options="options" :process="job.process" :job="job" :date="firstDay"
            :machine="lastRun?.machine" :shift="lastRun?.shift" @saved="replaced" @close="adding = false"
          />
          <button v-else class="text-sky-700 text-xs py-1" @click="adding = true">+ نوبت تازه</button>
        </template>
      </section>

      <section class="space-y-2">
        <h3>تولید واقعی</h3>
        <!-- Not beside the «+ نوبت» form: two «روز» boxes on one screen were taken for each other. -->
        <form v-if="open && rights.record && !adding && editRun === null" class="flex flex-wrap items-end gap-2 text-xs text-slate-500" @submit.prevent="record">
          <label class="space-y-1"><span class="block">نوبت</span>
            <select v-model="made.run" class="fld w-52">
              <option v-for="r in job.runs" :key="r.id" :value="r.id">{{ dayShort(r.date) }} · {{ r.machine_name }} · {{ r.shift_label }}</option>
              <option :value="null">بدون نوبت</option>
            </select>
          </label>
          <template v-if="!made.run">
            <label class="space-y-1 w-36"><span class="block">روز</span><JalaliDateField v-model="made.date" :clearable="false" /></label>
            <label class="space-y-1"><span class="block">شیفت</span>
              <select v-model="made.shift" class="fld w-20"><option v-for="s in options.shifts" :key="s.value" :value="s.value">{{ s.label }}</option></select>
            </label>
          </template>
          <label class="space-y-1"><span class="block">تولید شد ({{ job.unit }})</span><input v-model.number="made.qty" type="number" min="1" required class="fld w-28" /></label>
          <label class="space-y-1 flex-1 min-w-32"><span class="block">توضیح</span><input v-model="made.note" maxlength="200" class="fld w-full" /></label>
          <button class="bg-emerald-600 text-white rounded-xl px-4 py-2 text-sm">ثبت تولید</button>
        </form>
        <ul class="divide-y divide-slate-100 text-xs">
          <li v-for="o in job.outputs" :key="o.id" class="py-2 flex flex-wrap items-center gap-x-3" :class="o.voided ? 'text-slate-400' : 'text-slate-600'">
            <b :class="o.voided ? 'line-through' : 'text-ink'">{{ fa(o.qty) }}</b>
            <span>{{ dayShort(o.date) }} · {{ runText(o.run) }}</span><span>{{ o.by }}</span><span v-if="o.note">{{ o.note }}</span>
            <span v-if="o.voided">باطل: {{ o.void_reason }} ({{ o.voided_by }})</span>
            <span class="flex-1" />
            <template v-if="!o.voided && rights.manage && job.status !== 'cancelled'">
              <button class="text-sky-700 px-2 py-1" @click="openFix(o)">ویرایش</button>
              <button class="text-red-600 px-2 py-1" @click="voidOut(o.id, o.qty)">ابطال</button>
            </template>
            <form v-if="fix.id === o.id" class="w-full flex flex-wrap items-end gap-2 bg-slate-50 rounded-xl p-2 mt-1 text-slate-500" @submit.prevent="saveFix">
              <label v-if="open" class="space-y-1"><span class="block">تعداد ({{ job.unit }})</span><input v-model.number="fix.qty" type="number" min="1" required class="fld w-28" /></label>
              <label class="space-y-1"><span class="block">نوبت</span>
                <select v-model="fix.run" class="fld w-52">
                  <option v-for="r in job.runs" :key="r.id" :value="r.id">{{ dayShort(r.date) }} · {{ r.machine_name }} · {{ r.shift_label }}</option>
                  <option :value="null">بدون نوبت</option>
                </select>
              </label>
              <template v-if="!fix.run">
                <label class="space-y-1 w-36"><span class="block">روز</span><JalaliDateField v-model="fix.date" :clearable="false" /></label>
                <label class="space-y-1"><span class="block">شیفت</span>
                  <select v-model="fix.shift" class="fld w-20"><option v-for="s in options.shifts" :key="s.value" :value="s.value">{{ s.label }}</option></select>
                </label>
              </template>
              <label class="space-y-1 flex-1 min-w-32"><span class="block">توضیح</span><input v-model="fix.note" maxlength="200" class="fld w-full" /></label>
              <button class="bg-panel text-white rounded-xl px-4 py-2 text-sm disabled:opacity-50" :disabled="busy">ذخیره</button>
            </form>
          </li>
        </ul>
        <p v-if="!job.outputs.length" class="text-xs text-slate-400">هنوز تولیدی ثبت نشده است.</p>
      </section>

      <section v-if="job.history.length" class="space-y-2">
        <h3>تاریخچه</h3>
        <ol class="text-xs space-y-1.5">
          <li v-for="h in job.history" :key="h.id" class="flex flex-wrap gap-x-2 text-slate-500">
            <span class="text-ink">{{ h.label }}</span><span v-if="h.text">{{ faDigits(h.text) }}</span>
            <span class="flex-1" /><span>{{ h.by }}</span><span class="text-slate-400">{{ jalaliLabel(h.at) }}</span>
          </li>
        </ol>
      </section>
    </div>

    <template v-if="job && (rights.manage || rights.record)" #footer>
      <template v-if="rights.manage">
        <button v-if="open && (job.process === 'print' || !job.line) && !job.outputs.length" class="txt text-red-600" @click="remove">حذف</button>
        <button v-if="open" class="txt text-red-600" @click="withReason('cancel', 'لغو برنامه')">لغو برنامه</button>
        <button v-if="job.status === 'done'" class="txt text-sky-700" @click="withReason('reopen', 'بازگشایی برنامه')">بازگشایی</button>
      </template>
      <span class="flex-1" />
      <button
        v-if="rights.record && ['queued', 'scheduled'].includes(job.status)" class="bg-slate-100 text-ink rounded-xl px-4 py-2 text-sm"
        @click="act(() => planApi.act(job!.id, 'start'), 'شروع شد')"
      >شروع تولید</button>
      <button v-if="rights.manage && open && (job.produced || job.from_excel)" class="bg-emerald-600 text-white rounded-xl px-4 py-2 text-sm" @click="finish">پایان برنامه</button>
    </template>
  </Drawer>
  <JobForm v-if="job && editing" :options="options" :process="job.process" :job="job" @saved="replaced" @close="editing = false" />
</template>

<style scoped>
h3 { @apply text-sm font-bold text-ink; }
dt { @apply text-slate-400; }
th { @apply font-medium px-2 py-1; }
td { @apply px-2 py-1.5 whitespace-nowrap; }
.txt { @apply text-sm px-2 py-2; }
.fld { @apply bg-slate-100 rounded-xl px-3 py-2 text-sm text-ink outline-none focus:ring-2 focus:ring-slate-300; }
</style>
