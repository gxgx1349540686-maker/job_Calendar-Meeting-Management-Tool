"""Owner-scoped collection drafts, separate from formal ledger records."""
import json,uuid

def initialize(db):
 db.execute("CREATE TABLE IF NOT EXISTS item_collection_drafts(id TEXT PRIMARY KEY,owner TEXT,payload TEXT,version INTEGER,state TEXT,source TEXT,UNIQUE(owner,source))")
 if db.execute("SELECT 1 FROM sqlite_master WHERE name='item_intake'").fetchone():
  for owner,raw in db.execute('SELECT owner,payload FROM item_intake').fetchall():
   db.execute("INSERT OR IGNORE INTO item_collection_drafts VALUES(?,?,?,1,'收集中',?)",('legacy-'+owner,owner,raw,'legacy'))
  db.execute('DELETE FROM item_intake')
 db.commit()

def listing(db,owner):
 initialize(db)
 return [{'草稿编号':k,'内容':json.loads(raw),'版本':v,'状态':s} for k,raw,v,s in db.execute("SELECT id,payload,version,state FROM item_collection_drafts WHERE owner=? AND state IN ('收集中','待预览') ORDER BY rowid",(owner,))]

def save(db,owner,key,payload,version,source):
 initialize(db)
 with db:
  if key:
   if not db.execute("UPDATE item_collection_drafts SET payload=?,version=version+1 WHERE id=? AND owner=? AND version=? AND state='收集中'",(json.dumps(payload,ensure_ascii=False),key,owner,version)).rowcount:raise ValueError('草稿版本已变化')
  else:
   existing=db.execute('SELECT id FROM item_collection_drafts WHERE owner=? AND source=?',(owner,source)).fetchone()
   if existing:return existing[0]
   key=uuid.uuid4().hex
   db.execute("INSERT INTO item_collection_drafts VALUES(?,?,?,1,'收集中',?)",(key,owner,json.dumps(payload,ensure_ascii=False),source))
 if payload.get('来源会议编号'):snapshot(db,payload['来源会议编号'])
 return key

def finish(db,owner,key,state):
 with db:db.execute('UPDATE item_collection_drafts SET state=? WHERE id=? AND owner=?',(state,key,owner))
 row=db.execute('SELECT payload FROM item_collection_drafts WHERE id=? AND owner=?',(key,owner)).fetchone()
 if row:
  meeting=json.loads(row[0]).get('来源会议编号')
  if meeting:snapshot(db,meeting)

def snapshot(db,meeting):
 initialize(db)
 db.execute('CREATE TABLE IF NOT EXISTS meeting_item_snapshots(id TEXT PRIMARY KEY,meeting TEXT,payload TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP)')
 items=[{'草稿编号':k,'版本':v,'状态':state,'内容':json.loads(raw)} for k,raw,v,state in db.execute('SELECT id,payload,version,state FROM item_collection_drafts') if json.loads(raw).get('来源会议编号')==meeting]
 key=uuid.uuid4().hex
 with db:db.execute('INSERT INTO meeting_item_snapshots(id,meeting,payload) VALUES(?,?,?)',(key,meeting,json.dumps(items,ensure_ascii=False)))
 return {'快照编号':key,'会议编号':meeting,'事项':items}
