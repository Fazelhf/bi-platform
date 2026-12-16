<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { errorText } from "@/api/orders";
import { machinesOf, planApi, type Grid, type PlanJob, type PlanOptions, type Process, type Run } from "@/api/plan";
import { fa, specFa } from "@/components/orders/format";
import { dayLong } from "@/components/orders/plan/dates";
import JalaliDateField from "@/components/JalaliDateField.vue";
import { faDigits, jalaliLabel, todayIso } from "@/utils/jalali";

/**
 * The plan on paper for the hall: A4 landscape, black on white, day → shift
 * → line, with two blank columns for the supervisor's pen.
 */
const q = useRoute().query;
const process: Process = q.process === "print" ? "print" : "slitting";
const options = ref<PlanOptions | null>(null);
const grid = ref<Grid | null>(null);
const err = ref("");
const f = reactive({
  from: String(q.from || todayIso()), to: String(q.to || todayIso()),
  machines: String(q.machines || "").split(",").filter(Boolean).map(Number), shift: String(q.shift || ""), customer: false,
});
const machines = computed(() => machinesOf(options.value, process));

let turn = 0;
async function load() {
  const mine = ++turn;
  err.value = "";
  const p: Record<string, string> = { process, from: f.from, to: f.to, status: "scheduled,running,done" };
  if (f.machines.length) p.machines = f.machines.join(",");
  if (f.shift) p.shift = f.shift;
  try {
    const got = await planApi.runs(p);
    if (mine === turn) grid.value = got;
  } catch (e) {
    if (mine === turn) err.value = errorText(e);
  }
}
onMounted(async () => {
  load();
  try { options.value = await planApi.options(); } catch (e) { err.value = errorText(e); }
});
watch(() => [f.from, f.to, f.shift, f.machines.join()], load);

type Row = Run & { j: PlanJob };
interface Group { key: string; day: string; shift: string; machines: { name: string; rows: Row[] }[] }
/** The server sorts by day, shift, line and turn; only the breaks are found here. */
const groups = computed(() => {
  const out: Group[] = [];
  for (const r of grid.value?.runs ?? []) {
    const key = r.date + r.shift;
    let g = out[out.length - 1];
    if (g?.key !== key) out.push((g = { key, day: r.date, shift: r.shift_label, machines: [] }));
    let m = g.machines[g.machines.length - 1];
    if (m?.name !== r.machine_name) g.machines.push((m = { name: r.machine_name, rows: [] }));
    m.rows.push({ ...r, j: grid.value!.jobs[r.job] });
  }
  return out;
});
const unit = process === "print" ? "متر" : "رول";
const cols = computed(() => 11 + (process === "print" ? 1 : 0) + (f.customer ? 1 : 0));
const printNow = () => window.print();
const close = () => window.close();
</script>

<template>
  <div class="page" dir="rtl">
    <div class="no-print bar">
      <div class="w-40"><JalaliDateField v-model="f.from" :clearable="false" /></div>
      تا
      <div class="w-40"><JalaliDateField v-model="f.to" :clearable="false" /></div>
      <select v-model="f.shift" aria-label="شیفت">
        <option value="">هر دو شیفت</option>
        <option v-for="s in options?.shifts" :key="s.value" :value="s.value">{{ s.label }}</option>
      </select>
      <label v-for="m in machines" :key="m.id"><input v-model="f.machines" type="checkbox" :value="m.id" /> {{ m.name }}</label>
      <label><input v-model="f.customer" type="checkbox" /> نام مشتری</label>
      <span class="gap" />
      <button class="main" @click="printNow">چاپ</button>
      <button @click="close">بستن</button>
    </div>
    <p v-if="err">{{ err }}</p>
    <p v-if="grid?.capped" class="no-print">بازه خیلی بزرگ است و همه‌ی نوبت‌ها نیامده؛ بازه را کوتاه‌تر کنید.</p>

    <table v-if="grid">
      <thead>
        <tr>
          <th :colspan="cols" class="title">
            برنامه‌ی {{ process === "print" ? "چاپ" : "برش" }}
            <span>{{ jalaliLabel(f.from) }}<template v-if="f.to !== f.from"> تا {{ jalaliLabel(f.to) }}</template></span>
          </th>
        </tr>
        <tr>
          <th class="n">ردیف</th><th>برنامه</th><th>سفارش</th><th class="wide">شرح محصول</th>
          <th v-if="f.customer">مشتری</th><th>کاغذ</th>
          <template v-if="process === 'print'"><th>طرح</th><th>رنگ</th></template>
          <th v-else>کارتن</th>
          <th>مقدار ({{ unit }})</th><th>مانده</th><th>توضیح</th><th class="pen">تولید واقعی</th><th class="pen">امضای سرپرست</th>
        </tr>
      </thead>
      <tbody v-for="g in groups" :key="g.key">
        <tr class="day"><td :colspan="cols">{{ dayLong(g.day) }} — شیفت {{ g.shift }}</td></tr>
        <template v-for="m in g.machines" :key="m.name">
          <tr class="line"><td :colspan="cols">{{ m.name }}</td></tr>
          <tr v-for="(r, i) in m.rows" :key="r.id">
            <td>{{ fa(i + 1) }}</td>
            <td>{{ faDigits(r.j.plan_no || r.j.number) }}</td>
            <td>{{ faDigits(r.j.order_number) || "—" }}</td>
            <td class="wide">{{ specFa(r.j.title) }}</td>
            <td v-if="f.customer">{{ r.j.customer_name }}</td>
            <td>{{ r.j.paper_name || r.j.order_paper }}</td>
            <template v-if="process === 'print'"><td>{{ r.j.print_design }}</td><td>{{ fa(r.j.color_count) }}</td></template>
            <td v-else>{{ r.j.carton_name || r.j.order_carton }}<template v-if="r.j.per_carton"> · {{ fa(r.j.per_carton) }}تایی</template></td>
            <td><b>{{ fa(r.target_qty ?? r.start) }}</b></td>
            <td>{{ fa(r.start) }}</td>
            <td>{{ r.note || r.j.note }}</td><td></td><td></td>
          </tr>
        </template>
      </tbody>
      <tbody v-if="!groups.length"><tr><td :colspan="cols">برای این انتخاب نوبتی نیست.</td></tr></tbody>
    </table>
  </div>
</template>

<style scoped>
.page { max-width: 290mm; min-height: 100vh; margin: 0 auto; padding: 10mm; background: #fff; color: #000; font-size: 12px; }
.bar { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-bottom: 12px; }
.gap { flex: 1; }
.bar > button, .bar select { border: 1px solid #999; border-radius: 8px; padding: 6px 14px; background: #fff; }
.bar > button.main { background: #000; color: #fff; }
table { width: 100%; border-collapse: collapse; }
thead { display: table-header-group; }
tr { break-inside: avoid; }
th, td { border: 1px solid #333; padding: 5px 4px; text-align: center; }
thead th { background: #eee; font-weight: 700; }
thead th.title { background: #fff; border: 0; font-size: 16px; text-align: right; padding: 0 0 8px; }
.title span { font-size: 12px; font-weight: 400; margin-right: 12px; }
.n { width: 10mm; }
.wide { min-width: 45mm; }
.pen { width: 26mm; }
.day td { font-weight: 800; background: #ddd; text-align: right; break-after: avoid; }
.line td { font-weight: 700; background: #f4f4f4; text-align: right; break-after: avoid; }
@media print {
  @page { size: A4 landscape; margin: 8mm; }
  .no-print { display: none !important; }
  .page { padding: 0; min-height: 0; max-width: none; }
  th, td { print-color-adjust: exact; -webkit-print-color-adjust: exact; }
}
</style>
