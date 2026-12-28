ALTER TABLE visitors ADD COLUMN lang_at INTEGER;
ALTER TABLE visitors ADD COLUMN locale TEXT;
ALTER TABLE events ADD COLUMN translated_mid INTEGER;
CREATE TABLE spam_topics(bot INTEGER REFERENCES bots ON DELETE CASCADE,scope INTEGER,thread INTEGER,PRIMARY KEY(bot,scope));
CREATE TRIGGER switching_group AFTER UPDATE OF group_id ON bots WHEN NEW.group_id IS NOT OLD.group_id
BEGIN
  INSERT OR REPLACE INTO spam_topics(bot,scope,thread) VALUES(NEW.id,coalesce(OLD.group_id,0),OLD.spam_thread);
  UPDATE bots SET spam_thread=(SELECT thread FROM spam_topics WHERE bot=NEW.id AND scope=NEW.group_id),
    pairing=NULL,valid_until=NULL WHERE id=NEW.id;
  DELETE FROM challenges WHERE bot=NEW.id;
END;
CREATE TRIGGER last_admin BEFORE UPDATE OF role,is_active ON accounts
WHEN OLD.role='admin' AND OLD.is_active=1 AND (NEW.role!='admin' OR NEW.is_active=0)
AND NOT EXISTS(SELECT 1 FROM accounts WHERE role='admin' AND is_active=1 AND id!=OLD.id)
BEGIN
  SELECT RAISE(ABORT,'last_admin');
END;
