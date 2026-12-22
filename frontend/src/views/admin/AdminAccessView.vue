<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import api from "@/api/client";
import { toast } from "@/composables/useUi";
import { useAuthStore } from "@/stores/auth";
import SignatureField from "@/components/signature/SignatureField.vue";

/**
 * «دسترسی‌ها» — who opens which module.
 *
 * Every sidebar entry is a module. Without a setting a person sees what
 * their role and department always gave them («طبق نقش»); a switch here
 * opens or closes one module for one person, and the server enforces it
 * (apps.accounts.modules). Opening is for reading: entering data and
 * approving keep their own rules.
 *
 * Two layers: a **role** (access level within a department, «کارشناس ·
 * فروش همکار») sets it for all of them at once, and a **person** can still
 * be set apart — the person's own switch wins.
 */
interface ModuleDef { key: string; label: string; group: string; grantable: boolean; hint: string }
interface Person {
  id: number; name: string; username: string; role: string; department: string; job_title: string;
  defaults: Record<string, boolean>; overrides: Record<string, boolean>;
  sales_scope: string; sales_scope_default: string;
  signature_image?: string; signature_active?: boolean;
}

interface RoleGroup {
  role: string; department: string; members: string[];
  rule: Record<string, boolean | "mixed">; settings: Record<string, boolean>;
  sales_scope: string; sales_scope_rule: string;
}

const SALES_SCOPES = [
  { value: "", label: "پیش‌فرض" },
  { value: "own", label: "فقط خودش" },
  { value: "channel", label: "کانال فروش خودش" },
  { value: "all", label: "کل بخش فروش" },
] as const;
const SCOPE_LABEL: Record<string, string> = {
  own: "فقط خودش", channel: "کانال فروش خودش", all: "کل بخش فروش", mixed: "ترکیبی",
  // Outside sales nobody is limited by this; each section has its own rule.
  "": "قاعده‌ی خود هر بخش",
};

const auth = useAuthStore();
const view = ref<"people" | "roles">("people");
const roles = ref<RoleGroup[]>([]);
const roleKey = ref("");
const keyOf = (r: RoleGroup) => `${r.role}|${r.department}`;
const group = computed(() => roles.value.find((r) => keyOf(r) === roleKey.value) ?? null);

const modules = ref<ModuleDef[]>([]);
const people = ref<Person[]>([]);
const loading = ref(true);
const error = ref("");
const search = ref("");
const selectedId = ref<number | null>(null);
const saving = ref<string | null>(null);

const DEPT: Record<string, string> = {
  "": "بدون بخش", production: "تولید", support: "پشتیبانی", sales_org: "فروش بانکی", sales_team: "فروش همکار",
  sales_b2b: "فروش B2B", finance: "مالی", commercial: "بازرگانی",
};
const ROLE: Record<string, string> = {
  admin: "مدیر سامانه", executive: "مدیرعامل", manager: "مدیر بخش", operator: "کارشناس", viewer: "بیننده",
};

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
  const list = q
    ? people.value.filter((p) => [p.name, p.username, p.job_title, DEPT[p.department]].some((v) => v?.includes(q)))
    : people.value;
  const groups = new Map<string, Person[]>();
  for (const p of list) {
    const k = DEPT[p.department] ?? p.department;
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k)!.push(p);
  }
  return [...groups.entries()];
});

const person = computed(() => people.value.find((p) => p.id === selectedId.value) ?? null);

const grouped = computed(() => {
  const g = new Map<string, ModuleDef[]>();
  for (const m of modules.value) {
    if (!g.has(m.group)) g.set(m.group, []);
    g.get(m.group)!.push(m);
  }
  return [...g.entries()];
});

function isOpen(p: Person, key: string): boolean {
  return key in p.overrides ? p.overrides[key] : p.defaults[key];
}
function changedCount(p: Person): number {
  return Object.keys(p.overrides).length;
}
function openCount(p: Person): number {
  return modules.value.filter((m) => isOpen(p, m.key)).length;
}

async function setModule(p: Person, m: ModuleDef, value: boolean | null) {
  if (value === true && !m.grantable && !p.defaults[m.key]) {
    toast.info(m.hint || "این بخش را فقط می‌شود بست.");
    return;
  }
  saving.value = m.key;
  try {
    const { data } = await api.put(`/auth/modules/${p.id}/`, { [m.key]: value });
    Object.assign(p, data);
  } catch (e: any) {
    toast.error(e?.response?.data?.detail || "ذخیره نشد.");
  } finally {
    saving.value = null;
  }
}

// ---- by role ----
function roleOpen(r: RoleGroup, key: string): boolean | "mixed" {
  return key in r.settings ? r.settings[key] : r.rule[key];
}
function roleLabel(r: RoleGroup) {
  return `${ROLE[r.role] ?? r.role} · ${DEPT[r.department] ?? r.department}`;
}
async function setRole(r: RoleGroup, m: ModuleDef, value: boolean | null) {
  if (value === true && !m.grantable && r.rule[m.key] !== true) {
    toast.info(m.hint || "این بخش را فقط می‌شود بست.");
    return;
  }
  saving.value = m.key;
  try {
    const { data } = await api.put("/auth/modules/role/", {
      role: r.role, department: r.department, settings: { [m.key]: value },
    });
    roles.value = data.roles;
    // Its members' «طبق نقش» moved with it.
    for (const u of data.users as Person[]) {
      const p = people.value.find((x) => x.id === u.id);
      if (p) Object.assign(p, u);
    }
  } catch (e: any) {
    toast.error(e?.response?.data?.detail || "ذخیره نشد.");
  } finally {
    saving.value = null;
  }
}
async function setRoleSalesScope(r: RoleGroup, scope: string) {
  saving.value = "sales_scope";
  try {
    const { data } = await api.put("/auth/modules/role/", {
      role: r.role, department: r.department, sales_scope: scope,
    });
    roles.value = data.roles;
    for (const u of data.users as Person[]) {
      const p = people.value.find((x) => x.id === u.id);
      if (p) Object.assign(p, u);
    }
  } catch (e: any) {
    toast.error(e?.response?.data?.detail || "ذخیره نشد.");
  } finally {
    saving.value = null;
  }
}

async function setSalesScope(p: Person, scope: string) {
  saving.value = "sales_scope";
  try {
    const { data } = await api.put(`/auth/modules/${p.id}/`, { sales_scope: scope });
    Object.assign(p, data);
  } catch (e: any) {
    toast.error(e?.response?.data?.detail || "ذخیره نشد.");
  } finally {
    saving.value = null;
  }
}

async function resetRole(r: RoleGroup) {
  const settings = Object.fromEntries(Object.keys(r.settings).map((k) => [k, null]));
  if (!Object.keys(settings).length && !r.sales_scope) return;
  const { data } = await api.put("/auth/modules/role/", {
    role: r.role, department: r.department, settings, ...(r.sales_scope ? { sales_scope: "" } : {}),
  });
  roles.value = data.roles;
  for (const u of data.users as Person[]) {
    const p = people.value.find((x) => x.id === u.id);
    if (p) Object.assign(p, u);
  }
}

async function resetAll(p: Person) {
  const body: Record<string, any> = Object.fromEntries(Object.keys(p.overrides).map((k) => [k, null]));
  if (p.sales_scope) body.sales_scope = "";
  if (!Object.keys(body).length) return;
  const { data } = await api.put(`/auth/modules/${p.id}/`, body);
  Object.assign(p, data);
}
</script>

<template>
  <div class="space-y-3">
    <div class="bg-surface rounded-card shadow-soft p-4 text-sm text-slate-600 leading-7">
      هر بخش منوی کناری یک <b>ماژول</b> است. هر کس به‌طور پیش‌فرض همان بخش‌هایی را می‌بیند که نقش و واحدش می‌گوید
      (<span class="text-slate-400">طبق نقش</span>). اینجا می‌توانید برای هر نفر یک ماژول را <b>باز</b> یا <b>بسته</b> کنید.
      باز کردن یعنی <b>دیدن و خواندن</b>؛ ورود داده و تأیید همچنان با خود همان بخش است.
      <br />
      <b>بر اساس نقش</b> برای همه‌ی کسانی است که یک سطح دسترسی در یک بخش دارند (مثلاً همه‌ی کارشناسان فروش همکار)؛
      تنظیم <b>هر نفر</b> بر تنظیم نقشش مقدم است.
    </div>

    <div class="flex gap-1 bg-surface rounded-xl shadow-soft p-1 w-fit text-sm">
      <button class="px-4 py-1.5 rounded-lg transition"
              :class="view === 'people' ? 'bg-panel text-white' : 'text-slate-600 hover:bg-slate-50'"
              @click="view = 'people'">بر اساس نفر</button>
      <button class="px-4 py-1.5 rounded-lg transition"
              :class="view === 'roles' ? 'bg-panel text-white' : 'text-slate-600 hover:bg-slate-50'"
              @click="view = 'roles'">بر اساس نقش</button>
    </div>

    <p v-if="error" class="text-sm text-red-500">{{ error }}</p>
    <div v-else-if="loading" class="h-64 bg-slate-100 rounded-card animate-pulse"></div>

    <!-- By role -->
    <div v-else-if="view === 'roles'" class="grid md:grid-cols-[280px_1fr] gap-3">
      <aside class="bg-surface rounded-card shadow-soft p-3 md:max-h-[70vh] overflow-auto">
        <button v-for="r in roles" :key="keyOf(r)"
                class="w-full text-right rounded-xl px-3 py-2 text-sm flex items-center gap-2 transition"
                :class="keyOf(r) === roleKey ? 'bg-panel text-white' : 'hover:bg-slate-50 text-slate-700'"
                @click="roleKey = keyOf(r)">
          <span class="flex-1 truncate">{{ roleLabel(r) }}</span>
          <span class="text-[10px] opacity-60">{{ r.members.length.toLocaleString("fa-IR") }} نفر</span>
          <span v-if="Object.keys(r.settings).length"
                class="text-[10px] rounded-full px-1.5"
                :class="keyOf(r) === roleKey ? 'bg-white/20' : 'bg-amber-100 text-amber-700'">
            {{ Object.keys(r.settings).length.toLocaleString("fa-IR") }} تغییر
          </span>
        </button>
        <p v-if="!roles.length" class="text-xs text-slate-400 p-2">نقشی نیست.</p>
      </aside>

      <section v-if="group" class="bg-surface rounded-card shadow-soft p-4">
        <header class="flex flex-wrap items-start justify-between gap-2 pb-3 border-b border-slate-100">
          <div>
            <h2 class="font-bold text-ink">{{ roleLabel(group) }}</h2>
            <p class="text-xs text-slate-400 mt-0.5 leading-6">{{ group.members.join("، ") }}</p>
          </div>
          <button v-if="Object.keys(group.settings).length || group.sales_scope"
                  class="text-xs text-brand-600 hover:underline"
                  @click="resetRole(group)">برگرداندن همه به پیش‌فرض</button>
        </header>

        <div class="mt-4 rounded-xl border px-3 py-2.5 flex flex-wrap items-center justify-between gap-2"
             :class="group.sales_scope ? 'border-amber-200 bg-amber-50/40' : 'border-slate-100'">
          <div>
            <p class="text-sm text-ink">محدوده‌ی بخش فروش (فروش و سفارش‌ها)</p>
            <p class="text-[11px] text-slate-400">
              <template v-if="group.sales_scope">
                <span class="text-amber-700">تنظیم نقش</span>
                <button class="text-slate-400 hover:text-brand-600 mr-1.5" @click="setRoleSalesScope(group, '')">(پیش‌فرض: {{ SCOPE_LABEL[group.sales_scope_rule] ?? group.sales_scope_rule }})</button>
              </template>
              <template v-else>پیش‌فرض: {{ SCOPE_LABEL[group.sales_scope_rule] ?? group.sales_scope_rule }}</template>
            </p>
          </div>
          <div class="flex gap-1 bg-slate-100 rounded-lg p-0.5 text-xs">
            <button v-for="opt in SALES_SCOPES" :key="opt.value"
                    :disabled="saving === 'sales_scope'"
                    class="px-2.5 py-1 rounded-md transition"
                    :class="group.sales_scope === opt.value ? 'bg-panel text-white' : 'text-slate-600 hover:bg-white'"
                    @click="setRoleSalesScope(group, opt.value)">{{ opt.label }}</button>
          </div>
        </div>

        <div v-for="[g, list] in grouped" :key="g" class="mt-4">
          <p class="text-[11px] font-medium text-slate-400 mb-1.5">{{ g }}</p>
          <div class="grid sm:grid-cols-2 gap-2">
            <div v-for="m in list" :key="m.key"
                 class="flex items-center gap-3 rounded-xl border px-3 py-2.5"
                 :class="m.key in group.settings ? 'border-amber-200 bg-amber-50/40' : 'border-slate-100'">
              <div class="flex-1 min-w-0">
                <p class="text-sm text-ink">{{ m.label }}</p>
                <p class="text-[11px] mt-0.5">
                  <template v-if="m.key in group.settings">
                    <span class="text-amber-700">تنظیم نقش</span>
                    <button class="text-slate-400 hover:text-brand-600 mr-1.5"
                            @click="setRole(group, m, null)">(پیش‌فرض: {{ group.rule[m.key] === "mixed" ? "برای بعضی باز" : group.rule[m.key] ? "باز" : "بسته" }})</button>
                  </template>
                  <span v-else-if="group.rule[m.key] === 'mixed'" class="text-slate-400">پیش‌فرض: برای بعضی باز (طبق چارت)</span>
                  <span v-else class="text-slate-400">پیش‌فرض</span>
                </p>
              </div>
              <button role="switch" :aria-checked="roleOpen(group, m.key) === true"
                      :disabled="saving === m.key || (!m.grantable && group.rule[m.key] !== true)"
                      :title="!m.grantable && group.rule[m.key] !== true ? m.hint : ''"
                      class="relative w-11 h-6 rounded-full transition shrink-0 disabled:opacity-40"
                      :class="roleOpen(group, m.key) === true ? 'bg-emerald-500' : roleOpen(group, m.key) === 'mixed' ? 'bg-emerald-300' : 'bg-slate-300'"
                      @click="setRole(group, m, roleOpen(group, m.key) !== true)">
                <span class="absolute top-0.5 w-5 h-5 rounded-full bg-white shadow transition-all"
                      :class="roleOpen(group, m.key) === true ? 'right-0.5' : roleOpen(group, m.key) === 'mixed' ? 'right-[11px]' : 'right-[22px]'"></span>
              </button>
            </div>
          </div>
        </div>
        <p class="text-[11px] text-slate-400 mt-4 leading-6">
          برای همه‌ی افراد این نقش همان لحظه اعمال می‌شود، جز کسانی که در «بر اساس نفر» تنظیم جدا دارند.
          نقشی که خودتان در آن هستید اینجا نیست.
        </p>
      </section>
    </div>

    <div v-else class="grid md:grid-cols-[280px_1fr] gap-3">
      <!-- People -->
      <aside class="bg-surface rounded-card shadow-soft p-3 md:max-h-[70vh] overflow-auto">
        <input v-model="search" placeholder="جستجوی نام یا بخش…"
               class="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm mb-2" />
        <div v-for="[dept, list] in filtered" :key="dept" class="mb-2">
          <p class="text-[11px] text-slate-400 px-2 py-1">{{ dept }}</p>
          <button v-for="p in list" :key="p.id"
                  class="w-full text-right rounded-xl px-3 py-2 text-sm flex items-center gap-2 transition"
                  :class="p.id === selectedId ? 'bg-panel text-white' : 'hover:bg-slate-50 text-slate-700'"
                  @click="selectedId = p.id">
            <span class="flex-1 truncate">{{ p.name }}</span>
            <span v-if="changedCount(p)"
                  class="text-[10px] rounded-full px-1.5"
                  :class="p.id === selectedId ? 'bg-white/20' : 'bg-amber-100 text-amber-700'">
              {{ changedCount(p).toLocaleString("fa-IR") }} تغییر
            </span>
          </button>
        </div>
        <p v-if="!filtered.length" class="text-xs text-slate-400 p-2">کسی پیدا نشد.</p>
      </aside>

      <!-- Their modules -->
      <section v-if="person" class="bg-surface rounded-card shadow-soft p-4">
        <header class="flex flex-wrap items-start justify-between gap-2 pb-3 border-b border-slate-100">
          <div>
            <h2 class="font-bold text-ink">{{ person.name }}</h2>
            <p class="text-xs text-slate-400 mt-0.5">
              {{ ROLE[person.role] ?? person.role }} · {{ DEPT[person.department] }}
              <span v-if="person.job_title"> · {{ person.job_title }}</span>
              · {{ openCount(person).toLocaleString("fa-IR") }} بخش باز
            </p>
          </div>
          <button v-if="changedCount(person) || person.sales_scope"
                  class="text-xs text-brand-600 hover:underline"
                  @click="resetAll(person)">برگرداندن همه به حالت نقش</button>
        </header>

        <div class="mt-4 rounded-xl border px-3 py-2.5 flex flex-wrap items-center justify-between gap-2"
             :class="person.sales_scope ? 'border-amber-200 bg-amber-50/40' : 'border-slate-100'">
          <div>
            <p class="text-sm text-ink">محدوده‌ی بخش فروش (فروش و سفارش‌ها)</p>
            <p class="text-[11px] text-slate-400">
              <template v-if="person.sales_scope">
                <span class="text-amber-700">تنظیم دستی</span>
                <button class="text-slate-400 hover:text-brand-600 mr-1.5" @click="setSalesScope(person, '')">(طبق نقش: {{ SCOPE_LABEL[person.sales_scope_default] ?? person.sales_scope_default }})</button>
              </template>
              <template v-else>طبق نقش ({{ SCOPE_LABEL[person.sales_scope_default] ?? person.sales_scope_default }})</template>
            </p>
          </div>
          <div class="flex gap-1 bg-slate-100 rounded-lg p-0.5 text-xs">
            <button v-for="opt in SALES_SCOPES" :key="opt.value"
                    :disabled="saving === 'sales_scope'"
                    class="px-2.5 py-1 rounded-md transition"
                    :class="person.sales_scope === opt.value ? 'bg-panel text-white' : 'text-slate-600 hover:bg-white'"
                    @click="setSalesScope(person, opt.value)">{{ opt.label }}</button>
          </div>
        </div>

        <div v-if="auth.me?.is_superuser" class="py-3 border-b border-slate-100">
          <SignatureField :key="person.id" :user-id="person.id" :image="person.signature_image" :active="person.signature_active"
                          @saved="(img, on) => person && Object.assign(person, { signature_image: img, signature_active: on })" />
        </div>

        <div v-for="[group, list] in grouped" :key="group" class="mt-4">
          <p class="text-[11px] font-medium text-slate-400 mb-1.5">{{ group }}</p>
          <div class="grid sm:grid-cols-2 gap-2">
            <div v-for="m in list" :key="m.key"
                 class="flex items-center gap-3 rounded-xl border px-3 py-2.5"
                 :class="m.key in person.overrides ? 'border-amber-200 bg-amber-50/40' : 'border-slate-100'">
              <div class="flex-1 min-w-0">
                <p class="text-sm text-ink">{{ m.label }}</p>
                <p class="text-[11px] mt-0.5">
                  <template v-if="m.key in person.overrides">
                    <span class="text-amber-700">تنظیم دستی</span>
                    <button class="text-slate-400 hover:text-brand-600 mr-1.5"
                            @click="setModule(person, m, null)">(طبق نقش: {{ person.defaults[m.key] ? "باز" : "بسته" }})</button>
                  </template>
                  <span v-else class="text-slate-400">طبق نقش</span>
                </p>
              </div>
              <button role="switch" :aria-checked="isOpen(person, m.key)"
                      :disabled="saving === m.key || (!m.grantable && !person.defaults[m.key])"
                      :title="!m.grantable && !person.defaults[m.key] ? m.hint : ''"
                      class="relative w-11 h-6 rounded-full transition shrink-0 disabled:opacity-40"
                      :class="isOpen(person, m.key) ? 'bg-emerald-500' : 'bg-slate-300'"
                      @click="setModule(person, m, !isOpen(person, m.key))">
                <span class="absolute top-0.5 w-5 h-5 rounded-full bg-white shadow transition-all"
                      :class="isOpen(person, m.key) ? 'right-0.5' : 'right-[22px]'"></span>
              </button>
            </div>
          </div>
        </div>
        <p class="text-[11px] text-slate-400 mt-4 leading-6">
          تغییرها همان لحظه ذخیره می‌شوند؛ آن شخص با باز کردن دوباره‌ی صفحه منوی تازه را می‌بیند.
          دسترسی خودتان و مدیران ارشد سامانه اینجا نیست تا کسی ناخواسته خودش را بیرون نکند.
        </p>
      </section>
      <section v-else class="bg-surface rounded-card shadow-soft p-6 text-sm text-slate-400">
        کسی برای تنظیم نیست.
      </section>
    </div>
  </div>
</template>
