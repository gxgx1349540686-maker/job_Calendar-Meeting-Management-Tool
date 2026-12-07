"""Only the current schedule version can be an actionable review."""
import json

def exists(db, name):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (name,)).fetchone())

def current(db, week, revision):
    if not exists(db, 'schedule_runs'):return False
    row = db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1', (week,)).fetchone()
    return bool(row and row[0] == revision)

def tasks(db, userid):
    if not exists(db, 'schedule_review_queue'):
        return []
    return [(w, v, role, state) for w, v, role, state in db.execute(
        "SELECT week,revision,role,state FROM schedule_review_queue WHERE recipient=? AND state IN ('已送达待审核','待补充审核意见','要求修改','未通过','已通过')", (userid,))
        if current(db, w, v)]

def retire(db, week, revision):
    """Stop obsolete pending work, retaining decisions and all original records."""
    if not current(db, week, revision):
        return
    with db:
        if exists(db, 'schedule_review_queue'):
            db.execute("UPDATE schedule_review_queue SET state='旧版已停止' WHERE week=? AND revision!=? AND state!='已通过'", (week, revision))
        if exists(db, 'review_message_drafts'):
            db.execute("UPDATE review_message_drafts SET state='旧版已停止' WHERE week=? AND revision!=? AND state IN ('等待管理员确认正文','发送未获确认')", (week, revision))
        if exists(db, 'approval_jobs'):
            for number, raw in db.execute("SELECT id,reference FROM approval_jobs WHERE state IN ('待发送','待回复','待澄清','暂停')").fetchall():
                ref = json.loads(raw)
                if ref.get('kind') == 'formal_review' and ref.get('week') == week and ref.get('revision') != revision:
                    db.execute("UPDATE approval_jobs SET state='旧版已停止' WHERE id=?", (number,))
        if exists(db, 'action_reviews'):
            for number, raw in db.execute("SELECT id,payload FROM action_reviews WHERE kind='发送送审' AND state='待确认'").fetchall():
                data = json.loads(raw)
                if data.get('周一日期') == week and data.get('版本') != revision:
                    db.execute("UPDATE action_reviews SET state='旧版已停止' WHERE id=?", (number,))

def reconcile(db):
    if not exists(db, 'schedule_review_queue'):
        return
    for week, in db.execute('SELECT DISTINCT week FROM schedule_review_queue').fetchall():
        row=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
        if row:retire(db,week,row[0])
