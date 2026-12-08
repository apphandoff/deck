export async function api(path, options) {
  const response = await fetch('/api' + path, options)
  if (response.status === 204) return null
  const body = await response.json()
  if (!response.ok) {
    const detail = Array.isArray(body.detail)
      ? body.detail.map(item => item.loc.at(-1) + ' · ' + item.msg).join('\n')
      : body.detail
    throw new Error(detail || 'Deck could not finish the request.')
  }
  return body
}

export function post(path, body) {
  if (body instanceof FormData) return api(path, { method: 'POST', body })
  return api(path, { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body ?? {}) })
}

export const sessionPath = id => '/sessions/' + id
export const isActive = status => ['queued', 'running', 'rerolling'].includes(status)
export const download = url => url + (url.includes('?') ? '&' : '?') + 'download=true'
export const titleCase = text => text ? text[0].toUpperCase() + text.slice(1).replaceAll('_', ' ') : ''
export const time = (seconds = 0) => {
  const n = Math.floor(seconds || 0)
  const min = Math.floor(n / 60)
  return min + ':' + String(n % 60).padStart(2, '0')
}
const relative = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' })
export const date = epoch => {
  const days = Math.round((epoch * 1000 - Date.now()) / 86_400_000)
  return days >= -6 ? relative.format(days, 'day')
    : new Date(epoch * 1000).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })
}
export const transitions = ['cut', 'dissolve', 'dark_dip', 'camera_push', 'feathered_reveal']
export const efforts = ['none', 'low', 'medium', 'high', 'xhigh', 'max']
