<script setup>
// Hover/focus tooltip. The trigger is slotted; content is described-by for screen readers.
import { useId } from 'vue'
defineProps({
  placement: { type: String, default: 'bottom' }, // bottom | top
  align: { type: String, default: 'start' }, // start | end | center
  width: { type: String, default: 'w-72' },
})
const id = useId()
</script>

<template>
  <span class="group/tip relative inline-flex">
    <slot :describedby="id" />
    <span
      :id="id"
      role="tooltip"
      class="pointer-events-none absolute z-50 max-w-[calc(100vw-2rem)] rounded-[3px] border border-line-strong bg-raised px-3 py-2.5 text-left text-xs leading-relaxed font-normal normal-case tracking-normal text-fg-2 opacity-0 shadow-[0_8px_24px_rgba(0,0,0,0.6)] transition-opacity duration-150 group-hover/tip:opacity-100 group-focus-within/tip:opacity-100"
      :class="[
        width,
        placement === 'top' ? 'bottom-full mb-2' : 'top-full mt-2',
        align === 'end' ? 'right-0' : align === 'center' ? 'left-1/2 -translate-x-1/2' : 'left-0',
      ]"
    >
      <slot name="content" />
    </span>
  </span>
</template>
