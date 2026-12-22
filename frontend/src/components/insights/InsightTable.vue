<script setup lang="ts">
/** The small table under an answer, a section of تحلیل هوشمند or its report. */
interface Num { v: number | null; unit: string }
defineProps<{
  columns: string[];
  rows: (string | Num)[][];
  fmt: (n: Num | null | undefined) => string;
}>();
</script>

<template>
  <div class="overflow-x-auto">
    <table class="w-full text-xs">
      <thead>
        <tr class="text-slate-400">
          <th v-for="(c, i) in columns" :key="c" class="font-normal py-1 px-2" :class="i ? 'text-left' : 'text-right'">{{ c }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="(row, r) in rows" :key="r" class="border-t border-slate-100">
          <td v-for="(cell, c) in row" :key="c" class="py-1.5 px-2" :class="c ? 'text-left whitespace-nowrap' : 'text-ink'">
            {{ typeof cell === "string" ? cell : fmt(cell) }}
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
