<script setup lang="ts">
/**
 * The guide's robot. Pure SVG + CSS so it costs nothing to load and follows
 * the brand colour (and dark mode) through the theme variables.
 *
 *   wave  — hello / goodbye, the right arm waves
 *   talk  — explaining, the mouth moves
 *   point — explaining something on the page, the arm is raised toward it
 *   happy — the end of a tour, smiling eyes
 */
withDefaults(defineProps<{ mood?: "wave" | "talk" | "point" | "happy"; size?: number; idle?: boolean }>(), {
  mood: "talk",
  size: 96,
  idle: false,
});
</script>

<template>
  <svg
    class="robot"
    :class="[`mood-${mood}`, { idle }]"
    :width="size"
    :height="size * 1.1"
    viewBox="0 0 120 132"
    aria-hidden="true"
  >
    <defs>
      <linearGradient id="rb-shell" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0" stop-color="#ffffff" />
        <stop offset="1" stop-color="#dfe6f3" />
      </linearGradient>
      <linearGradient id="rb-screen" x1="0" y1="0" x2="1" y2="1">
        <stop offset="0" stop-color="rgb(var(--c-brand-700, 34 68 171))" />
        <stop offset="1" stop-color="#141a33" />
      </linearGradient>
      <radialGradient id="rb-glow">
        <stop offset="0" stop-color="#9ff3ff" />
        <stop offset="1" stop-color="rgb(var(--c-brand-500, 59 111 237))" />
      </radialGradient>
    </defs>

    <!-- shadow on the "floor" — shrinks as the robot floats up -->
    <ellipse class="rb-shadow" cx="60" cy="126" rx="26" ry="4" fill="rgba(15,23,42,.18)" />

    <g class="rb-float">
      <!-- antenna -->
      <line x1="60" y1="10" x2="60" y2="22" stroke="#9aa6bf" stroke-width="3" stroke-linecap="round" />
      <circle class="rb-bulb" cx="60" cy="8" r="5" fill="url(#rb-glow)" />

      <!-- ears -->
      <rect x="14" y="38" width="9" height="20" rx="4" fill="rgb(var(--c-brand-500, 59 111 237))" />
      <rect x="97" y="38" width="9" height="20" rx="4" fill="rgb(var(--c-brand-500, 59 111 237))" />

      <!-- head -->
      <rect x="20" y="20" width="80" height="56" rx="22" fill="url(#rb-shell)" stroke="#c8d2e6" stroke-width="1.5" />
      <rect x="28" y="28" width="64" height="40" rx="15" fill="url(#rb-screen)" />
      <!-- screen gloss -->
      <path d="M34 34 q10 -4 22 -3" stroke="rgba(255,255,255,.25)" stroke-width="3" fill="none" stroke-linecap="round" />

      <!-- eyes -->
      <g class="rb-eyes">
        <template v-if="mood === 'happy'">
          <path d="M40 50 q6 -8 12 0" stroke="#9ff3ff" stroke-width="4" fill="none" stroke-linecap="round" />
          <path d="M68 50 q6 -8 12 0" stroke="#9ff3ff" stroke-width="4" fill="none" stroke-linecap="round" />
        </template>
        <template v-else>
          <rect class="rb-eye" x="40" y="40" width="11" height="14" rx="5.5" fill="#9ff3ff" />
          <rect class="rb-eye" x="69" y="40" width="11" height="14" rx="5.5" fill="#9ff3ff" />
        </template>
      </g>
      <!-- cheeks -->
      <circle cx="36" cy="60" r="3" fill="#ff8fb1" opacity=".55" />
      <circle cx="84" cy="60" r="3" fill="#ff8fb1" opacity=".55" />
      <!-- mouth -->
      <path class="rb-mouth" d="M52 59 q8 7 16 0" stroke="#9ff3ff" stroke-width="3" fill="none" stroke-linecap="round" />

      <!-- neck + body -->
      <rect x="52" y="75" width="16" height="6" rx="2" fill="#9aa6bf" />
      <rect x="32" y="80" width="56" height="36" rx="16" fill="url(#rb-shell)" stroke="#c8d2e6" stroke-width="1.5" />
      <circle class="rb-core" cx="60" cy="97" r="7" fill="url(#rb-glow)" />

      <!-- arms: the left rests, the right waves or points -->
      <g class="rb-arm-l">
        <rect x="18" y="84" width="12" height="26" rx="6" fill="rgb(var(--c-brand-500, 59 111 237))" />
      </g>
      <g class="rb-arm-r">
        <rect x="90" y="84" width="12" height="26" rx="6" fill="rgb(var(--c-brand-500, 59 111 237))" />
        <circle cx="96" cy="110" r="6" fill="#ffffff" stroke="#c8d2e6" stroke-width="1.5" />
      </g>
    </g>
  </svg>
</template>

<style scoped>
.robot { overflow: visible; display: block; }

.rb-float { animation: rb-float 3.2s ease-in-out infinite; transform-origin: 60px 70px; }
.rb-shadow { animation: rb-shadow 3.2s ease-in-out infinite; transform-origin: 60px 126px; }
@keyframes rb-float { 0%, 100% { transform: translateY(0); } 50% { transform: translateY(-5px); } }
@keyframes rb-shadow { 0%, 100% { transform: scaleX(1); opacity: 1; } 50% { transform: scaleX(.82); opacity: .7; } }

.rb-bulb { animation: rb-bulb 1.6s ease-in-out infinite; }
@keyframes rb-bulb { 0%, 100% { opacity: 1; } 50% { opacity: .45; } }

.rb-core { animation: rb-bulb 2.2s ease-in-out infinite; }

/* blink every few seconds */
.rb-eye { transform-box: fill-box; transform-origin: center; animation: rb-blink 4.2s infinite; }
@keyframes rb-blink { 0%, 92%, 100% { transform: scaleY(1); } 95% { transform: scaleY(.1); } }

/* talking */
.mood-talk .rb-mouth,
.mood-point .rb-mouth,
.mood-wave .rb-mouth { transform-box: fill-box; transform-origin: center top; animation: rb-talk .32s ease-in-out infinite alternate; }
@keyframes rb-talk { from { transform: scaleY(.5); } to { transform: scaleY(1.4); } }
.idle .rb-mouth { animation: none !important; }

/* right arm: shoulder at (96, 86) */
.rb-arm-r { transform-box: view-box; transform-origin: 96px 86px; transition: transform .35s ease; }
.mood-wave .rb-arm-r { animation: rb-wave .9s ease-in-out infinite; }
@keyframes rb-wave { 0%, 100% { transform: rotate(-150deg); } 50% { transform: rotate(-115deg); } }
.mood-point .rb-arm-r { transform: rotate(-125deg); }
.mood-happy .rb-arm-r { animation: rb-wave 1.4s ease-in-out infinite; }

@media (prefers-reduced-motion: reduce) {
  .rb-float, .rb-shadow, .rb-bulb, .rb-core, .rb-eye, .rb-mouth, .rb-arm-r { animation: none !important; }
}
</style>
