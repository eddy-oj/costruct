const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'] as const

const validIsoParts = (year: number, month: number, day: number) => {
  const value = new Date(Date.UTC(year, month - 1, day))
  return value.getUTCFullYear() === year && value.getUTCMonth() === month - 1 && value.getUTCDate() === day
}

export function formatTimelineDate(value: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value)
  if (!match) return value
  const year = Number(match[1]); const month = Number(match[2]); const day = Number(match[3])
  if (!validIsoParts(year, month, day)) return value
  return `${String(day).padStart(2, '0')}-${MONTHS[month - 1]}-${String(year).slice(-2)}`
}

export function parseTimelineDate(value: string): string | null {
  const input = value.trim()
  const iso = /^(\d{4})-(\d{2})-(\d{2})$/.exec(input)
  if (iso) {
    const year = Number(iso[1]); const month = Number(iso[2]); const day = Number(iso[3])
    return validIsoParts(year, month, day) ? `${iso[1]}-${iso[2]}-${iso[3]}` : null
  }

  const display = /^(\d{1,2})-([A-Za-z]{3})-(\d{2}|\d{4})$/.exec(input)
  if (!display) return null
  const day = Number(display[1])
  const month = MONTHS.findIndex((item) => item.toLowerCase() === display[2].toLowerCase()) + 1
  const year = display[3].length === 2 ? 2000 + Number(display[3]) : Number(display[3])
  if (!month || !validIsoParts(year, month, day)) return null
  return `${year}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`
}
