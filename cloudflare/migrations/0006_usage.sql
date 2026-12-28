-- 列表按所需顺序读取，避免先按访客联表再对所有消息排序。
DROP INDEX kind;
DROP INDEX days;
CREATE INDEX feed ON events(bot,scope,id DESC) WHERE origin!='hold';
CREATE INDEX held ON events(bot,scope,id DESC) WHERE origin='hold';
CREATE INDEX pictures ON events(bot,scope,id DESC) WHERE origin!='hold' AND kind='photo' AND file_id IS NOT NULL;
CREATE INDEX linked ON events(bot,scope,id DESC) WHERE origin!='hold' AND links!='[]';
CREATE INDEX unanswered ON visitors(bot,scope,latest DESC) WHERE incoming>answered;
CREATE INDEX expired_sessions ON sessions(expires);
CREATE INDEX expired_attempts ON attempts(expires);
CREATE INDEX expired_challenges ON challenges(expires);

-- 每个收件范围有独立的版本号。随机版本也能区分重新创建或还原的数据。
CREATE TABLE inbox_state (
  bot INTEGER REFERENCES bots ON DELETE CASCADE, scope INTEGER, version TEXT NOT NULL,
  holds INTEGER NOT NULL DEFAULT 0, pending INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(bot,scope)
) WITHOUT ROWID;
INSERT INTO inbox_state(bot,scope,version,pending)
 SELECT bot,scope,hex(randomblob(12)),sum(incoming>answered) FROM visitors GROUP BY bot,scope;
UPDATE inbox_state SET holds=(SELECT count(*) FROM events INDEXED BY held
  WHERE bot=inbox_state.bot AND scope=inbox_state.scope AND origin='hold');

-- 15 分钟覆盖当前各时区的偏移量，统计按机器人当地午夜划分。
CREATE TABLE traffic (
  bot INTEGER REFERENCES bots ON DELETE CASCADE, scope INTEGER, slot INTEGER,
  incoming INTEGER, outgoing INTEGER, blocked INTEGER, PRIMARY KEY(bot,scope,slot)
) WITHOUT ROWID;
CREATE INDEX traffic_age ON traffic(slot);
INSERT INTO traffic SELECT bot,scope,created/900*900,sum(origin='in'),
  sum(origin IN ('panel','group','template','auto')),sum(origin='hold')
  FROM events WHERE created>=unixepoch()-1382400 GROUP BY bot,scope,created/900;

CREATE TRIGGER event_added AFTER INSERT ON events
BEGIN
  -- 普通消息通过 journal 更新访客，和待回复数量共用一次写入。
  UPDATE inbox_state SET version=hex(randomblob(12)),holds=holds+1
    WHERE NEW.origin='hold' AND bot=NEW.bot AND scope=NEW.scope;
  INSERT INTO traffic SELECT NEW.bot,NEW.scope,NEW.created/900*900,NEW.origin='in',
    NEW.origin IN ('panel','group','template','auto'),NEW.origin='hold' WHERE NEW.created>=unixepoch()-1382400
  ON CONFLICT(bot,scope,slot) DO UPDATE SET incoming=incoming+excluded.incoming,
    outgoing=outgoing+excluded.outgoing,blocked=blocked+excluded.blocked;
END;
CREATE TRIGGER event_edited AFTER UPDATE OF origin,revision,status ON events
WHEN NEW.origin!=OLD.origin OR NEW.revision!=OLD.revision OR NEW.status IS NOT OLD.status
BEGIN
  UPDATE inbox_state SET version=hex(randomblob(12)),holds=holds+(NEW.origin='hold')-(OLD.origin='hold')
    WHERE bot=NEW.bot AND scope=NEW.scope;
  UPDATE traffic SET incoming=incoming+(NEW.origin='in')-(OLD.origin='in'),
    blocked=blocked+(NEW.origin='hold')-(OLD.origin='hold')
    WHERE NEW.origin!=OLD.origin AND bot=NEW.bot AND scope=NEW.scope AND slot=NEW.created/900*900;
END;
CREATE TRIGGER event_removed AFTER DELETE ON events
BEGIN
  UPDATE inbox_state SET version=hex(randomblob(12)),holds=holds-(OLD.origin='hold')
    WHERE bot=OLD.bot AND scope=OLD.scope;
  UPDATE traffic SET incoming=incoming-(OLD.origin='in'),blocked=blocked-(OLD.origin='hold'),
    outgoing=outgoing-(OLD.origin IN ('panel','group','template','auto'))
    WHERE bot=OLD.bot AND scope=OLD.scope AND slot=OLD.created/900*900;
END;
CREATE TRIGGER visitor_changed AFTER UPDATE OF name,username,nickname,bio,color,note,banned,verified_at,latest,incoming,answered ON visitors
WHEN NEW.name IS NOT OLD.name OR NEW.username IS NOT OLD.username OR NEW.nickname IS NOT OLD.nickname
 OR NEW.bio IS NOT OLD.bio OR NEW.color IS NOT OLD.color OR NEW.note IS NOT OLD.note
 OR NEW.banned IS NOT OLD.banned OR NEW.verified_at IS NOT OLD.verified_at
 OR NEW.latest IS NOT OLD.latest OR NEW.incoming IS NOT OLD.incoming OR NEW.answered IS NOT OLD.answered
BEGIN
  UPDATE inbox_state SET version=hex(randomblob(12)),
    pending=pending+(NEW.incoming>NEW.answered)-(OLD.incoming>OLD.answered)
    WHERE bot=NEW.bot AND scope=NEW.scope;
END;
CREATE TRIGGER visitor_added AFTER INSERT ON visitors
BEGIN
  INSERT INTO inbox_state(bot,scope,version,pending) VALUES(NEW.bot,NEW.scope,hex(randomblob(12)),NEW.incoming>NEW.answered)
  ON CONFLICT(bot,scope) DO UPDATE SET version=excluded.version,pending=pending+excluded.pending;
END;
CREATE TABLE maintenance (name TEXT PRIMARY KEY, cursor INTEGER NOT NULL);
