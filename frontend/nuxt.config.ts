// https://nuxt.com/docs/api/configuration/nuxt-config
export default defineNuxtConfig({
  modules: [
    '@nuxtjs/tailwindcss',
    '@pinia/nuxt'
  ],
  css: [
    '~/assets/scss/main.scss'
  ],
  runtimeConfig: {
    public: {
      // Overridden by the NUXT_PUBLIC_API_BASE env var in production.
      apiBase: 'http://127.0.0.1:8000'
    }
  },
  devtools: { enabled: true }
})
