import assert from 'node:assert/strict'
import { test, before, after } from 'node:test'
import { randomBytes } from 'node:crypto'
import { Miniflare, convertV4MiniflareOptions } from 'miniflare'
import { migrate } from './migrate.js'
import worker from '../src/index.js'
import { database, sha, hex } from '../src/common.js'

const mf = new Miniflare(
  convertV4MiniflareOptions({
    script: 'export default { fetch(){return new Response()} }',
    modules: true,
    compatibilityDate: '2026-06-01',
    cf: false,
    d1Databases: ['DB'],
  }),
)
const session = randomBytes(32).toString('base64url')
const env = { TOKEN_KEY: randomBytes(32).toString('base64'), ADMIN_PASSWORD: randomBytes(24).toString('hex') }
let db,
  reads = 0,
  writes = 0
// 计入完整 API 调用的鉴权、机器人归属和列表查询，使用本地 D1 返回的行数。
function measure(result) {
  reads += result.meta.rows_read
  writes += result.meta.rows_written
  return result
}
function meter(DB) {
  return {
    prepare(sql) {
      return {
        bind(...args) {
          const statement = DB.prepare(sql).bind(...args)
          return {
            statement,
            all: async () => measure(await statement.all()),
            first: async () => measure(await statement.all()).results[0] ?? null,
            run: async () => measure(await statement.run()),
          }
        },
      }
    },
    async batch(list) {
      return (await DB.batch(list.map((i) => i.statement))).map(measure)
    },
  }
}
async function request(path, bot = 123456) {
  reads = 0
  writes = 0
  const response = await worker.fetch(
    new Request('https://test.example/api/bots/' + bot + path, {
      headers: { Authorization: 'Bearer ' + session },
    }),
    env,
    {},
  )
  const data = await response.json()
  assert.equal(response.status, 200, JSON.stringify(data).slice(0, 200))
  assert.equal(writes, 0, '读取接口不能写入 D1')
  return data
}
before(async () => {
  const DB = await migrate(mf)
  db = database({ DB })
  env.DB = meter(DB)
  await db.run(
    'INSERT INTO sessions(digest,account,expires) VALUES(?,1,unixepoch()+3600)',
    hex(await sha(session)),
  )
  await db.run(
    "INSERT INTO bots(id,username,uid,token,connected) VALUES(123456,'demo','main','test',1),(222222,'archive','archive','test',1)",
  )
})
after(() => mf.dispose())

test('默认同步的 D1 读取消耗与历史消息数量无关', async () => {
  let existing = 0
  const url = '/inbox/sync?scope=0&kind=all'
  for (const n of [1000, 10000, 50000]) {
    const users = n / 10
    await db.run(
      `WITH RECURSIVE x(n) AS (VALUES(1) UNION ALL SELECT n+1 FROM x WHERE n<?)
      INSERT OR IGNORE INTO visitors(bot,scope,uid,name) SELECT 123456,0,n+1000000000,printf('user%d',n) FROM x`,
      users,
    )
    await db.run(
      `WITH RECURSIVE x(n) AS (VALUES(?) UNION ALL SELECT n+1 FROM x WHERE n<?)
      INSERT INTO events(bot,scope,uid,origin,mid,body,group_mid)
      SELECT 123456,0,1000000001+(n-1)%?,CASE WHEN (n-1)/?%2=0 THEN 'in' ELSE 'panel' END,n,printf('%0100d',n),n FROM x`,
      existing + 1,
      n,
      users,
      users,
    )
    existing = n
    const start = await request(url)
    const first = reads
    assert.equal(start.contacts.items.length, 40)
    assert.equal(start.page.items[0].id, n)
    assert.equal(start.page.items.length, 50)
    assert.ok(first <= 260)
    const idle = await request(url + '&since=' + start.version)
    assert.equal(idle.unchanged, true)
    const poll = reads
    assert.ok(poll <= 8)
    const summary = await request('/stats')
    assert.equal(summary.users, users)
    assert.equal(summary.pending, start.pending)
    assert.equal(
      summary.daily.reduce((sum, day) => sum + day.incoming + day.outgoing, 0),
      n,
    )
    const cold = reads
    assert.ok(cold <= users + 32)
    assert.deepEqual(await request('/stats'), summary)
    assert.ok(reads <= 10)
    console.log({ history: n, first, poll, coldStats: cold, cachedStats: reads })
    for (const params of [
      'kind=photos',
      'kind=links',
      'kind=hold',
      'pending=true',
      'uid=1000000001',
      'before=800',
    ]) {
      await request('/inbox/sync?scope=0&' + params)
      assert.ok(reads <= 260, params + ' reads ' + reads)
    }
  }
})

test('旧消息清理默认关闭，按批保留待回复、最新记录和正在审核的原文', async () => {
  await db.run('INSERT INTO visitors(bot,scope,uid) VALUES(222222,0,5),(222222,0,6)')
  const old = Math.floor(Date.now() / 1000) - 100 * 86400
  await db.run(
    `WITH RECURSIVE x(n) AS (VALUES(1) UNION ALL SELECT n+1 FROM x WHERE n<25)
    INSERT INTO events(bot,scope,uid,origin,mid,created) SELECT 222222,0,5,'in',n,? FROM x`,
    old,
  )
  await db.run(
    `INSERT INTO events(bot,scope,uid,origin,mid,created) VALUES
    (222222,0,5,'panel',26,?),(222222,0,5,'hold',23,?),(222222,0,6,'in',27,?),
    (222222,0,6,'in',28,?),(222222,0,6,'auto',29,unixepoch())`,
    old,
    old,
    old,
    old,
  )
  const list = () => db.all('SELECT mid FROM events WHERE bot=222222 ORDER BY id')
  const tick = (days) => worker.scheduled({ scheduledTime: 900000 }, { ...env, HISTORY_DAYS: days })
  const head = await db.one('SELECT min(id) AS id FROM events WHERE bot=222222')
  await db.run("INSERT INTO maintenance VALUES('history',?)", head.id - 1)
  const snapshot = await request('/inbox/sync', 222222)
  assert.equal(snapshot.contacts.holds, 1)
  assert.equal(snapshot.pending, 1)
  await tick(undefined)
  await tick('5')
  await tick('invalid')
  assert.equal((await list()).length, 30)
  await tick('90')
  assert.equal((await list()).length, 10)
  await tick('90')
  assert.deepEqual(
    (await list()).map((r) => r.mid),
    [23, 26, 23, 27, 28, 29],
  )
  const fresh = await request('/inbox/sync?since=' + snapshot.version, 222222)
  assert.equal(fresh.pending, 1)
  assert.equal(fresh.contacts.holds, 1)
  assert.equal(fresh.contacts.items.length, 2)
  assert.equal((await db.all('PRAGMA foreign_key_check')).length, 0)
})
