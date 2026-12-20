<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from "vue";
import { attempt, machinesOf, planApi, type JobDetail, type PlanJob, type PlanOptions, type Process, type Run } from "@/api/plan";
import JalaliDateField from "@/components/JalaliDateField.vue";
import PickerField from "@/components/PickerField.vue";
import { fa, specFa } from "../format";
import { faDigits, jalaliLabel } from "@/utils/jalali";

/**
 * One نوبت: new (for a given job, or one picked here) or an existing one
 * being moved. After a new one is saved the line and shift stay, so the next
 * row is job + Enter.
 */
const props = defineProps<{
  options: PlanOptions; process: Process;
  job?: PlanJob | null; run?: Run | null;
  date?: string; machine?: number | null; shift?: string;
}>();
const emit = defineEmits<{ (e: "saved", job: JobDetail): void; (e: "close"): void }>();

const jobs = ref<PlanJob[]>([]);
const busy = ref(false);
const f = reactive({
  job: props.job?.id ?? null as number | null,
  date: props.run?.date ?? props.date ?? "",
  machine: props.run?.machine ?? props.machine ?? null as number | null,
  shift: props.run?.shift ?? props.shift ?? "day",
  sequence: props.run?.sequence ?? 0,
  target_qty: props.run?.target_qty ?? null as number | null | "",
  note: props.run?.note ?? "",
});
watch(() => props.date, (d) => { if (d && !props.run) f.date = d; });

const machines = computed(() => machinesOf(props.options, props.process).filter((m) => m.is_active || m.id === f.machine));
const picks = computed(() => jobs.value.map((j) => ({
  value: j.id,
  label: [faDigits([j.plan_no && `برنامه ${j.plan_no}`, j.order_number && `سفارش ${j.order_number}`].filter(Boolean).join(" · ")), specFa(j.title)].filter(Boolean).join(" · "),
  hint: `${j.customer_name ? `${j.customer_name} · ` : ""}مانده ${fa(j.remaining)} ${j.unit}`,
  keywords: j.number,
})));
const chosen = computed(() => props.job ?? jobs.value.find((j) => j.id === f.job) ?? null);

async function loadJobs() {
  if (!props.job && !props.run) jobs.value = (await planApi.jobs(props.process)).filter((j) => j.remaining > 0);
}
onMounted(loadJobs);

async function save() {
  if (busy.value) return;
  busy.value = true;
  const body = {
    date: f.date, machine: f.machine, shift: f.shift, sequence: f.sequence || 0,
    target_qty: f.target_qty || null, note: f.note,
  };
  const out = await attempt(() => props.run
    ? planApi.editRun(props.run.id, { ...body, seen_at: props.run.updated_at })
    : f.job ? planApi.act(f.job, "runs", body) : Promise.reject({ response: { data: { detail: "برنامه را انتخاب کنید." } } }),
  `نوبت ${jalaliLabel(f.date)} ثبت شد`);
  busy.value = false;
  if (!out) return;
  emit("saved", out);
  if (!props.job && !props.run) {
    Object.assign(f, { job: null, target_qty: null, note: "" });
    loadJobs();
  }
}
</script>

<template>
  <form class="flex flex-wrap items-end gap-2 text-xs text-slate-500" @submit.prevent="save">
    <label v-if="!job && !run" class="space-y-1 w-full sm:w-72"><span class="block">برنامه یا سفارش</span>
      <PickerField v-model="(f.job as any)" :options="picks" placeholder="شماره یا شرح را تایپ کنید" empty-text="برنامه‌ی بازی با مانده نیست" />
    </label>
    <label class="space-y-1 w-40"><span class="block">روز</span><JalaliDateField v-model="f.date" :clearable="false" /></label>
    <label class="space-y-1"><span class="block">دستگاه</span>
      <select v-model="f.machine" class="fld w-28" required>
        <option v-for="m in machines" :key="m.id" :value="m.id">{{ m.name }}</option>
      </select>
    </label>
    <label class="space-y-1"><span class="block">شیفت</span>
      <select v-model="f.shift" class="fld w-20"><option v-for="s in options.shifts" :key="s.value" :value="s.value">{{ s.label }}</option></select>
    </label>
    <label class="space-y-1"><span class="block">هدف نوبت ({{ chosen?.unit ?? (process === "print" ? "متر" : "رول") }})</span>
      <input v-model.number="f.target_qty" type="number" min="1" class="fld w-28" placeholder="اختیاری" />
    </label>
    <label class="space-y-1"><span class="block">ترتیب</span><input v-model.number="f.sequence" type="number" min="0" class="fld w-16" /></label>
    <label class="space-y-1 flex-1 min-w-32"><span class="block">توضیح</span><input v-model="f.note" maxlength="300" class="fld w-full" /></label>
    <button class="bg-panel text-white rounded-xl px-4 py-2 text-sm disabled:opacity-50" :disabled="busy || !f.date">{{ run ? "ذخیره" : "افزودن" }}</button>
    <button type="button" class="px-2 py-2 text-sm hover:text-ink" @click="emit('close')">بستن</button>
  </form>
</template>

<style scoped>
.fld { @apply bg-slate-100 rounded-xl px-3 py-2 text-sm text-ink outline-none focus:ring-2 focus:ring-slate-300; }
</style>
