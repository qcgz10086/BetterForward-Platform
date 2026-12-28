CREATE TABLE sessions (
  digest TEXT PRIMARY KEY,
  expires INTEGER NOT NULL
);

CREATE TABLE attempts (
  ip TEXT PRIMARY KEY,
  count INTEGER NOT NULL,
  expires INTEGER NOT NULL
);

CREATE TABLE bots (
  id INTEGER PRIMARY KEY,
  username TEXT NOT NULL,
  token TEXT NOT NULL,
  owner INTEGER,
  pairing TEXT,
  valid_until INTEGER,
  connected INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  bot INTEGER NOT NULL REFERENCES bots(id) ON DELETE CASCADE,
  visitor INTEGER NOT NULL,
  name TEXT,
  source TEXT NOT NULL CHECK (source IN ('visitor','telegram','web')),
  body TEXT NOT NULL,
  created INTEGER NOT NULL DEFAULT (unixepoch()),
  update_id INTEGER,
  owner INTEGER,
  relay_id INTEGER,
  status TEXT NOT NULL,
  through_id INTEGER,
  UNIQUE (bot, update_id),
  UNIQUE (bot, owner, relay_id)
);
CREATE INDEX history ON messages(bot, visitor, id);

CREATE TABLE chats (
  bot INTEGER NOT NULL REFERENCES bots(id) ON DELETE CASCADE,
  visitor INTEGER NOT NULL,
  name TEXT NOT NULL,
  latest INTEGER NOT NULL,
  incoming INTEGER NOT NULL,
  answered INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (bot, visitor)
);
CREATE INDEX recent ON chats(bot, latest DESC);

CREATE TRIGGER received AFTER INSERT ON messages WHEN NEW.source = 'visitor'
BEGIN
  INSERT INTO chats (bot, visitor, name, latest, incoming)
  VALUES (NEW.bot, NEW.visitor, NEW.name, NEW.id, NEW.id)
  ON CONFLICT (bot, visitor) DO UPDATE SET
    name = NEW.name, latest = NEW.id, incoming = NEW.id;
END;

-- 回复只处理发送前已读到的消息，发送期间的新追问仍标记为待回复。
CREATE TRIGGER replied AFTER UPDATE OF status ON messages
WHEN NEW.source != 'visitor' AND NEW.status = 'sent'
BEGIN
  UPDATE chats SET latest = max(latest, NEW.id), answered = max(answered, NEW.through_id)
    WHERE bot = NEW.bot AND visitor = NEW.visitor;
END;
