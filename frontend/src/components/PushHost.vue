<script setup lang="ts">
/**
 * System notifications, app-wide: keeps this device registered, follows a
 * tapped notification to its page, and asks for the browser's permission.
 * It invites, never orders: someone who feels pushed presses Block, which is
 * far harder to undo than «بعداً». Put away, it returns when the app is next
 * opened.
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { useAuthStore } from "@/stores/auth";
import { usePush, watchPermission } from "@/composables/usePush";
import PushGuide from "@/components/PushGuide.vue";
import { beatNow } from "@/composables/usePulse";

const auth = useAuthStore();
const router = useRouter();
const route = useRoute();
const { state, check } = usePush();

const signedIn = computed(() => auth.isAuthenticated && !!auth.me);
watch(signedIn, (yes) => { if (yes) check(); }, { immediate: true });

const later = ref(false);
// Only once inside: never over a sign-in page, not even while it is leaving.
const offer = computed(() => signedIn.value && !!route.meta.requiresAuth && !later.value
  && (state.value === "ask" || state.value === "denied" || state.value === "install"));

// Allowed but not registered (no connection just then): again on coming back,
// and by itself after half a minute, then ever less often.
let wait = 30_000;
let timer = 0;
watch(state, (now) => {
  window.clearTimeout(timer);
  if (now === "on") wait = 30_000;
  if (now !== "failed") return;
  timer = window.setTimeout(retry, wait);
  wait = Math.min(wait * 2, 600_000);
});
function retry() {
  if (signedIn.value && state.value === "failed" && !document.hidden) check();
}

function onMessage(e: MessageEvent) {
  if (e.data?.type === "open-notification") router.push({ name: "notification", params: { id: e.data.id } });
  if (e.data?.type === "notification" && signedIn.value) beatNow();
}
let unwatch = () => {};
onMounted(async () => {
  navigator.serviceWorker?.addEventListener("message", onMessage);
  document.addEventListener("visibilitychange", retry);
  window.addEventListener("online", retry);
  unwatch = await watchPermission(() => { if (signedIn.value) check(); });
});
onBeforeUnmount(() => {
  window.clearTimeout(timer);
  navigator.serviceWorker?.removeEventListener("message", onMessage);
  document.removeEventListener("visibilitychange", retry);
  window.removeEventListener("online", retry);
  unwatch();
});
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
      <p class="text-sm font-semibold text-ink">از خبرهای مهم جا نمانید</p>
      <PushGuide class="text-xs text-slate-500" />
      <button class="text-sm text-slate-500 py-1" @click="later = true">{{ state === "ask" ? "بعداً" : "متوجه شدم" }}</button>
    </div>
  </div>
</template>
