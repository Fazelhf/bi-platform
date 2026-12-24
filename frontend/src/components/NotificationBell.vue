<script setup lang="ts">
import { computed, ref } from "vue";
import { pulse, usePulse } from "@/composables/usePulse";
import { useRouter } from "vue-router";
import { notificationsApi } from "@/api/platform";
import { confirm, toast } from "@/composables/useUi";
import { mobile, usePush, windows } from "@/composables/usePush";
import PushGuide from "@/components/PushGuide.vue";
import { useClickOutside } from "@/composables/useClickOutside";
import type { AppNotification } from "@/types";

const router = useRouter();

const root = ref<HTMLElement | null>(null);
const open = ref(false);
useClickOutside(root, () => (open.value = false));
const unread = pulse.notifications;
const items = ref<AppNotification[]>([]);

const VERB_ICON: Record<string, string> = {
  submitted: "📥",
  approved: "✅",
  rejected: "❌",
  revision: "✏️",
  // اتوماسیون اداری (apps/office/notify.py)
  letter: "✉️",
  refer: "↪️",
  paraph: "✍️",
  letter_note: "🔒",
  task: "📋",
  calendar: "📅",
  task_done: "✅",
  task_comment: "💬",
};

async function refreshCount() {
  try {
    unread.value = await notificationsApi.unreadCount();
  } catch {
    /* token may be refreshing; next poll will catch up */
  }
}

async function toggle() {
  open.value = !open.value;
  if (open.value) {
    items.value = await notificationsApi.list();
  }
}

async function markAll() {
  await notificationsApi.markAllRead();
  unread.value = 0;
  items.value = items.value.map((n) => ({ ...n, is_read: true }));
}

const hasRead = computed(() => items.value.some((n) => n.is_read));

/**
 * Which notifications are showing their full text.
 *
 * An announcement has no page to open, so clicking it used to do nothing at
 * all — and a row that visibly ignores a click reads as broken. Those rows now
 * unfold instead, which is the only thing left to give: the message itself,
 * untruncated.
 */
const expanded = ref<Set<number>>(new Set());

function isExpanded(n: AppNotification): boolean {
  return expanded.value.has(n.id);
}

/** Reading it is what marks it read — locally too, so the badge drops at once. */
async function markOneRead(n: AppNotification) {
  if (n.is_read) return;
  n.is_read = true;
  unread.value = Math.max(0, unread.value - 1);
  try {
    await notificationsApi.markRead(n.id);
  } catch {
    await refreshCount();
  }
}

/**
 * Open a notification. The destination comes from the server, which knows the
 * reader's role — see `apps/core/notification_links.py`.
 */
async function openNotification(n: AppNotification) {
  await markOneRead(n);
  if (!n.link) {
    const next = new Set(expanded.value);
    next.has(n.id) ? next.delete(n.id) : next.add(n.id);
    expanded.value = next;
    return;
  }
  open.value = false;
  router.push({ name: n.link.name, params: n.link.params ?? {}, query: n.link.query ?? {} });
}

/** Remove one notification. Optimistic — the list is cheap to re-fetch. */
async function remove(n: AppNotification) {
  items.value = items.value.filter((i) => i.id !== n.id);
  if (!n.is_read) unread.value = Math.max(0, unread.value - 1);
  try {
    await notificationsApi.remove(n.id);
  } catch {
    toast.error("حذف نشد.");
    items.value = await notificationsApi.list();
    await refreshCount();
  }
}

async function clearRead() {
  const n = await notificationsApi.clearRead();
  items.value = items.value.filter((i) => !i.is_read);
  toast.success(n ? `${n} اعلان خوانده‌شده پاک شد.` : "اعلان خوانده‌شده‌ای نبود.");
}

async function clearAll() {
  const ok = await confirm({
    title: "پاک‌کردن همه اعلان‌ها",
    message: "همه‌ی اعلان‌ها — از جمله خوانده‌نشده‌ها — حذف می‌شوند. مطمئنید؟",
    danger: true,
  });
  if (!ok) return;
  await notificationsApi.clearAll();
  items.value = [];
  unread.value = 0;
  toast.success("همه اعلان‌ها پاک شد.");
}

function since(iso: string): string {
  const mins = Math.max(1, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
  if (mins < 60) return `${mins} دقیقه پیش`;
  const hours = Math.round(mins / 60);
  if (hours < 24) return `${hours} ساعت پیش`;
  return `${Math.round(hours / 24)} روز پیش`;
}

usePulse();

// ---- on this device: the phone's or the desktop's own notifications
const { state: push, busy: pushBusy, test } = usePush();
const pushResult = ref<{ ok: boolean; detail: string } | null>(null);
// Past the browser, only the system itself can hide one — and it tells nobody.
const HIDDEN_BY_SYSTEM = windows
  ? "اگر گوشه‌ی صفحه چیزی ندیدید، ویندوز آن را پنهان کرده: کلید Win+N را بزنید و زنگوله‌ی «مزاحم نشوید» (Do not disturb) را خاموش کنید."
  : mobile
    ? "اگر ندیدید، حالت «مزاحم نشوید» گوشی را خاموش کنید و در تنظیمات گوشی، اعلان‌های این برنامه (یا Chrome) را روشن کنید."
    : "اگر ندیدید، حالت «مزاحم نشوید» (Focus) سیستم را خاموش کنید و در تنظیمات سیستم، اعلان‌های Chrome را روشن کنید.";
async function testPush() {
  pushResult.value = null;
  try {
    pushResult.value = await test();
  } catch {
    pushResult.value = { ok: false, detail: "ارسال آزمایشی انجام نشد؛ اینترنت را بررسی کنید و دوباره بزنید." };
  }
}
</script>

<template>
  <div ref="root" class="relative" data-tour="bell">
    <button
      class="relative p-2 rounded-full hover:bg-slate-100 text-slate-600 transition-colors"
      title="اعلان‌ها"
      @click="toggle"
    >
      <svg
        xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none"
        stroke="currentColor" stroke-width="1.8" stroke-linecap="round"
        stroke-linejoin="round" class="w-5 h-5"
      >
        <path d="M18 8A6 6 0 1 0 6 8c0 7-3 9-3 9h18s-3-2-3-9" />
        <path d="M13.73 21a2 2 0 0 1-3.46 0" />
      </svg>
      <span
        v-if="unread > 0"
        class="absolute -top-0.5 -left-0.5 min-w-[18px] h-[18px] px-1 rounded-full bg-red-500 text-white text-[11px] leading-[18px] text-center font-bold ltr-nums"
      >{{ unread > 99 ? "۹۹+" : unread }}</span>
    </button>

    <div
      v-if="open"
      class="absolute left-0 mt-2 w-96 max-h-[28rem] overflow-auto bg-surface rounded-card shadow-pop z-50 animate-pop"
    >
      <div class="flex items-center justify-between gap-2 px-4 py-2 border-b border-slate-100">
        <span class="text-sm font-semibold text-ink">اعلان‌ها</span>
        <div class="flex items-center gap-2 text-xs">
          <button v-if="unread" class="text-brand-600 hover:underline" @click="markAll">
            همه خوانده شد
          </button>
          <button v-if="hasRead" class="text-slate-500 hover:underline" @click="clearRead">
            پاک‌کردن خوانده‌شده‌ها
          </button>
          <button v-if="items.length" class="text-red-500 hover:underline" @click="clearAll">
            پاک‌کردن همه
          </button>
        </div>
      </div>
      <div v-if="push !== 'checking'" class="px-4 py-2 border-b border-slate-100 text-xs text-slate-500">
        <div v-if="push === 'on'" class="flex items-center gap-3">
          <span class="flex-1">اعلان‌ها روی این دستگاه فعال است.</span>
          <button class="text-brand-600 hover:underline disabled:opacity-50" :disabled="pushBusy" @click="testPush">{{ pushBusy ? "در حال بررسی…" : "ارسال آزمایشی" }}</button>
        </div>
        <PushGuide v-else />
        <div v-if="push === 'on' && pushResult" class="mt-2 leading-6" role="status">
          <p :class="pushResult.ok ? 'text-emerald-600' : 'text-red-500'">{{ pushResult.detail }}</p>
          <p v-if="pushResult.ok">{{ HIDDEN_BY_SYSTEM }}</p>
        </div>
      </div>
      <div v-if="!items.length" class="p-6 text-center text-sm text-slate-400">
        اعلانی ندارید.
      </div>
      <div
        v-for="n in items"
        :key="n.id"
        class="group flex gap-2 px-4 py-3 border-b border-slate-50 text-sm cursor-pointer hover:bg-slate-50 transition-colors"
        :class="n.is_read ? 'bg-surface' : 'bg-brand-50/50'"
        role="button"
        tabindex="0"
        @click="openNotification(n)"
        @keyup.enter="openNotification(n)"
      >
        <span>{{ VERB_ICON[n.verb] ?? "🔹" }}</span>
        <div class="flex-1 min-w-0">
          <p class="text-slate-700 leading-6" :class="isExpanded(n) ? '' : 'line-clamp-2'">
            {{ n.message }}
          </p>
          <p class="text-xs text-slate-400 mt-1">
            {{ n.actor_name }} · {{ since(n.created_at) }}
            <span v-if="n.link" class="text-brand-600">· بازکردن ←</span>
          </p>
        </div>
        <button
          class="shrink-0 self-start w-6 h-6 rounded-full text-slate-300 hover:text-red-500 hover:bg-red-50 transition-colors leading-none"
          title="حذف این اعلان"
          @click.stop="remove(n)"
        >✕</button>
      </div>
    </div>
  </div>
</template>
