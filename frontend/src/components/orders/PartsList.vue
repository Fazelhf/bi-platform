<script setup lang="ts">
import { computed } from "vue";
import type { Line } from "@/api/orders";
import { fa, partTexts } from "./format";

/** How much of a row is made, and each part still to come with its own day. */
const props = defineProps<{ line: Line }>();
const texts = computed(() => partTexts(props.line));
const job = computed(() => (props.line.jobs ?? []).find((j) => j.process === "slitting" && ["scheduled", "running"].includes(j.status)));
const pct = computed(() => Math.min(100, Math.round(((job.value?.produced ?? 0) / (job.value?.qty || 1)) * 100)));
</script>

<template>
  <div v-if="line.stage === 'execution' && job" class="text-xs leading-5">
    <div v-if="job.produced" class="flex items-center gap-2 text-slate-600">
      <span class="tabular-nums">{{ fa(job.produced) }} از {{ fa(job.qty) }} رول {{ line.bought ? "رسیده" : "تولید شده" }}</span>
      <span class="flex-1 max-w-28 h-1 rounded-full bg-slate-200 overflow-hidden"><span class="block h-full rounded-full bg-sky-500" :style="{ width: `${pct}%` }" /></span>
    </div>
    <p v-if="job.produced >= job.qty && !line.bought" class="text-amber-700">همه تولید شد؛ «پایان تولید» هنوز در برنامه تولید زده نشده</p>
    <p v-for="t in texts" :key="t.text" :class="t.tone">{{ t.text }}</p>
  </div>
</template>
