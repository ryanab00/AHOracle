// Base URL of the FastAPI backend. Set NUXT_PUBLIC_API_BASE at build/deploy
// time (e.g. https://ahoracle-api.vercel.app); defaults to the local dev server.
export function apiBase() {
  return useRuntimeConfig().public.apiBase.replace(/\/+$/, '')
}
