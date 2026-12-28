import initSqlJs from 'sql.js'
import wasm from 'sql.js/dist/sql-wasm.wasm?url'
import { unpack, convertTables } from './snapshot.js'
export async function convert(form) {
  const file = form.get('backup')
  if (file && (await file.slice(0, 4).text()) !== 'BFB1') return
  const input = file
    ? await unpack(file, form.get('password'))
    : {
        bytes: new Uint8Array(await form.get('database').arrayBuffer()),
        words: await form.get('keywords')?.text(),
        meta: { language: form.get('language'), group_id: Number(form.get('group_id')) },
      }
  const SQL = await initSqlJs({ locateFile: () => wasm })
  const db = new SQL.Database(input.bytes)
  try {
    const data = convertTables(db, input)
    form.delete('backup')
    form.delete('database')
    form.delete('keywords')
    form.delete('password')
    const blob = new Blob([JSON.stringify(data)], { type: 'application/json' })
    if (blob.size > 14 * 1024 * 1024) throw new Error('转换后的快照超过 14 MiB')
    form.set('snapshot', blob, 'snapshot.json')
  } finally {
    db.close()
  }
}
