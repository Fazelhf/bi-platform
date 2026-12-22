<script setup lang="ts">
import { ref } from "vue";
import { CHANNELS, PRIVATE_CHANNEL, STATUS, type OrderFilter } from "@/composables/useOrderFilter";
import JalaliDateField from "@/components/JalaliDateField.vue";
import { fa } from "./format";

/** One line of small controls; on a phone folded behind its title. */
withDefaults(defineProps<{ f: OrderFilter; reps: string[]; active: number; title?: string; priv?: boolean; quickActive?: boolean; colored?: boolean }>(),
  { colored: undefined }); // left out = no such box, not «off»
defineEmits<{ (e: "clear"): void; (e: "update:colored", v: boolean): void }>();
const open = ref(false);
const cards = ref(false);
</script>

<template>
  <div class="text-sm space-y-2">
    <div class="flex flex-wrap items-center gap-2">
      <button class="lg:hidden text-slate-600 px-1 py-1" :aria-expanded="open" @click="open = !open">
        {{ title ?? "فیلتر" }}<span v-if="active || quickActive" class="text-amber-700"> ({{ fa(active + (quickActive ? 1 : 0)) }})</span>
      </button>
      <div class="items-center gap-2 lg:flex lg:flex-wrap w-full lg:w-auto" :class="open ? 'grid grid-cols-2 mt-1' : 'hidden'">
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
        <button
          v-if="$slots.cards"
          type="button"
          class="hidden lg:inline-flex items-center gap-1.5 sel hover:text-ink cursor-pointer"
          :class="cards || quickActive ? 'ring-1 ring-sky-500 text-sky-700 font-medium' : 'text-slate-600'"
          :aria-expanded="cards"
          @click="cards = !cards"
        >
          <span>وضعیت‌ها</span>
          <span class="text-xs">{{ cards ? "▴" : "▾" }}</span>
        </button>
        <label v-if="colored !== undefined" class="inline-flex items-center gap-1.5 sel cursor-pointer select-none text-slate-600 hover:text-ink">
          <input type="checkbox" class="w-4 h-4 accent-emerald-600 rounded" :checked="colored" @change="$emit('update:colored', ($event.target as HTMLInputElement).checked)" />
          <span class="whitespace-nowrap text-ink">نمایش رنگی وضعیت‌ها</span>
        </label>
        <button v-if="active" class="text-slate-500 hover:text-ink px-2 py-1.5 whitespace-nowrap" @click="$emit('clear')">پاک کردن فیلتر</button>
      </div>
    </div>
    <div v-if="$slots.cards && (open || cards)">
      <slot name="cards" />
    </div>
  </div>
</template>

<style>
.sel { @apply bg-surface shadow-soft rounded-lg px-2.5 py-2 lg:py-1.5 text-base lg:text-sm text-ink outline-none min-w-0; }
</style>
