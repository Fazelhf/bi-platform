<script setup lang="ts">
import { ref, watch } from "vue";
import api from "@/api/client";
import { toast } from "@/composables/useUi";
import { signatureFromFile } from "@/lib/signature";

/**
 * Someone's handwritten signature on file: shown, replaced from a photo or
 * scan, or removed. Saves at once. Printed under what they sign.
 */
const props = defineProps<{ userId: number; image?: string | null }>();
const emit = defineEmits<{ (e: "saved", image: string): void }>();
const current = ref(props.image || "");
const busy = ref(false);
watch(() => props.image, (v) => { current.value = v || ""; });

async function pick(e: Event) {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (!file) return;
  busy.value = true;
  try {
    const image = await signatureFromFile(file);
    const { data } = await api.put(`/auth/signature/${props.userId}/`, { image });
    current.value = data.signature_image;
    emit("saved", current.value);
    toast.success("امضا ثبت شد.");
  } catch (err: any) {
    toast.error(err?.response?.data?.detail || err?.message || "امضا ذخیره نشد.");
  } finally {
    busy.value = false;
  }
}

async function remove() {
  busy.value = true;
  try {
    await api.delete(`/auth/signature/${props.userId}/`);
    current.value = "";
    emit("saved", "");
  } catch {
    toast.error("حذف نشد.");
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div class="flex items-center gap-3 flex-wrap">
    <div class="w-44 h-16 rounded-xl border border-dashed border-slate-300 bg-white flex items-center justify-center overflow-hidden">
      <img v-if="current" :src="current" alt="امضا" class="max-w-full max-h-full object-contain" />
      <span v-else class="text-[11px] text-slate-400">امضا ثبت نشده</span>
    </div>
    <div class="flex flex-col gap-1">
      <label class="px-3 py-1.5 text-xs rounded-lg border border-slate-300 hover:bg-slate-50 cursor-pointer"
             :class="busy && 'opacity-50 pointer-events-none'">
        {{ current ? "عوض کردن امضا" : "آپلود امضا" }}
        <input type="file" accept="image/*" class="hidden" @change="pick" />
      </label>
      <button v-if="current" class="text-[11px] text-rose-500 hover:underline" :disabled="busy" @click="remove">حذف امضا</button>
    </div>
    <p class="text-[11px] text-slate-400 basis-full leading-5">
      امضا را روی کاغذ سفید با خودکار تیره بزنید و عکس بگیرید؛ کاغذ خودبه‌خود حذف می‌شود.
    </p>
  </div>
</template>
