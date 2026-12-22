<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import api from "@/api/client";
import { toast } from "@/composables/useUi";
import { useAuthStore } from "@/stores/auth";
import SignatureField from "@/components/signature/SignatureField.vue";
import AccessPanel, { type ModuleDef, type Patch, type ScopeField, type Target } from "@/components/admin/AccessPanel.vue";

/**
 * «دسترسی‌ها» — who opens which section, and whose figures they see in it.
 *
 * Two layers: a **role** (access level within a department, «کارشناس ·
 * فروش همکار») sets it for all of them at once, and a **person** can still
 * be set apart — the person's own setting wins. Without either, the built-in
 * rule of their role and department holds («پیش‌فرض»). The server enforces it
 * all (apps.accounts.modules). Opening is for reading: entering data and
 * approving keep their own rules.
 */
type Scopes = Record<ScopeField, string>;
interface Person {
  id: number; name: string; username: string; role: string; department: string; job_title: string;
  defaults: Record<string, boolean>; overrides: Record<string, boolean>; scopes: Scopes; scope_defaults: Scopes;
  signature_image?: string; signature_active?: boolean;
}
interface RoleGroup {
  role: string; department: string; members: string[];
  rule: Record<string, boolean | "mixed">; settings: Record<string, boolean>; scopes: Scopes; scope_defaults: Scopes;
}

const auth = useAuthStore();
const view = ref<"people" | "roles">("people");
const modules = ref<ModuleDef[]>([]);
const people = ref<Person[]>([]);
const roles = ref<RoleGroup[]>([]);
const loading = ref(true);
const saving = ref(false);
const error = ref("");
const search = ref("");
const selectedId = ref<number | null>(null);
const roleKey = ref("");

const DEPT: Record<string, string> = {
  "": "بدون بخش", production: "تولید", support: "پشتیبانی", sales_org: "فروش بانکی", sales_team: "فروش همکار",
  sales_b2b: "فروش B2B", finance: "مالی", commercial: "بازرگانی",
};
const ROLE: Record<string, string> = {
  admin: "مدیر سامانه", executive: "مدیرعامل", manager: "مدیر بخش", operator: "کارشناس", viewer: "بیننده",
};
const keyOf = (r: RoleGroup) => `${r.role}|${r.department}`;
const roleLabel = (r: RoleGroup) => `${ROLE[r.role] ?? r.role} · ${DEPT[r.department] ?? r.department}`;

onMounted(async () => {
  try {
    const { data } = await api.get("/auth/modules/");
    modules.value = data.modules;
    people.value = data.users;
    roles.value = data.roles ?? [];
    selectedId.value = data.users[0]?.id ?? null;
    roleKey.value = roles.value[0] ? keyOf(roles.value[0]) : "";
  } catch (e: any) {
    error.value = e?.response?.data?.detail || "فهرست دسترسی‌ها خوانده نشد.";
  } finally {
    loading.value = false;
  }
});

const filtered = computed(() => {
  const q = search.value.trim();
  const groups = new Map<string, Person[]>();
  for (const p of people.value) {
    if (q && ![p.name, p.username, p.job_title, DEPT[p.department]].some((v) => v?.includes(q))) continue;
    const k = DEPT[p.department] ?? p.department;
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k)!.push(p);
  }
  return [...groups.entries()];
});

const person = computed(() => people.value.find((p) => p.id === selectedId.value) ?? null);
const group = computed(() => roles.value.find((r) => keyOf(r) === roleKey.value) ?? null);

const personTarget = computed<Target | null>(() => person.value && {
  department: person.value.department, settings: person.value.overrides, defaults: person.value.defaults,
  scopes: person.value.scopes, scope_defaults: person.value.scope_defaults,
});
const roleTarget = computed<Target | null>(() => group.value && {
  department: group.value.department, settings: group.value.settings, defaults: group.value.rule,
  scopes: group.value.scopes, scope_defaults: group.value.scope_defaults,
});

const changes = (settings: Record<string, boolean>, scopes: Scopes) =>
  Object.keys(settings).length + Object.values(scopes).filter(Boolean).length;
/** Every setting dropped, as one request. */
const cleared = (settings: Record<string, boolean>): Patch => ({
  sales_scope: "", sales2_scope: "", orders_scope: "", ...Object.fromEntries(Object.keys(settings).map((k) => [k, null])),
});

async function send(work: () => Promise<void>) {
  saving.value = true;
  try {
    await work();
  } catch (e: any) {
    const d = e?.response?.data;
    toast.error(d?.detail || (Array.isArray(d) ? d[0] : "") || "ذخیره نشد.");
  } finally {
    saving.value = false;
  }
}

const savePerson = (p: Person, patch: Patch) => send(async () => {
  const { data } = await api.put(`/auth/modules/${p.id}/`, patch);
  Object.assign(p, data);
});

const saveRole = (r: RoleGroup, patch: Patch) => send(async () => {
  const scopes = Object.fromEntries(Object.entries(patch).filter(([k]) => k.endsWith("_scope")));
  const settings = Object.fromEntries(Object.entries(patch).filter(([k]) => !k.endsWith("_scope")));
  const { data } = await api.put("/auth/modules/role/", { role: r.role, department: r.department, ...scopes, settings });
  roles.value = data.roles;
  // What its members get without a setting of their own moved with it.
  for (const u of data.users as Person[]) {
    const p = people.value.find((x) => x.id === u.id);
    if (p) Object.assign(p, u);
  }
});
</script>

<template>
  <div class="space-y-3">
    <div class="flex flex-wrap items-center gap-3">
      <div class="flex gap-1 bg-surface rounded-xl shadow-soft p-1 w-fit text-sm">
        <button class="px-4 py-1.5 rounded-lg transition"
                :class="view === 'people' ? 'bg-panel text-white' : 'text-slate-600 hover:bg-slate-50'"
                @click="view = 'people'">هر نفر</button>
        <button class="px-4 py-1.5 rounded-lg transition"
                :class="view === 'roles' ? 'bg-panel text-white' : 'text-slate-600 hover:bg-slate-50'"
                @click="view = 'roles'">هر نقش</button>
      </div>
      <p class="text-xs text-slate-500">
        {{ view === "people" ? "تنظیم هر نفر بر تنظیم نقشش مقدم است." : "برای همه‌ی افراد نقش، جز کسی که تنظیم جدا دارد." }}
        اینجا فقط «دیدن» تعیین می‌شود؛ ثبت و تأیید با خود همان بخش است.
      </p>
    </div>

    <p v-if="error" class="text-sm text-red-500">{{ error }}</p>
    <div v-else-if="loading" class="h-64 bg-slate-100 rounded-card animate-pulse"></div>

    <div v-else class="grid md:grid-cols-[260px_1fr] gap-3 items-start">
      <aside class="bg-surface rounded-card shadow-soft p-3 max-h-64 md:max-h-[75vh] overflow-auto md:sticky md:top-4">
        <template v-if="view === 'people'">
          <input v-model="search" placeholder="جستجوی نام یا بخش…" aria-label="جستجوی نام یا بخش"
                 class="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm mb-2" />
          <div v-for="[dept, list] in filtered" :key="dept" class="mb-2">
            <p class="text-[11px] text-slate-500 px-2 py-1">{{ dept }}</p>
            <button v-for="p in list" :key="p.id"
                    class="w-full text-right rounded-xl px-3 py-2 text-sm flex items-center gap-2 transition"
                    :class="p.id === selectedId ? 'bg-panel text-white' : 'hover:bg-slate-50 text-slate-700'"
                    @click="selectedId = p.id">
              <span class="flex-1 truncate">{{ p.name }}</span>
              <span v-if="changes(p.overrides, p.scopes)" class="w-2 h-2 rounded-full bg-amber-400" title="تنظیم جدا دارد"></span>
            </button>
          </div>
          <p v-if="!filtered.length" class="text-xs text-slate-500 p-2">کسی پیدا نشد.</p>
        </template>
        <template v-else>
          <button v-for="r in roles" :key="keyOf(r)"
                  class="w-full text-right rounded-xl px-3 py-2 text-sm flex items-center gap-2 transition"
                  :class="keyOf(r) === roleKey ? 'bg-panel text-white' : 'hover:bg-slate-50 text-slate-700'"
                  @click="roleKey = keyOf(r)">
            <span class="flex-1 truncate">{{ roleLabel(r) }}</span>
            <span class="text-[11px] opacity-70">{{ r.members.length.toLocaleString("fa-IR") }} نفر</span>
            <span v-if="changes(r.settings, r.scopes)" class="w-2 h-2 rounded-full bg-amber-400" title="تنظیم جدا دارد"></span>
          </button>
          <p v-if="!roles.length" class="text-xs text-slate-500 p-2">نقشی نیست.</p>
        </template>
      </aside>

      <section v-if="view === 'people' && person && personTarget" class="bg-surface rounded-card shadow-soft p-4">
        <header class="flex flex-wrap items-start justify-between gap-2 mb-4">
          <div>
            <h2 class="font-bold text-lg text-ink">{{ person.name }}</h2>
            <p class="text-xs text-slate-500 mt-0.5">
              {{ person.job_title || ROLE[person.role] || person.role }} · {{ DEPT[person.department] }}
            </p>
          </div>
          <button v-if="changes(person.overrides, person.scopes)" class="text-xs text-brand-600 hover:underline"
                  @click="savePerson(person, cleared(person.overrides))">برگرداندن همه به پیش‌فرض</button>
        </header>
        <AccessPanel :target="personTarget" :modules="modules" :saving="saving" :is-role="false"
                     @save="(patch) => person && savePerson(person, patch)" />
        <div v-if="auth.me?.is_superuser" class="mt-4 pt-2 border-t border-slate-100">
          <SignatureField :key="person.id" :user-id="person.id" :image="person.signature_image" :active="person.signature_active"
                          @saved="(img, on) => person && Object.assign(person, { signature_image: img, signature_active: on })" />
        </div>
      </section>

      <section v-else-if="view === 'roles' && group && roleTarget" class="bg-surface rounded-card shadow-soft p-4">
        <header class="flex flex-wrap items-start justify-between gap-2 mb-4">
          <div>
            <h2 class="font-bold text-lg text-ink">{{ roleLabel(group) }}</h2>
            <p class="text-xs text-slate-500 mt-0.5 leading-6">{{ group.members.join("، ") }}</p>
          </div>
          <button v-if="changes(group.settings, group.scopes)" class="text-xs text-brand-600 hover:underline"
                  @click="saveRole(group, cleared(group.settings))">برگرداندن همه به پیش‌فرض</button>
        </header>
        <AccessPanel :target="roleTarget" :modules="modules" :saving="saving" is-role
                     @save="(patch) => group && saveRole(group, patch)" />
      </section>

      <section v-else class="bg-surface rounded-card shadow-soft p-6 text-sm text-slate-500">کسی برای تنظیم نیست.</section>
    </div>
  </div>
</template>
