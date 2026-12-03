// Pure text utilities for the evidence viewer. Output is plain data (offsets and
// segments) that Vue renders as text nodes, so note text never goes through v-html.

/**
 * Locate a verbatim quote inside a note.
 * 1) exact substring; 2) whitespace-tolerant (runs of whitespace collapse to one space,
 * case-sensitive), mapped back to offsets in the original text.
 * @returns {{start:number,end:number,mode:'exact'|'whitespace'}|null}
 */
export function findQuoteRange(text, quote) {
  if (!text || !quote) return null
  const exact = text.indexOf(quote)
  if (exact !== -1) return { start: exact, end: exact + quote.length, mode: 'exact' }

  const { norm, map } = collapseWhitespace(text)
  const q = collapseWhitespace(quote).norm.trim()
  if (!q) return null
  const i = norm.indexOf(q)
  if (i === -1) return null
  return { start: map[i], end: map[i + q.length - 1] + 1, mode: 'whitespace' }
}

/** Collapse whitespace runs to a single space; map[i] = original index of norm[i]. */
function collapseWhitespace(s) {
  let norm = ''
  const map = []
  let inWs = false
  for (let i = 0; i < s.length; i++) {
    const ch = s[i]
    if (/\s/.test(ch)) {
      if (!inWs) {
        norm += ' '
        map.push(i)
        inWs = true
      }
    } else {
      norm += ch
      map.push(i)
      inWs = false
    }
  }
  return { norm, map }
}

/**
 * Split [start, end) of text into segments; each carries the ids of ranges covering it.
 * Overlapping ranges are fine: a segment simply lists every id that covers it.
 * @param {{id:string,start:number,end:number}[]} ranges
 * @returns {{text:string,start:number,ids:string[]}[]}
 */
export function segmentText(text, start, end, ranges = []) {
  const cuts = new Set([start, end])
  for (const r of ranges) {
    if (r.end <= start || r.start >= end) continue
    cuts.add(Math.max(r.start, start))
    cuts.add(Math.min(r.end, end))
  }
  const points = [...cuts].sort((a, b) => a - b)
  const out = []
  for (let i = 0; i < points.length - 1; i++) {
    const a = points[i]
    const b = points[i + 1]
    if (b <= a) continue
    const ids = ranges.filter((r) => r.start <= a && r.end >= b).map((r) => r.id)
    out.push({ text: text.slice(a, b), start: a, ids })
  }
  return out
}

const HEADER_RE = /^[ \t]*(Subjective|Objective|Assessment\/Plan|Assessment|Plan|Procedure|Imaging)[ \t]*:[ \t]*/gm

/**
 * Split a SOAP note into sections, keeping original offsets so quote ranges line up.
 * Headers may sit on their own line (contract) or inline ("Subjective: 62yo ...").
 * @returns {{title:string|null, headerStart:number, headerEnd:number, bodyStart:number, bodyEnd:number}[]}
 */
export function parseSoapSections(text) {
  if (!text) return []
  const heads = []
  HEADER_RE.lastIndex = 0
  let m
  while ((m = HEADER_RE.exec(text)) !== null) {
    heads.push({ title: m[1], headerStart: m.index, headerEnd: m.index + m[0].length })
  }
  const sections = []
  const firstStart = heads.length ? heads[0].headerStart : text.length
  if (text.slice(0, firstStart).trim()) {
    sections.push({ title: null, headerStart: 0, headerEnd: 0, ...trimBody(text, 0, firstStart) })
  }
  heads.forEach((h, i) => {
    const end = i + 1 < heads.length ? heads[i + 1].headerStart : text.length
    sections.push({ ...h, ...trimBody(text, h.headerEnd, end) })
  })
  return sections
}

function trimBody(text, start, end) {
  let s = start
  let e = end
  while (s < e && /\s/.test(text[s])) s++
  while (e > s && /\s/.test(text[e - 1])) e--
  return { bodyStart: s, bodyEnd: e }
}

/**
 * Tokenise a pipe-delimited legacy EHR dump for subtle syntax colouring.
 * Token kinds: rec (leading record type), pipe (| ~ ^ delimiters), key (FOO: labels), text.
 * @returns {{kind:string,text:string}[][]} one array of tokens per line
 */
export function tokenizeRaw(dump) {
  if (!dump) return []
  return dump.split(/\r?\n/).map((line) => {
    const tokens = []
    const parts = line.split(/([|~^])/)
    parts.forEach((part, idx) => {
      if (part === '') return
      if (part === '|' || part === '~' || part === '^') {
        tokens.push({ kind: 'pipe', text: part })
        return
      }
      if (idx === 0 && parts.length > 1 && /^[A-Z][A-Z0-9_]{1,11}$/.test(part.trim())) {
        tokens.push({ kind: 'rec', text: part })
        return
      }
      // split out ALLCAPS "KEY:" labels inside a field
      const re = /\b([A-Z][A-Z0-9_/]{1,15}:)/g
      let last = 0
      let km
      while ((km = re.exec(part)) !== null) {
        if (km.index > last) tokens.push({ kind: 'text', text: part.slice(last, km.index) })
        tokens.push({ kind: 'key', text: km[1] })
        last = km.index + km[1].length
      }
      if (last < part.length) tokens.push({ kind: 'text', text: part.slice(last) })
    })
    return tokens
  })
}
