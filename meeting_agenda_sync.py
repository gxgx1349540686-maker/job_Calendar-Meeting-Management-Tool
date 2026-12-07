"""Link valid same-week agenda submissions to a unique existing decision meeting."""
import json

def link(db,week):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='meeting_submissions'").fetchone():return
    matches=[key for key,raw in db.execute('SELECT id,payload FROM meetings WHERE week=?',(week,)) if '业务决策' in str(json.loads(raw).get('名称') or '') and not json.loads(raw).get('已取消')]
    if len(matches)!=1:return
    db.execute('CREATE TABLE IF NOT EXISTS meeting_agenda_links(meeting TEXT,submission INTEGER,source TEXT,PRIMARY KEY(meeting,submission))')
    for number,raw in db.execute("SELECT id,fields FROM meeting_submissions WHERE kind='业务决策会议事项提报' AND status IN ('待核对','待管理员核对','已核对')").fetchall():
        p=json.loads(raw)
        if p.get('目标周')!=week or not p.get('业务决策会议事项提报'):continue
        old=db.execute('SELECT meeting FROM meeting_agenda_links WHERE submission=?',(number,)).fetchall()
        if old and any(key!=matches[0] for key, in old):continue
        db.execute('INSERT OR IGNORE INTO meeting_agenda_links VALUES(?,?,?)',(matches[0],number,'同周有效议题提报'+str(number)))
    db.commit()
