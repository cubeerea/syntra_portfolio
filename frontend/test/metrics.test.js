import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  computeMetrics, routeEncounter, filterEncounters, currentFindings, toApiEncounter,
  formatDelta, formatPct, REVIEW,
} from '../src/lib/metrics.js'

const f = (over = {}) => ({
  finding_id: 'x', engine: 'RULE_ENGINE', severity: 'DENIAL_RISK', quote_verified: true,
  confidence: 0.99, dollar_impact: 100, ...over,
})
const enc = (id, hasError, findings) => ({
  encounter_id: id,
  ground_truth: { has_error: hasError },
  baseline_audit: { findings },
})

// 3 error cases (one missed), 2 clean controls (one false positive)
const data = [
  enc('E1', true, [f({ dollar_impact: 112, severity: 'UNDERCODED' })]),
  enc('E2', true, [f({ confidence: 0.84 })]),
  enc('E3', true, []),
  enc('C1', false, []),
  enc('C2', false, [f({ quote_verified: false, confidence: 0.62 })]),
]

test('confusion matrix and ratios from ground truth', () => {
  const m = computeMetrics(data)
  assert.deepEqual([m.tp, m.fp, m.fn, m.tn], [2, 1, 1, 1])
  assert.equal(m.precision, 2 / 3)
  assert.equal(m.recall, 2 / 3)
  assert.equal(m.fpRate, 1 / 2)
  assert.equal(m.grounding, 2 / 3)
  assert.equal(m.netUsd, 0)
})

test('dismissing a clean-control FP keeps it an FP (reviewer-adjudicated)', () => {
  const m = computeMetrics(data, { reviews: { C2: REVIEW.DISMISSED } })
  assert.deepEqual([m.tp, m.fp, m.fn, m.tn], [2, 1, 1, 1])
})

test('dismissing a true error flag relabels it as an FP, not an FN', () => {
  const m = computeMetrics(data, { reviews: { E2: REVIEW.DISMISSED } })
  assert.deepEqual([m.tp, m.fp, m.fn, m.tn], [1, 2, 1, 1])
  assert.equal(m.precision, 1 / 3)
})

test('net $ sums approved findings only', () => {
  const m = computeMetrics(data, { reviews: { E1: REVIEW.APPROVED, E2: REVIEW.APPROVED, C1: REVIEW.APPROVED } })
  assert.equal(m.netUsd, 212)
})

test('live findings replace baseline', () => {
  const liveById = { E3: { findings: [f()] }, C2: { findings: [] } }
  assert.equal(currentFindings(data[2], liveById).length, 1)
  const m = computeMetrics(data, { liveById })
  assert.deepEqual([m.tp, m.fp, m.fn, m.tn], [3, 0, 0, 2])
  assert.equal(m.precision, 1)
  assert.equal(m.fpRate, 0)
})

test('ratios are null on empty denominators', () => {
  const m = computeMetrics([enc('C', false, [])])
  assert.equal(m.precision, null)
  assert.equal(m.recall, null)
  assert.equal(m.grounding, null)
  assert.equal(formatPct(m.precision), '—')
})

test('routing: strict > threshold, verified quotes required', () => {
  assert.equal(routeEncounter([], 0.9).route, 'AUTO')
  assert.equal(routeEncounter([f({ confidence: 0.96 })], 0.9).route, 'AUTO')
  const eq = routeEncounter([f({ confidence: 0.9 })], 0.9)
  assert.equal(eq.route, 'HITL')
  assert.match(eq.reason, /0\.90 = 0\.90/)
  const low = routeEncounter([f({ confidence: 0.84 })], 0.9)
  assert.equal(low.reason, 'min confidence 0.84 < 0.90')
  assert.equal(routeEncounter([f({ confidence: 0.84 })], 0.8).route, 'AUTO')
  const unv = routeEncounter([f({ confidence: 0.99, quote_verified: false })], 0.7)
  assert.equal(unv.route, 'HITL')
  assert.equal(unv.reason, 'unverified citation forces HITL')
})

test('filters: flagged, clean, hitl pending', () => {
  const opts = { threshold: 0.9, reviews: { E2: REVIEW.APPROVED } }
  assert.deepEqual(filterEncounters(data, 'flagged', opts).map((e) => e.encounter_id), ['E1', 'E2', 'C2'])
  assert.deepEqual(filterEncounters(data, 'clean', opts).map((e) => e.encounter_id), ['C1', 'C2'])
  assert.deepEqual(filterEncounters(data, 'hitl', opts).map((e) => e.encounter_id), ['C2'])
  assert.equal(filterEncounters(data, 'all', opts).length, 5)
})

test('api payload strips evaluation fields', () => {
  const out = toApiEncounter({ ...data[0], soap_note: 's' })
  assert.equal(out.ground_truth, undefined)
  assert.equal(out.baseline_audit, undefined)
  assert.equal(out.soap_note, 's')
})

test('delta formatting', () => {
  assert.equal(formatDelta({ severity: 'UNDERCODED', dollar_impact: 112 }), '+$112.00')
  assert.equal(formatDelta({ severity: 'DENIAL_RISK', dollar_impact: 180 }), '$180.00 denial/clawback prevented')
})
