import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import tailwindcss from '@tailwindcss/vite'
import { resolve } from 'node:path'

// BENCHMARK_FILE=/abs/path.json swaps the dataset (dev/QA only); default is src/data/benchmark_25.json.
const alt = process.env.BENCHMARK_FILE

export default defineConfig({
  plugins: [vue(), tailwindcss()],
  resolve: {
    alias: alt ? [{ find: /^\.\/data\/benchmark_25\.json$/, replacement: resolve(alt) }] : [],
  },
  server: { port: 5173, strictPort: true, fs: { allow: alt ? ['.', resolve(alt, '..')] : ['.'] } },
  preview: { port: 4173, strictPort: true },
})
