"""Shared per-user conversation state, independent of business-specific routes."""
import json

class AgentContext:
    def __init__(self,db):
        self.db=db
        db.executescript("""CREATE TABLE IF NOT EXISTS agent_turns(id INTEGER PRIMARY KEY,userid TEXT,message_id TEXT,role TEXT,content TEXT,UNIQUE(message_id,role));
        CREATE TABLE IF NOT EXISTS agent_tasks(userid TEXT,domain TEXT,payload TEXT,version INTEGER DEFAULT 1,state TEXT DEFAULT '草稿',PRIMARY KEY(userid,domain));""")
    def remember(self,uid,mid,role,content):
        with self.db:self.db.execute('INSERT OR IGNORE INTO agent_turns(userid,message_id,role,content) VALUES(?,?,?,?)',(uid,mid,role,content))
    def history(self,uid,limit=12):
        return [{'角色':r,'内容':c} for r,c in reversed(self.db.execute('SELECT role,content FROM agent_turns WHERE userid=? ORDER BY id DESC LIMIT ?',(uid,limit)).fetchall())]
    def tasks(self,uid):
        return [{'领域':d,'版本':v,'状态':s,'内容':json.loads(p)} for d,p,v,s in self.db.execute('SELECT domain,payload,version,state FROM agent_tasks WHERE userid=?',(uid,))]
    def update(self,uid,domain,changes,clear=(),expected=None):
        row=self.db.execute('SELECT payload,version FROM agent_tasks WHERE userid=? AND domain=?',(uid,domain)).fetchone()
        payload=json.loads(row[0]) if row else {};version=row[1] if row else 0
        if expected is not None and version!=expected:raise ValueError('任务版本已变化，需要重新核对')
        for key in clear:payload.pop(key,None)
        payload.update(changes)
        payload.setdefault('提报人ID',uid)
        if domain=='会议':
            from business_identity import defaults
            payload=defaults(payload,uid)
        elif not payload.get('负责人'):
            payload['负责人']=payload.get('提报人') or uid
            payload['负责人来源']='默认提报人'
        with self.db:self.db.execute('INSERT OR REPLACE INTO agent_tasks VALUES(?,?,?,?,?)',(uid,domain,json.dumps(payload,ensure_ascii=False),version+1,'草稿'))
        return payload,version+1
