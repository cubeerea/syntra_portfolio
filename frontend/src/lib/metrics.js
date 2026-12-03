// Pure evaluation + routing functions. No Vue, no DOM: unit-tested with `node --test`.
// Definitions follow docs/CONTRACT.md §Frontend exactly.

/** Review states for an encounter. */
export const REVIEW = Object.freeze({
  PENDING: 'pending',
  APPROVED: 'approved',
  DISMISSED: 'dismissed',
})

const EPS = 1e-9

/**
 * Findings currently in force for an encounter: live results replace baseline.
 * @param {object} encounter
 * @param {Record<string, {findings: object[]}>} [liveById]
 */
export function currentFindings(encounter, liveById = {}) {
  const live = liveById[encounter.encounter_id]
  if (live && Array.isArray(live.findings)) return live.findings
  return encounter.baseline_audit?.findings ?? []
}

/** Review state for an encounter id, defaulting to pending. */
export function reviewOf(reviews, id) {
  return reviews?.[id] ?? REVIEW.PENDING
}

/**
 * Routing decision for one encounter.
 * AUTO-SUBMIT READY iff (no findings OR min confidence > threshold) AND every quote verified.
 * @returns {{ route: 'AUTO'|'HITL', minConfidence: number|null, allVerified: boolean, reason: string }}
 */
export function routeEncounter(findings, threshold) {
  const list = findings ?? []
  const t = fmtConf(threshold)
  if (list.length === 0) {
    return { route: 'AUTO', minConfidence: null, allVerified: true, reason: 'no findings: clean claim submits' }
  }
  const allVerified = list.every((f) => f.quote_verified === true)
  const minConfidence = Math.min(...list.map((f) => Number(f.confidence) || 0))
  const m = fmtConf(minConfidence)
  if (!allVerified) {
    return { route: 'HITL', minConfidence, allVerified, reason: 'unverified citation forces HITL' }
  }
  if (minConfidence > threshold + EPS) {
    return { route: 'AUTO', minConfidence, allVerified, reason: `min confidence ${m} > ${t}, all quotes verified` }
  }
  const op = Math.abs(minConfidence - threshold) <= EPS ? '=' : '<'
  const tail = op === '=' ? ' (must exceed threshold)' : ''
  return { route: 'HITL', minConfidence, allVerified, reason: `min confidence ${m} ${op} ${t}${tail}` }
}

/**
 * Encounter-level confusion matrix and headline metrics.
 *
 * - flagged = ≥1 finding and the reviewer has not dismissed them.
 * - Dismissing all findings on an encounter makes it a reviewer-adjudicated FP
 *   (human adjudication is the label), regardless of ground_truth.
 * - TP = flagged & has_error; FP = flagged & !has_error, plus reviewer-dismissed flags;
 *   FN = !flagged & has_error; TN = !flagged & !has_error.
 * - FP rate = FP / (FP + TN): the negatives are clean controls plus adjudicated-FP encounters.
 * - Citation grounding = verified findings / all findings (current findings, dismissed included).
 * - Net $ = Σ dollar_impact over findings on approved encounters.
 *
 * Ratios are null when their denominator is 0.
 */
export function computeMetrics(encounters, { liveById = {}, reviews = {} } = {}) {
  let tp = 0, fp = 0, fn = 0, tn = 0
  let totalFindings = 0, verifiedFindings = 0
  let netUsd = 0
  for (const enc of encounters) {
    const findings = currentFindings(enc, liveById)
    const review = reviewOf(reviews, enc.encounter_id)
    totalFindings += findings.length
    verifiedFindings += findings.filter((f) => f.quote_verified === true).length

    if (findings.length > 0 && review === REVIEW.DISMISSED) {
      fp++
      continue
    }
    const flagged = findings.length > 0
    const truth = enc.ground_truth?.has_error === true
    if (flagged && truth) tp++
    else if (flagged && !truth) fp++
    else if (!flagged && truth) fn++
    else tn++

    if (review === REVIEW.APPROVED) {
      for (const f of findings) netUsd += Number(f.dollar_impact) || 0
    }
  }
  return {
    tp, fp, fn, tn,
    precision: ratio(tp, tp + fp),
    recall: ratio(tp, tp + fn),
    fpRate: ratio(fp, fp + tn),
    grounding: ratio(verifiedFindings, totalFindings),
    verifiedFindings,
    totalFindings,
    netUsd: round2(netUsd),
  }
}

/** True when the encounter currently counts as flagged (≥1 non-dismissed finding). */
export function isFlagged(encounter, liveById, reviews) {
  return currentFindings(encounter, liveById).length > 0 &&
    reviewOf(reviews, encounter.encounter_id) !== REVIEW.DISMISSED
}

/** Counts and membership for the left-rail filter pills. */
export function filterEncounters(encounters, filter, { liveById = {}, reviews = {}, threshold = 0.9 } = {}) {
  const pred = {
    all: () => true,
    flagged: (e) => isFlagged(e, liveById, reviews),
    clean: (e) => e.ground_truth?.has_error === false,
    hitl: (e) =>
      reviewOf(reviews, e.encounter_id) === REVIEW.PENDING &&
      routeEncounter(currentFindings(e, liveById), threshold).route === 'HITL',
  }[filter] ?? (() => true)
  return encounters.filter(pred)
}

/** Strip evaluation-only fields before sending an encounter to the live API. */
export function toApiEncounter(encounter) {
  // eslint-disable-next-line no-unused-vars
  const { ground_truth, baseline_audit, ...rest } = encounter
  return rest
}

// ---------- formatting ----------

const usd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', minimumFractionDigits: 2 })

export function formatUsd(n) {
  return usd.format(Number(n) || 0)
}

/** "+$112.00" for UNDERCODED, "$180.00 denial/clawback prevented" otherwise. */
export function formatDelta(finding) {
  const amt = formatUsd(Math.abs(Number(finding.dollar_impact) || 0))
  return finding.severity === 'UNDERCODED' ? `+${amt}` : `${amt} denial/clawback prevented`
}

export function formatPct(r, digits = 1) {
  if (r === null || r === undefined || Number.isNaN(r)) return '—'
  const v = r * 100
  return `${v === 100 || v === 0 ? v.toFixed(0) : v.toFixed(digits)}%`
}

export function fmtConf(c) {
  return (Number(c) || 0).toFixed(2)
}

function ratio(a, b) {
  return b === 0 ? null : a / b
}

function round2(n) {
  return Math.round(n * 100) / 100
}
