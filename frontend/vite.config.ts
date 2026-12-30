import { resolve } from 'node:path'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwind from '@tailwindcss/vite'

export default defineConfig(({ command }) => ({
  plugins: [react(), tailwind()],
  base: command === 'build' ? '/static/dist/' : '/',
  server: {
    proxy: Object.fromEntries(
      ['/companies', '/runs', '/sheet', '/health', '/static/mark.svg'].map((path) => [
        path,
        'http://127.0.0.1:8000',
      ]),
    ),
  },
  build: {
    outDir: '../scout/static/dist',
    emptyOutDir: true,
    cssCodeSplit: false,
    assetsInlineLimit: 0,
    rolldownOptions: {
      input: resolve(import.meta.dirname, 'src/main.tsx'),
      output: {
        entryFileNames: 'app.js',
        assetFileNames: (asset) =>
          asset.names.some((n) => n.endsWith('.css')) ? 'app.css' : 'assets/[name]-[hash][extname]',
      },
    },
  },
}))
