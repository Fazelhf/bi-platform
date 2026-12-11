<script setup lang="ts">
import { ref, watch } from "vue";
import { sales2Api, type LedgerDetail } from "@/api/sales2";
import { apiError } from "@/components/crm/formError";
import { toast } from "@/composables/useUi";

/**
 * Which CRM customer this آرپا party is. A party not linked to one is in
 * مطالبات but nowhere else (dashboard, customer page, credit limit); a wrong
 * link puts its debt on someone else. Suggestions are the closest names.
 */
const props = defineProps<{ account: LedgerDetail["account"]; canManage?: boolean }>();
const emit = defineEmits<{ (e: "changed"): void }>();

const editing = ref(false);
const q = ref("");
const results = ref<{ id: number; name: string }[]>([]);
const busy = ref(false);
let timer: number | undefined;

watch(q, (v) => {
  window.clearTimeout(timer);
  if (v.trim().length < 2) { results.value = []; return; }
  timer = window.setTimeout(async () => {
    const rows = await sales2Api.customers({ q: v.trim() });
    results.value = rows.slice(0, 8).map((c) => ({ id: c.id, name: c.name_fa }));
  }, 250);
});

async function link(id: number | null) {
  busy.value = true;
  try {
    await sales2Api.saveLedgerAccount(props.account.id, { customer: id });
    toast.success(id ? "به مشتری CRM وصل شد." : "اتصال برداشته شد.");
    editing.value = false;
    q.value = "";
    emit("changed");
  } catch (e) {
    toast.error(apiError(e));
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div class="rounded-xl border p-3 text-sm space-y-2"
       :class="!account.customer ? 'border-amber-200 bg-amber-50/40' : account.link_doubt ? 'border-red-200 bg-red-50/40' : 'border-slate-100'">
    <div class="flex flex-wrap items-center gap-2">
      <span class="text-xs text-slate-500">مشتری CRM:</span>
      <router-link v-if="account.customer" :to="{ name: 'sales2-customer', params: { id: account.customer } }"
                   class="font-medium text-ink hover:text-sky-600">{{ account.customer_name }}</router-link>
      <span v-else class="font-medium text-amber-700">وصل نیست</span>
      <span v-if="account.link_doubt" class="text-xs text-red-600">
        نام در آرپا «{{ account.party_name || account.name }}» است — همان شخص است؟
      </span>
      <span class="flex-1" />
      <template v-if="canManage">
        <button class="text-xs text-sky-600 hover:underline" @click="editing = !editing">
          {{ account.customer ? "تغییر" : "وصل کردن" }}
        </button>
        <button v-if="account.customer" class="text-xs text-slate-400 hover:text-red-600" :disabled="busy"
                @click="link(null)">قطع اتصال</button>
      </template>
    </div>
    <p v-if="!account.customer" class="text-[11px] text-slate-500">
      تا وصل نشود، این مانده در داشبورد، پرونده‌ی مشتری و سقف اعتبار دیده نمی‌شود (در جمع مطالبات هست).
    </p>
    <div v-if="canManage && (editing || (!account.customer && account.suggestions?.length))" class="space-y-2">
      <div v-if="account.suggestions?.length" class="flex flex-wrap items-center gap-1">
        <span class="text-[11px] text-slate-500">پیشنهاد:</span>
        <button v-for="s in account.suggestions" :key="s.id" :disabled="busy"
                class="text-xs rounded-full px-2.5 py-1 bg-surface border border-slate-200 hover:border-sky-400"
                @click="link(s.id)">{{ s.name }}</button>
      </div>
      <div v-if="editing" class="relative">
        <input v-model="q" placeholder="جستجوی مشتری در CRM…"
               class="w-full bg-slate-100 rounded-lg px-3 py-2 text-sm text-ink outline-none" />
        <div v-if="results.length" class="absolute z-10 mt-1 w-full bg-surface rounded-xl shadow-lg border border-slate-100 max-h-60 overflow-auto">
          <button v-for="r in results" :key="r.id" class="block w-full text-right px-3 py-2 text-sm hover:bg-slate-50"
                  :disabled="busy" @click="link(r.id)">{{ r.name }}</button>
        </div>
      </div>
    </div>
  </div>
</template>
