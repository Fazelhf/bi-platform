<script setup lang="ts">
/**
 * پاک‌سازی مطالبات — empty what فروش ۲'s مطالبات is built from, part by
 * part, then load it again. The phrase has to be typed; a button alone is
 * one slip away. See apps/sales2/wipe.py.
 */
import { computed, onMounted, ref } from "vue";
import { sales2Api, type ReceivablesWipeInfo } from "@/api/sales2";
import { confirm as ask, toast } from "@/composables/useUi";
import { apiError, faNum } from "@/utils/adminFormat";

const info = ref<ReceivablesWipeInfo | null>(null);
const chosen = ref<Set<string>>(new Set());
const phrase = ref("");
const busy = ref(false);
const removed = ref<Record<string, number> | null>(null);
const report = ref<string[]>([]);

async function load() {
  try {
    info.value = await sales2Api.receivablesWipeInfo();
    if (!chosen.value.size) chosen.value = new Set(info.value.parts.filter((p) => p.default).map((p) => p.key));
  } catch (e) { toast.error(apiError(e)); }
}
onMounted(load);

function toggle(key: string) {
  const s = new Set(chosen.value);
  if (s.has(key)) s.delete(key); else s.add(key);
  chosen.value = s;
}

const ready = computed(() => !!info.value && chosen.value.size > 0 && phrase.value.trim() === info.value.confirm);

async function doWipe() {
  if (!info.value || !ready.value) return;
  const labels = info.value.parts.filter((p) => chosen.value.has(p.key)).map((p) => `• ${p.label}`).join("\n");
  if (!(await ask({ title: "پاک‌سازی مطالبات", message: `این بخش‌ها برای همیشه پاک می‌شوند:\n${labels}`, danger: true, okText: "پاک شود" }))) return;
  busy.value = true;
  try {
    const r = await sales2Api.receivablesWipe([...chosen.value], phrase.value.trim());
    removed.value = r.removed;
    report.value = [];
    info.value = r;
    phrase.value = "";
    toast.success("داده‌های مطالبات پاک شد.");
  } catch (e) { toast.error(apiError(e)); } finally { busy.value = false; }
}

async function doReload() {
  busy.value = true;
  try {
    const r = await sales2Api.receivablesReload();
    report.value = r.report;
    info.value = r;
    toast.success("فاکتورها و تسویه‌های آرپا دوباره بارگذاری شد.");
  } catch (e) { toast.error(apiError(e)); } finally { busy.value = false; }
}
</script>

<template>
  <div class="space-y-4">
    <div class="bg-red-50 text-red-700 text-sm rounded-xl px-4 py-3">
      این کار داده‌هایی را که «مطالبات» فروش ۲ از آن‌ها ساخته می‌شود پاک می‌کند تا دوباره بارگذاری شوند.
      مشتریان، کالاها، پیش‌فاکتورها و سندهایی که خودِ فروش ۲ صادر کرده دست نمی‌خورند. برگشت‌پذیر نیست.
    </div>

    <div v-if="!info" class="text-sm text-slate-400">در حال بارگذاری…</div>
    <template v-else>
      <div class="grid md:grid-cols-2 gap-3">
        <label
          v-for="p in info.parts" :key="p.key"
          class="bg-surface rounded-card shadow-soft p-4 cursor-pointer border-2 transition"
          :class="chosen.has(p.key) ? 'border-red-400' : 'border-transparent'"
        >
          <div class="flex items-center gap-2">
            <input type="checkbox" :checked="chosen.has(p.key)" @change="toggle(p.key)" />
            <span class="font-bold text-ink text-sm">{{ p.label }}</span>
          </div>
          <ul class="mt-2 text-xs text-slate-600 space-y-0.5">
            <li v-for="it in p.items" :key="it.label" class="flex justify-between">
              <span>{{ it.label }}</span><span class="ltr-nums">{{ faNum(it.count) }}</span>
            </li>
          </ul>
          <p class="mt-2 text-[11px] text-slate-500">بارگذاری دوباره: {{ p.reload }}</p>
        </label>
      </div>

      <div class="bg-surface rounded-card shadow-soft p-4 flex flex-wrap items-center gap-3">
        <span class="text-sm text-slate-600">برای تأیید بنویسید «<b>{{ info.confirm }}</b>»</span>
        <input v-model="phrase" class="bg-slate-100 rounded-xl px-3 py-2 text-sm outline-none w-40" />
        <button
          class="px-4 py-2 rounded-xl text-sm text-white transition disabled:opacity-40"
          :class="ready ? 'bg-red-600 hover:bg-red-700' : 'bg-red-400'"
          :disabled="!ready || busy" @click="doWipe"
        >پاک‌سازی بخش‌های انتخاب‌شده</button>
        <span class="flex-1" />
        <button
          class="px-4 py-2 rounded-xl text-sm bg-panel text-white disabled:opacity-40"
          :disabled="busy" @click="doReload"
          title="همه‌ی فاکتورها، مرجوعی‌ها و تسویه‌های آرپا را از داده‌ی CRM دوباره به فروش ۲ می‌آورد"
        >بارگذاری دوباره از آرپا (CRM)</button>
      </div>

      <div v-if="removed" class="bg-surface rounded-card shadow-soft p-4 text-sm">
        <p class="font-bold text-ink mb-1">پاک شد:</p>
        <p v-for="(n, k) in removed" :key="k" class="text-slate-600">{{ k }}: <span class="ltr-nums">{{ faNum(n) }}</span></p>
      </div>
      <div v-if="report.length" class="bg-surface rounded-card shadow-soft p-4 text-sm">
        <p class="font-bold text-ink mb-1">گزارش بارگذاری:</p>
        <p v-for="(l, i) in report" :key="i" class="text-slate-600">{{ l }}</p>
      </div>
    </template>
  </div>
</template>
