// TMDB dates at the precision TMDB actually has. TMDB answers with whatever
// it knows — a full day, a month, or a bare year disguised as January 1st —
// and a label that invents precision reads like a lie («1 de enero» for a
// year nobody refined). So: full localized date when the day is known,
// month + year when it stops at the month, the year alone otherwise.
// Spanish joins with «de», English needs no preposition; every locale gets
// its own Intl pattern, so the date reads the way the user reads dates.
// The backend applies the same rule to the strings it builds (metadata.tmdb_date).

export function tmdbDate(raw, locale = 'en') {
  const s = String(raw ?? '').trim()
  const m = /^(\d{4})(?:-(\d{1,2})(?:-(\d{1,2}))?)?$/.exec(s)
  if (!m) return ''
  const year = Number(m[1])
  const month = m[2] ? Number(m[2]) : 0
  const day = m[3] ? Number(m[3]) : 0
  if (month < 1 || month > 12) return String(year)
  // TMDB's disguise for «we only know the year»: don't invent New Year's Day
  if (month === 1 && day === 1) return String(year)
  const fmt = (opts) =>
    new Intl.DateTimeFormat(String(locale || 'en'), opts)
      .format(new Date(year, month - 1, day || 1))
  return day ? fmt({ day: 'numeric', month: 'long', year: 'numeric' })
             : fmt({ month: 'long', year: 'numeric' })
}
