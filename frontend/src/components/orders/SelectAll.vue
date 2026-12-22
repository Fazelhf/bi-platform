<script setup lang="ts">
import type { Signing } from "@/composables/useSigning";

/** «انتخاب همه»: every row on screen that waits for this person. */
defineProps<{ sign: Signing }>();
</script>

<template>
  <label v-if="sign.able.length" data-tour="ord-select" class="flex items-center gap-3 px-4 py-1 text-sm text-slate-600 cursor-pointer select-none">
    <input type="checkbox" class="w-5 h-5 accent-emerald-600"
      :checked="sign.picked.length === sign.able.length"
      :indeterminate="sign.picked.length > 0 && sign.picked.length < sign.able.length"
      @change="sign.set(sign.able, ($event.target as HTMLInputElement).checked)" />
    انتخاب همه
  </label>
</template>
