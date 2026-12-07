"""Explicit identity changes and current linked views; source ownership stays immutable."""
import json
from business_identity import KNOWN_NAMES

IDENTITY=('负责人','负责人来源','提报人','提报人ID','提报人来源','提报人身份状态','原始提报人','原始提报人ID')
def table(db,name):return bool(db.execute('SELECT 1 FROM sqlite_master WHERE name=?',(name,)).fetchone())

def apply(db,payload,changes,origin):
 result={**payload,**changes}
 if not any(k in changes for k in ('负责人','提报人')):return result
 result.setdefault('原始提报人ID',payload.get('原始提报人ID') or origin)
 original_name=payload.get('提报人') if payload.get('提报人ID')==origin else None
 result.setdefault('原始提报人',payload.get('原始提报人') or original_name or KNOWN_NAMES.get(origin,origin))
 if '负责人' in changes:
  if not isinstance(changes['负责人'],str) or not changes['负责人'].strip():raise ValueError('负责人修改值不能为空')
  result['负责人']=changes['负责人'].strip();result['负责人来源']='用户明确指定'
 if '提报人' in changes:
  name=changes['提报人']
  if not isinstance(name,str) or not name.strip() or len(name)>80 or '\n' in name:raise ValueError('提报人修改值无效')
  name=name.strip();result['提报人']=name;result['提报人来源']='用户明确修改'
  from special_inquiries import contacts
  uid=contacts(db).get(name)
  if uid:result['提报人ID']=uid;result['提报人身份状态']='已核验缓存'
  else:result.pop('提报人ID',None);result['提报人身份状态']='姓名已更新，账号待核验'
 from business_identity import defaults
 return defaults(result,origin)

def sync(db,meeting,payload,source):
 """Update current linked intake versions only; archived copies/snapshots are history."""
 n=payload.get('来源收件')
 if n is None and str(meeting).startswith('submission-'):
  try:n=int(str(meeting)[11:])
  except ValueError:return
 if n is None or not table(db,'meeting_submissions'):return
 row=db.execute('SELECT fields,status FROM meeting_submissions WHERE id=?',(n,)).fetchone()
 if not row or row[1] in ('重复归档','已撤回','已取消','测试失败隔离'):return
 p=json.loads(row[0])
 for field in IDENTITY:
  if field in payload:p[field]=payload[field]
  elif field in ('负责人','提报人ID'):p.pop(field,None)
 raw=json.dumps(p,ensure_ascii=False)
 if p!=json.loads(row[0]):
  db.execute('CREATE TABLE IF NOT EXISTS meeting_submission_revisions(submission INTEGER,version INTEGER,payload TEXT,source TEXT,PRIMARY KEY(submission,version))')
  last=db.execute('SELECT MAX(version) FROM meeting_submission_revisions WHERE submission=?',(n,)).fetchone()[0]
  if last is None:db.execute('INSERT INTO meeting_submission_revisions VALUES(?,1,?,?)',(n,row[0],'before:'+source));last=1
  db.execute('UPDATE meeting_submissions SET fields=? WHERE id=?',(raw,n));db.execute('INSERT INTO meeting_submission_revisions VALUES(?,?,?,?)',(n,last+1,raw,source))
 if table(db,'meeting_draft_submission') and table(db,'meeting_drafts_v2'):
  for draft, in db.execute('SELECT draft FROM meeting_draft_submission WHERE submission=?',(n,)).fetchall():
   row=db.execute('SELECT payload,state FROM meeting_drafts_v2 WHERE id=?',(draft,)).fetchone()
   if not row or row[1] in ('重复归档','已撤回','已取消','测试失败隔离'):continue
   p=json.loads(row[0])
   for field in IDENTITY:
    if field in payload:p[field]=payload[field]
    elif field in ('负责人','提报人ID'):p.pop(field,None)
   if p!=json.loads(row[0]):
    from meeting_records import revision
    db.execute('UPDATE meeting_drafts_v2 SET payload=? WHERE id=?',(json.dumps(p,ensure_ascii=False),draft));revision(db,draft,p,source)

def invalidate_preview_checks(db,week):
 if table(db,'approval_jobs'):
  for n,raw in db.execute("SELECT id,reference FROM approval_jobs WHERE state IN ('待发送','待回复','待补充')").fetchall():
   ref=json.loads(raw)
   if ref.get('purpose')=='preview_admin_review' and ref.get('week')==week:db.execute("UPDATE approval_jobs SET state='业务已变更，等待新版核对' WHERE id=?",(n,))
