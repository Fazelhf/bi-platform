<script setup lang="ts">
/**
 * System notifications, app-wide: keeps this device's subscription fresh,
 * follows a tapped notification to its page, and — once, until answered —
 * offers to switch them on. The lasting switch is in the bell.
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { useAuthStore } from "@/stores/auth";
import { usePush } from "@/composables/usePush";
import { beatNow } from "@/composables/usePulse";
import { store } from "@/lib/storage";
import { toast } from "@/composables/useUi";

const auth = useAuthStore();
const router = useRouter();
const { state, busy, check, enable } = usePush();

const signedIn = computed(() => auth.isAuthenticated && !!auth.me);
watch(signedIn, (yes) => { if (yes) check(); }, { immediate: true });

// «بعداً» is an answer for two weeks, not for this page only.
const LATER_KEY = "push:later";
const LATER_MS = 14 * 24 * 3600 * 1000;
const later = ref(Date.now() - Number(store.get(LATER_KEY) ?? 0) < LATER_MS);
const offer = computed(() => signedIn.value && !later.value
  && (state.value === "install" || (state.value === "off" && Notification.permission === "default")));

function dismiss() {
  store.set(LATER_KEY, String(Date.now()));
  later.value = true;
}
async function accept() {
  try {
    await enable();
    if (state.value === "on") toast.success("اعلان‌ها روی این دستگاه فعال شد.");
  } catch (e) {
    toast.error(e instanceof Error && /[آ-ی]/.test(e.message) ? e.message : "اتصال به سرویس اعلان مرورگر برقرار نشد؛ کمی بعد دوباره امتحان کنید.");
  }
  dismiss();
}

function onMessage(e: MessageEvent) {
  if (e.data?.type === "open-notification") router.push({ name: "notification", params: { id: e.data.id } });
  if (e.data?.type === "notification" && signedIn.value) beatNow();
}
onMounted(() => navigator.serviceWorker?.addEventListener("message", onMessage));
onBeforeUnmount(() => navigator.serviceWorker?.removeEventListener("message", onMessage));
</script>

<template>
  <!-- At the top: the bottom is the phone's tab bar. -->
  <div
    v-if="offer"
    class="fixed top-0 inset-x-0 z-[90] flex justify-center px-3 pointer-events-none print:hidden"
    style="padding-top: calc(env(safe-area-inset-top, 0px) + 0.75rem)"
    dir="rtl"
  >
    <div class="pointer-events-auto w-full max-w-md bg-surface rounded-2xl shadow-pop border border-slate-200 p-4 space-y-3" role="dialog" aria-label="فعال‌کردن اعلان‌ها">
      <div>
        <p class="text-sm font-semibold text-ink">اعلان‌ها روی همین دستگاه بیاید؟</p>
        <p v-if="state === 'install'" class="text-xs text-slate-500 leading-6 mt-1">
          روی آیفون و آیپد، اول برنامه را نصب کنید: در Safari دکمه‌ی اشتراک‌گذاری (Share) و سپس «Add to Home Screen». بعد برنامه را از صفحه‌ی اصلی گوشی باز کنید و اعلان را فعال کنید.
        </p>
        <p v-else class="text-xs text-slate-500 leading-6 mt-1">
          نامه، کار، جلسه و سفارش جدید، حتی وقتی برنامه بسته است، مثل پیام‌های دیگر روی گوشی یا سیستم نمایش داده می‌شود.
        </p>
      </div>
      <div class="flex items-center gap-2">
        <button v-if="state === 'off'" class="bg-panel text-white rounded-xl px-4 py-2 text-sm disabled:opacity-50" :disabled="busy" @click="accept">{{ busy ? "در حال فعال‌سازی…" : "فعال کن" }}</button>
        <button class="text-sm text-slate-500 px-3 py-2" @click="dismiss">{{ state === "install" ? "متوجه شدم" : "بعداً" }}</button>
      </div>
    </div>
  </div>
</template>
