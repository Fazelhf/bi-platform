<script setup lang="ts">
/**
 * What is left to do before notifications reach this device, in the words of
 * the browser it is read in. Shown on the app-wide card and in the bell.
 */
import { computed } from "vue";
import { installed, mobile, usePush } from "@/composables/usePush";
import { toast } from "@/composables/useUi";

const { state, asking, enable } = usePush();

async function accept() {
  await enable();
  if (state.value === "connecting" || state.value === "on") toast.success("ممنون؛ خبرها از این پس روی همین دستگاه می‌آید.");
}

// Where the browser puts its Allow box, and where a refusal is undone.
const ALLOW = mobile
  ? "گوشی الان اجازه می‌خواهد؛ لطفاً «Allow» (مجاز) را بزنید."
  : installed
    ? "الان بالای پنجره، سمت راست، کروم اجازه می‌خواهد؛ لطفاً «Allow» (مجاز) را بزنید."
    : "الان بالای صفحه، کنار نشانی سایت، مرورگر اجازه می‌خواهد؛ لطفاً «Allow» (مجاز) را بزنید.";
const UNBLOCK = mobile
  ? installed
    ? ["آیکن برنامه را روی صفحه‌ی گوشی نگه دارید و «App info» (اطلاعات برنامه) را بزنید.", "«Notifications» (اعلان‌ها) را روشن کنید و به برنامه برگردید."]
    : ["آیکن کنار نشانی سایت را بزنید و «Permissions» (مجوزها) را باز کنید.", "«Notifications» (اعلان‌ها) را روشن کنید."]
  : installed
    ? ["بالای پنجره، سه‌نقطه‌ی «⋮» را بزنید و اولین گزینه، «App info» (اطلاعات برنامه)، را باز کنید.", "«Notifications» (اعلان‌ها) را روشن کنید."]
    : ["آیکن کنار نشانی سایت (سمت چپ نوار نشانی) را بزنید.", "«Notifications» (اعلان‌ها) را روشن کنید."];

const text = computed(() => ({
  checking: "",
  on: "",
  connecting: "اجازه داده شده و این دستگاه در پس‌زمینه وصل می‌شود؛ لازم نیست منتظر بمانید.",
  ask: "با فعال‌کردن اعلان‌ها، نامه، کار، جلسه و سفارش جدید حتی وقتی برنامه بسته است به شما خبر داده می‌شود. بعد از زدن دکمه، مرورگر یک بار اجازه می‌خواهد؛ لطفاً «Allow» (مجاز) را انتخاب کنید.",
  denied: "اعلان‌های این برنامه در مرورگر شما بسته است. اگر مایلید خبرها به شما برسد:",
  install: "روی آیفون و آیپد، اول برنامه را نصب کنید: در Safari دکمه‌ی اشتراک‌گذاری (Share) و سپس «Add to Home Screen». بعد برنامه را از صفحه‌ی اصلی گوشی باز کنید و اعلان را فعال کنید.",
  failed: "اجازه داده شده، ولی این دستگاه هنوز به سرویس اعلان وصل نشده است. برنامه خودش دوباره تلاش می‌کند؛ اگر طول کشید، اینترنت یا فیلترشکن را بررسی کنید.",
  unsupported: "این مرورگر اعلان روی دستگاه را پشتیبانی نمی‌کند؛ برنامه را با Chrome باز کنید.",
})[state.value]);
</script>

<template>
  <div class="leading-6 space-y-2">
    <p v-if="asking" class="font-semibold text-ink animate-pulse" role="status">{{ ALLOW }}</p>
    <template v-else>
      <p>{{ text }}</p>
      <ol v-if="state === 'denied'" class="list-decimal ps-5 space-y-1">
        <li v-for="step in UNBLOCK" :key="step">{{ step }}</li>
      </ol>
    </template>
    <button
      v-if="state === 'ask' || state === 'failed'"
      class="bg-panel text-white rounded-xl px-4 py-2 text-sm disabled:opacity-50"
      :disabled="asking"
      @click="accept"
    >{{ asking ? "منتظر اجازه‌ی شما…" : state === "failed" ? "تلاش دوباره" : "فعال‌کردن اعلان‌ها" }}</button>
  </div>
</template>
