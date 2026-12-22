<script setup lang="ts">
import { computed } from "vue";
import type { Line, Me } from "@/api/orders";
import type { Signing } from "@/composables/useSigning";
import { faDigits, jalaliLabel } from "@/utils/jalali";
import RowAction from "./RowAction.vue";
import StageSteps from "./StageSteps.vue";
import { fa, itemTitle, onlyParts, partTexts, roleTone, sheetLabel, specRest, statusText, statusTone, supplyText } from "./format";

/**
 * One line of the order table: everything the paper form says, two or three
 * short lines to a column, then the road it is on and — when it is your turn —
 * the one thing to do. History and rarer actions are in the panel.
 */
const props = defineProps<{ line: Line; selected?: boolean; sign?: Signing; /** Sheets not shown as groups: say which one it is on. */ withSheet?: boolean; me?: Me | null; colored?: boolean }>();
defineEmits<{ (e: "open"): void; (e: "changed"): void }>();

const pickable = computed(() => !!props.sign?.canPick(props.line));
const picked = computed(() => !!props.sign?.isPicked(props.line));
const mine = computed(() => props.line.todo.length > 0);
const parts = computed(() => partTexts(props.line));
const ft = computed(() => (props.colored ? roleTone(props.line, props.me) : null));
const prodPct = computed(() => {
  const { to_produce, produced } = props.line.progress;
  return to_produce > 0 ? Math.min(100, Math.round((produced / to_produce) * 100)) : 0;
});
</script>

<template>
  <div
    data-tour="ord-row"
    class="flex items-start gap-3 border-t border-slate-100 px-4 py-3 text-sm transition-colors"
    :class="[ft ? ft.row : '', selected ? (ft ? 'ring-2 ring-inset ring-sky-400' : 'bg-sky-50/60') : '']"
  >
    <input v-if="pickable" type="checkbox" class="mt-0.5 w-5 h-5 shrink-0 accent-emerald-600" :checked="picked"
      :aria-label="`انتخاب ردیف ${line.row}`" @change="sign!.set([line], ($event.target as HTMLInputElement).checked)" />

    <div class="order-grid flex-1 min-w-0 cursor-pointer" @click="$emit('open')">
      <div class="min-w-0">
        <p v-if="withSheet" class="text-xs text-slate-500" :class="line.is_demo ? 'text-violet-700' : ''">{{ sheetLabel(line.sheet_number, line.is_demo) }} · {{ line.channel_label }}</p>
        <p class="text-ink font-medium flex flex-wrap items-center gap-1.5">
          <span v-if="line.priority !== 'normal'" class="inline-flex items-center rounded px-1.5 py-0.5 text-[10px] font-bold shrink-0" :class="line.priority === 'critical' ? 'bg-red-600 text-white' : 'bg-rose-600 text-white'">{{ line.priority_label }}</span>
          <span>{{ itemTitle(line) }}</span>
        </p>
        <p class="sub">{{ specRest(line) }}</p>
        <p v-if="line.carton_type" class="sub">کارتن {{ line.carton_type }}</p>
      </div>
      <div class="whitespace-nowrap">
        <p class="text-ink font-bold">{{ fa(line.rolls) }}<span class="lg:hidden text-xs text-slate-400 font-normal"> رول</span></p>
        <p v-if="line.cartons" class="sub">{{ fa(line.cartons) }} کارتن{{ line.per_carton ? ` ${fa(line.per_carton)}تایی` : "" }}</p>
      </div>
      <div class="min-w-0">
        <p class="text-slate-700">{{ line.customer_name }}</p>
        <p v-if="line.marketer_name" class="sub">{{ line.marketer_name }}</p>
      </div>
      <div class="min-w-0">
        <p class="text-slate-700">{{ faDigits(line.settlement) || "—" }}</p>
        <p v-if="line.due_date" class="sub">تحویل {{ jalaliLabel(line.due_date) }}</p>
      </div>
      <div class="min-w-0 col-span-2 lg:col-span-1 space-y-1.5">
        <div class="flex flex-wrap items-center gap-x-2.5 gap-y-1">
          <StageSteps :line="line" class="shrink-0" data-tour="ord-steps" />
          <span v-if="ft" class="inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-bold whitespace-nowrap" :class="ft.badge">{{ ft.label }}</span>
          <span v-else-if="!mine && !onlyParts(line)" :class="statusTone(line)">{{ statusText(line) }}</span>
          <span v-if="mine && line.stage === 'ceo'" class="text-slate-600 text-xs">{{ supplyText(line) }}</span>
        </div>
        <div v-if="ft && line.stage === 'execution' && line.progress.to_produce > 0" class="flex items-center gap-2 text-xs text-slate-600">
          <div class="flex-1 h-1.5 rounded-full bg-slate-200/80 overflow-hidden max-w-[140px]">
            <div class="h-full rounded-full transition-all" :class="prodPct >= 100 ? 'bg-emerald-500' : 'bg-sky-500'" :style="{ width: `${prodPct}%` }" />
          </div>
          <span class="tabular-nums">{{ fa(line.progress.produced) }} از {{ fa(line.progress.to_produce) }} رول</span>
        </div>
        <p v-for="(t, i) in parts" :key="t.text" data-tour="ord-parts" :class="t.tone"><span v-if="!i" class="text-slate-400">{{ line.bought ? "پشتیبانی" : "کارخانه" }}: </span>{{ t.text }}</p>
        <RowAction v-if="mine" :line="line" :sign="sign" @click.stop @open="$emit('open')" @changed="$emit('changed')" />
      </div>
      <p v-if="line.note" class="col-span-full text-xs text-slate-600"><span class="text-slate-400">توضیح:</span> {{ line.note }}</p>
    </div>
  </div>
</template>

<style>
/* Shared with the header row, so the columns line up. */
.order-grid { @apply grid gap-x-4 gap-y-1.5 grid-cols-[minmax(0,1fr)_auto] lg:grid-cols-[minmax(0,1.2fr)_104px_minmax(0,1fr)_112px_minmax(0,2.2fr)]; }
.order-grid .sub { @apply text-xs text-slate-400 mt-0.5; }
</style>
