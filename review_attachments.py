"""Version-bound review text/image delivery, with receipts for each part."""
import json,hashlib,uuid
from pathlib import Path

def initialize(db):
 db.executescript('''CREATE TABLE IF NOT EXISTS review_send_options(week TEXT,revision TEXT,attach_map INTEGER,PRIMARY KEY(week,revision));
 CREATE TABLE IF NOT EXISTS review_delivery_parts(week TEXT,revision TEXT,recipient TEXT,part TEXT,state TEXT,receipt TEXT,PRIMARY KEY(week,revision,recipient,part));''');db.commit()
 db.execute('CREATE TABLE IF NOT EXISTS review_send_audit(id TEXT PRIMARY KEY,week TEXT,revision TEXT,logical_recipient TEXT,actual_recipient TEXT,part TEXT,payload_sha256 TEXT,state TEXT,receipt TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP)');db.commit()

def resume_allowed(db,week,revision,recipient):
 initialize(db)
 rows=db.execute('SELECT state FROM review_delivery_parts WHERE week=? AND revision=? AND recipient=?',(week,revision,recipient)).fetchall()
 return bool(rows) and all(r[0]=='已发送' for r in rows)

def deliver(workflow,week,revision,recipient,content,*,attempt=1):
 db=workflow.db;initialize(db);cli=workflow.ledgers['运营'].cli
 option=db.execute('SELECT attach_map FROM review_send_options WHERE week=? AND revision=?',(week,revision)).fetchone()
 # Department and organization reviews always include the bound map.
 parts=['文字','图片']
 for kind in parts:
  part=kind if attempt==1 else kind+"提醒"+str(attempt)
  old=db.execute('SELECT state FROM review_delivery_parts WHERE week=? AND revision=? AND recipient=? AND part=?',(week,revision,recipient,part)).fetchone()
  if old:
   if old[0]=='已发送':continue
   raise ValueError('该部分上次发送未获确认，不重复发送')
  payload={'chat_id':recipient,'msg_type':'markdown','markdown':{'content':content}}
  if kind=='图片':
   from lead_review import render
   from schedule_delivery import decorate
   row=db.execute('SELECT payload FROM schedule_runs WHERE week=? AND revision=?',(week,revision)).fetchone()
   if not row:raise ValueError('待送审的排期版本已不存在')
   state=json.loads(row[0]);decorate(db,state,week)
   folder=Path(workflow.scheduling.path).parent/'outputs';folder.mkdir(exist_ok=True)
   path=folder/f'送审日程-{week}-{revision}.png';render(state,revision,path)
   media=cli(['media','upload','--type','image','--file-path',str(path)])
   media_id=media.get('media_id') or (media.get('data') or {}).get('media_id')
   if not media_id:raise ValueError('图片未取得上传回执；已发送文字不会重发')
   payload={'chat_id':recipient,'msg_type':'image','image':{'media_id':media_id}}
  verified=db.execute("SELECT 1 FROM review_recipients WHERE userid=? AND verified=1 AND role IN ('部门领导','组织负责人')",(recipient,)).fetchone()
  if not verified:raise ValueError('审核人身份绑定尚未核实，未发送')
  actual=payload
  audit_id=uuid.uuid4().hex
  with db:
   db.execute('INSERT INTO review_delivery_parts VALUES(?,?,?,?,?,?)',(week,revision,recipient,part,'发送未获确认',''))
   db.execute('INSERT INTO review_send_audit(id,week,revision,logical_recipient,actual_recipient,part,payload_sha256,state,receipt) VALUES(?,?,?,?,?,?,?,?,?)',(audit_id,week,revision,recipient,actual['chat_id'],part,hashlib.sha256(json.dumps(actual,sort_keys=True,ensure_ascii=False).encode()).hexdigest(),'调用发送接口前',''))
  response=cli(['message','aibot','send','--json',json.dumps(payload,ensure_ascii=False)])
  if response.get('success') is not True:raise ValueError('没有成功送达回执')
  with db:
   db.execute('UPDATE review_delivery_parts SET state=?,receipt=? WHERE week=? AND revision=? AND recipient=? AND part=?',('已发送',json.dumps(response,ensure_ascii=False),week,revision,recipient,part))
   db.execute('UPDATE review_send_audit SET state=?,receipt=? WHERE id=?',('接口返回成功',json.dumps({k:response[k] for k in ('success','errcode','msgid','msg_id','request_id') if k in response}),audit_id))
 return {'success':True}
