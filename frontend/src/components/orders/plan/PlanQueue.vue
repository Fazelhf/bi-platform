<script setup lang="ts">
import type { PlanJob, Process, Queue, QueueJob, QueueLine, Rights } from "@/api/plan";
import { faDigits, jalaliLabel } from "@/utils/jalali";
import { fa, specFa } from "../format";

/** «سفارش‌های منتظر برنامه‌ریزی» beside the grid. */
defineProps<{ queue: Queue; process: Process; rights: Rights; factory?: boolean }>();
const emit = defineEmits<{
  (e: "open", id: number): void; (e: "plan", id: number): void;
  (e: "print-job", line: QueueLine): void; (e: "order", sheet: number): void;
}>();

const stock = (j: QueueJob) => [
  j.from_factory && `${fa(j.from_factory)} کارخانه`, j.from_tehran && `${fa(j.from_tehran)} تهران`,
].filter(Boolean).join("، ");
const head = (j: PlanJob | QueueLine) => faDigits(
  "order_number" in j && j.order_number ? `سفارش ${j.order_number} · ردیف ${j.row}` : ((j as PlanJob).plan_no ? `برنامه ${(j as PlanJob).plan_no}` : (j as PlanJob).number));
</script>

<template>
  <section class="bg-surface rounded-card shadow-soft p-3 space-y-2 text-xs" :class="factory && (queue.new.length + queue.orders.length) ? 'border-2 border-violet-300' : ''">
    <h3 class="text-sm font-bold text-ink flex items-center gap-2">
      <span>سفارش‌های منتظر برنامه‌ریزی</span>
      <span class="rounded-full px-2 py-0.5 text-xs font-bold" :class="factory && (queue.new.length + queue.orders.length) ? 'bg-violet-600 text-white' : 'text-slate-400 font-normal'">
        {{ fa(queue.new.length + queue.orders.length) }}
      </span>
    </h3>
    <p v-if="!queue.new.length && !queue.orders.length" class="text-slate-400 py-2">سفارشی منتظر نیست.</p>

    <article v-for="l in queue.orders" :key="`l${l.line}`" class="rounded-xl border p-2.5 space-y-1.5" :class="factory ? 'border-violet-300 bg-violet-50/70' : 'border-violet-100'">
      <p class="flex items-center gap-2"><span class="text-slate-500">{{ head(l) }}</span>
        <span v-if="l.priority !== 'normal'" class="bg-rose-600 text-white rounded px-1.5 font-bold">{{ l.priority_label }}</span></p>
      <p class="text-ink font-medium">{{ specFa(l.title) }}</p>
      <p class="text-slate-500">{{ l.customer_name }} · {{ fa(l.order_qty) }} رول</p>
      <button v-if="rights.edit" :class="factory ? 'rounded-lg bg-violet-600 text-white px-2.5 py-1 font-medium hover:bg-violet-700' : 'text-sky-700 font-medium py-1'" @click="emit('print-job', l)">ساخت برنامه‌ی چاپ</button>
    </article>

    <article v-for="j in queue.new" :key="j.id" class="rounded-xl border p-2.5 space-y-1.5" :class="factory ? (j.priority !== 'normal' ? 'border-rose-300 bg-rose-50/70' : 'border-sky-200 bg-sky-50/50') : 'border-slate-100'">
      <p class="flex items-center gap-2">
        <span class="text-slate-500">{{ head(j) }}</span>
        <span v-if="j.priority !== 'normal'" class="bg-rose-600 text-white rounded px-1.5 font-bold">{{ j.priority_label }}</span>
        <span class="flex-1" /><span class="text-slate-400">{{ j.order_stage }}</span>
      </p>
      <button class="text-ink font-medium text-right hover:underline" @click="emit('open', j.id)">{{ specFa(j.title) }}</button>
      <p v-if="j.customer_name" class="text-slate-500">{{ j.customer_name }}</p>
      <dl class="grid grid-cols-2 gap-x-3 gap-y-0.5 text-slate-500">
        <template v-if="j.order_qty"><dt>مقدار سفارش</dt><dd class="text-ink">{{ fa(j.order_qty) }} رول</dd></template>
        <template v-if="stock(j)"><dt>تأمین از انبار (اعلام پشتیبانی)</dt><dd class="text-ink">{{ stock(j) }}</dd></template>
        <dt>باید تولید شود</dt><dd class="text-ink font-bold">{{ fa(j.remaining) }} {{ j.unit }}</dd>
        <template v-if="j.ordered_on"><dt>تاریخ سفارش</dt><dd>{{ jalaliLabel(j.ordered_on.slice(0, 10)) }}</dd></template>
        <template v-if="j.promised"><dt>قول کارخانه تا</dt><dd class="text-ink">{{ jalaliLabel(j.promised) }}</dd></template>
        <template v-if="j.due_date"><dt>تحویل تا</dt><dd class="text-red-600">{{ jalaliLabel(j.due_date) }}</dd></template>
      </dl>
      <button v-if="rights.edit" :class="factory ? 'rounded-lg bg-sky-600 text-white px-2.5 py-1 font-medium hover:bg-sky-700' : 'text-sky-700 font-medium py-1'" @click="emit('plan', j.id)">برنامه‌ریزی</button>
    </article>

    <details v-if="queue.rest.length" class="space-y-2 pt-2" :open="queue.rest.length <= 5">
      <summary class="text-sm font-bold text-ink cursor-pointer py-1">مانده‌ی بدون نوبت بعدی <span class="text-slate-400 font-normal">{{ fa(queue.rest.length) }}</span></summary>
      <article v-for="j in queue.rest" :key="j.id" class="rounded-xl border p-2.5 space-y-1.5" :class="factory ? 'border-amber-300 bg-amber-50/70' : 'border-yellow-200'">
        <p class="text-slate-500">{{ head(j) }}</p>
        <button class="text-ink font-medium text-right hover:underline" @click="emit('open', j.id)">{{ specFa(j.title) }}</button>
        <p class="text-slate-500">مانده <b class="text-ink">{{ fa(j.remaining) }}</b> از {{ fa(j.qty) }} {{ j.unit }}</p>
        <button v-if="rights.edit" :class="factory ? 'rounded-lg bg-amber-500 text-white px-2.5 py-1 font-medium hover:bg-amber-600' : 'text-sky-700 font-medium py-1'" @click="emit('plan', j.id)">نوبت بعدی</button>
      </article>
    </details>

    <template v-if="queue.short.length">
      <h3 class="text-sm font-bold text-ink pt-2">کسری، منتظر تصمیم پشتیبانی</h3>
      <button v-for="l in queue.short" :key="l.line" class="w-full text-right rounded-xl border border-orange-200 p-2.5 space-y-1" @click="emit('order', l.sheet)">
        <p class="text-slate-500">{{ head(l) }}</p>
        <p class="text-ink">{{ specFa(l.title) }}</p>
        <p class="text-orange-700">کسری {{ fa(l.shortage) }} رول</p>
      </button>
    </template>
  </section>
</template>
