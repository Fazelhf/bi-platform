<script setup lang="ts">
import type { Line } from "@/api/orders";
import StageSteps from "./StageSteps.vue";
import { fa, sizeText, specRest, statusText, statusTone } from "./format";

/**
 * One order row. On a wide screen it is a line of the paper form; on a
 * phone it is a small card: product and quantity, customer, then where
 * it is now.
 */
defineProps<{ line: Line; selected?: boolean }>();
defineEmits<{ (e: "open"): void }>();
</script>

<template>
  <button
    class="w-full text-right border-t border-slate-100 hover:bg-slate-50 px-4 py-3 lg:py-2.5"
    :class="[selected ? 'bg-sky-50/60' : '', line.my_role ? 'bg-amber-50/50' : '']"
    @click="$emit('open')"
  >
    <!-- phone -->
    <span class="lg:hidden block space-y-1.5">
      <span class="flex items-baseline gap-2">
        <span class="text-xs text-slate-400">{{ fa(line.row) }}</span>
        <span class="text-ink font-medium">{{ sizeText(line) ? `رول ${sizeText(line)}` : line.product_label }}</span>
        <span v-if="line.priority !== 'normal'" class="text-[11px] text-red-600">{{ line.priority_label }}</span>
        <span class="flex-1" />
        <span class="text-ink font-bold whitespace-nowrap">{{ fa(line.rolls) }} <span class="text-xs text-slate-400 font-normal">رول</span></span>
      </span>
      <span class="block text-xs text-slate-400 truncate">{{ specRest(line) }}</span>
      <span class="block text-sm text-slate-700 truncate">
        {{ line.customer_name }}<span v-if="line.marketer_name" class="text-xs text-slate-400"> · {{ line.marketer_name }}</span>
      </span>
      <span class="flex items-center gap-3">
        <StageSteps :line="line" class="shrink-0" />
        <span class="text-sm truncate" :class="statusTone(line)">
          {{ line.my_role ? "منتظر امضای شما" : statusText(line) }}
        </span>
      </span>
    </span>

    <!-- desktop -->
    <span class="hidden lg:grid grid-cols-[36px_minmax(0,1.6fr)_80px_minmax(0,1.2fr)_150px_minmax(0,1.3fr)] items-center gap-3">
      <span class="text-xs text-slate-400">{{ fa(line.row) }}</span>
      <span class="min-w-0">
        <span class="block text-ink font-medium truncate">
          {{ sizeText(line) ? `رول ${sizeText(line)}` : line.product_label }}
          <span v-if="line.priority !== 'normal'" class="text-[11px] text-red-600 font-normal mr-1">{{ line.priority_label }}</span>
        </span>
        <span class="block text-xs text-slate-400 truncate">{{ specRest(line) }}</span>
      </span>
      <span class="text-ink">{{ fa(line.rolls) }} <span class="text-xs text-slate-400">رول</span></span>
      <span class="min-w-0">
        <span class="block text-slate-700 truncate">{{ line.customer_name }}</span>
        <span class="block text-xs text-slate-400 truncate">{{ line.marketer_name }}</span>
      </span>
      <StageSteps :line="line" />
      <span class="min-w-0 text-sm truncate" :class="statusTone(line)">
        {{ line.my_role ? "منتظر امضای شما" : statusText(line) }}
      </span>
    </span>
  </button>
</template>
