<script setup lang="ts">
import { ref } from "vue";
import { sales2Api } from "@/api/sales2";
import { toast } from "@/composables/useUi";
import { saveAsFile } from "@/utils/download";

/**
 * «خروجی اکسل» of a فروش ۲ page. The file is built by the server from the
 * same filters the page is showing, so it holds every row, not the screenful.
 */
const props = defineProps<{ what: string; params?: Record<string, string | number | null | undefined> }>();
const busy = ref(false);

async function run() {
  if (busy.value) return;
  busy.value = true;
  try {
    saveAsFile(await sales2Api.exportFile(props.what, props.params), "فروش.xlsx");
  } catch {
    toast.error("خروجی اکسل ساخته نشد. دوباره امتحان کنید.");
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <button type="button" class="shrink-0 rounded-xl px-3 py-2 text-xs bg-slate-100 text-slate-700 hover:bg-slate-200 disabled:opacity-60 whitespace-nowrap"
          :disabled="busy" @click="run">{{ busy ? "در حال ساخت…" : "خروجی اکسل" }}</button>
</template>
