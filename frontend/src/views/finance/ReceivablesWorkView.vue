<script setup lang="ts">
import LedgerReceivables from "@/components/sales2/LedgerReceivables.vue";

/**
 * مالی › مطالبات — where finance works the receivables: آرپا's two books and
 * finance's workbook brought in, parties set aside, and اصلاح حسابدار — a
 * correction with its reason that sits in the party's balance until finance
 * changes it, so the report reaches the real figure without the hand-kept
 * Excel. Every change can be undone for 72 hours. فروش ۲ shows the same
 * figures as charts, to read.
 */
</script>

<template>
  <LedgerReceivables />
</template>
