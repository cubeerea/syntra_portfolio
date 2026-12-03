<script setup>
import { computed } from 'vue'
import Tip from './Tip.vue'
import { formatPct, formatUsd, fmtConf } from '../lib/metrics.js'

const props = defineProps({
  metrics: { type: Object, required: true },
  threshold: { type: Number, required: true },
  autoCount: { type: Number, required: true },
  hitlCount: { type: Number, required: true },
  ticks: { type: Array, default: () => [] }, // [{ id, conf }]
  meta: { type: Object, default: () => ({}) },
  total: { type: Number, required: true },
})
const emit = defineEmits(['update:threshold'])

const MIN = 0.7
const MAX = 0.99
const pct = (v) => `${(((v - MIN) / (MAX - MIN)) * 100).toFixed(2)}%`

const readouts = computed(() => {
  const m = props.metrics
  return [
    { key: 'precision', label: 'Precision', value: formatPct(m.precision), hint: `TP / (TP + FP) = ${m.tp} / ${m.tp + m.fp}` },
    { key: 'recall', label: 'Recall', value: formatPct(m.recall), hint: `TP / (TP + FN) = ${m.tp} / ${m.tp + m.fn}` },
    { key: 'fpr', label: 'FP rate', value: formatPct(m.fpRate), hint: `FP / (FP + TN) = ${m.fp} / ${m.fp + m.tn}. Alert-fatigue metric: clean claims flagged, plus reviewer-dismissed flags.` },
    { key: 'grounding', label: 'Verified quotes', value: formatPct(m.grounding), hint: `${m.verifiedFindings} of ${m.totalFindings} findings cite a span found verbatim in the note.` },
  ]
})

function onInput(e) {
  emit('update:threshold', Math.round(Number(e.target.value) * 100) / 100)
}
</script>

<template>
  <header class="relative z-30 flex h-16 shrink-0 items-stretch border-b border-line bg-canvas">
    <!-- identity -->
    <div class="flex min-w-[260px] shrink-0 flex-col justify-center gap-1.5 border-r border-line px-4">
      <div class="flex items-center gap-2.5">
        <h1 class="text-[13px] leading-none font-semibold tracking-[0.02em] whitespace-nowrap text-fg">
          SYNTRA <span class="text-faint">//</span> PRE-BILL AUDIT HARNESS
        </h1>
        <Tip v-if="meta.source === 'seeded'" align="start" width="w-80">
          <template #default="{ describedby }">
            <button
              type="button"
              :aria-describedby="describedby"
              class="rounded-[3px] border border-dashed border-fg-2/60 px-1.5 py-[3px] font-mono text-[9.5px] leading-none font-semibold tracking-[0.06em] text-fg-2 hover:border-fg hover:text-fg"
            >SEEDED BASELINE</button>
          </template>
          <template #content>
            <strong class="font-semibold text-fg">Baseline findings are seeded, not live model output.</strong>
            Rule-engine findings come from the real Stage 1 rules and every quote was checked by the real Stage 3 verifier,
            but the LLM findings were hand-authored offline (no API key at generation time). They include one deliberate false
            positive and one low-confidence finding. Press <span class="kbd">Enter</span> on any chart to run the live auditor.
          </template>
        </Tip>
      </div>
      <span class="text-2xs whitespace-nowrap text-muted">Unofficial proof-of-work · synthetic data, no PHI</span>
    </div>

    <!-- eval readouts -->
    <div class="flex min-w-0 flex-1 items-center gap-x-5 px-5" aria-label="Benchmark metrics">
      <div v-for="r in readouts" :key="r.key" class="flex flex-col gap-1" :title="r.hint">
        <span class="label whitespace-nowrap">{{ r.label }}</span>
        <span
          class="font-mono text-[16px] leading-none font-medium tabular-nums"
          
          aria-live="polite"
        >{{ r.value }}</span>
      </div>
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
        <label for="autonomy" class="label">Autonomy threshold</label>
        <span class="font-mono text-2xs tabular-nums text-muted"><span class="text-fg">{{ autoCount }}</span>{{ ' Auto ' }}<span class="text-faint">/</span>{{ ' ' }}<span class="text-fg">{{ hitlCount }}</span>{{ ' HITL' }}</span>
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
            aria-label="Autonomy confidence threshold, from Day-30 Copilot (0.70) to Day-90 Autopilot (0.99)"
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
