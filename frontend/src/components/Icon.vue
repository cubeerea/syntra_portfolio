<script setup>
// Tiny authored icon set: one 16px grid, 1.5 stroke, round caps.
defineProps({
  name: { type: String, required: true },
  size: { type: [Number, String], default: 14 },
})
const PATHS = {
  check: 'M3.5 8.5l3 3 6-7',
  alert: 'M8 2.5l6 11H2l6-11zM8 6.5v3.25M8 11.75v.01',
  x: 'M4 4l8 8M12 4l-8 8',
  undo: 'M5.5 4L2.5 7l3 3M2.5 7h7a4 4 0 010 8h-2',
  play: 'M5 3.5v9l7-4.5-7-4.5z',
  rotate: 'M13 3v3.5H9.5M12.6 6.5A5 5 0 103 8.5',
  info: 'M8 14A6 6 0 108 2a6 6 0 000 12zM8 7.5V11M8 5v.01',
  dot: 'M8 8h.01',
  bolt: 'M9 1.5L3.5 9H8l-1 5.5L12.5 7H8l1-5.5z',
  reset: 'M2.5 8a5.5 5.5 0 109.6-3.7M12.5 1.5v3h-3',
  revert: 'M6 3.5L2.5 7 6 10.5M2.5 7H10a3.5 3.5 0 010 7H8',
}
</script>

<template>
  <svg
    :width="size"
    :height="size"
    viewBox="0 0 16 16"
    fill="none"
    stroke="currentColor"
    stroke-width="1.5"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
    focusable="false"
    class="shrink-0"
  >
    <path :d="PATHS[name]" />
  </svg>
</template>
