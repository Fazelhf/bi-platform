<script setup lang="ts">
/** One on/off switch of «دسترسی‌ها»; `mixed` is a role whose members differ. */
defineProps<{ on: boolean | "mixed"; disabled?: boolean; label: string }>();
defineEmits<{ toggle: [] }>();
</script>

<template>
  <button type="button" role="switch" :aria-checked="on === true" :aria-label="label" :disabled="disabled"
          class="relative w-11 h-6 rounded-full transition shrink-0 disabled:opacity-40"
          :class="on === true ? 'bg-emerald-500' : on === 'mixed' ? 'bg-emerald-300' : 'bg-slate-300'"
          @click="$emit('toggle')">
    <span class="absolute top-0.5 w-5 h-5 rounded-full bg-white shadow transition-all"
          :class="on === true ? 'right-0.5' : on === 'mixed' ? 'right-[11px]' : 'right-[22px]'"></span>
  </button>
</template>
