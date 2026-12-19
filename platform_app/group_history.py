"""Keep Telegram topic and message IDs scoped to their forwarding group."""

from contextlib import closing
import sqlite3

from diskcache import Cache


def activate_group(directory, group_id):
    """Switch the engine's live tables while keeping previous groups available."""
    # Telegram group IDs are negative. Zero represents the unbound state.
    group_id = group_id or 0
    uri = (directory / "storage.db").as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        previous = conn.execute("SELECT value FROM settings WHERE key='platform_group_id'").fetchone()
        if not previous:
            # On first launch an imported database belongs to the supplied group.
            conn.execute("INSERT INTO settings(key,value) VALUES('platform_group_id',?)", (str(group_id),))
            return
        old_group = int(previous[0])
        if old_group == group_id:
            return

        # Both directions of the visitor/topic cache must expire before reusing IDs.
        with Cache(str(directory / "cache")) as cache:
            cache.clear()
        for table, columns in (
            ("topics", "id,user_id,thread_id,note"),
            ("messages", "id,received_id,forwarded_id,topic_id,in_group"),
        ):
            archive = f"platform_archived_{table}"
            conn.execute(f"CREATE TABLE IF NOT EXISTS {archive} AS "
                         f"SELECT 0 AS group_id,{columns} FROM {table} WHERE 0")
            conn.execute(f"INSERT INTO {archive} SELECT ?,{columns} FROM {table}", (old_group,))
            conn.execute(f"DELETE FROM {table}")
            conn.execute(f"INSERT INTO {table} ({columns}) SELECT {columns} FROM {archive} "
                         "WHERE group_id=?", (group_id,))
            conn.execute(f"DELETE FROM {archive} WHERE group_id=?", (group_id,))

        conn.execute("CREATE TABLE IF NOT EXISTS platform_spam_topics(group_id INTEGER PRIMARY KEY, topic TEXT)")
        conn.execute("INSERT OR REPLACE INTO platform_spam_topics SELECT ?,value FROM settings "
                     "WHERE key='spam_topic'", (old_group,))
        conn.execute("DELETE FROM settings WHERE key='spam_topic'")
        conn.execute("INSERT INTO settings(key,value) SELECT 'spam_topic',topic FROM platform_spam_topics "
                     "WHERE group_id=?", (group_id,))
        conn.execute("UPDATE settings SET value=? WHERE key='platform_group_id'", (str(group_id),))
