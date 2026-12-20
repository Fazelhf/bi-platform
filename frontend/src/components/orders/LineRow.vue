<script setup lang="ts">
import { computed } from "vue";
import type { Line } from "@/api/orders";
import type { Signing } from "@/composables/useSigning";
import { faDigits, jalaliLabel } from "@/utils/jalali";
import RowAction from "./RowAction.vue";
import StageSteps from "./StageSteps.vue";
import { fa, factoryAnswer, itemTitle, onlyAnswer, sheetLabel, specRest, statusText, statusTone, supplyText } from "./format";

/**
 * One line of the order table: everything the paper form says, two or three
 * short lines to a column, then the road it is on and — when it is your turn —
 * the one thing to do. History and rarer actions are in the panel.
 */
const props = defineProps<{ line: Line; selected?: boolean; sign?: Signing; /** Sheets not shown as groups: say which one it is on. */ withSheet?: boolean }>();
defineEmits<{ (e: "open"): void; (e: "changed"): void }>();

const pickable = computed(() => !!props.sign?.canPick(props.line));
const picked = computed(() => !!props.sign?.isPicked(props.line));
const mine = computed(() => props.line.todo.length > 0);
const answer = computed(() => factoryAnswer(props.line));
</script>

<template>
  <div class="flex items-start gap-3 border-t border-slate-100 px-4 py-3 text-sm" :class="selected ? 'bg-sky-50/60' : ''">
    <input v-if="pickable" type="checkbox" class="mt-0.5 w-5 h-5 shrink-0 accent-emerald-600" :checked="picked"
      :aria-label="`انتخاب ردیف ${line.row}`" @change="sign!.set([line], ($event.target as HTMLInputElement).checked)" />

    <div class="order-grid flex-1 min-w-0 cursor-pointer" @click="$emit('open')">
      <div class="min-w-0">
        <p v-if="withSheet" class="text-xs text-slate-500" :class="line.is_demo ? 'text-violet-700' : ''">{{ sheetLabel(line.sheet_number, line.is_demo) }} · {{ line.channel_label }}</p>
        <p class="text-ink font-medium">
          {{ itemTitle(line) }}
          <span v-if="line.priority !== 'normal'" class="text-xs text-red-600 font-normal">{{ line.priority_label }}</span>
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
        <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
          <StageSteps :line="line" class="shrink-0" />
          <span v-if="!mine && !(answer && onlyAnswer(line))" :class="statusTone(line)">{{ statusText(line) }}</span>
          <span v-else-if="mine && line.stage === 'ceo'" class="text-slate-600">{{ supplyText(line) }}</span>
        </div>
        <p v-if="answer" :class="answer.tone"><span class="text-slate-400">{{ answer.who }}:</span> {{ answer.text }}</p>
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
