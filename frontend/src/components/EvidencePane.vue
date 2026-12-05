<script setup>
import { computed, ref, watch, nextTick } from 'vue'
import Icon from './Icon.vue'
import { findQuoteRange, segmentText, parseSoapSections, tokenizeRaw } from '../lib/text.js'
import { findingKey, sevOf, displayId } from '../lib/ui.js'

const props = defineProps({
  encounter: { type: Object, default: null },
  findings: { type: Array, default: () => [] },
  activeKey: { type: String, default: null }, // hovered ?? pinned
  scrollKey: { type: String, default: null }, // pinned only: drives smooth scroll
  view: { type: String, default: 'soap' },
  shown: { type: Boolean, default: true }, // false while hidden behind a mobile tab
})
const emit = defineEmits(['update:view', 'hover', 'pin'])

const note = computed(() => props.encounter?.soap_note ?? '')
const sections = computed(() => parseSoapSections(note.value))

// Only verified quotes get highlighted.
const located = computed(() =>
  props.findings.map((f, i) => {
    const key = findingKey(f, i)
    const range = f.quote_verified === true ? findQuoteRange(note.value, f.verbatim_quote) : null
    return { key, f, range }
  }),
)
const ranges = computed(() =>
  located.value.filter((x) => x.range).map((x) => ({ id: x.key, start: x.range.start, end: x.range.end, sev: x.f.severity })),
)
const sevById = computed(() => Object.fromEntries(ranges.value.map((r) => [r.id, r.sev])))

const active = computed(() => located.value.find((x) => x.key === props.activeKey) ?? null)
const missing = computed(() => (active.value && !active.value.range ? active.value.f : null))

function segs(start, end) {
  return segmentText(note.value, start, end, ranges.value)
}
function markStyle(seg) {
  const id = seg.ids.includes(props.activeKey) ? props.activeKey : seg.ids[0]
  return { '--sev': sevOf(sevById.value[id]).var }
}

const rawLines = computed(() => tokenizeRaw(props.encounter?.raw_legacy_ehr_dump ?? ''))
const RAW_CLASS = {
  rec: 'text-fg font-semibold',
  pipe: 'text-rule/55',
  key: 'text-llm/80',
  text: 'text-fg-2',
}

// ---- scrolling ----
const scroller = ref(null)
async function scrollToKey(key, smooth = true) {
  await nextTick()
  const el = scroller.value
  if (!el) return
  if (!key) return
  const mark = el.querySelector(`mark[data-fid~="${CSS.escape(key)}"]`)
  mark?.scrollIntoView({ block: 'center', behavior: smooth ? 'smooth' : 'auto' })
}
watch(
  () => props.encounter?.encounter_id,
  async () => {
    await nextTick()
    if (scroller.value) scroller.value.scrollTop = 0
  },
)
watch(
  () => [props.scrollKey, props.encounter?.encounter_id, props.view],
  ([key]) => {
    if (props.view === 'soap' && props.shown) scrollToKey(key)
  },
  { flush: 'post' },
)
// revealed on mobile: jump straight to the pinned evidence
watch(
  () => props.shown,
  (shown) => {
    if (shown && props.view === 'soap') scrollToKey(props.scrollKey, false)
  },
  { flush: 'post' },
)

const VIEWS = [
  { key: 'soap', label: 'Normalized SOAP', hk: '1' },
  { key: 'raw', label: 'Raw Legacy EHR', hk: '2' },
]
</script>

<template>
  <section class="@container flex min-h-0 min-w-0 flex-1 basis-0 flex-col bg-canvas md:border-r md:border-line" aria-label="Clinical documentation">
    <div class="flex h-11 shrink-0 items-center gap-3 border-b border-line px-4 sm:px-5">
      <h2 class="label @max-xl:sr-only">Clinical documentation</h2>
      <div class="flex rounded-[3px] border border-line p-0.5 @max-xl:flex-1 @xl:ml-auto" role="tablist" aria-label="Note view">
        <button
          v-for="v in VIEWS"
          :key="v.key"
          type="button"
          role="tab"
          :aria-selected="view === v.key"
          class="flex items-center justify-center gap-2 rounded-[2px] px-2.5 py-1 text-xs whitespace-nowrap transition-colors duration-150 @max-xl:flex-1 @max-xl:py-1.5"
          :class="view === v.key ? 'bg-raised text-fg' : 'text-muted hover:text-fg'"
          @click="emit('update:view', v.key)"
        >
          {{ v.label }}
          <span class="kbd !h-4 !min-w-4 !text-[9px]" aria-hidden="true">{{ v.hk }}</span>
        </button>
      </div>
    </div>

    <div v-if="encounter" class="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-1 border-b border-line bg-surface/60 px-4 py-2 text-2xs whitespace-nowrap text-muted @xl:flex-nowrap sm:px-5">
      <span class="font-mono text-fg-2 max-xl:hidden">{{ displayId(encounter.encounter_id) }}</span>
      <span>{{ encounter.specialty }}</span>
      <span class="font-mono">{{ encounter.patient_meta?.age }}{{ encounter.patient_meta?.sex }}</span>
      <span class="min-w-0 truncate" :title="encounter.patient_meta?.payer">{{ encounter.patient_meta?.payer }}</span>
      <span v-if="encounter.date_of_service" class="ml-auto shrink-0 font-mono">DOS {{ encounter.date_of_service }}</span>
    </div>

    <div
      v-if="view === 'soap' && missing"
      class="flex shrink-0 items-start gap-2.5 border-b border-line bg-compliance/[0.06] px-4 py-2.5 sm:px-5 text-xs leading-relaxed"
      role="status"
    >
      <Icon name="alert" :size="14" class="mt-px text-compliance" />
      <div class="min-w-0">
        <p class="font-medium text-compliance">Quote not found in note</p>
        <p class="mt-0.5 text-fg-2">
          The model cited <q class="text-fg italic">{{ missing.verbatim_quote }}</q>. No exact or whitespace-tolerant match exists in the note,
          so nothing is highlighted and the chart is held for review.
        </p>
      </div>
    </div>

    <div ref="scroller" class="min-h-0 flex-1 overflow-y-auto">
      <div v-if="!encounter" class="p-6 text-sm text-muted">Select an encounter from the queue.</div>

      <!-- normalized SOAP -->
      <article v-else-if="view === 'soap'" class="max-w-[78ch] px-4 pt-5 pb-[40vh] sm:px-6">
        <section v-for="(sec, si) in sections" :key="si" class="mb-6 last:mb-0">
          <h3 v-if="sec.title" class="mb-2 flex items-center gap-3">
            <span class="label text-fg-2">
              <template v-for="seg in segs(sec.headerStart, sec.headerStart + sec.title.length)" :key="seg.start">
                <mark
                  v-if="seg.ids.length"
                  class="ev"
                  :class="{ active: seg.ids.includes(activeKey) }"
                  :data-fid="seg.ids.join(' ')"
                  :style="markStyle(seg)"
                >{{ seg.text }}</mark>
                <template v-else>{{ seg.text }}</template>
              </template>
            </span>
            <span class="h-px flex-1 bg-line" aria-hidden="true" />
          </h3>
          <p class="text-[15px] leading-[1.7] break-words whitespace-pre-wrap text-fg-2 sm:text-[14px]">
            <template v-for="seg in segs(sec.bodyStart, sec.bodyEnd)" :key="seg.start">
              <mark
                v-if="seg.ids.length"
                class="ev cursor-pointer"
                :class="{ active: seg.ids.includes(activeKey) }"
                :data-fid="seg.ids.join(' ')"
                :style="markStyle(seg)"
                @mouseenter="emit('hover', seg.ids[0])"
                @mouseleave="emit('hover', null)"
                @click="emit('pin', seg.ids[0])"
              >{{ seg.text }}</mark>
              <template v-else>{{ seg.text }}</template>
            </template>
          </p>
        </section>
      </article>

      <!-- raw legacy dump -->
      <div v-else class="pb-24">
        <p class="border-b border-line px-4 py-2 text-2xs text-muted sm:px-5">
          Unparsed export as received from the source EHR. The normalized view is produced by the ingestion step.
        </p>
        <div class="py-3 font-mono text-[12px] leading-[1.75]" role="region" aria-label="Raw legacy EHR export">
          <div v-for="(line, li) in rawLines" :key="li" class="flex hover:bg-surface/70">
            <span class="w-9 shrink-0 pr-3 text-right text-faint select-none sm:w-12 sm:pr-4" aria-hidden="true">{{ li + 1 }}</span>
            <code class="min-w-0 pr-4 break-all sm:pr-5 whitespace-pre-wrap"><span
              v-for="(tok, ti) in line"
              :key="ti"
              :class="RAW_CLASS[tok.kind]"
            >{{ tok.text }}</span></code>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>
