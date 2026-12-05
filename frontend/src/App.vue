<script setup>
import { computed, reactive, ref, watch, onMounted, onBeforeUnmount } from 'vue'
import benchmark from './data/benchmark_25.json'
import TelemetryBar from './components/TelemetryBar.vue'
import QueueRail from './components/QueueRail.vue'
import EvidencePane from './components/EvidencePane.vue'
import ClaimPane from './components/ClaimPane.vue'
import {
  REVIEW, computeMetrics, currentFindings, routeEncounter, filterEncounters, reviewOf,
  toApiEncounter, formatUsd,
} from './lib/metrics.js'
import { findingKey, displayId, SPECIALTY_ABBR } from './lib/ui.js'
import { useMediaQuery } from './lib/media.js'
import Icon from './components/Icon.vue'

const meta = benchmark.meta ?? {}
const encounters = benchmark.encounters ?? []
const ids = new Set(encounters.map((e) => e.encounter_id))
const API_URL = (import.meta.env.VITE_AUDIT_API_URL ?? '').trim()
const TIMEOUT_MS = 20_000
const DEFAULT_THRESHOLD = 0.9

// ---------------- persistence ----------------
const STORAGE_KEY = 'syntra-harness:v1'
const fingerprint = `${meta.generated_at ?? ''}|${encounters.length}`
function loadSaved() {
  try {
    const s = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? 'null')
    if (!s || s.fingerprint !== fingerprint) return {}
    return s
  } catch {
    return {}
  }
}
const saved = loadSaved()
const onlyKnown = (obj) => Object.fromEntries(Object.entries(obj ?? {}).filter(([k]) => ids.has(k)))

const threshold = ref(typeof saved.threshold === 'number' ? saved.threshold : DEFAULT_THRESHOLD)
const reviews = reactive(onlyKnown(saved.reviews))
const liveById = reactive(onlyKnown(saved.live))
const view = ref(saved.view === 'raw' ? 'raw' : 'soap')

watch(
  [threshold, reviews, liveById, view],
  () => {
    try {
      localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({ fingerprint, threshold: threshold.value, reviews, live: liveById, view: view.value }),
      )
    } catch {
      /* storage full or disabled: session still works in memory */
    }
  },
  { deep: true },
)

// ---------------- layout ----------------
// >= xl (1280): queue | note | claim side by side.
// md..xl (768-1279): Queue tab, or an Audit tab with note | claim side by side.
// < md: one pane at a time (Queue / Note / Claim) behind a bottom tab bar.
const isDesktop = useMediaQuery('(min-width: 1280px)')
const isSplit = useMediaQuery('(min-width: 768px)')
const tab = ref('queue') // 'queue' | 'note' | 'claim'
const TABS = [
  { key: 'queue', label: 'Queue', icon: 'list', show: '' },
  { key: 'note', label: 'Note', icon: 'note', show: 'md:hidden' },
  { key: 'claim', label: 'Claim', icon: 'receipt', show: 'md:hidden' },
  { key: 'audit', label: 'Audit', icon: 'receipt', show: 'max-md:hidden' },
]
const tabActive = (k) => (k === 'audit' ? tab.value !== 'queue' : tab.value === k)
// which panes are hidden below xl, per tab
const paneClass = computed(() => ({
  queue: tab.value === 'queue' ? '' : 'max-xl:hidden',
  note: tab.value === 'queue' ? 'max-xl:hidden' : tab.value === 'claim' ? 'max-md:hidden' : '',
  claim: tab.value === 'queue' ? 'max-xl:hidden' : tab.value === 'note' ? 'max-md:hidden' : '',
}))
function setTab(t) {
  if (t === 'audit') t = 'claim'
  hoverKey.value = null // touch has no mouseleave: drop sticky hover between panes
  tab.value = t
}
function openFromQueue(id) {
  selectedId.value = id
  if (!isDesktop.value) setTab('claim')
}
function showEvidence(key) {
  pinnedKey.value = key
  view.value = 'soap'
  setTab('note')
}

// ---------------- derived state ----------------
const filter = ref('all')
const selectedId = ref(encounters[0]?.encounter_id ?? null)
const hoverKey = ref(null)
const pinnedKey = ref(null)
const undoStack = ref([])
const liveState = reactive({}) // id -> { status: 'loading'|'error', title, message }
const flash = ref('')

const findingsById = computed(() =>
  Object.fromEntries(encounters.map((e) => [e.encounter_id, currentFindings(e, liveById)])),
)
const routingById = computed(() =>
  Object.fromEntries(encounters.map((e) => [e.encounter_id, routeEncounter(findingsById.value[e.encounter_id], threshold.value)])),
)
const metrics = computed(() => computeMetrics(encounters, { liveById, reviews }))
const filterOpts = computed(() => ({ liveById, reviews, threshold: threshold.value }))
const counts = computed(() => ({
  all: encounters.length,
  flagged: filterEncounters(encounters, 'flagged', filterOpts.value).length,
  clean: filterEncounters(encounters, 'clean', filterOpts.value).length,
  hitl: filterEncounters(encounters, 'hitl', filterOpts.value).length,
}))
const visible = computed(() => filterEncounters(encounters, filter.value, filterOpts.value))
const rows = computed(() =>
  visible.value.map((enc) => ({
    enc,
    route: routingById.value[enc.encounter_id].route,
    review: reviewOf(reviews, enc.encounter_id),
    severities: findingsById.value[enc.encounter_id].map((f) => f.severity),
    live: !!liveById[enc.encounter_id],
  })),
)
const autoCount = computed(() => Object.values(routingById.value).filter((r) => r.route === 'AUTO').length)
const ticks = computed(() =>
  Object.entries(routingById.value)
    .filter(([, r]) => r.minConfidence !== null && r.allVerified)
    .map(([id, r]) => ({ id, conf: r.minConfidence })),
)

const position = computed(() => {
  const i = visible.value.findIndex((e) => e.encounter_id === selectedId.value)
  return i === -1 ? null : { i, n: visible.value.length }
})

const selected = computed(() => encounters.find((e) => e.encounter_id === selectedId.value) ?? null)
const selFindings = computed(() => (selected.value ? findingsById.value[selected.value.encounter_id] : []))
const selRouting = computed(() => (selected.value ? routingById.value[selected.value.encounter_id] : null))
const selReview = computed(() => reviewOf(reviews, selectedId.value))
const activeKey = computed(() => hoverKey.value ?? pinnedKey.value)

function defaultPin() {
  const list = selFindings.value
  const i = list.findIndex((f) => f.quote_verified)
  pinnedKey.value = list.length ? findingKey(list[i === -1 ? 0 : i], i === -1 ? 0 : i) : null
}
watch(selectedId, () => {
  hoverKey.value = null
  defaultPin()
}, { immediate: true })

watch(filter, () => {
  if (!visible.value.some((e) => e.encounter_id === selectedId.value)) {
    selectedId.value = visible.value[0]?.encounter_id ?? selectedId.value
  }
})

// ---------------- actions ----------------
let flashTimer = null
function say(msg) {
  flash.value = msg
  clearTimeout(flashTimer)
  flashTimer = setTimeout(() => (flash.value = ''), 2600)
}

function move(delta) {
  const list = visible.value
  if (!list.length) return
  const i = list.findIndex((e) => e.encounter_id === selectedId.value)
  const j = i === -1 ? 0 : Math.min(list.length - 1, Math.max(0, i + delta))
  selectedId.value = list[j].encounter_id
}

function setReview(id, state) {
  if (state === REVIEW.PENDING) delete reviews[id]
  else reviews[id] = state
}

/** Apply a review, record undo, then advance to the next chart in the current filter. */
function review(state) {
  const enc = selected.value
  if (!enc) return
  const id = enc.encounter_id
  const before = visible.value.map((e) => e.encounter_id)
  const idx = before.indexOf(id)
  undoStack.value.push({ id, prev: reviewOf(reviews, id) })
  if (undoStack.value.length > 50) undoStack.value.shift()
  setReview(id, state)

  const after = visible.value.map((e) => e.encounter_id)
  const stillIdx = after.indexOf(id)
  let next = id
  if (stillIdx !== -1) next = after[stillIdx + 1] ?? id
  else if (after.length) next = after[Math.min(Math.max(idx, 0), after.length - 1)]
  selectedId.value = next
}

function approve() {
  const enc = selected.value
  if (!enc) return
  const f = selFindings.value
  const usd = f.reduce((s, x) => s + (Number(x.dollar_impact) || 0), 0)
  review(REVIEW.APPROVED)
  say(f.length ? `Approved ${displayId(enc.encounter_id)}: ${f.length} fix${f.length > 1 ? 'es' : ''}, ${formatUsd(usd)}` : `Confirmed ${displayId(enc.encounter_id)} clean`)
}

function dismiss() {
  const enc = selected.value
  if (!enc) return
  if (!selFindings.value.length) {
    say('Nothing to dismiss: chart has no findings')
    return
  }
  review(REVIEW.DISMISSED)
  say(`Dismissed ${displayId(enc.encounter_id)} as false positive`)
}

function undo() {
  const last = undoStack.value.pop()
  if (!last) {
    say('Nothing to undo')
    return
  }
  setReview(last.id, last.prev)
  if (!visible.value.some((e) => e.encounter_id === last.id)) filter.value = 'all'
  selectedId.value = last.id
  say(`Undid review on ${displayId(last.id)}`)
}

function resetSession() {
  for (const k of Object.keys(reviews)) delete reviews[k]
  for (const k of Object.keys(liveById)) delete liveById[k]
  for (const k of Object.keys(liveState)) delete liveState[k]
  undoStack.value = []
  threshold.value = DEFAULT_THRESHOLD
  filter.value = 'all'
  view.value = 'soap'
  selectedId.value = encounters[0]?.encounter_id ?? null
  defaultPin()
  say('Session reset')
}

function viaLabel(url) {
  try {
    const u = new URL(url)
    if (u.hostname.includes('lambda-url')) return 'AWS Lambda'
    return u.host
  } catch {
    return 'API'
  }
}

class LiveError extends Error {
  constructor(title, message) {
    super(message)
    this.title = title
  }
}

async function runLive() {
  const enc = selected.value
  if (!enc) return
  const id = enc.encounter_id
  if (liveState[id]?.status === 'loading') return
  if (!API_URL) {
    liveState[id] = {
      status: 'error',
      title: 'Live audit not configured',
      message: 'VITE_AUDIT_API_URL is not set. Add it to frontend/.env.development (or .env.production) and restart Vite. Baseline findings are unchanged.',
    }
    return
  }
  liveState[id] = { status: 'loading' }
  const ctrl = new AbortController()
  const timer = setTimeout(() => ctrl.abort(), TIMEOUT_MS)
  const t0 = performance.now()
  try {
    const res = await fetch(API_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ encounter: toApiEncounter(enc) }),
      signal: ctrl.signal,
    })
    let body = null
    try {
      body = await res.json()
    } catch {
      body = null
    }
    const clientMs = Math.round(performance.now() - t0)
    if (res.status === 429) {
      const retry = Number(res.headers.get('Retry-After') ?? body?.retry_after_s) || null
      const scopes = {
        ip: `this client's limit of ${body?.limit ?? 10} audits per minute`,
        container: `the per-instance limit of ${body?.limit ?? 20} audits per minute`,
        global_minute: `the global limit of ${body?.limit ?? 30} audits per minute`,
        global_day: `the global daily limit of ${body?.limit ?? 1000} audits`,
      }
      const what = scopes[body?.scope] ?? 'the audit API rate limit'
      const when = retry ? ` Try again in ${retry > 120 ? `${Math.ceil(retry / 3600)}h` : `${retry}s`}.` : ' Wait a moment, then press Enter again.'
      throw new LiveError('Rate limited (HTTP 429)', `Hit ${what}.${when} Baseline findings are unchanged.`)
    }
    if (!res.ok) {
      throw new LiveError(`Audit API error (HTTP ${res.status})`, body?.error ?? body?.message ?? (res.statusText || 'Unexpected response from the audit API.'))
    }
    if (!body || !Array.isArray(body.findings)) {
      throw new LiveError('Malformed response', 'The audit API responded without a findings array. Baseline findings are unchanged.')
    }
    liveById[id] = {
      findings: body.findings,
      model: body.model ?? null,
      llm_status: body.llm_status ?? 'ok',
      llm_error: body.llm_error ?? null,
      budget: body.budget ?? null,
      latency_ms: body.latency_ms ?? null,
      stage_timings_ms: body.stage_timings_ms ?? null,
      client_ms: clientMs,
      via: viaLabel(API_URL),
      at: new Date().toISOString(),
    }
    delete liveState[id]
    const hadReview = reviewOf(reviews, id) !== REVIEW.PENDING
    if (hadReview) setReview(id, REVIEW.PENDING)
    if (selectedId.value === id) defaultPin()
    if (hadReview) say('Live findings loaded: review reset to pending')
  } catch (e) {
    let title = e.title ?? 'Live audit failed'
    let message = e.message
    if (e.name === 'AbortError') {
      title = 'Live audit timed out'
      message = `No response within ${TIMEOUT_MS / 1000}s from ${API_URL}. Baseline findings are unchanged.`
    } else if (e instanceof TypeError) {
      title = 'Could not reach the audit API'
      message = `Network error calling ${API_URL}. Check the backend is running (python backend/local_server.py) and that CORS allows this origin.`
    }
    liveState[id] = { status: 'error', title, message }
  } finally {
    clearTimeout(timer)
  }
}

function clearError() {
  if (selectedId.value) delete liveState[selectedId.value]
}

function revertLive() {
  const id = selectedId.value
  if (!liveById[id]) return
  delete liveById[id]
  if (reviewOf(reviews, id) !== REVIEW.PENDING) setReview(id, REVIEW.PENDING)
  defaultPin()
  say(`Reverted ${displayId(id)} to baseline findings`)
}

// ---------------- hotkeys ----------------
function onKey(e) {
  if (e.metaKey || e.ctrlKey || e.altKey) return
  const t = e.target instanceof Element ? e.target : null
  if (t?.closest('input, textarea, select, [contenteditable=""], [contenteditable="true"]')) return
  const k = e.key
  if (k === 'Enter') {
    // let Enter activate ordinary focused buttons; queue rows forward Enter to re-run
    if (t?.closest('button') && !t.closest('[data-enc]')) return
    e.preventDefault()
    if (!e.repeat) runLive()
    return
  }
  const once = (fn) => {
    e.preventDefault()
    if (!e.repeat) fn()
  }
  switch (k) {
    case 'a': case 'A': return once(approve)
    case 'r': case 'R': return once(dismiss)
    case 'u': case 'U': return once(undo)
    case '1': return once(() => (view.value = 'soap'))
    case '2': return once(() => (view.value = 'raw'))
    case 'j': case 'J': case 'ArrowDown':
      e.preventDefault()
      return move(1)
    case 'k': case 'K': case 'ArrowUp':
      e.preventDefault()
      return move(-1)
  }
}
onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKey)
  clearTimeout(flashTimer)
})
</script>

<template>
  <div class="flex h-dvh flex-col overflow-hidden">
    <TelemetryBar
      v-model:threshold="threshold"
      :metrics="metrics"
      :auto-count="autoCount"
      :ticks="ticks"
      :total="encounters.length"
    />
    <!-- small screens: current chart + prev/next, on the detail tabs -->
    <div
      v-if="selected && tab !== 'queue'"
      class="flex h-11 shrink-0 items-center gap-1 border-b border-line bg-surface px-1.5 xl:hidden"
    >
      <button
        type="button"
        class="flex size-10 items-center justify-center rounded-[3px] text-fg-2 hover:bg-raised hover:text-fg disabled:opacity-30"
        :disabled="!position || position.i === 0"
        aria-label="Previous chart"
        @click="move(-1)"
      >
        <Icon name="chevron-left" :size="16" />
      </button>
      <button type="button" class="flex min-w-0 flex-1 items-center justify-center gap-2 rounded-[3px] py-2" @click="setTab('queue')">
        <span class="font-mono text-[13px] text-fg">{{ displayId(selected.encounter_id) }}</span>
        <span class="rounded-[2px] border border-line px-1 font-mono text-[10px] leading-[14px] text-muted">{{ SPECIALTY_ABBR[selected.specialty] ?? selected.specialty }}</span>
        <span
          class="rounded-[2px] px-1 font-mono text-[10px] leading-[14px] font-semibold tracking-[0.04em]"
          :class="selRouting?.route === 'AUTO' ? 'border border-line-strong text-muted' : 'bg-fg-2 text-canvas'"
        >{{ selRouting?.route }}</span>
        <span v-if="position" class="font-mono text-[11px] tabular-nums text-muted">{{ position.i + 1 }}/{{ position.n }}</span>
      </button>
      <button
        type="button"
        class="flex size-10 items-center justify-center rounded-[3px] text-fg-2 hover:bg-raised hover:text-fg disabled:opacity-30"
        :disabled="!position || position.i === position.n - 1"
        aria-label="Next chart"
        @click="move(1)"
      >
        <Icon name="chevron-right" :size="16" />
      </button>
    </div>

    <main class="flex min-h-0 flex-1">
      <QueueRail
        :class="paneClass.queue"
        v-model:filter="filter"
        :rows="rows"
        :counts="counts"
        :selected-id="selectedId"
        :threshold="threshold"
        @select="openFromQueue"
        @reset="resetSession"
      />
      <EvidencePane
        v-model:view="view"
        :class="paneClass.note"
        :shown="isDesktop || tab === 'note' || (isSplit && tab !== 'queue')"
        :encounter="selected"
        :findings="selFindings"
        :active-key="activeKey"
        :scroll-key="pinnedKey"
        @hover="hoverKey = $event"
        @pin="pinnedKey = $event"
      />
      <ClaimPane
        :class="paneClass.claim"
        :encounter="selected"
        :findings="selFindings"
        :routing="selRouting"
        :review="selReview"
        :active-key="activeKey"
        :pinned-key="pinnedKey"
        :live="selected ? liveById[selected.encounter_id] ?? null : null"
        :live-state="selected ? liveState[selected.encounter_id] ?? null : null"
        :threshold="threshold"
        :can-undo="undoStack.length > 0"
        :flash="flash"
        @hover="hoverKey = $event"
        @pin="pinnedKey = $event"
        @approve="approve"
        @dismiss="dismiss"
        @rerun="runLive"
        @revert="revertLive"
        @undo="undo"
        @clear-error="clearError"
        @show-evidence="showEvidence"
      />
    </main>

    <!-- small screens: pane switcher -->
    <nav class="pb-safe shrink-0 border-t border-line bg-canvas xl:hidden" aria-label="Panes">
      <div class="grid grid-cols-3 md:grid-cols-2" role="tablist">
        <button
          v-for="t in TABS"
          :key="t.key"
          type="button"
          role="tab"
          :aria-selected="tabActive(t.key)"
          class="relative flex h-14 flex-col items-center justify-center gap-1 text-[11px] font-medium transition-colors duration-150"
          :class="[t.show, tabActive(t.key) ? 'text-fg' : 'text-muted hover:text-fg-2']"
          @click="setTab(t.key)"
        >
          <span v-if="tabActive(t.key)" class="absolute inset-x-6 top-0 h-px bg-fg" aria-hidden="true" />
          <Icon :name="t.icon" :size="18" />
          <span class="flex items-center gap-1">
            {{ t.label }}
            <span
              v-if="(t.key === 'claim' || t.key === 'audit') && selFindings.length"
              class="min-w-4 rounded-full bg-fg-2 px-1 font-mono text-[9.5px] leading-[14px] text-canvas tabular-nums"
              :aria-label="`${selFindings.length} findings`"
            >{{ selFindings.length }}</span>
          </span>
        </button>
      </div>
    </nav>
  </div>
</template>
