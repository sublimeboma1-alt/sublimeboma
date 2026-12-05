import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  // Les fichiers compiles sont servis par Django depuis STATIC_URL.
  base: '/static/',
  server: {
    host: '0.0.0.0',
    proxy: Object.fromEntries(
      ['/admin', '/comptes', '/eleves', '/frais_scolaires', '/depense', '/repartition', '/misenjour', '/api', '/media']
        .map((path) => [path, { target: 'http://127.0.0.1:8000' }]),
    ),
  },
})
