"""Request-scoped execution diagnostics, never substituted by business data."""
from contextvars import ContextVar
request=ContextVar('agent_request',default={})
class AgentNodeError(RuntimeError):
    def __init__(self,node,cause):self.node=node;self.cause=cause;super().__init__(node+': '+cause)
def initialize(db):
    db.executescript("""CREATE TABLE IF NOT EXISTS agent_failures(id INTEGER PRIMARY KEY,userid TEXT,mid TEXT,node TEXT,error TEXT,task TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS agent_model_diagnostics(id INTEGER PRIMARY KEY,mid TEXT,node TEXT,attempt INTEGER,finish_reason TEXT,chars INTEGER,state TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP);""")
def record(db,uid,mid,node,error,task):
    initialize(db)
    with db:db.execute('INSERT INTO agent_failures(userid,mid,node,error,task) VALUES(?,?,?,?,?)',(uid,mid,node,error[:500],task[:3000]))
def latest(db,uid):
    initialize(db)
    return db.execute('SELECT mid,node,error,task FROM agent_failures WHERE userid=? ORDER BY id DESC LIMIT 1',(uid,)).fetchone()
