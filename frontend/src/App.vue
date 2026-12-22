<script setup lang="ts">
import UiHost from "@/components/UiHost.vue";
// Above the router view, not inside a shell: offline and «نسخه‌ی جدید» are
// true of the whole app, including the login page and the CRM and admin
// layouts, which have shells of their own.
import PwaBanner from "@/components/PwaBanner.vue";
// Notifications on the device itself: the offer to switch them on, and taps on them.
import PushHost from "@/components/PushHost.vue";
// The guide robot's overlay; the «راهنما» button in each shell starts it.
import TourHost from "@/components/tour/TourHost.vue";
// Christmas / New Year dress: snow, stars, the sleigh, a greeting.
import ChristmasLayer from "@/components/holiday/ChristmasLayer.vue";
</script>

<template>
  <router-view />
  <UiHost />
  <PwaBanner />
  <PushHost />
  <TourHost />
  <ChristmasLayer />
</template>
