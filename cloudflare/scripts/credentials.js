import { randomBytes } from 'node:crypto'
import { writeFileSync } from 'node:fs'

const credentials = {
  ADMIN_PASSWORD: randomBytes(24).toString('base64url'),
  TOKEN_KEY: randomBytes(32).toString('base64'),
}

try {
  writeFileSync('.secrets.json', JSON.stringify(credentials, null, 2) + '\n', { mode: 0o600, flag: 'wx' })
  console.log('已生成 .secrets.json，请在本地查看管理员密码并安全备份该文件。')
} catch (error) {
  if (error.code !== 'EEXIST') throw error
  console.error('已有 .secrets.json，已停止初始化。首次部署中断请按 README 重试，日常更新用 npm run deploy。')
  process.exitCode = 1
}
