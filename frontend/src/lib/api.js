/**
 * Central fetch wrapper. On 401 anywhere, it broadcasts `finops:unauthorized`
 * so the app flips back to the Login screen with a "session expired" state —
 * previously only the chat view noticed expiry and everything else degraded
 * silently.
 *
 * Every request carries `X-Requested-With: finops-ui`: the backend requires
 * it on cookie-authenticated writes (CSRF defense — a cross-site form can't
 * set custom headers, and a cross-origin fetch with one fails CORS preflight).
 */
export async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    ...options,
    headers: { 'X-Requested-With': 'finops-ui', ...(options.headers || {}) },
  })
  if (res.status === 401) {
    window.dispatchEvent(new CustomEvent('finops:unauthorized'))
  }
  return res
}

/** Friendly message for a 429 (backend rate limit), using Retry-After when present. */
export function rateLimitMessage(res) {
  const retryAfter = parseInt(res.headers.get('Retry-After') || '60', 10)
  return `Too many requests — please wait ${retryAfter} seconds and try again.`
}
