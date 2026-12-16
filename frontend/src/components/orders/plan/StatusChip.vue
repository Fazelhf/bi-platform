<script setup lang="ts">
import { RUN_CLASS } from "@/api/plan";
defineProps<{ status: string; label: string }>();
</script>

<template>
  <span class="inline-block rounded-full px-2 py-0.5 text-xs whitespace-nowrap" :class="RUN_CLASS[status]">{{ label }}</span>
</template>
