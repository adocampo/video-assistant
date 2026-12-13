// Minimal HTTP client: same-origin + session cookies.
async function req(method, path, body) {
  const res = await fetch(path, {
    method,
    credentials: 'same-origin',
    headers: body ? { 'Content-Type': 'application/json' } : {},
    body: body ? JSON.stringify(body) : undefined,
  })
  // an old backend answers the SPA's HTML to /api routes it doesn't know:
  // if it's not JSON, better to fail here than propagate a weird object to the views
  const ct = res.headers.get('content-type') || ''
  if (res.ok && !ct.includes('json')) {
    const err = new Error(`server did not return JSON (${path})`)
    err.status = res.status
    throw err
  }
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    const err = new Error(data.error || data.detail || res.statusText)
    err.status = res.status
    throw err
  }
  return data
}

const qs = (o) => {
  const e = new URLSearchParams()
  for (const [k, v] of Object.entries(o || {}))
    if (v !== undefined && v !== null && v !== '') e.set(k, v)
  const s = e.toString()
  return s ? `?${s}` : ''
}

export const api = {
  get: (p, params) => req('GET', p + qs(params)),
  post: (p, b) => req('POST', p, b),
  put: (p, b) => req('PUT', p, b),
  delete: (p) => req('DELETE', p),
}
