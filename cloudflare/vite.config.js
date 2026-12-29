import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import tailwind from '@tailwindcss/vite'
import { existsSync, cpSync, mkdirSync, appendFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { execFileSync } from 'node:child_process'
import { version } from './package.json'

function buildCommit() {
  let sha = process.env.BETTERFORWARD_COMMIT || process.env.WORKERS_CI_COMMIT_SHA
  if (!sha) {
    try {
      sha = execFileSync('git', ['rev-parse', 'HEAD'], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim()
    } catch {
      return ''
    }
  }
  if (!/^[a-f0-9]{40}$/i.test(sha)) throw new Error('构建提交号必须为完整的 40 位 Git SHA')
  return sha.toLowerCase()
}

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
  plugins: [
    vue(),
    tailwind(),
    {
      name: 'build-version',
      generateBundle() {
        this.emitFile({
          type: 'asset',
          fileName: 'version.json',
          source: JSON.stringify({ version, commit: buildCommit() }),
        })
      },
    },
  ],
  build: { outDir: resolve('dist'), emptyOutDir: true, target: 'es2022' },
})
