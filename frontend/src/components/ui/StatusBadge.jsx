const TONE_CLASSES = {
  critical: 'bg-rose-100 text-rose-800 border-rose-200',
  high: 'bg-amber-100 text-amber-800 border-amber-200',
  watch: 'bg-sky-100 text-sky-800 border-sky-200',
  ok: 'bg-emerald-100 text-emerald-800 border-emerald-200',
  info: 'bg-teal-100 text-teal-800 border-teal-200',
  neutral: 'bg-slate-100 text-slate-700 border-slate-200',
}

export function StatusBadge({ label, tone = 'neutral' }) {
  const classes = TONE_CLASSES[tone] || TONE_CLASSES.neutral
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-semibold whitespace-nowrap ${classes}`}
    >
      {label}
    </span>
  )
}
