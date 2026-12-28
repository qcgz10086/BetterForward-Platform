CREATE UNIQUE INDEX single_broadcast ON jobs(bot) WHERE status IN ('queued','running');

CREATE TRIGGER cancel_broadcast AFTER UPDATE OF enabled,group_id,token ON bots
WHEN NEW.enabled=0 OR NEW.group_id IS NOT OLD.group_id OR NEW.token!=OLD.token
BEGIN
  DELETE FROM targets WHERE task IN (SELECT task_id FROM jobs WHERE bot=NEW.id AND status IN ('queued','running'));
  UPDATE jobs SET status='error',skipped=total-sent-failed,lease=0 WHERE bot=NEW.id AND status IN ('queued','running');
END;

CREATE TRIGGER disable_broadcast AFTER UPDATE OF is_active ON accounts WHEN NEW.is_active=0
BEGIN
  DELETE FROM targets WHERE task IN (SELECT task_id FROM jobs JOIN bots ON jobs.bot=bots.id WHERE bots.account=NEW.id);
  UPDATE jobs SET status='error',skipped=total-sent-failed,lease=0
    WHERE bot IN (SELECT id FROM bots WHERE account=NEW.id) AND status IN ('queued','running');
END;
