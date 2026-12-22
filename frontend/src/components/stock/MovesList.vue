<script setup lang="ts">
import { cartonsText, storeLabel, type Move } from "@/api/stock";
import { faDigits, jalaliLabel } from "@/utils/jalali";
import { fa } from "@/components/orders/format";

/** گردش: newest first; in green, out red, always with why. */
defineProps<{ moves: Move[]; /** Inside one item's sheet its name is already said. */ plain?: boolean }>();
defineEmits<{ (e: "open", item: number): void }>();
</script>

<template>
  <ul class="divide-y divide-slate-100 text-sm">
    <li v-for="m in moves" :key="m.id" class="py-2.5 flex items-start gap-3">
      <b class="w-20 shrink-0 text-left tabular-nums" :class="m.qty > 0 ? 'text-emerald-700' : 'text-red-600'" dir="ltr">{{ m.qty > 0 ? "+" : "−" }}{{ fa(Math.abs(m.qty)) }}</b>
      <div class="flex-1 min-w-0">
        <button v-if="!plain" class="text-ink font-medium text-right hover:underline" @click="$emit('open', m.item)">{{ faDigits(m.title) }}</button>
        <p class="text-xs leading-6 text-slate-500">
          <span class="text-slate-700">{{ m.kind_label }}</span> · {{ storeLabel(m.store) }}
          <template v-if="m.carton_type"> · {{ faDigits(m.carton_type) }}</template>
          <template v-if="cartonsText(Math.abs(m.qty), m.per_carton, fa)"> · {{ cartonsText(Math.abs(m.qty), m.per_carton, fa) }}</template>
          <template v-if="m.order">
            · <router-link v-if="m.order.sheet" class="text-sky-700" :to="{ name: 'orders-sheet', params: { id: m.order.sheet } }">{{ faDigits(m.order.text) }}</router-link>
            <template v-else>{{ m.order.text }}</template>
            {{ m.order.customer }}
          </template>
          <template v-else-if="m.note"> · {{ faDigits(m.note) }}</template>
        </p>
      </div>
      <span class="text-xs text-slate-400 shrink-0 text-left leading-6">{{ jalaliLabel(m.date) }}<br />{{ m.by }}</span>
    </li>
  </ul>
</template>
