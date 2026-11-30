import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('.', import.meta.url))
const renderer = fileURLToPath(new URL('../..', import.meta.url))

export default defineConfig({
  root,
  base: './',
  plugins: [vue()],
  server: { host: '127.0.0.1', port: 4180, strictPort: true, fs: { allow: [renderer] } },
  preview: { host: '127.0.0.1', port: 4180, strictPort: true },
  build: { outDir: fileURLToPath(new URL('../../../../.local/build/ui-0', import.meta.url)), emptyOutDir: true },
  cacheDir: fileURLToPath(new URL('../../node_modules/.vite-ui-0', import.meta.url)),
})
