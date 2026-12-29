import { test } from 'node:test'
import assert from 'node:assert/strict'
import { checkVersion } from '../src/version.js'

const deployed = 'a'.repeat(40)
const latest = 'b'.repeat(40)
const assets = { fetch: () => Response.json({ version: 'test', commit: deployed }) }
const head = (sha) => Response.json({ object: { sha } })
const compare = (files, status = 'ahead') => checkVersion(assets, (url) => {
  if (url.endsWith('/git/ref/heads/main?deployed=' + deployed)) return head(latest)
  assert.ok(url.endsWith('/compare/' + deployed + '...' + latest + '?per_page=1'))
  return Response.json({ status, files })
})

test('相同提交只查询一次 GitHub', async () => {
  let requests = 0
  const result = await checkVersion(assets, () => {
    requests++
    return head(deployed)
  })
  assert.equal(requests, 1)
  assert.deepEqual(result, {
    current: 'test', branch: 'main', deployed, latest: deployed, same: true, status: 'current',
  })
})

test('仅文档更新与程序更新分别提示，重命名检查原路径', async () => {
  const docs = ['README.md', 'cloudflare/README.md', 'docs/guide.md'].map(filename => ({ filename }))
  assert.equal((await compare(docs)).status, 'docs')
  for (const change of [
    { filename: 'cloudflare/src/index.js' },
    { filename: 'web/src/a.vue', status: 'removed' },
    { filename: 'README.md', status: 'renamed', previous_filename: 'app.js' },
  ]) {
    const result = await compare([...docs, change])
    assert.equal(result.status, 'update')
    assert.equal(result.same, false)
  }
})

test('分叉、上游落后和不完整的比较不会误报最新版或仅文档更新', async () => {
  const doc = { filename: 'README.md' }
  assert.equal((await compare([doc], 'diverged')).status, 'different')
  for (const files of [[], undefined, Array(300).fill(doc)])
    assert.equal((await compare(files)).status, 'unavailable')
})

test('GitHub 缓存返回旧提交时标明部署领先', async () => {
  const result = await compare([], 'behind')
  assert.equal(result.status, 'ahead')
  assert.equal(result.same, false)
})

test('构建信息缺失或无效时跳过 GitHub 请求', async () => {
  let requests = 0
  for (const binding of [undefined, { fetch: () => new Response('<html>') },
    { fetch: () => Response.json({ commit: deployed.slice(0, 7) }) }]) {
    const result = await checkVersion(binding, () => requests++)
    assert.equal(result.status, 'unmarked')
    assert.equal(result.same, null)
  }
  assert.equal(requests, 0)
})

test('GitHub 限流、超时、异常内容及比较失败均提示稍后重试', async () => {
  for (const request of [
    () => new Response('', { status: 403 }),
    () => Promise.reject(new Error('timeout')),
    () => new Response('invalid'),
    () => head('short'),
    url => url.includes('/compare/') ? new Response('', { status: 404 }) : head(latest),
  ]) {
    const result = await checkVersion(assets, request)
    assert.equal(result.status, 'unavailable')
    assert.equal(result.same, null)
  }
})
