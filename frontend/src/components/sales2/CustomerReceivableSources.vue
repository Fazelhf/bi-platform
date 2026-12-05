<script setup lang="ts">
import { onMounted, ref } from "vue";
import { sales2Api, type CustomerReceivableSources } from "@/api/sales2";
import Skeleton from "@/components/Skeleton.vue";
import { apiError } from "@/components/crm/formError";
import { faDate } from "@/utils/adminFormat";

/** One customer's مطالبات, record by record, each with where it came from. */
const props = defineProps<{ customer: number }>();
const FA = new Intl.NumberFormat("fa-IR");
const fa = (v: number | string | null | undefined) => FA.format(Math.round(Number(v ?? 0)));

const data = ref<CustomerReceivableSources | null>(null);
const error = ref("");
onMounted(async () => {
  try {
    data.value = await sales2Api.customerReceivableSources(props.customer);
  } catch (e) {
    error.value = apiError(e);
  }
});
</script>

<template>
  <div class="bg-slate-50 rounded-xl p-3 space-y-3 text-xs">
    <p v-if="error" class="text-red-600">{{ error }}</p>
    <Skeleton v-else-if="!data" class="h-16 rounded-xl" />
    <template v-else>
      <table class="w-full">
        <thead>
          <tr class="text-slate-400">
            <th class="text-right font-medium py-1">سند</th>
            <th class="text-right font-medium">شماره / برگه‌ی آرپا</th>
            <th class="text-right font-medium">تاریخ</th>
            <th class="text-right font-medium">منبع</th>
            <th class="text-right font-medium">مبلغ</th>
            <th class="text-right font-medium">تسویه‌شده</th>
            <th class="text-right font-medium">مانده</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(it, i) in data.items" :key="i" class="border-t border-slate-200">
            <td class="py-1" :class="it.kind === 'return' ? 'text-emerald-700' : 'text-ink'">{{ it.label }}</td>
            <td class="ltr-nums">
              <router-link v-if="it.doc" :to="{ name: 'sales2-document', params: { id: it.doc } }"
                           class="text-sky-600 hover:underline" @click.stop>{{ it.number }}</router-link>
              <span v-if="it.arpa_no" class="text-slate-500"> · آرپا {{ FA.format(Number(it.arpa_no)).replace(/٬/g, "") }}</span>
            </td>
            <td>{{ faDate(it.date) }}</td>
            <td class="text-slate-600">{{ it.origin }}</td>
            <td class="ltr-nums">{{ fa(it.amount) }}</td>
            <td class="ltr-nums text-emerald-700">{{ Number(it.settled) ? fa(it.settled) : "—" }}</td>
            <td class="ltr-nums font-medium" :class="Number(it.remaining) > 0 ? 'text-red-600' : 'text-slate-500'">
              {{ fa(it.remaining) }}
            </td>
          </tr>
        </tbody>
      </table>

      <div v-if="data.receipts.length">
        <p class="font-bold text-ink mb-1">دریافت‌ها و تسویه‌ها</p>
        <table class="w-full">
          <tbody>
            <tr v-for="(r, i) in data.receipts" :key="i" class="border-t border-slate-200"
                :class="r.counts ? '' : 'line-through text-slate-400'">
              <td class="py-1 ltr-nums">{{ r.number }}</td>
              <td>{{ faDate(r.date) }}</td>
              <td>{{ r.method }}</td>
              <td class="text-slate-600">{{ r.origin }}</td>
              <td class="ltr-nums text-emerald-700">{{ fa(r.amount) }}</td>
              <td class="text-slate-500">{{ r.status }}</td>
              <td class="text-slate-500">{{ r.note }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-else class="text-amber-700">هیچ دریافت یا تسویه‌ای برای این مشتری ثبت نشده؛ کل فاکتورها مطالبه حساب شده‌اند.</p>
      <p v-if="Number(data.unallocated)" class="text-amber-700">
        {{ fa(data.unallocated) }} ریال دریافت به هیچ فاکتوری تخصیص نیافته (از مانده کم شده، ولی ستون «تسویه‌شده» بالا آن را نشان نمی‌دهد).
      </p>
    </template>
  </div>
</template>
