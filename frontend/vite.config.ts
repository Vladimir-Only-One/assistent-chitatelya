import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  plugins: [react()],
  preview: {
    host: '127.0.0.1',
    port: 8080,
    strictPort: true,
    headers: { 'X-Frame-Options': 'DENY' },
    proxy: { '/api': { target: 'http://127.0.0.1:8000', changeOrigin: false } },
  },
  test: { environment: 'happy-dom', maxWorkers: 2 },
})
