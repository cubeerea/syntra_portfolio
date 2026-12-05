// Presentation constants shared by components (Tailwind class names must be literal
// strings so the v4 scanner picks them up).
export const SEVERITY = {
  UNDERCODED: { label: 'Undercoded', text: 'text-under', chip: 'text-under border-under/35 bg-under/8', var: 'var(--color-under)' },
  DENIAL_RISK: { label: 'Denial risk', text: 'text-denial', chip: 'text-denial border-denial/35 bg-denial/8', var: 'var(--color-denial)' },
  COMPLIANCE_RISK: { label: 'Compliance risk', text: 'text-compliance', chip: 'text-compliance border-compliance/35 bg-compliance/8', var: 'var(--color-compliance)' },
}
export const ENGINE = {
  RULE_ENGINE: { label: 'RULE_ENGINE', chip: 'text-rule border-rule/35 bg-rule/8' },
  LLM_SEMANTIC: { label: 'LLM_SEMANTIC', chip: 'text-llm border-llm/35 bg-llm/8' },
}
export const sevOf = (s) => SEVERITY[s] ?? { label: s ?? 'Finding', text: 'text-fg-2', chip: 'text-fg-2 border-line-strong', var: '#a3a3a3' }
export const engineOf = (e) => ENGINE[e] ?? { label: e ?? 'ENGINE', chip: 'text-fg-2 border-line-strong' }

/** Display id: 'ENC-008-EM_UNDER' -> 'ENC-008'. The suffix is the answer key; never show it. */
export const displayId = (id) => String(id ?? '').match(/^ENC-\d+/)?.[0] ?? id

/** Stable key for a finding within its encounter's current finding list. */
export const findingKey = (f, i) => f?.finding_id || `finding-${i}`

export const SPECIALTY_ABBR = {
  'Primary Care': 'PCP',
  Orthopedics: 'ORTHO',
  Dermatology: 'DERM',
  Cardiology: 'CARD',
  Gastroenterology: 'GI',
  'Urgent Care': 'URG',
  'Behavioral Health': 'BH',
}
