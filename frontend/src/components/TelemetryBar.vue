<script setup>
import { computed } from 'vue'
import Tip from './Tip.vue'
import { formatPct, formatUsd, fmtConf } from '../lib/metrics.js'

const props = defineProps({
  metrics: { type: Object, required: true },
  threshold: { type: Number, required: true },
  autoCount: { type: Number, required: true },
  ticks: { type: Array, default: () => [] }, // [{ id, conf }]
  total: { type: Number, required: true },
})
const emit = defineEmits(['update:threshold'])

const MIN = 0.7
const MAX = 0.99
const pct = (v) => `${(((v - MIN) / (MAX - MIN)) * 100).toFixed(2)}%`

const readouts = computed(() => {
  const m = props.metrics
  return [
    { key: 'precision', label: 'Precision', value: formatPct(m.precision), matrix: `TP / (TP + FP) = ${m.tp} / ${m.tp + m.fp}` },
    { key: 'recall', label: 'Recall', value: formatPct(m.recall), matrix: `TP / (TP + FN) = ${m.tp} / ${m.tp + m.fn}` },
    { key: 'fpr', label: 'FP rate', value: formatPct(m.fpRate), hint: `FP / (FP + TN) = ${m.fp} / ${m.fp + m.tn}. Alert-fatigue metric: clean claims flagged, plus reviewer-dismissed flags.` },
    { key: 'grounding', label: 'Verified quotes', value: formatPct(m.grounding), hint: `${m.verifiedFindings} of ${m.totalFindings} findings cite a span found verbatim in the note.` },
  ]
})

const confusion = computed(() => [['TP', props.metrics.tp], ['FP', props.metrics.fp], ['FN', props.metrics.fn], ['TN', props.metrics.tn]])

function onInput(e) {
  emit('update:threshold', Math.round(Number(e.target.value) * 100) / 100)
}
</script>

<template>
  <header class="relative z-30 flex h-16 shrink-0 items-stretch border-b border-line bg-canvas">
    <!-- identity -->
    <div class="flex shrink-0 items-center border-r border-line px-4">
      <h1 class="text-[13px] leading-none font-semibold tracking-[0.02em] whitespace-nowrap text-fg">
        SYNTRA <span class="text-faint">//</span> PRE-BILL AUDIT HARNESS
      </h1>
    </div>

    <!-- eval readouts -->
    <div class="flex min-w-0 flex-1 items-center gap-x-5 px-5" aria-label="Benchmark metrics">
      <template v-for="r in readouts" :key="r.key">
        <Tip v-if="r.matrix" width="w-56">
          <template #default="{ describedby }">
            <div class="flex cursor-default flex-col gap-1" tabindex="0" :aria-describedby="describedby">
              <span class="label whitespace-nowrap">{{ r.label }}</span>
              <span class="font-mono text-[16px] leading-none font-medium tabular-nums" aria-live="polite">{{ r.value }}</span>
            </div>
          </template>
          <template #content>
            <span class="mb-2 block font-mono text-[11px] text-fg-2">{{ r.matrix }}</span>
            <span class="grid grid-cols-2 gap-px overflow-hidden rounded-[3px] border border-line bg-line font-mono text-[11px] tabular-nums">
              <span v-for="c in confusion" :key="c[0]" class="flex items-center justify-between bg-raised px-2 py-1">
                <span class="text-muted">{{ c[0] }}</span><span class="text-fg">{{ c[1] }}</span>
              </span>
            </span>
            <span class="mt-2 block text-[10.5px] text-muted">Encounter-level, {{ total }} charts</span>
          </template>
        </Tip>
        <div v-else class="flex flex-col gap-1" :title="r.hint">
          <span class="label whitespace-nowrap">{{ r.label }}</span>
          <span class="font-mono text-[16px] leading-none font-medium tabular-nums" aria-live="polite">{{ r.value }}</span>
        </div>
      </template>
      <div class="flex flex-col gap-1 border-l border-line pl-5" title="Σ dollar impact of approved findings: revenue recovered + denials/clawbacks prevented">
        <span class="label whitespace-nowrap">Net impact</span>
        <span class="font-mono text-[16px] leading-none font-medium tabular-nums" :class="metrics.netUsd > 0 ? 'text-under' : 'text-fg'" aria-live="polite">
          {{ formatUsd(metrics.netUsd) }}
        </span>
      </div>

    </div>

    <!-- autonomy gate -->
    <div class="flex w-[340px] shrink-0 flex-col justify-center gap-1 border-l border-line px-5">
      <div class="flex items-baseline justify-between">
        <label for="autonomy" class="label">Confidence threshold</label>
      </div>
      <div class="flex items-center gap-3">
        <div class="relative flex-1">
          <!-- each tick = one flagged chart's min confidence (verified quotes only) -->
          <div class="pointer-events-none absolute inset-x-[5px] -top-[1px] h-[5px]" aria-hidden="true">
            <span
              v-for="t in ticks"
              :key="t.id"
              class="absolute top-0 h-[5px] w-px"
              :class="t.conf > threshold + 1e-9 ? 'bg-fg/80' : 'bg-faint'"
              :style="{ left: pct(Math.min(MAX, Math.max(MIN, t.conf))) }"
            />
          </div>
          <input
            id="autonomy"
            type="range"
            class="slider block w-full"
            :min="MIN"
            :max="MAX"
            step="0.01"
            :value="threshold"
            :style="{ '--pct': pct(threshold) }"
            aria-label="Confidence threshold, from Day-30 Copilot (0.70) to Day-90 Autopilot (0.99)"
            :aria-valuetext="`${fmtConf(threshold)}: ${autoCount} of ${total} charts auto-submit`"
            @input="onInput"
          />
        </div>
        <output for="autonomy" class="w-9 text-right font-mono text-[15px] leading-none font-medium tabular-nums text-fg">{{ fmtConf(threshold) }}</output>
      </div>
      <div class="flex justify-between pr-12 text-[10px] leading-none text-muted">
        <span>Day-30 Copilot</span>
        <span>Day-90 Autopilot</span>
      </div>
    </div>
  </header>
</template>
