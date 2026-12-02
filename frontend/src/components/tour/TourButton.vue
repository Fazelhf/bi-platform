<script setup lang="ts">
/**
 * «راهنما» in the top bar. A click brings the robot back for this page.
 * Only the very first time someone uses the app does a tour start by itself
 * (with the menu and header explained); after that it never pops up on its
 * own again, on any page — the button is there when they want it.
 */
import { onBeforeUnmount, watch } from "vue";
import { useRoute } from "vue-router";
import { useAuthStore } from "@/stores/auth";
import { anyTourSeen, markSeen, resolveSteps, tourSeen, useTour } from "@/composables/useTour";
import { hasPageTour, tourFor } from "@/lib/tour/tours";
import RobotMascot from "@/components/tour/RobotMascot.vue";

const props = defineProps<{ pageTitle: string }>();

const route = useRoute();
const auth = useAuthStore();
const { start, state } = useTour();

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

/* First visit: wait for the page to settle (its data loads after the route
   does), i.e. until the number of things the tour can point at stops
   growing, then start. */
let timer = 0;
function autoStart() {
  clearTimeout(timer);
  const name = String(route.name ?? "");
  if (!hasPageTour(name) || anyTourSeen()) return;
  const tour = build();
  let lastCount = -1;
  let tries = 0;
  const poll = () => {
    if (state.open || String(route.name) !== name) return;
    if (state.held) {
      timer = window.setTimeout(poll, 500);
      return;
    }
    const n = resolveSteps(tour.steps).filter((s) => s.el).length;
    tries++;
    if ((n > 2 && n === lastCount) || tries > 20) {
      open();
      return;
    }
    lastCount = n;
    timer = window.setTimeout(poll, 400);
  };
  timer = window.setTimeout(poll, 700);
}

watch(() => route.name, autoStart, { immediate: true });
onBeforeUnmount(() => clearTimeout(timer));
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
