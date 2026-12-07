"""Deliver persisted late submissions after connection; uncertain sends stop."""
from message_templates import render as _message
import hashlib,json
from scheduling_graph import ADMIN

async def tick(workflow,bot):
 db=workflow.db
 db.execute('CREATE TABLE IF NOT EXISTS late_submission_delivery(submission INTEGER,revision TEXT,state TEXT,receipt TEXT,PRIMARY KEY(submission,revision))');db.commit()
 if not db.execute("SELECT 1 FROM sqlite_master WHERE name='meeting_submissions'").fetchone():return
 rows=db.execute("SELECT id,fields FROM meeting_submissions WHERE status='迟报待最高管理员核对' ORDER BY id").fetchall()
 for number,raw in rows:
  fields=json.loads(raw);canonical=json.dumps(fields,ensure_ascii=False,sort_keys=True)
  revision=hashlib.sha256(canonical.encode()).hexdigest()
  if db.execute('SELECT 1 FROM late_submission_delivery WHERE submission=? AND revision=?',(number,revision)).fetchone():continue
  lines=[_message('late_submission_delivery.tick_01', p0=f'{number}'), _message('late_submission_delivery.tick_02')]
  for label in ('目标周','会议名称','提报人','负责人','预期开会时间','预计时长','必选参会人','会议地点'):
   lines.append(_message('late_submission_delivery.field_line',label=label,value=str(fields.get(label) or _message('common.pending'))))
  lines.append(_message('late_submission_delivery.tick_03'))
  with db:db.execute('INSERT OR IGNORE INTO late_submission_delivery VALUES(?,?,?,?)',(number,revision,'结果待核对',''))
  try:
   response=await bot.send_message(ADMIN,{'msgtype':'markdown','markdown':{'content':'\n'.join(lines)}})
   if not isinstance(response,dict):raise ValueError('没有有效发送回执')
   body=response.get('body') or {}
   if any(obj.get('success') is False or obj.get('errcode',0) not in (0,None) for obj in (response,body)):raise ValueError('回执未确认成功')
   receipt=json.dumps({'errcode':response.get('errcode',body.get('errcode',0)),'request_id':(response.get('headers') or {}).get('req_id')},ensure_ascii=False)
  except Exception as error:
   with db:db.execute('UPDATE late_submission_delivery SET receipt=? WHERE submission=? AND revision=?',(type(error).__name__,number,revision))
   continue
  with db:db.execute('UPDATE late_submission_delivery SET state=?,receipt=? WHERE submission=? AND revision=?',('已发送',receipt,number,revision))
