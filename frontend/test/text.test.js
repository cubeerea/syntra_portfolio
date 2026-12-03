import { test } from 'node:test'
import assert from 'node:assert/strict'
import { findQuoteRange, segmentText, parseSoapSections, tokenizeRaw } from '../src/lib/text.js'

const note = 'Subjective:\n62yo female.\n\nAssessment/Plan:\n1. DM2 uncontrolled.\n2. HTN  - increase lisinopril.'

test('exact quote match', () => {
  const r = findQuoteRange(note, '62yo female.')
  assert.equal(r.mode, 'exact')
  assert.equal(note.slice(r.start, r.end), '62yo female.')
})

test('whitespace-tolerant match maps back to original offsets', () => {
  const r = findQuoteRange(note, 'Assessment/Plan: 1. DM2 uncontrolled. 2. HTN - increase lisinopril.')
  assert.equal(r.mode, 'whitespace')
  assert.equal(note.slice(r.start, r.end), 'Assessment/Plan:\n1. DM2 uncontrolled.\n2. HTN  - increase lisinopril.')
})

test('no match and case-sensitivity', () => {
  assert.equal(findQuoteRange(note, 'not in the note'), null)
  assert.equal(findQuoteRange(note, '62YO FEMALE.'), null)
  assert.equal(findQuoteRange(note, ''), null)
})

test('segments carry covering ids, including overlaps', () => {
  const segs = segmentText('abcdefgh', 0, 8, [{ id: 'a', start: 1, end: 5 }, { id: 'b', start: 3, end: 7 }])
  assert.deepEqual(segs.map((s) => [s.text, s.ids]), [
    ['a', []], ['bc', ['a']], ['de', ['a', 'b']], ['fg', ['b']], ['h', []],
  ])
  assert.equal(segs.map((s) => s.text).join(''), 'abcdefgh')
})

test('SOAP sections keep offsets', () => {
  const s = parseSoapSections(note)
  assert.deepEqual(s.map((x) => x.title), ['Subjective', 'Assessment/Plan'])
  assert.equal(note.slice(s[0].bodyStart, s[0].bodyEnd), '62yo female.')
  assert.ok(note.slice(s[1].bodyStart, s[1].bodyEnd).startsWith('1. DM2'))
  const inline = parseSoapSections('Subjective: pain\nObjective: ok')
  assert.equal(inline.length, 2)
  assert.equal('Subjective: pain\nObjective: ok'.slice(inline[0].bodyStart, inline[0].bodyEnd), 'pain')
})

test('raw tokenizer marks record types, pipes and keys', () => {
  const [line] = tokenizeRaw('HDR|ECW_V9|SUBJ: PT PRESENTS')
  assert.deepEqual(line.map((t) => t.kind), ['rec', 'pipe', 'text', 'pipe', 'key', 'text'])
  assert.equal(line.map((t) => t.text).join(''), 'HDR|ECW_V9|SUBJ: PT PRESENTS')
})
