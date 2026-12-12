<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { errorText, ordersApi, type Sheet } from "@/api/orders";
import { confirm, toast } from "@/composables/useUi";
import { jalaliLabel } from "@/utils/jalali";
import LineRow from "@/components/orders/LineRow.vue";
import LineDrawer from "@/components/orders/LineDrawer.vue";
import Skeleton from "@/components/Skeleton.vue";
import { fa, sheetLabel } from "@/components/orders/format";
import { useAuthStore } from "@/stores/auth";

/** برگه سفارش — the sheet as it was sent, each row with where it is now. */
const route = useRoute();
const auth = useAuthStore();
const router = useRouter();
const sheet = ref<Sheet | null>(null);
const loading = ref(true);
const error = ref("");
const busy = ref(false);
const openId = ref<number | null>(null);

async function load() {
  error.value = "";
  try {
    sheet.value = await ordersApi.sheet(String(route.params.id));
  } catch (e) {
    error.value = errorText(e);
  } finally {
    loading.value = false;
  }
}

const open = computed(() => sheet.value?.lines.find((l) => l.id === openId.value) ?? null);
const signable = computed(() => (sheet.value?.lines ?? []).filter((l) => l.my_role && l.stage !== "support"));
const unsent = computed(() => (sheet.value?.lines ?? []).filter((l) => l.stage === "draft" || l.stage === "revision").length);

async function signAll() {
  if (!(await confirm({ title: "تأیید یکجا", message: `${fa(signable.value.length)} ردیف به نام شما امضا می‌شود.`, okText: "تأیید همه" }))) return;
  busy.value = true;
  try {
    await ordersApi.decide(signable.value.map((l) => ({ line: l.id, action: "approve" as const })));
    toast.success("امضا شد");
    await load();
  } catch (e) {
    toast.error(errorText(e));
  } finally {
    busy.value = false;
  }
}

async function submit() {
  busy.value = true;
  try {
    sheet.value = await ordersApi.submit(sheet.value!.id);
    toast.success("برای تأیید فرستاده شد");
  } catch (e) {
    toast.error(errorText(e));
  } finally {
    busy.value = false;
  }
}

/**
 * Deleting a sent sheet — real or demo — is the system admin's alone.
 * An unsent draft is still its writer's to throw away.
 */
const canDelete = computed(() => {
  const s = sheet.value;
  if (!s) return false;
  if (auth.me?.is_superuser) return true;
  return !s.number && s.created_by.id === auth.me?.id;
});

async function remove() {
  const s = sheet.value!;
  const what = !s.number ? "این پیش‌نویس" : `${sheetLabel(s.number, s.is_demo)} با همه‌ی ردیف‌ها، دستورهای تولید، ارسال‌ها و اعلان‌هایش`;
  if (!(await confirm({ title: "حذف برگه", message: `${what} برای همیشه پاک می‌شود.`, danger: true, okText: "حذف" }))) return;
  try {
    await ordersApi.deleteSheet(s.id);
    toast.success("برگه حذف شد");
    router.replace({ name: "orders-home" });
  } catch (e) {
    toast.error(errorText(e));
  }
}

watch(() => route.params.id, () => { loading.value = true; load(); });
onMounted(load);
</script>

<template>
  <div class="space-y-3 max-w-6xl">
    <div v-if="loading" class="space-y-2"><Skeleton v-for="i in 3" :key="i" class="h-16 rounded-card" /></div>
    <p v-else-if="error" class="bg-red-50 text-red-600 text-sm rounded-xl px-3 py-2">{{ error }}</p>

    <template v-else-if="sheet">
      <div class="bg-surface rounded-card shadow-soft px-4 py-3 flex flex-wrap items-center gap-x-5 gap-y-2">
        <button class="text-sm text-slate-500 hover:text-ink" @click="router.back()">بازگشت</button>
        <div>
          <p class="font-bold" :class="sheet.is_demo ? 'text-violet-700' : 'text-ink'">
            {{ sheetLabel(sheet.number, sheet.is_demo) }}
            <span v-if="sheet.number" class="text-xs text-slate-400 font-normal mr-1">{{ sheet.number }}</span>
          </p>
          <p class="text-xs text-slate-400">
            {{ sheet.channel_label }} · {{ sheet.created_by.name }}
            <template v-if="sheet.submitted_at"> · {{ jalaliLabel(sheet.submitted_at) }}</template>
            <template v-if="sheet.sales_manager"> · مدیر فروش: {{ sheet.sales_manager.name }}</template>
          </p>
        </div>
        <p class="text-sm text-slate-500">{{ fa(sheet.line_count) }} ردیف · {{ fa(sheet.rolls) }} رول</p>
        <span class="flex-1" />
        <button v-if="signable.length > 1" class="bg-emerald-600 text-white rounded-xl px-4 py-2 text-sm" :disabled="busy" @click="signAll">
          تأیید همه ({{ fa(signable.length) }})
        </button>
        <template v-if="sheet.editable">
          <button class="bg-slate-100 text-ink rounded-xl px-3 py-2 text-sm" @click="router.push({ name: 'orders-edit', params: { id: sheet.id } })">ویرایش</button>
          <button v-if="unsent" class="bg-panel text-white rounded-xl px-4 py-2 text-sm" :disabled="busy" @click="submit">ارسال برای تأیید</button>
        </template>
        <button v-if="canDelete" class="text-sm text-red-500" @click="remove">{{ sheet.number ? "حذف برگه" : "حذف پیش‌نویس" }}</button>
        <button v-if="sheet.number" class="bg-slate-100 text-ink rounded-xl px-3 py-2 text-sm" @click="router.push({ name: 'orders-print', params: { id: sheet.id } })">نسخه چاپی</button>
      </div>
      <p v-if="sheet.note" class="text-sm text-slate-500 px-1">{{ sheet.note }}</p>

      <div class="bg-surface rounded-card shadow-soft overflow-hidden">
        <div class="hidden lg:grid grid-cols-[36px_minmax(0,1.6fr)_80px_minmax(0,1.2fr)_150px_minmax(0,1.3fr)] gap-3 px-4 py-2 text-xs text-slate-400 bg-slate-50">
          <span>ردیف</span><span>کالا</span><span>تعداد</span><span>خریدار</span><span>مسیر</span><span>وضعیت</span>
        </div>
        <LineRow v-for="l in sheet.lines" :key="l.id" :line="l" :selected="openId === l.id" @open="openId = l.id" />
      </div>
      <p class="text-xs text-slate-400 px-1">برای امضا، زمان ارسال و تاریخچه‌ی هر ردیف روی آن بزنید.</p>
    </template>

    <LineDrawer v-if="open" :line="open" @close="openId = null" @changed="load" />
  </div>
</template>
