<script setup lang="ts">
/** Column names over the rows; `ticks` leaves room for the checkbox column. */
defineProps<{ ticks?: boolean }>();
</script>

<template>
  <div class="hidden lg:flex gap-3 px-4 py-2 text-xs text-slate-400">
    <span v-if="ticks" class="w-5 shrink-0" />
    <div class="order-grid flex-1"><span>کالا</span><span>رول</span><span>خریدار</span><span>تسویه</span><span>وضعیت</span></div>
  </div>
</template>
