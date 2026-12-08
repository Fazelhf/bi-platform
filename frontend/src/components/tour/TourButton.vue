<script setup lang="ts">
/**
 * «راهنما» in the top bar. A click brings the robot for this page — the
 * only way it appears: no tour starts by itself, not even the first time.
 */
import { useRoute } from "vue-router";
import { useAuthStore } from "@/stores/auth";
import { markSeen, tourSeen, useTour } from "@/composables/useTour";
import { tourFor } from "@/lib/tour/tours";
import RobotMascot from "@/components/tour/RobotMascot.vue";

const props = defineProps<{ pageTitle: string }>();

const route = useRoute();
const auth = useAuthStore();
const { start } = useTour();

function build() {
  const withShell = !tourSeen("shell");
  return tourFor({
    routeName: String(route.name ?? ""),
    pageTitle: props.pageTitle,
    userName: auth.me?.display_name_fa?.split(" ")[0] || "",
    withShell,
  });
}

function open() {
  const tour = build();
  if (tour.steps.length) {
    start(tour);
    if (tour.steps.some((s) => s.target === '[data-tour="sidebar"]')) markSeen("shell");
  }
}

</script>

<template>
  <button
    data-tour="help"
    class="help-btn flex items-center gap-1.5 rounded-full pl-3 pr-1 py-1 text-sm font-medium transition-colors
           bg-brand-50 text-brand-700 hover:bg-brand-500 hover:text-white no-print"
    title="راهنمای این صفحه"
    aria-label="راهنمای این صفحه"
    @click="open"
  >
    <span class="help-face"><RobotMascot :size="26" mood="talk" idle /></span>
    <span class="hidden sm:inline">راهنما</span>
  </button>
</template>

<style scoped>
.help-face { display: inline-flex; margin-top: -2px; }
.help-btn:hover .help-face { animation: help-hop .5s ease; }
@keyframes help-hop { 0%, 100% { transform: translateY(0); } 40% { transform: translateY(-4px) rotate(-8deg); } }
</style>
