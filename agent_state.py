"""Shared version checks and explicit task state for bounded execution."""
import hashlib,json

def initialize(db):
    db.executescript("""CREATE TABLE IF NOT EXISTS agent_task_events(id INTEGER PRIMARY KEY,userid TEXT,domain TEXT,reference TEXT,event TEXT,payload TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS agent_pending_context(userid TEXT PRIMARY KEY,domain TEXT,reference TEXT,question TEXT,updated_at TEXT DEFAULT CURRENT_TIMESTAMP);""")
def event(db,uid,domain,reference,name,payload):
    initialize(db)
    with db:db.execute('INSERT INTO agent_task_events(userid,domain,reference,event,payload) VALUES(?,?,?,?,?)',(uid,domain,reference,name,json.dumps(payload,ensure_ascii=False)))
def pending(db,uid,domain,reference,question):
    initialize(db)
    with db:db.execute('INSERT OR REPLACE INTO agent_pending_context(userid,domain,reference,question) VALUES(?,?,?,?)',(uid,domain,reference,question))
def input_version(db,week):
    sources={'meetings':db.execute('SELECT id,payload FROM meetings WHERE week=? ORDER BY id',(week,)).fetchall()}
    for name,sql in [('bu','SELECT meeting_date,title,starts,ends FROM bu_schedule_import WHERE week_start=? ORDER BY meeting_date,title,starts'),('rules','SELECT payload FROM schedule_week_rules WHERE week=?')]:
        table='bu_schedule_import' if name=='bu' else 'schedule_week_rules'
        if db.execute("SELECT 1 FROM sqlite_master WHERE name=?",(table,)).fetchone():sources[name]=db.execute(sql,(week,)).fetchall()
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='meeting_agenda_links'").fetchone():
        sources['agenda']=db.execute('SELECT l.meeting,l.submission,s.fields FROM meeting_agenda_links l JOIN meeting_submissions s ON s.id=l.submission JOIN meetings m ON m.id=l.meeting WHERE m.week=? ORDER BY l.meeting,l.submission',(week,)).fetchall()
    return hashlib.sha256(json.dumps(sources,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
