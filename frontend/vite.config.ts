import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
// Nothing inlined as data: URLs, so the Content-Security-Policy can stay strict.
export default defineConfig({ plugins: [react()], build: { assetsInlineLimit: 0 } })
