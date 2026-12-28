CREATE TABLE accounts (
 id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE COLLATE NOCASE, password TEXT,
 display_name TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'user', max_bots INTEGER NOT NULL DEFAULT 3,
 is_active INTEGER NOT NULL DEFAULT 1, tg_user_id INTEGER UNIQUE, tg_username TEXT, tg_photo_url TEXT,
 created_at INTEGER DEFAULT (unixepoch()), last_login_at INTEGER
);
INSERT INTO accounts(id,username,display_name,role,max_bots) VALUES(1,'admin','管理员','admin',100);
CREATE TABLE platform (id INTEGER PRIMARY KEY, registration_mode TEXT, default_max_bots INTEGER, master TEXT);
INSERT INTO platform VALUES(1,'invite_only',3,NULL);
CREATE TABLE invites (code TEXT PRIMARY KEY,note TEXT,max_uses INTEGER,used_count INTEGER DEFAULT 0,
 expires_at INTEGER,created_by INTEGER,created_at INTEGER DEFAULT (unixepoch()));
DELETE FROM sessions;
ALTER TABLE sessions ADD COLUMN account INTEGER REFERENCES accounts(id) ON DELETE CASCADE;
ALTER TABLE bots ADD COLUMN account INTEGER NOT NULL DEFAULT 1;
ALTER TABLE bots ADD COLUMN uid TEXT;
ALTER TABLE bots ADD COLUMN title TEXT;
ALTER TABLE bots ADD COLUMN language TEXT DEFAULT 'zh_CN';
ALTER TABLE bots ADD COLUMN endpoint TEXT DEFAULT '';
ALTER TABLE bots ADD COLUMN group_id INTEGER;
ALTER TABLE bots ADD COLUMN group_title TEXT;
ALTER TABLE bots ADD COLUMN panel_only INTEGER DEFAULT 1;
ALTER TABLE bots ADD COLUMN enabled INTEGER DEFAULT 1;
ALTER TABLE bots ADD COLUMN failure TEXT;
ALTER TABLE bots ADD COLUMN spam_thread INTEGER;
ALTER TABLE bots ADD COLUMN mask TEXT;
ALTER TABLE bots ADD COLUMN hook TEXT;
UPDATE bots SET uid=lower(hex(randomblob(16))),title=username,enabled=connected;
CREATE UNIQUE INDEX bot_uid ON bots(uid);
CREATE INDEX owned ON bots(account);

CREATE TABLE settings (bot INTEGER REFERENCES bots ON DELETE CASCADE, name TEXT, data TEXT NOT NULL,
 revision INTEGER NOT NULL DEFAULT 1, PRIMARY KEY(bot,name));
CREATE TABLE rules (id INTEGER PRIMARY KEY AUTOINCREMENT,bot INTEGER REFERENCES bots ON DELETE CASCADE,kind TEXT,data TEXT);
CREATE INDEX bot_rules ON rules(bot,kind);
CREATE TABLE candidates (bot INTEGER REFERENCES bots ON DELETE CASCADE,chat_id INTEGER,chat_title TEXT,
 is_forum INTEGER,can_manage_topics INTEGER,can_delete_messages INTEGER,PRIMARY KEY(bot,chat_id));
CREATE TABLE visitors (bot INTEGER REFERENCES bots ON DELETE CASCADE,scope INTEGER,uid INTEGER,
 name TEXT,username TEXT,note TEXT,tag TEXT,nickname TEXT,bio TEXT,color TEXT DEFAULT 'teal',lang TEXT,
 thread INTEGER,banned INTEGER DEFAULT 0,verified_at INTEGER,permissions TEXT DEFAULT '{}',
 first_seen INTEGER DEFAULT (unixepoch()),last_seen INTEGER DEFAULT (unixepoch()),
 last_notice INTEGER DEFAULT 0,message_count INTEGER DEFAULT 0,latest INTEGER DEFAULT 0,
 incoming INTEGER DEFAULT 0,answered INTEGER DEFAULT 0,PRIMARY KEY(bot,scope,uid),UNIQUE(bot,scope,thread));
CREATE INDEX visitor_latest ON visitors(bot,scope,latest DESC);
CREATE TABLE events (
 id INTEGER PRIMARY KEY AUTOINCREMENT,bot INTEGER REFERENCES bots ON DELETE CASCADE,scope INTEGER,uid INTEGER,
 origin TEXT,mid INTEGER,kind TEXT DEFAULT 'text',body TEXT DEFAULT '',translation TEXT,links TEXT DEFAULT '[]',
 file_id TEXT,created INTEGER DEFAULT (unixepoch()),edited INTEGER,reason TEXT,revision INTEGER DEFAULT 1,
 through_id INTEGER,relay_id INTEGER,owner INTEGER,group_mid INTEGER,status TEXT DEFAULT 'sent',
 UNIQUE(bot,scope,uid,origin,mid), UNIQUE(bot,owner,relay_id), UNIQUE(bot,scope,group_mid));
CREATE INDEX dialog ON events(bot,scope,uid,id);
CREATE INDEX kind ON events(bot,scope,origin,id);
CREATE INDEX days ON events(bot,scope,created);
CREATE TABLE updates (bot INTEGER REFERENCES bots ON DELETE CASCADE,update_id INTEGER,created INTEGER DEFAULT (unixepoch()),PRIMARY KEY(bot,update_id));
CREATE INDEX update_age ON updates(created);
CREATE TABLE feedback (bot INTEGER REFERENCES bots ON DELETE CASCADE,scope INTEGER,event INTEGER,label INTEGER,body TEXT,PRIMARY KEY(bot,scope,event));
CREATE TABLE challenges (bot INTEGER REFERENCES bots ON DELETE CASCADE,scope INTEGER,uid INTEGER,
 kind TEXT,token TEXT UNIQUE,data TEXT,expires INTEGER,attempts INTEGER DEFAULT 0,PRIMARY KEY(bot,scope,uid,kind));
CREATE TABLE jobs (task_id TEXT PRIMARY KEY,bot INTEGER REFERENCES bots ON DELETE CASCADE,scope INTEGER,
 data TEXT,total INTEGER,sent INTEGER DEFAULT 0,failed INTEGER DEFAULT 0,skipped INTEGER DEFAULT 0,
 status TEXT DEFAULT 'queued',lease INTEGER DEFAULT 0);
CREATE TABLE targets (task TEXT REFERENCES jobs ON DELETE CASCADE,uid INTEGER,PRIMARY KEY(task,uid));

INSERT INTO visitors(bot,scope,uid,name,latest,incoming,answered,message_count)
 SELECT bot,0,visitor,name,latest,incoming,answered,1 FROM chats;
INSERT INTO events(id,bot,scope,uid,origin,body,created,owner,relay_id,status,through_id)
 SELECT id,bot,0,visitor,CASE source WHEN 'visitor' THEN 'in' WHEN 'web' THEN 'panel' ELSE 'group' END,
 body,created,owner,relay_id,status,through_id FROM messages;
INSERT INTO updates(bot,update_id) SELECT bot,update_id FROM messages WHERE update_id IS NOT NULL;
DROP TABLE chats;
DROP TABLE messages;

CREATE TRIGGER journal AFTER INSERT ON events WHEN NEW.origin!='hold'
BEGIN
 UPDATE visitors SET latest=max(latest,NEW.id),
 incoming=CASE WHEN NEW.origin='in' THEN max(incoming,NEW.id) ELSE incoming END,
 message_count=message_count+(NEW.origin='in'),last_seen=max(last_seen,NEW.created),
 answered=CASE WHEN NEW.origin IN ('group','panel','template') THEN max(answered,coalesce(NEW.through_id,NEW.id)) ELSE answered END
 WHERE bot=NEW.bot AND scope=NEW.scope AND uid=NEW.uid;
END;

CREATE TRIGGER released AFTER UPDATE OF origin ON events WHEN OLD.origin='hold' AND NEW.origin='in'
BEGIN
 UPDATE visitors SET latest=max(latest,NEW.id),incoming=max(incoming,NEW.id),message_count=message_count+1
 WHERE bot=NEW.bot AND scope=NEW.scope AND uid=NEW.uid;
END;
