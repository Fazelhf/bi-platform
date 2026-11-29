<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { rosterApi, salesApi } from "@/api/sales";
import { customerGroupApi, salesInputApi, type SalesInput } from "@/api/salesInput";
import { currentPeriodId, type MonthProgress, type Period } from "@/types";
import { toast, confirm, prompt } from "@/composables/useUi";
import { num, pct, rial } from "@/utils/format";
import { submitHint, submittedMessage } from "@/utils/approval";
import MoneyInput from "@/components/MoneyInput.vue";
import ExportActions from "@/components/ExportActions.vue";
import PeriodCalendar from "@/components/PeriodCalendar.vue";
import ExcelImport from "@/components/ExcelImport.vue";

/**
 * Every cell is the same grouped input; what differs is what each row may
 * hold, and that comes from the server (metric_rows[].kind), the same rule it
 * checks on save and the Excel import checks per row. Counts used to be bare
 * number boxes that took «۱.۵» or «-۳» — and dropped Persian digits — while
 * the rial rows beside them grouped digits and accepted them.
 */
const isWhole = (m: { kind?: string }) => m.kind !== "decimal";

// Targets belong to the CEO's «تارگت» section and are stored per month in
// their own table. This sheet never writes them — for anyone, CEO included —
// so they are shown read-only here rather than as an input that would look
// editable and then silently discard what was typed.
const isLocked = (field: string) =>
  (data.value?.readonly_fields ?? []).includes(field);

const props = withDefaults(defineProps<{ channel?: string; title?: string }>(), {
  channel: "team",
  title: "ورود اطلاعات فروش",
});

const periods = ref<Period[]>([]);
const selectedMonth = ref<number | null>(null);
const data = ref<SalesInput | null>(null);
const loading = ref(true);
const saving = ref("");

// When the month is split into weeks the sheet is filled in one week at a
// time; the month itself then holds no figures of its own.
const progress = ref<MonthProgress | null>(null);
const selectedWeek = ref<number | null>(null);
const selectedDay = ref<number | null>(null);
const weeks = computed(() => progress.value?.weeks ?? []);
const isWeekly = computed(() => weeks.value.length > 1);

/**
 * «کل ماه» — the month as the sum of its weeks, read-only. Figures are still
 * entered one week at a time; this is where the manager checks they add up,
 * without opening four sheets and adding them by hand.
 */
const monthView = ref(false);
const readonly = computed(() => !!data.value?.is_rollup);
/** A کارشناس's sheet: their own column only, no adding or removing people. */
const ownOnly = computed(() => !!data.value?.own_only);
/** Why this week cannot be entered yet — earlier week empty, or not started. */
const entryBlock = computed(() => data.value?.entry_block ?? "");
/** Nothing on the sheet can be typed into: the month roll-up, or a closed week. */
const frozen = computed(() => readonly.value || !!entryBlock.value);

function openMonthView() {
  if (monthView.value) return;
  monthView.value = true;
  load();
}

function pickWeek(id: number) {
  const wasMonth = monthView.value;
  monthView.value = false;
  if (selectedWeek.value === id) {
    if (wasMonth) load();
  } else {
    selectedWeek.value = id;
  }
}

const isStock = (field: string) => (data.value?.stock_fields ?? []).includes(field);

function breakdownSum(field: string): number {
  return (data.value?.breakdown ?? []).reduce((s, w) => s + Number(w.totals[field] || 0), 0);
}

/** Flow measures only: the month column should equal the weeks added up. */
function matches(field: string): boolean {
  return Math.abs(rowTotal(field) - breakdownSum(field)) < 0.5;
}

/** The days of the week being filled in — empty unless this month is daily. */
const days = computed(
  () => weeks.value.find((w) => w.id === selectedWeek.value)?.day_periods ?? [],
);
const isDaily = computed(() => days.value.length > 0);

/**
 * The period the sheet actually reads and writes: figures live on leaves, so
 * it is the day when the month is daily, the week when it is weekly, and the
 * month itself otherwise.
 */
const selectedPeriod = computed(() => {
  if (monthView.value) return selectedMonth.value;
  if (isDaily.value) return selectedDay.value;
  return isWeekly.value ? selectedWeek.value : selectedMonth.value;
});

const showCalendar = ref(false);
const selectedWeekSeq = computed(
  () => weeks.value.find((w) => w.id === selectedWeek.value)?.seq ?? null,
);
/** Which days of the month the week being filled in covers. */
const currentWeek = computed(() =>
  progress.value?.calendar.weeks.find((w) => w.seq === selectedWeekSeq.value) ?? null,
);
function pickWeekBySeq(seq: number) {
  const match = weeks.value.find((w) => w.seq === seq);
  if (match) selectedWeek.value = match.id;
}

// ---- Add-salesperson picker (choose an existing person first, else new) ----
const allEmployees = ref<{ id: number; full_name_fa: string; team_name?: string }[]>([]);
const showAdd = ref(false);
const pickId = ref<number | "new" | "">("");
const newName = ref("");
// Names already used as columns in the current table — hide them from the list.
const usedNames = computed(() => new Set((data.value?.columns ?? []).map((c) => String(c.name).trim())));
const pickableEmployees = computed(() =>
  allEmployees.value.filter((e) => !usedNames.value.has(e.full_name_fa.trim())),
);

// Live جمع (sum) per metric row across all salesperson columns.
function rowTotal(field: string): number {
  return (data.value?.columns ?? []).reduce((s, c) => s + Number(c[field] || 0), 0);
}

/** Re-read the strip WITHOUT moving the person to another week or day. */
async function refreshProgress() {
  if (!selectedMonth.value) return;
  try {
    progress.value = await salesApi.monthProgress(selectedMonth.value, { channel: props.channel });
  } catch {
    progress.value = null;
  }
}

async function loadMonth() {
  monthView.value = false;
  await refreshProgress();
  // Land on the first week that still needs filling in, else the last one.
  if (isWeekly.value) {
    const next = weeks.value.find((w) => w.state === "empty") ?? weeks.value[weeks.value.length - 1];
    selectedWeek.value = next?.id ?? null;
  } else {
    selectedWeek.value = null;
  }
  pickFirstUnfilledDay();
}

/** Same idea one level down: open on the first day still to be entered. */
function pickFirstUnfilledDay() {
  if (!days.value.length) {
    selectedDay.value = null;
    return;
  }
  const next = days.value.find((d) => d.state === "empty") ?? days.value[days.value.length - 1];
  selectedDay.value = next?.id ?? null;
}

async function load() {
  if (!selectedPeriod.value) return;
  loading.value = true;
  try {
    data.value = await salesInputApi.get(selectedPeriod.value, props.channel);
  } finally {
    loading.value = false;
  }
}

async function openAddPicker() {
  pickId.value = "";
  newName.value = "";
  showAdd.value = true;
  // Salespeople only. The picker used to list every person in the company —
  // the factory floor included — because it read the whole employee table.
  try {
    allEmployees.value = (await rosterApi.available(props.channel)).map((e) => ({
      id: e.id, full_name_fa: e.name, team_name: e.team_name,
    }));
  } catch {
    allEmployees.value = [];
  }
}

function addColumn(employeeId: number | null, name: string) {
  const blank: Record<string, any> = { employee_id: employeeId, name: name.trim(), status: "draft" };
  for (const m of data.value!.metric_rows) blank[m.field] = "0";
  data.value!.columns.push(blank);
}

async function confirmAdd() {
  if (pickId.value === "new") {
    if (!newName.value.trim()) return;
    addColumn(null, newName.value);
  } else if (typeof pickId.value === "number") {
    const emp = allEmployees.value.find((e) => e.id === pickId.value);
    if (!emp) return;
    addColumn(emp.id, emp.full_name_fa);
  } else {
    return; // nothing chosen
  }
  showAdd.value = false;
  // Persist straight away. Adding a column used to live only in the browser
  // until someone remembered to press ذخیره — so a reload, a week switch or a
  // closed tab silently threw the new salesperson away.
  await autoSave("فروشنده اضافه شد.");
}

/**
 * Removing a column also takes the person off the channel roster.
 *
 * Deleting only this period's figures looked like it worked and then undid
 * itself: the sheet is rebuilt from the roster, so the column reappeared —
 * blank — on the very next load.
 */
const removedEmployeeIds = ref<number[]>([]);

async function removeSalesperson(i: number) {
  const c = data.value!.columns[i];
  const ok = await confirm({
    title: "حذف فروشنده",
    message: `«${c.name}» از این بخش حذف شود؟ ستون او و اطلاعات این دوره پاک می‌شود.`,
    danger: true,
  });
  if (!ok) return;
  if (c.employee_id) removedEmployeeIds.value.push(c.employee_id);
  data.value!.columns.splice(i, 1);
  await autoSave("فروشنده حذف شد.");
}

/**
 * Save without leaving the sheet — used for structural edits (adding or
 * removing a salesperson) so the table on screen is always what is stored.
 * Figures typed into cells still wait for the explicit ذخیره, because
 * saving on every keystroke would fight the person typing.
 */
async function autoSave(message: string) {
  if (!selectedPeriod.value || !data.value) return;
  saving.value = "در حال ذخیره…";
  try {
    await salesInputApi.save({
      period: selectedPeriod.value,
      channel: props.channel,
      submit: false,
      columns: data.value.columns,
      provinces: data.value.provinces,
      customer_groups: data.value.customer_groups,
      remove_employee_ids: removedEmployeeIds.value,
    });
    removedEmployeeIds.value = [];
    saving.value = "";
    toast.success(message);
    // Refresh the dots, but stay on the day being worked on — loadMonth()
    // would jump to the first unfilled one and throw the view away.
    await Promise.all([refreshProgress(), load()]);
  } catch (e: any) {
    saving.value = "";
    toast.error(e?.response?.status === 403 ? "دسترسی ندارید." : "ذخیره نشد.");
  }
}

// ---- Province block -------------------------------------------------------
// All 31 provinces are always listed, because any of them may get its first
// sale this month. The previous layout repeated the "فروش (ریال)" and
// "تارگت ماهانه" captions once per province — 62 labels and a 2,200px wall to
// scroll past. They are column headers, so they are written once, and the
// list is split across two aligned tables to halve the height.
const provinceSearch = ref("");
const onlyWithSales = ref(false);

const visibleProvinces = computed(() => {
  const q = provinceSearch.value.trim();
  let all = data.value?.provinces ?? [];
  if (q) all = all.filter((p) => p.name.includes(q));
  if (onlyWithSales.value) all = all.filter((p) => Number(p.sales_rial || 0) > 0);
  return all;
});

/** Two balanced columns, so the section is half as tall on a wide screen. */
const provinceColumns = computed(() => {
  const list = visibleProvinces.value;
  const half = Math.ceil(list.length / 2);
  return [list.slice(0, half), list.slice(half)].filter((c) => c.length);
});

const provinceTotals = computed(() => {
  const all = data.value?.provinces ?? [];
  const sales = all.reduce((s, p) => s + Number(p.sales_rial || 0), 0);
  const target = all.reduce((s, p) => s + Number(p.target_rial || 0), 0);
  return {
    sales,
    target,
    filled: all.filter((p) => Number(p.sales_rial || 0) > 0).length,
    achievement: target ? (sales / target) * 100 : 0,
  };
});

function provinceAchievement(p: { sales_rial: any; target_rial: any }): number | null {
  const t = Number(p.target_rial || 0);
  return t ? (Number(p.sales_rial || 0) / t) * 100 : null;
}

// ---- Customer segments (B2B) ---------------------------------------------
// The segment split is entered as department totals, so the one thing worth
// checking on screen is whether it reconciles with the salespeople's column
// total — a silent mismatch would make every segment report wrong.
const groupTotals = computed(() => {
  const rows = data.value?.customer_groups ?? [];
  const sales = rows.reduce((s, g) => s + Number(g.sales_rial || 0), 0);
  const profit = rows.reduce((s, g) => s + Number(g.profit_rial || 0), 0);
  const channelSales = (data.value?.columns ?? []).reduce(
    (s, c) => s + Number(c.revenue_rial || 0), 0,
  );
  const gap = channelSales - sales;
  return {
    sales,
    profit,
    margin: sales ? (profit / sales) * 100 : 0,
    gap,
    // Nothing entered yet is not a mismatch worth shouting about.
    matches: sales === 0 || gap === 0,
  };
});

function groupShare(g: { sales_rial: any }): number | null {
  const total = groupTotals.value.sales;
  return total ? (Number(g.sales_rial || 0) / total) * 100 : null;
}

// The manager maintains the segment list itself — the segments a department
// sells into change with the market, and routing every rename through an
// administrator is how reference data goes stale.
const manageGroups = ref(false);
const newGroupName = ref("");

async function addGroup() {
  const name = newGroupName.value.trim();
  if (!name) return;
  try {
    await customerGroupApi.create({
      name_fa: name,
      sort_order: (data.value?.customer_groups.length ?? 0) + 1,
    });
    newGroupName.value = "";
    await load();
    toast.success("گروه اضافه شد.");
  } catch (e: any) {
    toast.error(e?.response?.status === 403
      ? "اجازه‌ی مدیریت گروه‌ها را ندارید."
      : "گروه اضافه نشد.");
  }
}

async function renameGroup(groupId: number, current: string) {
  const name = (await prompt({
    title: "تغییر نام گروه", message: "نام تازه:", value: current,
  }))?.trim();
  if (!name || name === current) return;
  try {
    await customerGroupApi.patch(groupId, { name_fa: name });
    await load();
    toast.success("نام گروه تغییر کرد.");
  } catch {
    toast.error("تغییر نام انجام نشد.");
  }
}

async function removeGroup(groupId: number, name: string) {
  const ok = await confirm({
    title: "حذف گروه",
    message: `«${name}» حذف شود؟ اگر برای این گروه عددی ثبت شده باشد، `
      + "به‌جای حذف بایگانی می‌شود تا گزارش‌های گذشته عنوانشان را از دست ندهند.",
    danger: true,
  });
  if (!ok) return;
  try {
    await customerGroupApi.remove(groupId);
    await load();
    toast.success("گروه حذف شد.");
  } catch {
    toast.error("حذف انجام نشد.");
  }
}

/**
 * After a week is sent for approval, move on to the next one still empty.
 *
 * Only on ارسال — finishing a week is the one moment when moving somewhere
 * else is what the person wants — and only when an empty week actually
 * exists. With no such week the old code fell back to «the last one», which
 * is how ذخیره became a button that teleported you to هفته ۴.
 */
function advanceToNextEmpty() {
  if (!isWeekly.value) return;
  const next = weeks.value.find((w) => w.state === "empty");
  if (next && next.id !== selectedWeek.value) selectedWeek.value = next.id;
}

async function save(submit: boolean) {
  saving.value = submit ? "در حال ارسال…" : "در حال ذخیره…";
  try {
    await salesInputApi.save({
      period: selectedPeriod.value,
      channel: props.channel,
      submit,
      columns: data.value!.columns,
      provinces: data.value!.provinces,
      customer_groups: data.value!.customer_groups,
      remove_employee_ids: removedEmployeeIds.value,
    });
    removedEmployeeIds.value = [];
    saving.value = "";
    toast.success(submit ? submittedMessage() : "پیش‌نویس ذخیره شد.");
    // Refresh the dots and the sheet, but stay on the week being filled in.
    //
    // This used to call loadMonth(), which does not just re-read the strip —
    // it re-picks the week, landing on the first one still empty or, when
    // none is, on the last. So pressing «ذخیره پیش‌نویس» in هفته ۲ of a month
    // whose weeks were all started threw the person into هفته ۴, looking at
    // figures they had not asked for. Saving is not navigation.
    await Promise.all([refreshProgress(), load()]);
    if (submit) advanceToNextEmpty();
  } catch (e: any) {
    saving.value = "";
    toast.error(e?.response?.status === 403 ? "دسترسی ندارید." : "ذخیره نشد.");
  }
}

/** After an Excel import: the dots and the sheet, on the day being viewed. */
async function afterImport() {
  await Promise.all([refreshProgress(), load()]);
}

onMounted(async () => {
  periods.value = await salesApi.periods();
  // Today's month — where daily figures go. This used to open on the first
  // row of the table (فروردین), while the dashboard opened on the latest
  // month: the two pages started out looking at different months.
  selectedMonth.value = currentPeriodId(periods.value);
  await loadMonth();
  await load();
});
watch([selectedMonth, () => props.channel], async () => {
  await loadMonth();
  await load();
});
watch(selectedWeek, () => { pickFirstUnfilledDay(); if (!isDaily.value) load(); });
watch(selectedDay, load);
</script>

<template>
  <div class="space-y-4 pb-8">
    <div class="flex items-center justify-between flex-wrap gap-3">
      <div>
        <h2 class="text-lg font-bold text-ink">{{ title }}</h2>
        <p class="text-xs text-slate-400 mt-0.5">
          <template v-if="ownOnly">ارقام فروش خودتان را برای هر هفته، در همان هفته وارد کنید.</template>
          <template v-else>هر فروشنده یک ستون است. می‌توانید فروشنده اضافه یا حذف کنید؛ ستون «جمع» خودکار محاسبه می‌شود.</template>
        </p>
      </div>
      <div class="flex items-center gap-3">
        <span class="text-sm" :class="saving.startsWith('خطا') ? 'text-red-500' : 'text-accent-600'">{{ saving }}</span>
        <span v-if="!readonly" data-tour="excel-import" class="flex items-center gap-3">
          <ExcelImport
            :import-key="`sales-daily-${channel}`"
            label="ورود فروشندگان از اکسل"
            :params="{ action: 'draft' }"
            @done="afterImport"
          />
          <ExcelImport
            v-if="!ownOnly"
            :import-key="`sales-province-${channel}`"
            label="ورود استان‌ها از اکسل"
            :params="{ action: 'draft' }"
            @done="afterImport"
          />
        </span>
        <ExportActions :excel="false" />
        <select v-model.number="selectedMonth" data-tour="month" class="bg-surface border border-slate-200 rounded-xl px-3 py-1.5 text-sm">
          <option v-for="p in periods" :key="p.id" :value="p.id">{{ p.label }}</option>
        </select>
      </div>
    </div>

    <!-- Week picker + calendar: only when this month is recorded weekly -->
    <div v-if="isWeekly" class="bg-surface rounded-card shadow-soft p-3 space-y-3">
     <div class="flex items-center gap-2 flex-wrap" data-tour="entry-weeks">
      <span class="text-xs text-slate-500 px-1">هفته:</span>
      <button
        class="px-3 py-1.5 rounded-xl text-sm transition-colors border"
        :class="monthView
          ? 'bg-panel text-white border-panel'
          : 'bg-surface hover:bg-slate-50 text-accent-600 border-accent-500/40'"
        title="جمع همه‌ی هفته‌های این ماه — فقط برای دیدن"
        @click="openMonthView"
      >کل ماه</button>
      <button
        v-for="w in weeks"
        :key="w.id"
        class="px-3 py-1.5 rounded-xl text-sm transition-colors flex items-center gap-1.5"
        :class="!monthView && selectedWeek === w.id
          ? 'bg-panel text-white'
          : 'bg-slate-50 hover:bg-slate-100 text-slate-600'"
        :title="`${w.days} روز`"
        @click="pickWeek(w.id)"
      >
        <span
          class="w-2 h-2 rounded-full"
          :class="{
            'bg-accent-500': w.state === 'approved',
            'bg-amber-400': w.state === 'submitted',
            'bg-brand-500': w.state === 'draft',
            'bg-slate-300': w.state === 'empty',
          }"
        ></span>
        هفته {{ w.seq }}
      </button>
      <span v-if="progress" class="text-xs text-slate-400 mr-auto">
        {{ progress.entered }} از {{ progress.total }} هفته ثبت شده
      </span>
      <button
        class="text-xs text-brand-600 hover:underline"
        @click="showCalendar = !showCalendar"
      >{{ showCalendar ? "بستن تقویم" : "نمایش تقویم" }}</button>
     </div>

     <!-- Day picker: one level below the week, when this month is daily.
          Figures live on the day, so this is the row actually being written. -->
     <div v-if="isDaily && !monthView" class="flex items-center gap-1.5 flex-wrap border-t border-slate-100 pt-3">
       <span class="text-xs text-slate-500 px-1">روز:</span>
       <button
         v-for="d in days"
         :key="d.id"
         class="w-9 h-9 rounded-xl text-xs transition-colors relative flex items-center justify-center"
         :class="selectedDay === d.id
           ? 'bg-panel text-white'
           : 'bg-slate-50 hover:bg-slate-100 text-slate-600'"
         :title="d.label"
         @click="selectedDay = d.id"
       >
         {{ d.jalali_day }}
         <span
           class="absolute bottom-1 w-1.5 h-1.5 rounded-full"
           :class="{
             'bg-accent-500': d.state === 'approved',
             'bg-amber-400': d.state === 'submitted',
             'bg-brand-500': d.state === 'draft',
             'bg-transparent': d.state === 'empty',
           }"
         ></span>
       </button>
       <span class="text-xs text-slate-400 mr-auto">
         {{ days.filter(d => d.state !== "empty").length }} از {{ days.length }} روز ثبت شده
       </span>
     </div>

     <!-- Which days does the selected week actually cover? -->
     <div v-if="showCalendar" class="border-t border-slate-100 pt-3">
       <PeriodCalendar
         :calendar="progress?.calendar ?? null"
         :selected-week="selectedWeekSeq"
         @pick="pickWeekBySeq"
       />
     </div>

     <p v-else-if="monthView" class="text-xs text-slate-500 px-1">
       نمایش
       <span class="font-medium text-ink">کل {{ periods.find(p => p.id === selectedMonth)?.label }}</span>
       — جمع همه‌ی هفته‌ها، فقط خواندنی. برای ویرایش یک هفته را انتخاب کنید.
     </p>

     <p v-else-if="currentWeek" class="text-xs text-slate-500 px-1">
       در حال ثبت
       <span class="font-medium text-ink">هفته {{ currentWeek.seq }}</span>
       — روزهای
       <span class="ltr-nums font-medium text-ink">
         {{ currentWeek.first_day }} تا {{ currentWeek.last_day }}
       </span>
       {{ periods.find(p => p.id === selectedMonth)?.label }}
       ({{ currentWeek.days }} روز)
     </p>
    </div>

    <div v-if="loading || !data" class="text-slate-400">در حال بارگذاری…</div>

    <template v-else>
      <!-- «کل ماه»: the weeks side by side, the month as their sum -->
      <section v-if="readonly" class="bg-surface rounded-card shadow-soft p-5">
        <div class="flex items-start justify-between gap-3 flex-wrap mb-3">
          <div>
            <h3 class="font-bold text-ink">جمع هفته‌ها = ماه</h3>
            <p class="text-xs text-slate-400 mt-1 leading-5 max-w-2xl">
              این نما فقط برای دیدن است؛ ارقام در هر هفته وارد می‌شوند.
              جدول‌های پایین جمع کل ماه به تفکیک فروشنده، استان و گروه مشتری است.
            </p>
          </div>
          <span
            v-if="progress"
            class="text-xs rounded-full px-2.5 py-1"
            :class="progress.complete ? 'bg-accent-50 text-accent-600' : 'bg-amber-50 text-amber-600'"
          >{{ progress.complete ? "✓ همه‌ی هفته‌ها ثبت شده" : `${progress.entered} از ${progress.total} هفته ثبت شده` }}</span>
        </div>
        <div class="overflow-x-auto">
          <table v-entry-table class="w-full text-sm">
            <thead>
              <tr class="text-[11px] text-slate-400 border-b border-slate-100">
                <th class="text-right font-medium pb-2 pe-3">شاخص</th>
                <th
                  v-for="w in data.breakdown" :key="w.period_id"
                  class="text-left font-medium pb-2 px-2 whitespace-nowrap"
                >{{ w.label }}</th>
                <th class="text-left font-medium pb-2 px-2 text-accent-600 whitespace-nowrap">جمع ماه</th>
                <th class="pb-2 w-8"></th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="m in data.metric_rows.filter((r) => !isLocked(r.field))" :key="`b-${m.field}`"
                class="border-b border-slate-50 last:border-0"
              >
                <td class="py-1.5 pe-3 whitespace-nowrap text-slate-600">
                  {{ m.label }}
                  <span v-if="isStock(m.field)" class="text-[10px] text-slate-400">(آخرین مقدار)</span>
                </td>
                <td
                  v-for="w in data.breakdown" :key="w.period_id"
                  class="py-1.5 px-2 text-left ltr-nums text-slate-500"
                >{{ num(Number(w.totals[m.field] || 0)) }}</td>
                <td class="py-1.5 px-2 text-left ltr-nums font-bold text-ink">{{ num(rowTotal(m.field)) }}</td>
                <td class="py-1.5 text-center text-xs">
                  <span
                    v-if="isStock(m.field)"
                    class="text-slate-300"
                    title="این شاخص وضعیت است نه جریان؛ ماه آخرین مقدار را نشان می‌دهد، نه جمع هفته‌ها"
                  >—</span>
                  <span v-else-if="matches(m.field)" class="text-accent-600" title="جمع هفته‌ها با ماه برابر است">✓</span>
                  <span
                    v-else
                    class="text-red-500"
                    :title="`اختلاف: ${num(rowTotal(m.field) - breakdownSum(m.field))}`"
                  >✗</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- Closed for entry: say why, instead of letting a save bounce -->
      <div
        v-if="entryBlock && !readonly"
        class="bg-amber-50 border border-amber-200 text-amber-800 rounded-card px-4 py-3 text-sm leading-6"
      >{{ entryBlock }}</div>

      <!-- Main table: metrics as rows, salespeople as columns -->
      <section data-tour="entry-table" class="bg-surface rounded-card shadow-soft p-5">
        <div class="flex items-center justify-between mb-2">
          <h3 class="font-bold text-ink">جدول عملکرد فروشندگان</h3>
          <span v-if="readonly" class="text-xs text-slate-400">جمع کل ماه — فقط خواندنی</span>
          <button v-else-if="!ownOnly && !entryBlock" data-tour="add-salesperson" class="text-sm bg-accent-500 hover:bg-accent-600 text-white rounded-xl px-3 py-1.5 transition-colors" @click="openAddPicker">
            + افزودن فروشنده
          </button>
        </div>
        <p class="text-xs text-slate-400 mb-4 leading-6">
          ردیف «تارگت فروش» ماهانه است و در بخش «تارگت» تعیین می‌شود؛
          {{ isWeekly ? "در همه‌ی هفته‌های این ماه یکسان دیده می‌شود" : "اینجا فقط برای مقایسه نمایش داده می‌شود" }}.
          بقیه‌ی ردیف‌ها را شما پر می‌کنید.
        </p>
        <div class="overflow-x-auto">
          <table v-entry-table class="text-sm border-separate" style="border-spacing: 0">
            <thead>
              <tr>
                <th class="text-right font-medium text-slate-500 py-2 px-3 sticky right-0 bg-surface z-10 min-w-[150px]">شاخص</th>
                <th v-for="(c, i) in data.columns" :key="i" class="font-medium py-2 px-2 min-w-[130px]">
                  <div v-if="frozen || ownOnly" class="text-center text-xs text-ink px-2 py-1">{{ c.name }}</div>
                  <div v-else class="flex items-center justify-center gap-1">
                    <input
                      v-model="c.name"
                      class="w-24 bg-slate-50 focus:bg-surface border border-transparent focus:border-accent-500 rounded-lg px-2 py-1 text-center text-xs outline-none"
                    />
                    <button class="text-red-400 hover:text-red-600 text-xs" title="حذف ستون" @click="removeSalesperson(i)">✕</button>
                  </div>
                </th>
                <th class="font-medium py-2 px-3 text-accent-600 min-w-[130px] sticky left-0 bg-surface z-20 border-r border-slate-100">جمع</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="m in data.metric_rows" :key="m.field" class="border-t border-slate-50">
                <td class="py-1.5 px-3 font-medium whitespace-nowrap sticky right-0 bg-surface z-10">
                  {{ m.label }}
                  <span
                    v-if="isLocked(m.field)"
                    class="text-[10px] text-slate-400 font-normal"
                  >(ماهانه — توسط مدیرعامل)</span>
                </td>
                <td v-for="(c, i) in data.columns" :key="i" class="py-1 px-1">
                  <div
                    v-if="isLocked(m.field) || frozen"
                    class="w-full px-2 py-1.5 text-center ltr-nums text-slate-500 bg-slate-100/60 rounded-lg cursor-not-allowed"
                    :title="isLocked(m.field) ? 'تارگت توسط مدیرعامل تعیین می‌شود' : entryBlock || 'جمع هفته‌ها — برای ویرایش یک هفته را انتخاب کنید'"
                  >{{ num(Number(c[m.field] || 0)) }}</div>
                  <MoneyInput
                    v-else
                    v-model="c[m.field]"
                    :integer="isWhole(m)"
                    :signed="!!m.signed"
                    class="cell-input ltr-nums text-center"
                  />
                </td>
                <td class="sum-cell py-1.5 px-3 text-center font-bold ltr-nums sticky left-0 z-20 border-r border-slate-100">
                  {{ num(rowTotal(m.field)) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-if="!data.columns.length" class="text-sm text-slate-400 text-center py-6">
          هنوز فروشنده‌ای اضافه نشده. با دکمه «افزودن فروشنده» شروع کنید.
        </p>
      </section>

      <!-- Province block — the channel's, so the manager's; a rep has none -->
      <section v-if="!ownOnly" data-tour="entry-province" class="bg-surface rounded-card shadow-soft p-5">
        <div class="flex items-start justify-between gap-3 flex-wrap mb-3">
          <div>
            <h3 class="font-bold text-ink">فروش به تفکیک استان</h3>
            <p class="text-xs text-slate-400 mt-1 max-w-xl leading-5">
              فقط برای استان‌هایی که فروش داشته‌اید مبلغ وارد کنید؛ بقیه صفر بماند.
              این ارقام فقط مربوط به «{{ title.replace("ورود اطلاعات ", "") }}» است و از
              سایر کانال‌های فروش جداست. تارگت ماهانه است و در بخش «تارگت» تعیین می‌شود.
            </p>
          </div>
          <div class="flex items-center gap-2">
            <button
              class="text-xs rounded-xl px-3 py-1.5 border transition-colors"
              :class="onlyWithSales
                ? 'bg-panel text-white border-panel'
                : 'bg-surface text-slate-500 border-slate-200 hover:bg-slate-50'"
              @click="onlyWithSales = !onlyWithSales"
            >فقط دارای فروش</button>
            <input
              v-model="provinceSearch"
              placeholder="جستجوی استان…"
              class="bg-slate-50 border border-slate-200 rounded-xl px-3 py-1.5 text-sm w-40 focus:outline-none focus:ring-2 focus:ring-accent-500/30 transition"
            />
          </div>
        </div>

        <!-- Running totals: what has been entered, against the CEO's plan -->
        <div class="grid grid-cols-2 sm:grid-cols-4 gap-3 mb-4">
          <div class="bg-slate-50 rounded-xl px-3 py-2">
            <p class="text-[11px] text-slate-400">مجموع فروش واردشده</p>
            <p class="text-sm font-bold text-ink ltr-nums">{{ rial(provinceTotals.sales) }}</p>
          </div>
          <div class="bg-slate-50 rounded-xl px-3 py-2">
            <p class="text-[11px] text-slate-400">مجموع تارگت</p>
            <p class="text-sm font-bold text-slate-500 ltr-nums">{{ rial(provinceTotals.target) }}</p>
          </div>
          <div class="bg-slate-50 rounded-xl px-3 py-2">
            <p class="text-[11px] text-slate-400">تحقق</p>
            <p
              class="text-sm font-bold ltr-nums"
              :class="provinceTotals.achievement >= 100 ? 'text-green-600'
                : provinceTotals.achievement >= 70 ? 'text-amber-600' : 'text-red-500'"
            >{{ pct(provinceTotals.achievement) }}</p>
          </div>
          <div class="bg-slate-50 rounded-xl px-3 py-2">
            <p class="text-[11px] text-slate-400">استان‌های پرشده</p>
            <p class="text-sm font-bold text-ink ltr-nums">{{ num(provinceTotals.filled) }} از {{ num(data.provinces.length) }}</p>
          </div>
        </div>

        <!-- Two aligned tables: the captions are column headers, written once.
             lg, not xl: the sidebar eats 256px, so on a 1440px laptop the
             content is ~1150px and an xl breakpoint would never fire. -->
        <div class="grid grid-cols-1 lg:grid-cols-2 gap-x-8 gap-y-2">
          <table v-for="(col, ci) in provinceColumns" :key="ci" v-entry-table class="w-full text-sm">
            <thead>
              <tr class="text-[11px] text-slate-400 border-b border-slate-100">
                <th class="text-right font-medium pb-2">استان</th>
                <th class="text-left font-medium pb-2 w-36">فروش (ریال)</th>
                <th class="text-left font-medium pb-2 w-32">تارگت ماهانه</th>
                <th class="text-left font-medium pb-2 w-16">تحقق</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="p in col" :key="p.province_id"
                class="border-b border-slate-50 last:border-0"
                :class="Number(p.sales_rial || 0) > 0 ? 'bg-accent-500/5' : ''"
              >
                <td class="py-1 text-slate-600 whitespace-nowrap">{{ p.name }}</td>
                <td class="py-1">
                  <div v-if="frozen" class="px-2 py-1.5 text-left ltr-nums text-ink">{{ num(Number(p.sales_rial || 0)) }}</div>
                  <MoneyInput
                    v-else
                    v-model="p.sales_rial" integer :signed="false"
                    class="cell-input ltr-nums text-left"
                  />
                </td>
                <td class="py-1 text-left ltr-nums text-slate-400 px-2" title="در بخش «تارگت» تعیین می‌شود">
                  {{ num(Number(p.target_rial || 0)) }}
                </td>
                <td class="py-1 text-left ltr-nums px-1">
                  <span
                    v-if="provinceAchievement(p) !== null"
                    :class="provinceAchievement(p)! >= 100 ? 'text-green-600'
                      : provinceAchievement(p)! >= 70 ? 'text-amber-600' : 'text-red-500'"
                  >{{ pct(provinceAchievement(p)!) }}</span>
                  <span v-else class="text-slate-300">—</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-if="!visibleProvinces.length" class="text-sm text-slate-400 py-3">
          {{ onlyWithSales ? "هنوز برای هیچ استانی فروش وارد نشده است." : "استانی با این نام پیدا نشد." }}
        </p>
      </section>

      <!-- ===== Customer segments (B2B only) =====
           Four rows a month. The department total per segment, not a figure
           per salesperson — which segment carries the channel is a
           department-level question. -->
      <section
        v-if="data.customer_groups.length"
        data-tour="entry-segments"
        class="bg-surface rounded-card shadow-soft p-5"
      >
        <div class="flex flex-wrap items-baseline justify-between gap-2 mb-1">
          <h2 class="font-semibold text-ink">فروش به تفکیک گروه مشتری</h2>
          <div class="flex items-center gap-3">
            <span class="text-xs text-slate-400">
              جمع فروش گروه‌ها باید با کل فروش این ماه بخواند
            </span>
            <button
              v-if="!readonly"
              class="text-xs px-2.5 py-1 rounded-lg transition"
              :class="manageGroups
                ? 'bg-panel text-white'
                : 'bg-slate-100 text-slate-600 hover:bg-slate-200'"
              @click="manageGroups = !manageGroups"
            >{{ manageGroups ? "پایان ویرایش" : "مدیریت گروه‌ها" }}</button>
          </div>
        </div>
        <p class="text-xs text-slate-400 mb-4">
          مجموع کل دپارتمان در هر گروه — نه به تفکیک کارشناس.
        </p>

        <!-- Segment list management, folded away until asked for so the
             everyday job (typing four numbers) stays the obvious one. -->
        <div v-if="manageGroups" class="bg-slate-50 rounded-xl p-3 mb-4 space-y-2">
          <div class="flex flex-wrap gap-2">
            <input
              v-model="newGroupName"
              placeholder="نام گروه تازه — مثلاً داروخانه‌ها"
              class="flex-1 min-w-[200px] border border-slate-200 rounded-xl px-3 py-2 text-sm bg-surface focus:outline-none focus:ring-2 focus:ring-accent-500/30 transition"
              @keyup.enter="addGroup"
            />
            <button
              class="px-4 py-2 text-sm rounded-xl bg-accent-500 text-white hover:bg-accent-600 disabled:opacity-40 transition-colors"
              :disabled="!newGroupName.trim()"
              @click="addGroup"
            >افزودن گروه</button>
          </div>
          <ul class="flex flex-wrap gap-1.5">
            <li
              v-for="g in data.customer_groups" :key="`m-${g.group_id}`"
              class="flex items-center gap-1.5 bg-surface border border-slate-200 rounded-xl px-2.5 py-1 text-xs"
            >
              <span class="text-ink">{{ g.name }}</span>
              <button
                class="text-brand-600 hover:underline"
                @click="renameGroup(g.group_id, g.name)"
              >ویرایش</button>
              <button
                class="text-red-500 hover:underline"
                @click="removeGroup(g.group_id, g.name)"
              >حذف</button>
            </li>
          </ul>
          <p class="text-[11px] text-slate-400">
            گروهی که برایش عدد ثبت شده باشد بایگانی می‌شود، نه حذف — تا گزارش‌های
            ماه‌های گذشته عنوانشان را از دست ندهند.
          </p>
        </div>

        <div class="grid grid-cols-2 lg:grid-cols-4 gap-2 mb-4">
          <div class="bg-slate-50 rounded-xl px-3 py-2">
            <p class="text-[11px] text-slate-400">مجموع فروش گروه‌ها</p>
            <p class="text-sm font-bold text-ink ltr-nums">{{ rial(groupTotals.sales) }}</p>
          </div>
          <div class="bg-slate-50 rounded-xl px-3 py-2">
            <p class="text-[11px] text-slate-400">مجموع سود</p>
            <p class="text-sm font-bold text-ink ltr-nums">{{ rial(groupTotals.profit) }}</p>
          </div>
          <div class="bg-slate-50 rounded-xl px-3 py-2">
            <p class="text-[11px] text-slate-400">حاشیه سود</p>
            <p class="text-sm font-bold text-ink ltr-nums">{{ pct(groupTotals.margin) }}</p>
          </div>
          <div
            class="rounded-xl px-3 py-2"
            :class="groupTotals.matches ? 'bg-slate-50' : 'bg-amber-50'"
          >
            <p class="text-[11px] text-slate-400">اختلاف با کل فروش</p>
            <p
              class="text-sm font-bold ltr-nums"
              :class="groupTotals.matches ? 'text-green-600' : 'text-amber-600'"
            >{{ groupTotals.matches ? "بدون اختلاف" : rial(groupTotals.gap) }}</p>
          </div>
        </div>

        <table v-entry-table class="w-full text-sm">
          <thead>
            <tr class="text-[11px] text-slate-400 border-b border-slate-100">
              <th class="text-right font-medium pb-2">گروه مشتری</th>
              <th class="text-left font-medium pb-2 w-40">فروش (ریال)</th>
              <th class="text-left font-medium pb-2 w-40">سود ناخالص (ریال)</th>
              <th class="text-left font-medium pb-2 w-28">تعداد فاکتور</th>
              <th class="text-left font-medium pb-2 w-20">سهم</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="g in data.customer_groups" :key="g.group_id"
              class="border-b border-slate-50 last:border-0"
            >
              <td class="py-1.5 text-ink">{{ g.name }}</td>
              <td class="py-1.5">
                <span v-if="frozen" class="ltr-nums">{{ num(Number(g.sales_rial || 0)) }}</span>
                <MoneyInput v-else v-model="g.sales_rial" integer :signed="false" class="cell-input ltr-nums text-left" />
              </td>
              <td class="py-1.5">
                <span v-if="frozen" class="ltr-nums">{{ num(Number(g.profit_rial || 0)) }}</span>
                <MoneyInput v-else v-model="g.profit_rial" integer class="cell-input ltr-nums text-left" />
              </td>
              <td class="py-1.5">
                <span v-if="frozen" class="ltr-nums">{{ num(Number(g.invoice_count || 0)) }}</span>
                <MoneyInput v-else v-model="g.invoice_count" integer :signed="false" class="cell-input ltr-nums text-left" />
              </td>
              <td class="py-1.5 text-left text-xs text-slate-500 ltr-nums">
                {{ groupShare(g) === null ? "—" : pct(groupShare(g)!) }}
              </td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- Sticky action bar -->
      <!-- z-30: the table's frozen first/last columns are z-10/z-20, so without
           this the sheet scrolled over the save buttons. -->
      <div v-if="!frozen" data-tour="entry-save" class="sticky bottom-4 z-30 bg-panel text-white rounded-card shadow-pop p-3 flex flex-wrap items-center justify-between">
        <span class="text-sm text-white/70 px-2">{{ submitHint() }}</span>
        <div class="flex gap-2">
          <button class="px-4 py-2 rounded-xl bg-white/10 hover:bg-white/20 text-sm transition-colors" @click="save(false)">ذخیره پیش‌نویس</button>
          <button class="px-5 py-2 rounded-xl bg-accent-500 hover:bg-accent-600 text-sm font-medium transition-colors" @click="save(true)">ذخیره و ارسال برای تایید</button>
        </div>
      </div>
    </template>

    <!-- Add-salesperson picker: choose an existing person first, else add new -->
    <div
      v-if="showAdd"
      class="fixed inset-0 bg-black/30 flex items-center justify-center z-50 p-4"
      @click.self="showAdd = false"
    >
      <div class="bg-surface rounded-card shadow-pop w-full max-w-sm p-6 animate-pop">
        <h3 class="font-bold text-ink mb-4">افزودن فروشنده</h3>

        <label class="block text-xs text-slate-500 mb-1">انتخاب از فروشندگان موجود</label>
        <select
          v-model="pickId"
          class="w-full border border-slate-200 rounded-xl px-3 py-2 text-sm bg-surface focus:outline-none focus:ring-2 focus:ring-accent-500/30 transition mb-3"
        >
          <option value="">— یک فروشنده را انتخاب کنید —</option>
          <option v-for="e in pickableEmployees" :key="e.id" :value="e.id">
            {{ e.full_name_fa }}{{ e.team_name ? ` — ${e.team_name}` : "" }}
          </option>
        </select>

        <!-- No «فروشنده جدید» here any more: a name typed into this box used
             to create a new person, which is how the same کارشناس ended up in
             the database twice. People are added in منابع انسانی. -->
        <p class="text-xs text-slate-400">
          <template v-if="!pickableEmployees.length">همه‌ی افراد موجود قبلاً در جدول هستند.</template>
          کارشناس تازه را مدیریت در «منابع انسانی» به چارت اضافه می‌کند؛ از آن پس خودکار در این برگه می‌آید.
        </p>

        <div class="flex justify-end gap-2 pt-5">
          <button class="px-4 py-2 text-sm rounded-lg hover:bg-slate-100 transition-colors" @click="showAdd = false">انصراف</button>
          <button
            class="px-4 py-2 text-sm rounded-lg bg-accent-500 text-white hover:bg-accent-600 disabled:opacity-50 transition-colors"
            :disabled="typeof pickId !== 'number'"
            @click="confirmAdd"
          >افزودن</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* One look for every figure cell on the sheet — salespeople, provinces and
   customer groups used to be three different boxes. */
.cell-input {
  @apply w-full bg-slate-50 focus:bg-surface border border-transparent focus:border-accent-500 rounded-lg px-2 py-1.5 outline-none transition;
}
</style>
