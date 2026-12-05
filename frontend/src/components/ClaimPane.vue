<script setup>
import { computed } from 'vue'
import Icon from './Icon.vue'
import Tip from './Tip.vue'
import FindingCard from './FindingCard.vue'
import { findingKey, sevOf } from '../lib/ui.js'
import { formatUsd, REVIEW } from '../lib/metrics.js'

const props = defineProps({
  encounter: { type: Object, default: null },
  findings: { type: Array, default: () => [] },
  routing: { type: Object, default: null },
  review: { type: String, default: 'pending' },
  activeKey: { type: String, default: null },
  pinnedKey: { type: String, default: null },
  live: { type: Object, default: null }, // stored live result for this encounter
  liveState: { type: Object, default: null }, // { status: 'loading'|'error', message }
  threshold: { type: Number, required: true },
  canUndo: { type: Boolean, default: false },
  flash: { type: String, default: '' },
})
const emit = defineEmits(['hover', 'pin', 'approve', 'dismiss', 'rerun', 'revert', 'undo', 'clear-error', 'show-evidence'])

const keyed = computed(() => props.findings.map((f, i) => ({ f, key: findingKey(f, i) })))
const activeFinding = computed(() => keyed.value.find((x) => x.key === props.activeKey)?.f ?? null)
const affectedBy = computed(() => {
  const m = {}
  for (const f of props.findings) (m[f.code_affected] ??= []).push(f)
  return m
})
const lines = computed(() => props.encounter?.cpt_codes ?? [])
const totalBilled = computed(() =>
  lines.value.reduce((s, l) => s + (Number(l.billed_usd) || 0) * (Number(l.units) || 1), 0),
)
const isClean = computed(() => props.findings.length === 0)
const loading = computed(() => props.liveState?.status === 'loading')
const source = computed(() => (props.live ? 'LIVE' : 'BASELINE'))
const via = computed(() => props.live?.via ?? 'API')

function lineClass(code) {
  if (activeFinding.value?.code_affected === code) return 'is-hit'
  return ''
}
function lineStyle(code) {
  const f = activeFinding.value?.code_affected === code ? activeFinding.value : null
  return f ? { '--sev': sevOf(f.severity).var } : {}
}
</script>

<template>
  <section class="@container flex min-h-0 min-w-0 flex-1 basis-0 flex-col bg-canvas xl:min-w-[440px]" aria-label="Drafted claim and audit findings">
    <div class="flex h-11 shrink-0 items-center gap-3 border-b border-line px-4 max-md:hidden sm:px-5">
      <h2 class="label">Drafted claim &amp; findings</h2>
      <span
        v-if="encounter && review !== REVIEW.PENDING"
        class="ml-auto flex items-center gap-1 text-2xs"
        :class="{
          'text-under': review === REVIEW.APPROVED,
          'text-fg-2': review === REVIEW.DISMISSED,
        }"
      >
        <Icon v-if="review === REVIEW.APPROVED" name="check" :size="12" />
        <Icon v-else-if="review === REVIEW.DISMISSED" name="x" :size="12" />
        {{ review === REVIEW.APPROVED ? (isClean ? 'Confirmed clean' : 'Approved') : 'Dismissed as false positive' }}
      </span>
    </div>

    <div v-if="!encounter" class="p-6 text-sm text-muted">No encounter selected.</div>

    <template v-else>
      <!-- routing verdict -->
      <div class="flex shrink-0 items-center gap-3 border-b border-line px-4 py-2.5 sm:px-5" role="status" aria-live="polite">
        <Tip width="w-72">
          <template #default="{ describedby }">
            <span
              tabindex="0"
              :aria-describedby="describedby"
              class="shrink-0 cursor-default rounded-[2px] px-1.5 font-mono text-[10.5px] leading-[18px] font-semibold tracking-[0.04em] whitespace-nowrap"
              :class="routing.route === 'AUTO' ? 'border border-fg/40 text-fg' : 'bg-fg-2 text-canvas'"
            >{{ routing.route === 'AUTO' ? 'AUTO-SUBMIT READY' : 'HITL REVIEW REQUIRED' }}</span>
          </template>
          <template #content><span class="font-mono text-[11px]">{{ routing.reason }}</span></template>
        </Tip>
        <span
          v-if="review !== REVIEW.PENDING"
          class="ml-auto flex items-center gap-1 text-2xs md:hidden"
          :class="review === REVIEW.APPROVED ? 'text-under' : 'text-fg-2'"
        >
          <Icon :name="review === REVIEW.APPROVED ? 'check' : 'x'" :size="12" />
          {{ review === REVIEW.APPROVED ? (isClean ? 'Confirmed clean' : 'Approved') : 'Dismissed' }}
        </span>
      </div>

      <div class="min-h-0 flex-1 overflow-y-auto">
        <!-- claim lines -->
        <div class="px-4 pt-4 sm:px-5">
          <h3 class="label mb-2">Billed claim lines</h3>
          <table class="w-full border-collapse font-mono text-[12px] tabular-nums">
            <thead>
              <tr class="border-b border-line text-left text-[10px] tracking-[0.06em] text-muted uppercase">
                <th scope="col" class="py-1.5 pr-3 pl-2.5 font-medium">CPT</th>
                <th scope="col" class="py-1.5 pr-3 font-sans font-medium">Description</th>
                <th scope="col" class="py-1.5 pr-3 font-medium @max-md:hidden">Mod</th>
                <th scope="col" class="py-1.5 pr-3 text-right font-medium">Units</th>
                <th scope="col" class="py-1.5 pr-2.5 text-right font-medium">Billed</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="(l, i) in lines"
                :key="i"
                class="claim-row border-b border-line/70 transition-colors duration-150"
                :class="lineClass(l.code)"
                :style="lineStyle(l.code)"
              >
                <td class="claim-code py-2 pr-3 pl-2.5 text-fg">{{ l.code }}</td>
                <td class="max-w-0 py-2 pr-3 font-sans text-[12px] text-fg-2">
                  <span class="block truncate" :title="l.description">{{ l.description }}</span>
                  <span v-if="l.modifiers?.length" class="mt-0.5 block font-mono text-[11px] text-muted @md:hidden">Mod {{ l.modifiers.join(', ') }}</span>
                </td>
                <td class="py-2 pr-3 @max-md:hidden" :class="l.modifiers?.length ? 'text-fg' : 'text-faint'">{{ l.modifiers?.length ? l.modifiers.join(', ') : '--' }}</td>
                <td class="py-2 pr-3 text-right text-fg-2">{{ l.units ?? 1 }}</td>
                <td class="py-2 pr-2.5 text-right text-fg">{{ formatUsd(l.billed_usd) }}</td>
              </tr>
            </tbody>
            <tfoot>
              <tr class="text-2xs text-muted">
                <td colspan="4" class="pt-2 pl-2.5 font-sans @max-md:hidden">Total</td>
                <td colspan="3" class="pt-2 pl-2.5 font-sans @md:hidden">Total</td>
                <td class="pt-2 pr-2.5 text-right text-fg-2">{{ formatUsd(totalBilled) }}</td>
              </tr>
            </tfoot>
          </table>

          <div class="mt-3 flex flex-wrap items-center gap-1.5 pl-2.5">
            <span class="mr-1 text-[10px] font-medium tracking-[0.06em] text-muted uppercase">ICD-10</span>
            <span
              v-for="c in encounter.icd10_codes"
              :key="c"
              class="rounded-[2px] border px-1.5 font-mono text-[11.5px] leading-[18px] transition-colors duration-150"
              :class="activeFinding?.code_affected === c ? 'text-fg' : affectedBy[c] ? 'border-line-strong text-fg' : 'border-line text-fg-2'"
              :style="activeFinding?.code_affected === c ? { borderColor: sevOf(activeFinding.severity).var, background: `color-mix(in oklab, ${sevOf(activeFinding.severity).var} 14%, transparent)` } : {}"
            >{{ c }}</span>
          </div>
        </div>

        <!-- live audit status -->
        <div v-if="liveState?.status === 'error'" class="mx-4 mt-4 sm:mx-5 flex items-start gap-2.5 rounded-[3px] border border-compliance/40 bg-compliance/[0.06] px-3 py-2.5 text-xs leading-relaxed" role="alert">
          <Icon name="alert" :size="14" class="mt-px text-compliance" />
          <div class="min-w-0 flex-1">
            <p class="font-medium text-compliance">{{ liveState.title }}</p>
            <p class="mt-0.5 break-words text-fg-2">{{ liveState.message }}</p>
          </div>
          <button type="button" class="rounded-[2px] p-0.5 text-muted hover:text-fg" aria-label="Dismiss error" @click="emit('clear-error')">
            <Icon name="x" :size="12" />
          </button>
        </div>
        <div v-if="live && live.llm_status !== 'ok'" class="mx-4 mt-4 sm:mx-5 flex items-start gap-2.5 rounded-[3px] border border-line-strong bg-surface px-3 py-2.5 text-xs leading-relaxed" role="status">
          <Icon name="info" :size="14" class="mt-px text-fg-2" />
          <p class="text-fg-2">
            <template v-if="live.llm_status === 'skipped_no_key'"><span class="font-medium text-fg">rules-only: backend has no API key.</span> Stage 2 (LLM) was skipped; only deterministic rule findings are shown.</template>
            <template v-else-if="live.llm_status === 'budget_exhausted'"><span class="font-medium text-fg">rules-only: monthly LLM budget reached.</span> {{ live.llm_error }} The cap is enforced in code, so the API keeps serving deterministic rule findings until the budget resets.</template>
            <template v-else-if="live.llm_status === 'budget_unavailable' || live.llm_status === 'budget_unconfigured'"><span class="font-medium text-fg">rules-only: spend ledger unavailable.</span> {{ live.llm_error }} The LLM stage fails closed when spend can't be metered.</template>
            <template v-else><span class="font-medium text-fg">LLM stage failed.</span> {{ live.llm_error || 'Unknown error' }}. Showing rule-engine findings only.</template>
          </p>
        </div>

        <!-- findings -->
        <div class="px-4 pt-5 pb-6 sm:px-5">
          <div class="mb-2 flex items-center gap-2">
            <h3 class="label">Audit findings ({{ findings.length }})</h3>
            <span class="font-mono text-[10px] text-muted">{{ source }}</span>
            <button
              v-if="live"
              type="button"
              class="-my-1.5 ml-auto flex items-center gap-1 rounded-[2px] px-1 py-1.5 text-2xs text-muted hover:text-fg"
              @click="emit('revert')"
            >
              <Icon name="revert" :size="11" /> Revert to baseline
            </button>
          </div>
          <div v-if="isClean" class="rounded-[4px] border border-dashed border-line px-4 py-5 text-[13px] leading-relaxed text-muted">
            No findings.
          </div>
          <ul v-else class="flex flex-col gap-2">
            <li v-for="x in keyed" :key="x.key">
              <FindingCard
                :finding="x.f"
                :fkey="x.key"
                :active="x.key === activeKey"
                :pinned="x.key === pinnedKey"
                :source="source"
                :approved="review === REVIEW.APPROVED"
                :dismissed="review === REVIEW.DISMISSED"
                @hover="emit('hover', $event)"
                @pin="emit('pin', $event)"
              />
              <button
                v-if="x.key === pinnedKey && x.f.quote_verified"
                type="button"
                class="mt-1 flex w-full items-center justify-end gap-1 py-1.5 text-xs text-fg-2 hover:text-fg md:hidden"
                @click="emit('show-evidence', x.key)"
              >
                View evidence in note <Icon name="chevron-right" :size="12" />
              </button>
            </li>
          </ul>
        </div>
      </div>

      <!-- action bar -->
      <div class="shrink-0 border-t border-line bg-surface px-3 pt-3 pb-2.5 sm:px-4">
        <div class="flex items-center gap-2">
          <button
            type="button"
            class="flex h-11 items-center justify-center gap-2 rounded-[3px] whitespace-nowrap bg-fg px-2.5 text-[13px] font-medium text-canvas max-xl:min-w-0 max-xl:flex-1 xl:h-8 transition-colors duration-150 hover:bg-white"
            @click="emit('approve')"
          >
            {{ isClean ? 'Confirm clean' : 'Approve' }}
            <span class="kbd !border-canvas/25 !bg-canvas/10 !text-canvas/80" aria-hidden="true">A</span>
          </button>
          <button
            type="button"
            :disabled="isClean"
            :title="isClean ? 'Nothing to dismiss on a clean chart' : 'Dismiss flags as false positive'"
            class="flex h-11 items-center justify-center gap-2 rounded-[3px] whitespace-nowrap border border-line-strong px-2.5 text-[13px] text-fg transition-colors duration-150 enabled:hover:bg-raised disabled:cursor-not-allowed max-xl:min-w-0 max-xl:flex-1 xl:h-8 disabled:opacity-40"
            @click="emit('dismiss')"
          >
            Dismiss
            <span class="kbd" aria-hidden="true">R</span>
          </button>
          <button
            type="button"
            :disabled="loading"
            class="flex h-11 items-center justify-center gap-2 rounded-[3px] whitespace-nowrap border border-line-strong px-2.5 text-[13px] text-fg transition-colors duration-150 enabled:hover:bg-raised disabled:cursor-wait max-xl:min-w-0 max-xl:flex-1 xl:h-8"
            @click="emit('rerun')"
          >
            <span v-if="loading" class="size-3 rounded-full border-[1.5px] border-fg-2 border-t-transparent animate-[spin_0.7s_linear_infinite]" aria-hidden="true" />
            <Icon v-else name="bolt" :size="12" />
            <span class="max-xl:hidden">{{ loading ? 'Auditing…' : 'Re-run live audit' }}</span><span class="xl:hidden">{{ loading ? 'Auditing…' : 'Re-run' }}</span>
            <span class="kbd" aria-hidden="true">↵</span>
          </button>
          <button
            type="button"
            :disabled="!canUndo"
            title="Undo last review action (U)"
            class="flex h-11 items-center justify-center gap-1.5 rounded-[3px] px-1.5 text-xs text-muted max-xl:w-11 max-xl:border max-xl:border-line-strong xl:ml-auto xl:h-8 transition-colors duration-150 enabled:hover:text-fg disabled:opacity-40"
            aria-label="Undo last review action"
            @click="emit('undo')"
          >
            <Icon name="undo" :size="12" /><span class="hidden min-[1400px]:inline">Undo</span> <span class="kbd max-xl:hidden" aria-hidden="true">U</span>
          </button>
        </div>
        <div v-if="flash || live" class="mt-2.5 flex min-h-5 items-center text-[11px] text-muted">
          <span class="ml-auto truncate" role="status" aria-live="polite">
            <span v-if="flash" class="text-fg-2">{{ flash }}</span>
            <Tip v-else-if="live" placement="top" align="end" width="w-64">
              <template #default="{ describedby }">
                <button type="button" :aria-describedby="describedby" class="flex items-center gap-1.5 rounded-[2px] border border-line-strong px-1.5 font-mono text-[11px] leading-[18px] text-fg">
                  {{ live.client_ms }}ms via {{ via }}
                </button>
              </template>
              <template #content>
                <span class="block font-mono text-[11px] leading-5">
                  <span class="flex justify-between"><span class="text-muted">client round-trip</span><span class="text-fg">{{ live.client_ms }}ms</span></span>
                  <span class="flex justify-between"><span class="text-muted">server total</span><span class="text-fg">{{ live.latency_ms ?? '—' }}ms</span></span>
                  <span v-for="(v, k) in live.stage_timings_ms ?? {}" :key="k" class="flex justify-between"><span class="text-muted">· {{ k }}</span><span class="text-fg-2">{{ v }}ms</span></span>
                  <span class="mt-1 flex justify-between border-t border-line pt-1"><span class="text-muted">model</span><span class="text-fg-2">{{ live.model ?? '—' }}</span></span>
                  <span class="flex justify-between"><span class="text-muted">llm_status</span><span class="text-fg-2">{{ live.llm_status }}</span></span>
                  <template v-if="live.budget">
                    <span v-if="live.budget.call_cost_usd != null" class="mt-1 flex justify-between border-t border-line pt-1"><span class="text-muted">call cost</span><span class="text-fg-2">${{ live.budget.call_cost_usd.toFixed(5) }}</span></span>
                    <span class="flex justify-between" :class="live.budget.call_cost_usd == null && 'mt-1 border-t border-line pt-1'"><span class="text-muted">budget {{ live.budget.period }}</span><span class="text-fg-2">${{ live.budget.spent_usd.toFixed(4) }} / ${{ live.budget.cap_usd.toFixed(2) }}</span></span>
                  </template>
                </span>
              </template>
            </Tip>
          </span>
        </div>
      </div>
    </template>
  </section>
</template>

<style scoped>
.claim-row.is-hit {
  background: color-mix(in oklab, var(--sev) 10%, transparent);
}
/* severity bar on the cell, not the <tr> (Safari drops box-shadow on rows) */
.claim-row.is-hit > .claim-code {
  box-shadow: inset 2px 0 0 var(--sev);
}
</style>
