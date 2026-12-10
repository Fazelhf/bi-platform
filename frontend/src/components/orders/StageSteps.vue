<script setup lang="ts">
import { computed } from "vue";
import type { Line } from "@/api/orders";
import { steps } from "./format";

/** The row's road as dots: signed, here now, still to come. */
const props = withDefaults(defineProps<{ line: Line; labels?: boolean }>(), { labels: false });
const list = computed(() => steps(props.line));

const DOT: Record<string, string> = {
  done: "bg-emerald-500 border-emerald-500",
  current: "bg-amber-400 border-amber-400 ring-4 ring-amber-400/25",
  todo: "bg-surface border-slate-300",
  skip: "bg-slate-100 border-slate-200",
  stop: "bg-red-500 border-red-500 ring-4 ring-red-500/25",
};
const BAR: Record<string, string> = { done: "bg-emerald-400" };
</script>

<template>
  <div class="flex items-start" :class="labels ? 'gap-0' : 'gap-0'">
    <template v-for="(s, i) in list" :key="s.key">
      <div class="flex flex-col items-center" :class="labels ? 'min-w-[44px] sm:min-w-[54px]' : ''" :title="s.label">
        <span class="w-2.5 h-2.5 rounded-full border-2 mt-1" :class="DOT[s.state]" />
        <span v-if="labels" class="text-[10px] mt-1 whitespace-nowrap"
          :class="s.state === 'current' ? 'text-amber-700 font-medium' : s.state === 'stop' ? 'text-red-600' : s.state === 'skip' ? 'text-slate-300 line-through' : 'text-slate-400'">
          {{ s.label }}
        </span>
      </div>
      <span v-if="i < list.length - 1" class="h-0.5 mt-[9px] flex-1"
        :class="[labels ? 'min-w-[10px]' : 'w-3', BAR[s.state] ?? 'bg-slate-200']" />
    </template>
  </div>
</template>
