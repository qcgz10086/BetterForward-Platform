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

const entry = (sha) => '<entry>\n <id>tag:github.com,2008:Grit::Commit/' + sha + '</id></entry>'
const feed = (entries) => new Response(
  '<feed><id>tag:github.com,2008:/qcgz10086/BetterForward-Platform/commits/main</id>' + entries + '</feed>',
)

test('GitHub API 限流或超时时改用公开提交订阅，每次请求有独立超时', async () => {
  for (const issue of ['rate_limit', 'network']) {
    const calls = []
    const result = await checkVersion(assets, (url, options) => {
      calls.push({ url, signal: options.signal })
      if (calls.length === 2) return feed(entry(deployed) + entry(latest))
      if (issue === 'network') throw new Error('timeout')
      return new Response('', { status: 403, headers: { 'x-ratelimit-remaining': '0' } })
    })
    assert.equal(calls.length, 2)
    assert.notEqual(calls[0].signal, calls[1].signal)
    assert.ok(calls[1].url.startsWith('https://github.com/qcgz10086/BetterForward-Platform/commits/main.atom?'))
    assert.equal(result.status, 'current')
    assert.equal(result.apiIssue, issue)
    assert.equal(result.latest, deployed)
  }
})

test('订阅首条异常、仓库不符或两个来源都失败，不能使用旧记录判定最新', async () => {
  for (const request of [
    () => new Response('', { status: 403 }),
    () => Promise.reject(new Error('timeout')),
    () => new Response('invalid'),
    () => head('short'),
    () => feed(entry('short') + entry(deployed)),
    () => new Response('<feed>' + entry(deployed) + '</feed>'),
  ]) {
    const result = await checkVersion(assets, request)
    assert.equal(result.status, 'unavailable')
    assert.equal(result.same, null)
  }
})

test('已获取两个不同的提交号但无法比较时保留差异链接所需信息', async () => {
  for (const request of [
    url => url.includes('/compare/') ? new Response('', { status: 404 }) : head(latest),
    url => url.includes('.atom') ? feed(entry(latest)) : new Response('', { status: 429 }),
  ]) {
    const result = await checkVersion(assets, request)
    assert.equal(result.status, 'different')
    assert.equal(result.same, false)
    assert.equal(result.latest, latest)
  }
})
