"""Version-bound step receipts; uncertain external effects are never retried blindly."""
from message_templates import render as _message
import json

def initialize(db):
 db.execute("CREATE TABLE IF NOT EXISTS post_sync_steps(action INTEGER,revision TEXT,step TEXT,state TEXT,result TEXT,PRIMARY KEY(action,revision,step))")
 db.commit()

def step(db,action,revision,name,call):
 initialize(db)
 previous=db.execute('SELECT state,result FROM post_sync_steps WHERE action=? AND revision=? AND step=?',(action,revision,name)).fetchone()
 if previous:
  if previous[0]=='已完成':return previous[1]
  if previous[0]!='待恢复':raise ValueError(name+'上次结果待核对，未重复调用')
 with db:db.execute("INSERT OR REPLACE INTO post_sync_steps VALUES(?,?,?,'执行中','')",(action,revision,name))
 try:result=call()
 except Exception as error:
  with db:db.execute("UPDATE post_sync_steps SET state='结果待核对',result=? WHERE action=? AND revision=? AND step=?",(str(error),action,revision,name))
  raise
 message=result if isinstance(result,str) else json.dumps(result,ensure_ascii=False)
 with db:db.execute("UPDATE post_sync_steps SET state='已完成',result=? WHERE action=? AND revision=? AND step=?",(message,action,revision,name))
 return message

def copy_reviewers(workflow,action,week,revision):
 db=workflow.db;initialize(db);missing=[]
 if not db.execute("SELECT 1 FROM sqlite_master WHERE name='review_recipients'").fetchone():return ['审批接收人尚未配置']
 for role in ('部门领导','组织负责人'):
  row=db.execute('SELECT userid FROM review_recipients WHERE role=? AND verified=1',(role,)).fetchone()
  if not row:missing.append(role+'账号待核实');continue
  def send(recipient=row[0]):
   payload={'chat_id':recipient,'msg_type':'markdown','markdown':{'content':_message('sync_journal.copy_reviewers_01', p0=f'{week}', p1=f'{revision}')}}
   response=workflow.ledgers['运营'].cli(['message','aibot','send','--json',json.dumps(payload,ensure_ascii=False)])
   if response.get('success') is not True:raise ValueError('未获抄送成功回执')
   return '已送达'
  try:step(db,action,revision,'抄送-'+role,send)
  except Exception as error:missing.append(role+'：'+str(error))
 return missing

def reconcile(db,action,revision,meeting):
 initialize(db)
 rows=db.execute("SELECT step FROM post_sync_steps WHERE action=? AND revision=? AND state IN ('执行中','结果待核对')",(action,revision)).fetchall()
 for name, in rows:
  state=None
  if name=='已有企业日程' and db.execute("SELECT 1 FROM sqlite_master WHERE name='native_calendar_links'").fetchone():
   receipt=db.execute('SELECT state,revision FROM native_calendar_links WHERE meeting=?',(meeting,)).fetchone()
   if receipt and receipt[0] in ('已核验','已取消并核验') and receipt[1]==revision:state='已完成'
   elif not receipt:state='待恢复' # There was no invitation to update.
  if name=='群图文':
   exists=db.execute("SELECT 1 FROM sqlite_master WHERE name='publication_parts'").fetchone()
   parts=db.execute('SELECT part,state FROM publication_parts WHERE publication=?',('post-change-'+str(action),)).fetchall() if exists else []
   if dict(parts).get('文字')=='已发送' and dict(parts).get('图片')=='已发送':state='已完成'
   elif all(value=='已发送' for _,value in parts):state='待恢复' # Only absent parts may be attempted.
  if state:
   with db:db.execute('UPDATE post_sync_steps SET state=? WHERE action=? AND revision=? AND step=?',(state,action,revision,name))
