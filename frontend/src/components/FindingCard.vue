<script setup>
import { computed } from 'vue'
import Icon from './Icon.vue'
import { sevOf, engineOf } from '../lib/ui.js'
import { formatDelta, fmtConf } from '../lib/metrics.js'

const props = defineProps({
  finding: { type: Object, required: true },
  fkey: { type: String, required: true },
  active: { type: Boolean, default: false },
  pinned: { type: Boolean, default: false },
  source: { type: String, default: 'BASELINE' },
  dismissed: { type: Boolean, default: false },
  approved: { type: Boolean, default: false },
})
const emit = defineEmits(['hover', 'pin'])

const sev = computed(() => sevOf(props.finding.severity))
const eng = computed(() => engineOf(props.finding.engine))
const rationale = computed(() => {
  const parts = String(props.finding.rationale ?? '').split(/(?<=[.!?])\s+/)
  return parts.slice(0, 2).join(' ')
})
</script>

<template>
  <button
    type="button"
    :data-finding="fkey"
    :aria-pressed="pinned"
    class="relative block w-full rounded-[4px] border px-3.5 py-3 text-left transition-[background-color,border-color] duration-150"
    :class="[
      active ? 'border-fg/35 bg-raised' : 'border-line bg-surface hover:border-line-strong',
      dismissed ? 'opacity-55' : '',
    ]"
    @mouseenter="emit('hover', fkey)"
    @mouseleave="emit('hover', null)"
    @focus="emit('hover', fkey)"
    @blur="emit('hover', null)"
    @click="emit('pin', fkey)"
  >
    <span class="flex flex-wrap items-center gap-1.5">
      <span class="rounded-[2px] border px-1.5 font-mono text-[10px] leading-[16px] font-semibold tracking-[0.03em]" :class="eng.chip">{{ eng.label }}</span>
      <span v-if="finding.rule_id" class="font-mono text-[11px] text-fg-2">{{ finding.rule_id }}</span>
      <span class="rounded-[2px] border px-1.5 font-mono text-[10px] leading-[16px] font-semibold tracking-[0.03em] uppercase" :class="sev.chip">{{ finding.severity }}</span>
      <span class="ml-auto flex items-center gap-2">
        <span
          v-if="finding.quote_verified"
          class="flex items-center gap-1 rounded-full border border-line-strong px-1.5 text-[10.5px] leading-[16px] text-fg-2"
          title="verbatim_quote found in the SOAP note by the Stage 3 verifier"
        ><Icon name="check" :size="10" class="text-under" />Verified span</span>
        <span
          v-else
          class="flex items-center gap-1 rounded-full border border-compliance/45 px-1.5 text-[10.5px] leading-[16px] text-compliance"
          title="Quote not found in the note: confidence capped at 0.65 and routed to HITL"
        ><Icon name="alert" :size="10" />Unverified</span>
        <span class="font-mono text-[12px] tabular-nums" :class="finding.confidence >= 0.9 ? 'text-fg' : 'text-fg-2'" :title="'Model confidence'">{{ fmtConf(finding.confidence) }}</span>
      </span>
    </span>

    <span class="mt-2.5 block text-[13px] leading-[1.55] text-fg-2">{{ rationale }}</span>

    <span class="mt-2.5 flex items-start gap-2 text-[13px] leading-snug font-medium text-fg">
      <span class="mt-[3px] font-mono text-[10px] text-muted" aria-hidden="true">FIX</span>
      <span>{{ finding.recommended_action }}</span>
    </span>

    <span class="mt-3 flex items-center gap-3 border-t border-line/80 pt-2.5">
      <span class="font-mono text-[12.5px] font-medium tabular-nums" :class="sev.text">{{ formatDelta(finding) }}</span>
      <span class="ml-auto flex items-center gap-2 font-mono text-[10px] text-muted">
        <span v-if="approved" class="flex items-center gap-1 text-under"><Icon name="check" :size="10" />APPROVED</span>
        <span v-if="dismissed" class="flex items-center gap-1"><Icon name="x" :size="10" />DISMISSED</span>
        <span>{{ finding.code_affected }}</span>
        <span
          class="rounded-[2px] px-1 leading-[14px]"
          :class="source === 'LIVE' ? 'bg-fg text-canvas font-semibold' : 'border border-line'"
        >{{ source }}</span>
      </span>
    </span>
  </button>
</template>
