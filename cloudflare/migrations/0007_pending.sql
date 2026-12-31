-- 封禁期间保留实际收发记录，解封后按原记录判断是否需要回复。
DROP TRIGGER visitor_changed;
DROP TRIGGER visitor_added;
CREATE TRIGGER visitor_changed AFTER UPDATE OF name,username,nickname,bio,color,note,banned,verified_at,latest,incoming,answered ON visitors
WHEN NEW.name IS NOT OLD.name OR NEW.username IS NOT OLD.username OR NEW.nickname IS NOT OLD.nickname
 OR NEW.bio IS NOT OLD.bio OR NEW.color IS NOT OLD.color OR NEW.note IS NOT OLD.note
 OR NEW.banned IS NOT OLD.banned OR NEW.verified_at IS NOT OLD.verified_at
 OR NEW.latest IS NOT OLD.latest OR NEW.incoming IS NOT OLD.incoming OR NEW.answered IS NOT OLD.answered
BEGIN
  UPDATE inbox_state SET version=hex(randomblob(12)),
    pending=pending+((NEW.banned=0 AND NEW.incoming>NEW.answered))-((OLD.banned=0 AND OLD.incoming>OLD.answered))
    WHERE bot=NEW.bot AND scope=NEW.scope;
END;
CREATE TRIGGER visitor_added AFTER INSERT ON visitors
BEGIN
  INSERT INTO inbox_state(bot,scope,version,pending) VALUES(NEW.bot,NEW.scope,hex(randomblob(12)),(NEW.banned=0 AND NEW.incoming>NEW.answered))
  ON CONFLICT(bot,scope) DO UPDATE SET version=excluded.version,pending=pending+excluded.pending;
END;

UPDATE inbox_state SET version=hex(randomblob(12)), pending=(
  SELECT count(*) FROM visitors v INDEXED BY unanswered
  WHERE v.bot=inbox_state.bot AND v.scope=inbox_state.scope AND v.banned=0 AND v.incoming>v.answered
);
