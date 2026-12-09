export const RISK_TONE_MAP = {
  Critical: 'critical',
  High: 'high',
  Watch: 'watch',
  OK: 'ok',
}

export function getRiskTone(level) {
  return RISK_TONE_MAP[level] || 'neutral'
}

export function formatRiskLabel(level) {
  return level || 'Not Analyzed'
}
