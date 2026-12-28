import { readFileSync, readdirSync } from 'node:fs'
export async function migrate(instance, seed = false, beforeUpgrade) {
  const db = await instance.getD1Database('DB')
  for (const name of readdirSync('migrations').sort()) {
    if (name.startsWith('0006')) await beforeUpgrade?.(db)
    const sql = readFileSync('migrations/' + name, 'utf8')
      .replaceAll('\r', '')
      .replace(/^--.*$/gm, '')
    for (const match of sql.matchAll(/CREATE TRIGGER[\s\S]*?\nEND;|[^\s;][^;]*;/g))
      await db.prepare(match[0]).run()
    if (seed && name.startsWith('0001')) {
      await db.prepare("INSERT INTO bots(id,username,token,connected) VALUES(22,'prior','test',1)").run()
      await db
        .prepare(
          "INSERT INTO messages(bot,visitor,name,source,body,status) VALUES(22,11,'guest','visitor','from cf1','panel')",
        )
        .run()
    }
  }
  return db
}
