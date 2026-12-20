<script setup lang="ts">
import { ref } from "vue";
import { CHANNELS, PRIVATE_CHANNEL, STATUS, type OrderFilter } from "@/composables/useOrderFilter";
import JalaliDateField from "@/components/JalaliDateField.vue";
import { fa } from "./format";

/** One line of small controls; on a phone folded behind its title. */
defineProps<{ f: OrderFilter; reps: string[]; active: number; title?: string; priv?: boolean }>();
defineEmits<{ (e: "clear"): void }>();
const open = ref(false);
</script>

<template>
  <div class="text-sm">
    <button class="lg:hidden text-slate-600 px-1 py-1" :aria-expanded="open" @click="open = !open">
      {{ title ?? "فیلتر" }}<span v-if="active" class="text-amber-700"> ({{ fa(active) }})</span>
    </button>
    <div class="items-center gap-2 lg:flex lg:flex-wrap" :class="open ? 'grid grid-cols-2 mt-1' : 'hidden'">
      <select v-model="f.rep" class="sel" aria-label="کارشناس">
        <option value="">همه‌ی کارشناسان</option>
        <option v-for="r in reps" :key="r" :value="r">{{ r }}</option>
      </select>
      <select v-model="f.stage" class="sel" aria-label="وضعیت">
        <option value="">همه‌ی وضعیت‌ها</option>
        <option v-for="s in STATUS" :key="s.value" :value="s.value">{{ s.label }}</option>
      </select>
      <select v-model="f.channel" class="sel" aria-label="کانال">
        <option value="">همه‌ی کانال‌ها</option>
        <option v-for="c in CHANNELS" :key="c.value" :value="c.value">{{ c.label }}</option>
        <option v-if="priv" :value="PRIVATE_CHANNEL">فروش نمابر مهر</option>
      </select>
      <slot />
      <div class="lg:w-36"><JalaliDateField v-model="f.from" placeholder="از تاریخ" /></div>
      <div class="lg:w-36"><JalaliDateField v-model="f.to" placeholder="تا تاریخ" /></div>
      <button v-if="active" class="text-slate-500 hover:text-ink px-2 py-1.5 whitespace-nowrap" @click="$emit('clear')">پاک کردن فیلتر</button>
    </div>
  </div>
</template>

<style>
.sel { @apply bg-surface shadow-soft rounded-lg px-2.5 py-2 lg:py-1.5 text-base lg:text-sm text-ink outline-none min-w-0; }
</style>
