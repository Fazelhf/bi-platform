<script setup lang="ts">
import { computed } from "vue";
import AccessSwitch from "./AccessSwitch.vue";

/**
 * What one person — or one role — may open.
 *
 * فروش ۱, فروش ۲ and سفارش‌ها come first, each a card of its own: a switch
 * and, under it, whose figures it shows. The three are independent on the
 * server too (apps.accounts.modules): moving one never moves another.
 * Everything else is a plain switch below.
 */
export interface ModuleDef { key: string; label: string; group: string; grantable: boolean; hint: string }
export type ScopeField = "sales_scope" | "sales2_scope" | "orders_scope";
export interface Target {
  department: string;
  /** Its own settings, and what it gets without them. */
  settings: Record<string, boolean>;
  defaults: Record<string, boolean | "mixed">;
  scopes: Record<ScopeField, string>;
  scope_defaults: Record<ScopeField, string>;
}
export type Patch = Record<string, boolean | null | string>;

const props = defineProps<{ target: Target; modules: ModuleDef[]; saving: boolean; isRole: boolean }>();
const emit = defineEmits<{ save: [Patch] }>();

const CHANNELS = [
  { key: "sales_team", label: "همکار" }, { key: "sales_org", label: "بانکی" }, { key: "sales_b2b", label: "B2B" },
];
const SCOPES = [
  { value: "own", label: "فقط خودش" }, { value: "channel", label: "کانال خودش" }, { value: "all", label: "همه‌ی کانال‌ها" },
];
const CARD_KEYS = new Set(["sales_team", "sales_org", "sales_b2b", "sales2", "orders"]);

const seller = computed(() => CHANNELS.some((c) => c.key === props.target.department));
const channelName = computed(() => CHANNELS.find((c) => c.key === props.target.department)?.label ?? "");

const isOn = (key: string): boolean | "mixed" => props.target.settings[key] ?? props.target.defaults[key] ?? false;
const isSet = (key: string) => key in props.target.settings;
const scopeOf = (f: ScopeField) => props.target.scopes[f] || props.target.scope_defaults[f];

const rest = (group: string) => props.modules.filter((m) => m.group === group && !CARD_KEYS.has(m.key));

// ---- فروش ۱ ------------------------------------------------------------------
const sales1On = computed<boolean | "mixed">(() => {
  const all = CHANNELS.map((c) => isOn(c.key));
  return all.includes(true) ? true : all.includes("mixed") ? "mixed" : false;
});
const channels = (v: (key: string) => boolean | null): Patch => Object.fromEntries(CHANNELS.map((c) => [c.key, v(c.key)]));

/** The scope opens the other channels by itself; a leftover switch on one of them goes. */
function sales1Scope(scope: string) {
  const mine = props.target.department;
  emit("save", {
    sales_scope: scope,
    ...channels((k) => (props.isRole ? null : k === mine || scope === "all" ? true : null)),
  });
}
function toggleSales1() {
  if (sales1On.value === true) emit("save", { sales_scope: "", ...channels(() => false) });
  else if (seller.value) sales1Scope("");
  else emit("save", { sales_scope: "all", ...channels(() => true) });
}
/** Outside sales there is no channel of one's own: the channels are picked by name. */
function toggleChannel(key: string) {
  const next = channels((k) => (k === key ? isOn(k) !== true : isOn(k) === true));
  emit("save", { sales_scope: Object.values(next).some(Boolean) ? "all" : "", ...next });
}

// ---- فروش ۲، سفارش‌ها ----------------------------------------------------------
const cards = computed(() => [
  {
    id: "sales1", title: "فروش ۱", about: "داشبوردهای فروش و ورود فروش", on: sales1On.value, toggle: toggleSales1,
    field: "sales_scope" as ScopeField, scopes: SCOPES, pick: sales1Scope, extra: rest("فروش ۱"),
    changed: CHANNELS.some((c) => isSet(c.key)) || !!props.target.scopes.sales_scope,
    reset: () => emit("save", { sales_scope: "", ...channels(() => null) }), outside: "",
  },
  {
    id: "sales2", title: "فروش ۲", about: "فاکتور، دریافت، مطالبات و گزارش‌های آرپا", on: isOn("sales2"),
    toggle: () => emit("save", { sales2: isOn("sales2") !== true, sales2_scope: "" }),
    field: "sales2_scope" as ScopeField, scopes: SCOPES, pick: (v: string) => emit("save", { sales2_scope: v }),
    extra: rest("فروش ۲"), changed: isSet("sales2") || !!props.target.scopes.sales2_scope,
    reset: () => emit("save", { sales2: null, sales2_scope: "" }), outside: "همه‌ی کانال‌ها را می‌بیند.",
  },
  {
    id: "orders", title: "سفارش‌ها", about: "فرم سفارش، امضاها و ارسال", on: isOn("orders"),
    toggle: () => {
      const on = isOn("orders") !== true;
      emit("save", { orders: on, orders_scope: on && !seller.value ? "all" : "" });
    },
    field: "orders_scope" as ScopeField, scopes: SCOPES.slice(0, 2), pick: (v: string) => emit("save", { orders_scope: v }),
    extra: [] as ModuleDef[], changed: isSet("orders") || !!props.target.scopes.orders_scope,
    reset: () => emit("save", { orders: null, orders_scope: "" }), outside: "سفارش‌های همه‌ی کانال‌ها.",
  },
]);

const groups = computed(() => {
  const g = new Map<string, ModuleDef[]>();
  for (const m of props.modules) {
    if (CARD_KEYS.has(m.key) || m.group === "فروش ۱" || m.group === "فروش ۲") continue;
    if (!g.has(m.group)) g.set(m.group, []);
    g.get(m.group)!.push(m);
  }
  return [...g.entries()];
});

/** A duty rather than a page: it can be closed, never handed to someone. */
const closeOnly = (m: ModuleDef) => !m.grantable && props.target.defaults[m.key] !== true;
const toggle = (m: ModuleDef) => emit("save", { [m.key]: isOn(m.key) !== true });
</script>

<template>
  <div class="space-y-3" :class="saving ? 'pointer-events-none opacity-70' : ''" :aria-busy="saving">
    <article v-for="c in cards" :key="c.id" class="rounded-2xl border border-slate-200 p-4" :data-card="c.id">
      <div class="flex items-center gap-3">
        <div class="flex-1 min-w-0">
          <h3 class="font-bold text-ink">{{ c.title }}</h3>
          <p class="text-xs text-slate-500 mt-0.5">{{ c.about }}</p>
        </div>
        <button v-if="c.changed" class="text-xs text-slate-500 hover:text-brand-600 underline underline-offset-4"
                @click="c.reset">پیش‌فرض</button>
        <AccessSwitch :on="c.on" :label="c.title" @toggle="c.toggle" />
      </div>

      <div v-if="c.on" class="mt-3 pt-3 border-t border-slate-100 space-y-3">
        <div v-if="seller" class="flex flex-wrap items-center gap-x-3 gap-y-2">
          <span class="text-sm text-slate-600">چه چیزی را ببیند؟</span>
          <div class="flex flex-wrap gap-1 bg-slate-100 rounded-xl p-1 text-sm" role="radiogroup" :aria-label="`محدوده‌ی ${c.title}`">
            <button v-for="o in c.scopes" :key="o.value" role="radio" :aria-checked="scopeOf(c.field) === o.value"
                    class="px-3 py-1.5 rounded-lg transition"
                    :class="scopeOf(c.field) === o.value ? 'bg-panel text-white' : 'text-slate-600 hover:bg-white'"
                    @click="c.pick(o.value)">
              {{ o.value === "channel" ? `کانال خودش (${channelName})` : o.value === "own" && isRole ? "هر کس فقط خودش" : o.label }}
            </button>
          </div>
        </div>
        <div v-else-if="c.id === 'sales1'" class="flex flex-wrap items-center gap-2">
          <span class="text-sm text-slate-600">کدام کانال‌ها؟</span>
          <button v-for="ch in CHANNELS" :key="ch.key" :aria-pressed="isOn(ch.key) === true"
                  class="px-3 py-1.5 rounded-xl text-sm transition"
                  :class="isOn(ch.key) === true ? 'bg-panel text-white' : 'bg-slate-100 text-slate-600 hover:bg-slate-200'"
                  @click="toggleChannel(ch.key)">{{ ch.label }}</button>
        </div>
        <p v-else class="text-sm text-slate-600">{{ c.outside }}</p>

        <p v-if="c.id === 'orders'" class="text-xs text-slate-500 leading-6">
          <template v-if="seller">سفارش کانال‌های دیگر را نمی‌بیند. </template>«نمابر مهر» فقط برای مدیرعامل، مدیر پشتیبانی و ادمین سیستم است.
        </p>
      </div>

      <div v-if="c.extra.length" class="mt-3 pt-3 border-t border-slate-100 grid sm:grid-cols-2 gap-x-6 gap-y-2.5">
        <div v-for="m in c.extra" :key="m.key" class="flex items-center gap-3" :title="m.hint">
          <span class="flex-1 min-w-0 text-sm text-slate-600">{{ m.label }}</span>
          <button v-if="isSet(m.key)" class="text-xs text-slate-500 hover:text-brand-600 underline underline-offset-4"
                  @click="emit('save', { [m.key]: null })">پیش‌فرض</button>
          <AccessSwitch :on="isOn(m.key)" :label="m.label" :disabled="closeOnly(m)" @toggle="toggle(m)" />
        </div>
      </div>
    </article>

    <section v-for="[g, list] in groups" :key="g" class="rounded-2xl border border-slate-200 p-4">
      <h3 class="font-bold text-ink text-sm mb-3">{{ g }}</h3>
      <div class="grid sm:grid-cols-2 gap-x-6 gap-y-3">
        <div v-for="m in list" :key="m.key" class="flex items-center gap-3" :title="m.hint">
          <span class="flex-1 min-w-0 text-sm text-slate-600">{{ m.label }}</span>
          <button v-if="isSet(m.key)" class="text-xs text-slate-500 hover:text-brand-600 underline underline-offset-4"
                  @click="emit('save', { [m.key]: null })">پیش‌فرض</button>
          <AccessSwitch :on="isOn(m.key)" :label="m.label" :disabled="closeOnly(m)" @toggle="toggle(m)" />
        </div>
      </div>
    </section>
  </div>
</template>
