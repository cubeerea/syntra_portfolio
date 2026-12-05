<script setup>
import { ref, watch, nextTick, onBeforeUnmount } from 'vue'
import Icon from './Icon.vue'
import { SPECIALTY_ABBR, displayId } from '../lib/ui.js'
import { REVIEW } from '../lib/metrics.js'

const props = defineProps({
  rows: { type: Array, required: true }, // [{ enc, route, review, severities, live }]
  filter: { type: String, required: true },
  counts: { type: Object, required: true },
  selectedId: { type: String, default: null },
  threshold: { type: Number, required: true },
})
const emit = defineEmits(['select', 'update:filter', 'reset'])

const FILTERS = [
  { key: 'all', label: 'All' },
  { key: 'flagged', label: 'Flagged' },
  { key: 'clean', label: 'Clean Controls' },
  { key: 'hitl', label: 'HITL Pending' },
]

const list = ref(null)
watch(
  () => props.selectedId,
  async (id) => {
    await nextTick()
    list.value?.querySelector(`[data-enc="${CSS.escape(id ?? '')}"]`)?.scrollIntoView({ block: 'nearest' })
  },
)

// two-step reset, no modal
const confirming = ref(false)
let timer = null
function onReset() {
  if (!confirming.value) {
    confirming.value = true
    clearTimeout(timer)
    timer = setTimeout(() => (confirming.value = false), 3500)
    return
  }
  confirming.value = false
  emit('reset')
}
onBeforeUnmount(() => clearTimeout(timer))

const REVIEW_LABEL = {
  [REVIEW.PENDING]: 'Pending',
  [REVIEW.APPROVED]: 'Approved',
  [REVIEW.DISMISSED]: 'Dismissed',
}
function onRowKey(e) {
  // Enter on a row re-runs the audit via the global hotkey; don't also "click" the row.
  if (e.key === 'Enter') e.preventDefault()
}
</script>

<template>
  <nav class="flex min-h-0 w-full shrink-0 flex-col bg-canvas xl:w-[260px] xl:border-r xl:border-line" aria-label="Encounter triage queue">
    <div class="flex items-center justify-between px-4 pt-3 pb-2">
      <h2 class="label">Queue</h2>
      <span class="font-mono text-2xs tabular-nums text-muted">{{ rows.length }} / {{ counts.all }} charts</span>
    </div>

    <div class="grid grid-cols-2 gap-1.5 px-3 pb-3 sm:grid-cols-4 xl:grid-cols-2 xl:gap-1" role="group" aria-label="Filter encounters">
      <button
        v-for="f in FILTERS"
        :key="f.key"
        type="button"
        :aria-pressed="filter === f.key"
        :aria-label="`Show ${f.label}: ${counts[f.key]} encounters`"
        class="flex h-9 items-center justify-between rounded-[3px] border px-2.5 text-xs xl:h-7 xl:px-2 transition-colors duration-150"
        :class="filter === f.key
          ? 'border-fg/80 bg-fg text-canvas'
          : 'border-line text-fg-2 hover:border-line-strong hover:bg-surface hover:text-fg'"
        @click="emit('update:filter', f.key)"
      >
        <span class="truncate font-medium">{{ f.label }}</span>
        <span class="ml-1 font-mono text-[11px] tabular-nums" :class="filter === f.key ? 'text-canvas/70' : 'text-muted'">{{ counts[f.key] }}</span>
      </button>
    </div>

    <ul ref="list" class="min-h-0 flex-1 overflow-y-auto border-t border-line">
      <li v-for="row in rows" :key="row.enc.encounter_id">
        <button
          type="button"
          :data-enc="row.enc.encounter_id"
          :aria-current="row.enc.encounter_id === selectedId ? 'true' : undefined"
          class="group relative flex w-full flex-col gap-1.5 border-b border-line/70 px-4 py-3 text-left xl:py-2.5 transition-colors duration-100 focus-visible:-outline-offset-2"
          :class="row.enc.encounter_id === selectedId ? 'bg-raised' : 'hover:bg-surface'"
          @click="emit('select', row.enc.encounter_id)"
          @keydown="onRowKey"
        >
          <span
            v-if="row.enc.encounter_id === selectedId"
            class="absolute inset-y-0 left-0 w-px bg-fg"
            aria-hidden="true"
          />
          <span class="flex items-center justify-between gap-2">
            <span
              class="truncate font-mono text-[12px] leading-4"
              :class="[
                row.enc.encounter_id === selectedId ? 'text-fg' : 'text-fg-2',
                row.review === 'dismissed' ? 'line-through decoration-faint' : '',
              ]"
            >{{ displayId(row.enc.encounter_id) }}</span>
            <span
              class="shrink-0 rounded-[2px] px-1 py-px font-mono text-[10px] leading-[14px] font-semibold tracking-[0.04em]"
              :class="row.route === 'AUTO' ? 'border border-line-strong text-muted' : 'bg-fg-2 text-canvas'"
              :title="row.route === 'AUTO' ? 'Auto-submit ready at current threshold' : 'Routed to human review at current threshold'"
            >{{ row.route }}</span>
          </span>
          <span class="flex items-center gap-2 text-2xs">
            <span class="rounded-[2px] border border-line px-1 font-mono text-[10px] leading-[14px] text-muted" :title="row.enc.specialty">
              {{ SPECIALTY_ABBR[row.enc.specialty] ?? row.enc.specialty }}
            </span>
            <span v-if="row.severities.length" class="text-muted">{{ row.severities.length }} finding{{ row.severities.length === 1 ? '' : 's' }}</span>
            <span v-if="row.live" class="font-mono text-[10px] text-fg-2">LIVE</span>
            <span
              v-if="row.review !== 'pending'"
              class="ml-auto flex items-center gap-1"
              :class="{
                'text-under': row.review === 'approved',
                'text-muted': row.review === 'dismissed',
              }"
            >
              <Icon v-if="row.review === 'approved'" name="check" :size="11" />
              <Icon v-else-if="row.review === 'dismissed'" name="x" :size="11" />
              {{ row.review === 'approved' && !row.severities.length ? 'Confirmed' : REVIEW_LABEL[row.review] }}
            </span>
          </span>
        </button>
      </li>
      <li v-if="!rows.length" class="px-4 py-6 text-xs leading-relaxed text-muted">
        <template v-if="filter === 'hitl'">
          HITL queue is clear at threshold <span class="font-mono text-fg-2">{{ threshold.toFixed(2) }}</span>.
          Raise the threshold to route more charts to review.
        </template>
        <template v-else>No encounters match this filter.</template>
      </li>
    </ul>

    <!-- session -->
    <div class="border-t border-line px-4 py-3">
      <button
        type="button"
        class="flex w-full items-center justify-center gap-1.5 rounded-[3px] border px-2 py-2.5 text-xs xl:py-1.5 transition-colors duration-150"
        :class="confirming ? 'border-compliance/60 text-compliance hover:bg-compliance/10' : 'border-line text-muted hover:border-line-strong hover:text-fg'"
        @click="onReset"
      >
        <Icon name="reset" :size="12" />
        {{ confirming ? 'Click again to clear all reviews' : 'Reset session' }}
      </button>
    </div>
  </nav>
</template>
