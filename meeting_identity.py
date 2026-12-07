"""Read-only canonical object projection; name equality never establishes identity."""
import hashlib,json
from collections import Counter
from meeting_records import key

INACTIVE=('已取消','已撤回','重复归档','测试失败隔离')
def table(db,name):return bool(db.execute('SELECT 1 FROM sqlite_master WHERE name=?',(name,)).fetchone())

def inferred_links(db):
 if not (table(db,'meeting_drafts_v2') and table(db,'meeting_submissions')):return {}
 links=dict(db.execute('SELECT draft,submission FROM meeting_draft_submission')) if table(db,'meeting_draft_submission') else {}
 drafts=[(n,key(owner,json.loads(raw))) for n,owner,raw,state in db.execute('SELECT id,owner,payload,state FROM meeting_drafts_v2') if state not in INACTIVE and n not in links]
 used=set(links.values())
 submissions=[(n,key(owner,json.loads(raw))) for n,owner,raw,state in db.execute("SELECT id,sender,fields,status FROM meeting_submissions WHERE kind='会议提报'") if state not in INACTIVE and n not in used]
 dc=Counter(k for n,k in drafts);sc=Counter(k for n,k in submissions);by={k:n for n,k in submissions if sc[k]==1}
 return {n:by[k] for n,k in drafts if dc[k]==1 and k in by}

def backfill_links(db,source):
 from meeting_records import initialize
 initialize(db);pairs=inferred_links(db)
 db.execute('CREATE TABLE IF NOT EXISTS meeting_identity_link_audit(draft INTEGER,submission INTEGER,source TEXT,PRIMARY KEY(draft,submission))')
 with db:
  for draft,submission in pairs.items():
   db.execute('INSERT OR IGNORE INTO meeting_draft_submission VALUES(?,?)',(draft,submission))
   db.execute('INSERT OR IGNORE INTO meeting_identity_link_audit VALUES(?,?,?)',(draft,submission,source))
 return pairs

def catalog(db,week):
 from meeting_field_contract import normalize
 from meeting_followup import version
 links=dict(db.execute('SELECT draft,submission FROM meeting_draft_submission')) if table(db,'meeting_draft_submission') else {}
 links.update(inferred_links(db));result={}
 def add(identity,kind,n,owner,p,raw,state):
  fields=normalize(p)
  result[identity]={'identity':identity,'kind':kind,'id':n,'owner':owner,'name':fields.get('会议名称'),'time':fields.get('预期开会时间'),'responsible':fields.get('负责人'),'fields':fields,'version':version(db,n) if kind=='draft' else hashlib.sha256((raw+'|'+state).encode()).hexdigest(),'published':False}
 if table(db,'meeting_drafts_v2'):
  for n,owner,raw,state in db.execute("SELECT id,owner,payload,state FROM meeting_drafts_v2 WHERE state IN ('草稿','待核对','待安排','已提交')"):
   p=json.loads(raw)
   if p.get('目标周')==week:add('submission-'+str(links[n]) if n in links else 'draft-'+str(n),'draft',n,owner,p,raw,state)
 if table(db,'meeting_submissions'):
  for n,owner,raw,state in db.execute("SELECT id,sender,fields,status FROM meeting_submissions WHERE kind='会议提报'"):
   p=json.loads(raw)
   if state in INACTIVE or p.get('目标周')!=week:continue
   identity='submission-'+str(n)
   if identity not in result:add(identity,'submission',n,owner,p,raw,state)
 if table(db,'meetings'):
  for n,owner,raw in db.execute('SELECT id,owner,payload FROM meetings WHERE week=?',(week,)):
   p=json.loads(raw)
   if p.get('状态') in INACTIVE:continue
   add(n,'meeting',n,owner,p,raw,str(p.get('状态') or ''))
 return list(result.values())
