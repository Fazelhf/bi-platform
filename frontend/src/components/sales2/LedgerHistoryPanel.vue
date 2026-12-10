<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { sales2Api, type LedgerChange } from "@/api/sales2";
import Skeleton from "@/components/Skeleton.vue";
import { apiError } from "@/components/crm/formError";
import { confirm, toast } from "@/composables/useUi";
import { faDigits, isoToJalali } from "@/utils/jalali";

/**
 * تاریخچه و بازگردانی — every key change to مطالبات (a book from آرپا,
 * finance's workbook, the ignore list, a deleted account, a note) with who
 * and when; for 72 hours each can be put back. An import waits for a later
 * one of the same kind to be undone first, so nothing is silently lost.
 */
const emit = defineEmits<{ (e: "close"): void; (e: "changed"): void }>();

const FA = new Intl.NumberFormat("fa-IR");
const data = ref<Awaited<ReturnType<typeof sales2Api.ledgerChanges>> | null>(null);
const error = ref("");
const busy = ref<number | null>(null);

const when = (iso: string) => {
  const d = new Date(iso);
  const j = isoToJalali(iso.slice(0, 10));
  const t = d.toLocaleTimeString("fa-IR", { hour: "2-digit", minute: "2-digit" });
  return j ? `${faDigits(`${j.jy}/${String(j.jm).padStart(2, "0")}/${String(j.jd).padStart(2, "0")}`)} · ${t}` : t;
};
const hoursLeft = (c: LedgerChange) => Math.max(0, Math.ceil((new Date(c.undo_until).getTime() - Date.now()) / 3_600_000));

const ICON: Record<LedgerChange["kind"], { icon: string; cls: string }> = {
  book_import: { icon: "⇪", cls: "bg-sky-50 text-sky-700" },
  collections: { icon: "▤", cls: "bg-violet-50 text-violet-700" },
  ignore: { icon: "⊘", cls: "bg-slate-100 text-slate-600" },
  restore: { icon: "↺", cls: "bg-emerald-50 text-emerald-700" },
  delete: { icon: "✕", cls: "bg-red-50 text-red-600" },
  edit: { icon: "✎", cls: "bg-amber-50 text-amber-700" },
  adjust: { icon: "±", cls: "bg-orange-50 text-orange-700" },
};

async function load() {
  try {
    data.value = await sales2Api.ledgerChanges();
  } catch (e) {
    error.value = apiError(e);
  }
}
onMounted(load);

const byId = computed(() => new Map((data.value?.changes ?? []).map((c) => [c.id, c])));

async function undo(c: LedgerChange) {
  const ok = await confirm({
    title: "بازگردانی",
    message: `«${c.kind_label}» — ${c.summary}\nبه حالت پیش از این تغییر برگردد؟`,
    okText: "بازگردانی",
    danger: c.kind === "book_import" || c.kind === "collections",
  });
  if (!ok) return;
  busy.value = c.id;
  try {
    const res = await sales2Api.ledgerUndo(c.id);
    toast.success(res.message);
    emit("changed");
    await load();
  } catch (e) {
    toast.error(apiError(e));
  } finally {
    busy.value = null;
  }
}
</script>

<template>
  <section class="bg-surface rounded-card shadow-soft p-4 space-y-3">
    <div class="flex items-center gap-2">
      <h3 class="font-bold text-ink text-sm">تاریخچه و بازگردانی</h3>
      <span class="text-xs text-slate-400">
        ورود فایل، کنار گذاشتن، حذف و ویرایش — هر کدام تا {{ FA.format(data?.window_hours ?? 72) }} ساعت برگشت‌پذیر است
      </span>
      <span class="flex-1" />
      <button class="text-slate-400 hover:text-ink text-sm" @click="emit('close')">✕</button>
    </div>
    <p v-if="data && !data.can_manage" class="bg-amber-50 text-amber-700 text-xs rounded-xl px-3 py-2">
      بازگردانی فقط برای کارشناسان مالی و مدیر سامانه است؛ شما فقط تاریخچه را می‌بینید.
    </p>
    <p v-if="error" class="bg-red-50 text-red-600 text-xs rounded-xl px-3 py-2">{{ error }}</p>
    <div v-if="!data && !error" class="space-y-2"><Skeleton v-for="i in 3" :key="i" class="h-12 rounded-xl" /></div>
    <p v-else-if="data && !data.changes.length" class="text-sm text-slate-400 py-4 text-center">هنوز تغییری ثبت نشده.</p>

    <ol v-else-if="data" class="space-y-2 max-h-[420px] overflow-y-auto">
      <li
        v-for="c in data.changes" :key="c.id"
        class="flex items-start gap-3 border border-slate-100 rounded-xl p-3"
        :class="c.undone_at ? 'opacity-60' : ''"
      >
        <span class="w-8 h-8 shrink-0 rounded-lg grid place-items-center text-sm" :class="ICON[c.kind].cls">{{ ICON[c.kind].icon }}</span>
        <div class="flex-1 min-w-0">
          <p class="text-sm text-ink">
            <span class="font-medium">{{ c.kind_label }}</span>
            <span v-if="c.book_label" class="text-xs text-slate-400"> · {{ c.book_label }}</span>
          </p>
          <p class="text-xs text-slate-600 mt-0.5 break-words">{{ c.summary }}</p>
          <p class="text-[11px] text-slate-400 mt-1">
            {{ c.user || "—" }} · {{ when(c.created_at) }}
            <template v-if="c.undone_at"> · برگردانده شد توسط {{ c.undone_by || "—" }} ({{ when(c.undone_at) }})</template>
          </p>
        </div>
        <div class="shrink-0 text-left">
          <template v-if="!c.undone_at && c.undoable">
            <button
              class="rounded-lg px-3 py-1.5 text-xs"
              :class="c.blocked_by ? 'bg-slate-100 text-slate-400 cursor-not-allowed' : 'bg-panel text-white'"
              :disabled="busy !== null || !!c.blocked_by"
              :title="c.blocked_by ? `اول «${byId.get(c.blocked_by)?.kind_label ?? ''}» بعدتر را برگردانید` : ''"
              @click="undo(c)"
            >{{ busy === c.id ? "…" : "بازگردانی" }}</button>
            <p class="text-[10px] text-slate-400 mt-1">{{ FA.format(hoursLeft(c)) }} ساعت مانده</p>
          </template>
          <span v-else-if="c.undone_at" class="text-[11px] text-emerald-600">↺ برگشته</span>
          <span v-else class="text-[11px] text-slate-400">مهلت گذشته</span>
        </div>
      </li>
    </ol>
  </section>
</template>
