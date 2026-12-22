<script setup lang="ts">
import { computed } from "vue";
import InsightTable from "@/components/insights/InsightTable.vue";

/**
 * گزارش مدیریتی — the same reading as the analysis tab, laid out as a report
 * a manager can print or forward: the headline, what to do, each section's
 * figures against last month, then what moved. Every number and sentence
 * comes from /dashboards/insights/ (backend/apps/dashboards/insights*.py).
 */
interface Num { v: number | null; unit: string }
interface Finding {
  tone: "good" | "bad" | "warn" | "info"; text: string; values: Record<string, Num>;
  action?: string; section?: string;
}
interface Row { label: string; now: Num; before: Num; change: Num; higher_is_good: boolean }
interface Section {
  key: string; label: string; note?: string;
  stats: { label: string; value: Num; change?: Num }[];
  findings: Finding[]; table?: Row[];
  lists?: { title: string; columns: string[]; rows: (string | Num)[][] }[];
}

const props = defineProps<{
  periodLabel: string;
  comparedTo: string | null;
  unitLabel: string;
  sections: Section[];
  summary: Finding[];
  actions: Finding[];
  fmt: (n: Num | null | undefined) => string;
  pieces: (text: string, values: Record<string, Num>) => { t: string; num?: boolean }[];
}>();

const FA = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 1 });
const today = new Intl.DateTimeFormat("fa-IR", { dateStyle: "long" }).format(new Date());

const TONE: Record<string, { dot: string; text: string; label: string }> = {
  bad: { dot: "bg-red-500", text: "text-red-700", label: "فوری" },
  warn: { dot: "bg-amber-500", text: "text-amber-700", label: "مهم" },
  good: { dot: "bg-emerald-500", text: "text-emerald-700", label: "" },
  info: { dot: "bg-slate-300", text: "text-slate-500", label: "" },
};

/** A section's notable findings: what went well or badly, not the plain facts. */
const notable = (s: Section) => s.findings.filter((f) => f.tone !== "info").slice(0, 8);
/** Sections that have something to report. */
const shown = computed(() => props.sections.filter((s) => s.stats.length || s.table?.length || s.lists?.length || notable(s).length));

/** Green when the move is good for the business, red when bad — a cost going up is red. */
function changeClass(r: Row) {
  const c = r.change.v;
  if (c === null || Math.abs(c) < 0.5) return "text-slate-400";
  return (c > 0) === r.higher_is_good ? "text-emerald-600" : "text-red-600";
}
const counts = computed(() => ({
  bad: props.sections.reduce((n, s) => n + s.findings.filter((f) => f.tone === "bad").length, 0),
  good: props.sections.reduce((n, s) => n + s.findings.filter((f) => f.tone === "good").length, 0),
}));
</script>

<template>
  <article class="report space-y-5 bg-surface rounded-card shadow-soft p-6 print:p-0 print:shadow-none">
    <header class="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-4">
      <div>
        <h1 class="text-xl font-bold text-ink">گزارش مدیریتی {{ periodLabel }}</h1>
        <p class="text-xs text-slate-400 mt-1">
          {{ comparedTo ? `مقایسه با ${comparedTo}` : "" }} · مبالغ به {{ unitLabel }} · تهیه‌شده در {{ today }}
        </p>
      </div>
      <div class="flex gap-4 text-center">
        <div><p class="text-2xl font-bold text-red-600">{{ FA.format(counts.bad) }}</p><p class="text-[11px] text-slate-400">نیاز به توجه</p></div>
        <div><p class="text-2xl font-bold text-emerald-600">{{ FA.format(counts.good) }}</p><p class="text-[11px] text-slate-400">نکته‌ی مثبت</p></div>
        <div><p class="text-2xl font-bold text-ink">{{ FA.format(actions.length) }}</p><p class="text-[11px] text-slate-400">اقدام پیشنهادی</p></div>
      </div>
    </header>

    <!-- خلاصه -->
    <section v-if="summary.length" data-tour="rep-summary" class="space-y-2 break-inside-avoid">
      <h2 class="font-bold text-ink">خلاصه برای مدیر</h2>
      <ol class="space-y-1.5 list-decimal pr-5 text-sm leading-7 marker:text-slate-400">
        <li v-for="(f, i) in summary" :key="i">
          <span class="inline-block h-2 w-2 rounded-full ml-1.5 align-middle" :class="TONE[f.tone].dot" />
          <template v-for="(pc, j) in pieces(f.text, f.values)" :key="j">
            <b v-if="pc.num" class="font-semibold text-ink">{{ pc.t }}</b><template v-else>{{ pc.t }}</template>
          </template>
        </li>
      </ol>
    </section>

    <!-- اقدام‌ها -->
    <section v-if="actions.length" data-tour="rep-actions" class="space-y-2 break-inside-avoid">
      <h2 class="font-bold text-ink">اقدام‌های پیشنهادی</h2>
      <div class="overflow-x-auto">
        <table class="w-full text-sm">
          <thead>
            <tr class="text-xs text-slate-400 border-b border-slate-100">
              <th class="text-right font-medium py-2 w-8">#</th>
              <th class="text-right font-medium py-2 w-24">بخش</th>
              <th class="text-right font-medium py-2">اقدام</th>
              <th class="text-right font-medium py-2 w-14">اولویت</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(a, i) in actions" :key="i" class="border-b border-slate-50 align-top">
              <td class="py-2 text-slate-400">{{ FA.format(i + 1) }}</td>
              <td class="py-2 text-xs text-slate-500">{{ a.section }}</td>
              <td class="py-2">
                <p class="font-medium text-ink">{{ a.action }}</p>
                <p class="text-xs text-slate-500 leading-6 mt-0.5">
                  <template v-for="(pc, j) in pieces(a.text, a.values)" :key="j">
                    <b v-if="pc.num" class="font-semibold">{{ pc.t }}</b><template v-else>{{ pc.t }}</template>
                  </template>
                </p>
              </td>
              <td class="py-2 text-xs font-semibold" :class="TONE[a.tone].text">{{ TONE[a.tone].label || "عادی" }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- هر بخش -->
    <section v-for="s in shown" :key="s.key" data-tour="rep-section" class="space-y-3 border-t border-slate-100 pt-4 break-inside-avoid">
      <div>
        <h2 class="font-bold text-ink">{{ s.label }}</h2>
        <p v-if="s.note" class="text-[11px] text-slate-400 mt-0.5">{{ s.note }}</p>
      </div>
      <div v-if="s.table?.length" class="overflow-x-auto">
        <table class="w-full text-sm">
          <thead>
            <tr class="text-xs text-slate-400 border-b border-slate-100">
              <th class="text-right font-medium py-1.5">شاخص</th>
              <th class="text-left font-medium py-1.5 px-2">{{ periodLabel }}</th>
              <th class="text-left font-medium py-1.5 px-2">{{ comparedTo || "ماه قبل" }}</th>
              <th class="text-left font-medium py-1.5 px-2 w-20">تغییر</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="r in s.table" :key="r.label" class="border-b border-slate-50">
              <td class="py-1.5 text-ink">{{ r.label }}</td>
              <td class="py-1.5 px-2 text-left font-semibold text-ink whitespace-nowrap">{{ fmt(r.now) }}</td>
              <td class="py-1.5 px-2 text-left text-slate-500 whitespace-nowrap">{{ fmt(r.before) }}</td>
              <td class="py-1.5 px-2 text-left text-xs whitespace-nowrap" :class="changeClass(r)">
                <template v-if="r.change.v !== null">{{ r.change.v >= 0 ? "▲" : "▼" }} {{ FA.format(Math.abs(r.change.v)) }}٪</template>
                <template v-else>—</template>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-else-if="s.stats.length" class="flex flex-wrap gap-5">
        <div v-for="st in s.stats" :key="st.label">
          <p class="text-[11px] text-slate-400">{{ st.label }}</p>
          <p class="text-sm font-bold text-ink">{{ fmt(st.value) }}</p>
        </div>
      </div>
      <ul v-if="notable(s).length" class="space-y-1 text-sm leading-7">
        <li v-for="(f, i) in notable(s)" :key="i" class="flex gap-2">
          <span class="mt-2.5 h-2 w-2 shrink-0 rounded-full" :class="TONE[f.tone].dot" />
          <span>
            <template v-for="(pc, j) in pieces(f.text, f.values)" :key="j">
              <b v-if="pc.num" class="font-semibold text-ink">{{ pc.t }}</b><template v-else>{{ pc.t }}</template>
            </template>
          </span>
        </li>
      </ul>
      <div v-for="l in s.lists ?? []" :key="l.title" class="break-inside-avoid">
        <h3 class="text-xs font-semibold text-slate-500 mb-1">{{ l.title }}</h3>
        <InsightTable :columns="l.columns" :rows="l.rows" :fmt="fmt" />
      </div>
    </section>

    <footer class="text-[11px] text-slate-400 border-t border-slate-100 pt-3">
      محاسبه‌شده با قاعده‌های ثابت از روی عددهای ثبت‌شده در سامانه (فروش و تولید فقط از ردیف‌های تاییدشده)؛ هیچ داده‌ای به سرویس بیرونی فرستاده نمی‌شود.
    </footer>
  </article>
</template>

<style scoped>
@media print {
  .report { border: 0 !important; }
  .report :deep(table) { font-size: 11px; }
}
</style>
