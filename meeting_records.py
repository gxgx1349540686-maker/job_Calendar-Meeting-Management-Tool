"""Business identity, revision audit and exact-content deduplication for meeting intake."""
import hashlib,json
from meeting_field_contract import normalize

def key(owner,payload):
 fields=normalize(payload)
 canonical={'owner':owner,'week':payload.get('目标周'),'fields':fields}
 return hashlib.sha256(json.dumps(canonical,ensure_ascii=False,sort_keys=True).encode()).hexdigest()

def initialize(db):
 db.executescript("""CREATE TABLE IF NOT EXISTS meeting_draft_revisions(draft INTEGER,version INTEGER,payload TEXT,source TEXT,PRIMARY KEY(draft,version));
 CREATE TABLE IF NOT EXISTS meeting_draft_submission(draft INTEGER PRIMARY KEY,submission INTEGER UNIQUE);
 CREATE TABLE IF NOT EXISTS meeting_duplicate_aliases(kind TEXT,duplicate INTEGER,canonical INTEGER,original TEXT,PRIMARY KEY(kind,duplicate));
 CREATE TABLE IF NOT EXISTS meeting_draft_inputs(message TEXT,draft INTEGER,raw TEXT,PRIMARY KEY(message,draft));""")

def collapse_duplicates(db):
 initialize(db);seen={}
 for n,owner,raw,state in db.execute("SELECT id,owner,payload,state FROM meeting_drafts_v2 WHERE state IN ('草稿','待核对','已提交') ORDER BY id").fetchall():
  signature=key(owner,json.loads(raw))
  if signature in seen:
   with db:
    db.execute('INSERT OR IGNORE INTO meeting_duplicate_aliases VALUES(?,?,?,?)',('draft',n,seen[signature],json.dumps({'payload':json.loads(raw),'state':state},ensure_ascii=False)))
    db.execute("UPDATE meeting_drafts_v2 SET state='重复归档' WHERE id=?",(n,))
  else:seen[signature]=n

 if not db.execute("SELECT 1 FROM sqlite_master WHERE name='meeting_submissions'").fetchone():return
 seen={}
 for n,owner,raw,status in db.execute("SELECT id,sender,fields,status FROM meeting_submissions WHERE kind='会议提报' AND status NOT IN ('重复归档','已撤回','已取消') ORDER BY id").fetchall():
  signature=key(owner,json.loads(raw))
  if signature in seen:
   # Already scheduled records cannot be silently collapsed; require a separate migration review.
   if db.execute("SELECT 1 FROM sqlite_master WHERE name='meetings'").fetchone() and db.execute('SELECT 1 FROM meetings WHERE id=?',('submission-'+str(n),)).fetchone():continue
   with db:
    db.execute('INSERT OR IGNORE INTO meeting_duplicate_aliases VALUES(?,?,?,?)',('submission',n,seen[signature],json.dumps({'fields':json.loads(raw),'status':status},ensure_ascii=False)))
    db.execute("UPDATE meeting_submissions SET status='重复归档' WHERE id=?",(n,))
  else:seen[signature]=n
 # Unique full-content evidence associates old representations; no name merging.
 from meeting_identity import backfill_links
 backfill_links(db,'exact-legacy-content-reconciliation')

def revision(db,n,payload,source):
 raw=json.dumps(payload,ensure_ascii=False,sort_keys=True)
 prior=db.execute('SELECT version,payload FROM meeting_draft_revisions WHERE draft=? ORDER BY version DESC LIMIT 1',(n,)).fetchone()
 if prior and prior[1]==raw:return prior[0]
 version=prior[0]+1 if prior else 1
 db.execute('INSERT INTO meeting_draft_revisions VALUES(?,?,?,?)',(n,version,raw,source));return version
