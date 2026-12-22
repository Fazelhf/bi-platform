<script setup lang="ts">
import { reactive, ref, watch } from "vue";
import { attempt, planApi, type ExcelReport, type PlanOption, type PlanOptions } from "@/api/plan";
import { confirm, prompt } from "@/composables/useUi";
import { jalaliLabel } from "@/utils/jalali";
import { fa } from "../format";

/** The lists the forms offer, and what happens to a surplus. */
const props = defineProps<{ options: PlanOptions }>();
const emit = defineEmits<{ (e: "changed"): void }>();
const LISTS = [{ kind: "paper", label: "کاغذها" }, { kind: "carton", label: "کارتن‌ها" }] as const;
const POLICIES = [
  { value: "warn", label: "با هشدار قبول شود" },
  { value: "tolerance", label: "با هشدار، تا سقف درصد قبول شود" },
  { value: "block", label: "قبول نشود" },
];
const add = reactive<Record<string, string>>({ paper: "", carton: "" });
const rule = reactive({ ...props.options.settings });
watch(() => props.options.settings, (s) => Object.assign(rule, s));

async function run(send: () => Promise<unknown>, done = "ذخیره شد"): Promise<boolean> {
  const ok = !!(await attempt(() => send().then(() => true), done));
  if (ok) emit("changed");
  return ok;
}
async function create(kind: string) {
  if (add[kind].trim() && await run(() => planApi.addOption(kind, add[kind]))) add[kind] = "";
}
async function rename(o: PlanOption) {
  const name = await prompt({ title: "نام تازه", value: o.name });
  if (name && name !== o.name) run(() => planApi.setOption(o.id, { name }));
}
async function drop(o: PlanOption) {
  if (await confirm({ message: `«${o.name}» حذف شود؟`, danger: true })) run(() => planApi.dropOption(o.id), "حذف شد");
}

// -- the factory's own Excel: first what it would add, then adding it
const file = ref<File | null>(null);
const report = ref<ExcelReport | null>(null);
const reading = ref(false);
async function excel(save: boolean) {
  if (!file.value || reading.value) return;
  reading.value = true;
  report.value = await attempt(() => planApi.excel(file.value!, save), save ? "وارد شد" : undefined);
  reading.value = false;
}
function pick(e: Event) {
  file.value = (e.target as HTMLInputElement).files?.[0] ?? null;
  report.value = null;
  excel(false);
}
</script>

<template>
  <div class="grid lg:grid-cols-3 gap-3 items-start text-sm">
    <section v-for="l in LISTS" :key="l.kind" data-tour="ps-list" class="bg-surface rounded-card shadow-soft p-4 space-y-2">
      <h3 class="font-bold text-ink">{{ l.label }}</h3>
      <form class="flex gap-2" @submit.prevent="create(l.kind)">
        <input v-model="add[l.kind]" maxlength="80" class="fld flex-1 min-w-0" placeholder="نام تازه" :aria-label="`نام تازه برای ${l.label}`" />
        <button class="bg-panel text-white rounded-xl px-4">افزودن</button>
      </form>
      <ul class="divide-y divide-slate-100">
        <li v-for="o in options.options.filter((x) => x.kind === l.kind)" :key="o.id" class="flex items-center gap-1 py-1.5">
          <span class="flex-1" :class="o.is_active ? 'text-ink' : 'text-slate-400 line-through'">{{ o.name }}</span>
          <button class="act" @click="rename(o)">تغییر نام</button>
          <button class="act" @click="run(() => planApi.setOption(o.id, { is_active: !o.is_active }))">{{ o.is_active ? "غیرفعال" : "فعال" }}</button>
          <button class="act text-red-600" @click="drop(o)">حذف</button>
        </li>
      </ul>
    </section>
    <section data-tour="ps-excel" class="bg-surface rounded-card shadow-soft p-4 space-y-3 lg:col-span-2">
      <h3 class="font-bold text-ink">ورود از اکسل برنامه تولید</h3>
      <p class="text-slate-500">همان فایل کارخانه با برگه‌ی هر ماه. دوباره دادن فایل، فقط نوبت‌های تازه را اضافه می‌کند.</p>
      <input type="file" accept=".xlsx" class="block w-full text-sm" aria-label="فایل اکسل برنامه تولید" :disabled="reading" @change="pick" />
      <p v-if="reading" class="text-slate-500">در حال خواندن فایل…</p>
      <template v-if="report">
        <p class="text-ink">
          {{ jalaliLabel(report.from) }} تا {{ jalaliLabel(report.to) }}: {{ fa(report.cells) }} خانه‌ی پر.
          <b v-if="report.jobs || report.runs || report.updated">{{ fa(report.jobs) }} برنامه و {{ fa(report.runs) }} نوبت تازه<template v-if="report.updated">، {{ fa(report.updated) }} وضعیت به‌روز</template>.</b>
          <b v-else>چیز تازه‌ای ندارد.</b>
        </p>
        <p class="text-xs text-slate-500">
          {{ fa(report.done) }} برنامه OK و {{ fa(report.open) }} برنامه باز<template v-if="report.no_number"> · {{ fa(report.no_number) }} بدون شماره</template><template v-if="report.no_qty"> · {{ fa(report.no_qty) }} بدون مقدار</template><template v-if="report.repeated"> · {{ fa(report.repeated) }} خانه‌ی تکراری</template>
        </p>
        <button v-if="!report.saved && (report.jobs || report.runs || report.updated)" class="bg-panel text-white rounded-xl px-4 py-2 disabled:opacity-50" :disabled="reading" @click="excel(true)">ثبت در سامانه</button>
      </template>
    </section>
    <form data-tour="ps-over" class="bg-surface rounded-card shadow-soft p-4 space-y-3" @submit.prevent="run(() => planApi.setSettings({ ...rule }))">
      <h3 class="font-bold text-ink">تولید بیشتر از برنامه</h3>
      <label v-for="p in POLICIES" :key="p.value" class="flex items-center gap-2 py-0.5">
        <input v-model="rule.over_policy" type="radio" name="over" :value="p.value" />{{ p.label }}
      </label>
      <label v-if="rule.over_policy === 'tolerance'" class="flex items-center gap-2">
        سقف<input v-model.number="rule.over_tolerance_pct" type="number" min="0" max="100" class="fld w-20" />درصد کل برنامه
      </label>
      <button class="bg-panel text-white rounded-xl px-4 py-2">ذخیره</button>
    </form>
  </div>
</template>

<style scoped>
.fld { @apply bg-slate-100 rounded-xl px-3 py-2 text-ink outline-none focus:ring-2 focus:ring-slate-300; }
.act { @apply text-xs px-2 py-1.5 rounded-lg hover:bg-slate-100; }
</style>
