<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { sales2Api } from "@/api/sales2";
import { useRoute, useRouter } from "vue-router";
import AdminFormulasView from "@/views/admin/AdminFormulasView.vue";
import AdminAppearanceView from "@/views/admin/AdminAppearanceView.vue";
import AdminPeriodsView from "@/views/admin/AdminPeriodsView.vue";
import AdminBoardsView from "@/views/admin/AdminBoardsView.vue";
import AdminAccessView from "@/views/admin/AdminAccessView.vue";
import { useAuthStore } from "@/stores/auth";

const route = useRoute();
const router = useRouter();
const auth = useAuthStore();

// User management, base data and the audit trail moved to the Admin Panel
// (/admin) — they are system administration, not the CEO's business controls.
// What stays here is what the CEO genuinely owns: the reporting calendar,
// the KPI formulas behind the numbers, and how the platform looks.
// «داشبوردها» sits here rather than on the boards themselves: composing what
// a section reports is something only the CEO does, and a control only one
// person may use does not belong on a page the whole company opens.
// «دسترسی‌ها»: who opens which sidebar module. The system administrator
// sets it too, and sees only that tab — the rest are the CEO's controls.
const ALL_TABS = [
  { key: "access", label: "دسترسی‌ها", comp: AdminAccessView },
  { key: "appearance", label: "طرح گرافیکی", comp: AdminAppearanceView },
  { key: "boards", label: "داشبوردها", comp: AdminBoardsView },
  { key: "periods", label: "دوره‌ها", comp: AdminPeriodsView },
  { key: "formulas", label: "فرمول‌ها", comp: AdminFormulasView },
];
const tabs = computed(() => ALL_TABS.filter((t) =>
  t.key === "access" ? !!auth.me?.can_manage_modules : auth.isExecutive));

const active = computed(() => (route.query.tab as string) || tabs.value[0]?.key || "appearance");
const activeComp = computed(() => tabs.value.find((t) => t.key === active.value)?.comp ?? tabs.value[0]?.comp);

// Housekeeping that is the managers' to fix, not the dashboard's to show:
// debtors in مطالبات not linked to a CRM customer.
const unlinked = ref<{ count: number; rial: string } | null>(null);
onMounted(async () => {
  if (!auth.isSystemAdmin) return;  // linking is the system admin's job
  try {
    unlinked.value = (await sales2Api.summary()).receivable_unlinked ?? null;
  } catch { /* no فروش ۲ access: nothing to show */ }
});
const billions = (v: string) => (Number(v) / 1e9).toLocaleString("fa-IR", { maximumFractionDigits: 1 });

function select(key: string) {
  router.replace({ name: "settings", query: { tab: key } });
}
</script>

<template>
  <div class="space-y-4">
    <h1 class="text-xl font-bold text-ink">تنظیمات سایت</h1>

    <router-link v-if="unlinked?.count" :to="{ name: 'finance-receivables', query: { list: 'unlinked' } }"
                 class="flex flex-wrap items-center gap-2 rounded-2xl bg-amber-50 border border-amber-200 px-4 py-3 text-sm text-amber-800 hover:bg-amber-100">
      <span>⚠</span>
      <span>
        {{ unlinked.count.toLocaleString("fa-IR") }} بدهکار مطالبات ({{ billions(unlinked.rial) }} میلیارد ریال) به مشتری CRM وصل نیست؛
        در داشبورد و پرونده‌ی مشتری دیده نمی‌شوند.
      </span>
      <span class="font-medium underline">وصل کردن ←</span>
    </router-link>

    <!-- Sub-tabs. Scrolls horizontally on narrow screens instead of wrapping. -->
    <div class="flex gap-1 bg-surface rounded-2xl shadow-soft p-1.5 max-w-full overflow-x-auto md:w-fit">
      <button
        v-for="t in tabs"
        :key="t.key"
        class="px-4 py-2 rounded-xl text-sm transition whitespace-nowrap shrink-0"
        :class="active === t.key ? 'bg-panel text-white' : 'text-slate-500 hover:bg-slate-100'"
        @click="select(t.key)"
      >{{ t.label }}</button>
    </div>

    <component :is="activeComp" />

    <p v-if="auth.isAdminPanelUser" class="text-xs text-slate-400">
      مدیریت کاربران، داده‌های پایه و تاریخچه رخدادها به
      <RouterLink :to="{ name: 'admin-dashboard' }" class="text-brand-600 hover:underline">پنل مدیریت</RouterLink>
      منتقل شده است.
    </p>
  </div>
</template>
