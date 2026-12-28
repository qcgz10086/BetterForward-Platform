import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import tailwind from '@tailwindcss/vite'
import { existsSync, cpSync, mkdirSync, appendFileSync } from 'node:fs'
import { resolve } from 'node:path'

// 仓库和独立部署包使用同一份原版控制台源码。
const source = existsSync('web/index.html') ? 'web' : '../web'
mkdirSync('.console', { recursive: true })
cpSync('package.json', '.console/package.json')
for (const path of ['index.html', 'src']) cpSync(source + '/' + path, '.console/' + path, { recursive: true })
cpSync('ui/legacy.js', '.console/src/legacy.js')
cpSync('ui/snapshot.js', '.console/src/snapshot.js')
appendFileSync(
  '.console/src/main.ts',
  "\nwindow.convertSnapshot = async form => (await import('./legacy.js')).convert(form)\n",
)
export default defineConfig({
  root: '.console',
  publicDir: resolve('public'),
  define: { 'import.meta.env.VITE_CLOUDFLARE': 'true' },
  plugins: [vue(), tailwind()],
  build: { outDir: resolve('dist'), emptyOutDir: true, target: 'es2022' },
})
