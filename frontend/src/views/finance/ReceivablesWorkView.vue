<script setup lang="ts">
import { computed } from "vue";
import { useRoute } from "vue-router";
import LedgerReceivables from "@/components/sales2/LedgerReceivables.vue";

/**
 * مالی › مطالبات — where finance works the receivables: آرپا's two books and
 * finance's workbook brought in, parties set aside, and اصلاح حسابدار — a
 * correction with its reason that sits in the party's balance until finance
 * changes it, so the report reaches the real figure without the hand-kept
 * Excel. Every change can be undone for 72 hours. فروش ۲ shows the same
 * figures as charts, to read.
 */
const route = useRoute();
// ?list=unlinked (from تنظیمات): the debtors not linked to a CRM customer, to link them.
const preset = computed(() => route.query.list === "unlinked"
  ? { title: "بدهکاران بدون مشتری CRM — ردیف را باز کنید و وصل کنید", book: "all" as const,
      filters: { side: "debit" as const, crm: "unlinked" as const }, sortKey: "balance" as const, sortDir: "desc" as const }
  : undefined);
</script>

<template>
  <LedgerReceivables :key="String(route.query.list ?? '')" :preset="preset" />
</template>
