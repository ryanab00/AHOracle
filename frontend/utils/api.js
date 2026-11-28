import { useRealmStore } from '~/stores/realm'

// Base URL of the FastAPI backend. Set NUXT_PUBLIC_API_BASE at build/deploy
// time (e.g. https://ahoracle-api.vercel.app); defaults to the local dev server.
export function apiBase() {
  return useRuntimeConfig().public.apiBase.replace(/\/+$/, '')
}

// "region=US&realm=doomhowl" for the selected realm ("" = API default).
export function realmQuery() {
  const realm = useRealmStore().current
  return realm ? `region=${encodeURIComponent(realm.region)}&realm=${encodeURIComponent(realm.slug)}` : ''
}

// Build an API URL with the realm attached: apiUrl('/auctions', { faction: 'Horde' })
export function apiUrl(path, params = {}) {
  const qs = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== '') qs.set(k, v)
  }
  const realm = realmQuery()
  const query = [qs.toString(), realm].filter(Boolean).join('&')
  return `${apiBase()}${path}${query ? `?${query}` : ''}`
}
