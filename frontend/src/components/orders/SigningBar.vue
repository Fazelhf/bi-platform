<script setup lang="ts">
import type { Signing } from "@/composables/useSigning";
import { fa } from "./format";

/** Shown once something is ticked: «۱۲ مورد انتخاب شد» and what to do with it. */
defineProps<{ sign: Signing }>();
</script>

<template>
  <div v-if="sign.picked.length" class="sticky bottom-4 z-20 bg-surface rounded-card shadow-pop px-4 py-3 flex flex-wrap items-center gap-3 text-sm">
    <p class="w-full sm:w-auto sm:flex-1">
      <b class="text-ink">{{ fa(sign.picked.length) }} مورد انتخاب شد</b>
      <span v-if="sign.unanswered.length" class="text-amber-700 mr-2">انبار تهران برای {{ fa(sign.unanswered.length) }} مورد مشخص نشده</span>
    </p>
    <button class="text-slate-500 hover:text-ink px-2 py-2" @click="sign.set(sign.able, false)">لغو انتخاب</button>
    <button class="bg-emerald-600 text-white rounded-xl px-6 py-2.5 font-medium disabled:opacity-40 flex-1 sm:flex-none" :disabled="!!sign.unanswered.length || sign.busy" @click="sign.approve()">
      تأیید
    </button>
  </div>
</template>
