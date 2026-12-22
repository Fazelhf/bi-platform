<script setup lang="ts">
/**
 * Where a tapped system notification lands: it is marked read and its own page
 * opens, exactly as from the bell. One with no page (an announcement) is read here.
 */
import { ref, watch } from "vue";
import { useRouter } from "vue-router";
import { notificationsApi } from "@/api/platform";
import { beatNow } from "@/composables/usePulse";
import type { AppNotification } from "@/types";

const props = defineProps<{ id: string }>();
const router = useRouter();
const n = ref<AppNotification | null>(null);
const missing = ref(false);

watch(() => props.id, async (id) => {
  n.value = null;
  missing.value = false;
  try {
    const got = await notificationsApi.markRead(Number(id));
    beatNow();
    if (got.link) await router.replace({ name: got.link.name, params: got.link.params ?? {}, query: got.link.query ?? {} });
    else n.value = got;
  } catch {
    missing.value = true;
  }
}, { immediate: true });
</script>

<template>
  <div class="max-w-xl mx-auto p-4">
    <div v-if="n" class="bg-surface rounded-card shadow-card p-5 space-y-2">
      <p class="text-sm leading-7 text-ink whitespace-pre-line">{{ n.message }}</p>
      <p v-if="n.actor_name" class="text-xs text-slate-400">{{ n.actor_name }}</p>
    </div>
    <p v-else class="text-sm text-slate-500 text-center p-8">{{ missing ? "این اعلان پیدا نشد؛ شاید حذف شده باشد." : "در حال بازکردن…" }}</p>
  </div>
</template>
