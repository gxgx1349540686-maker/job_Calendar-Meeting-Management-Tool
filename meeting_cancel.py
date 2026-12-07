"""Withdraw intake records without deleting history; resume only a matching question."""
import json,re
from meeting_edit import table,initialize_receipts
from scheduling_graph import ADMIN

def source_action(db,mid,uid):
 if not (table(db,'agent_plan_actions') and table(db,'agent_plans')):return None
 return db.execute("SELECT p.id,a.id,p.source,a.payload FROM agent_plans p JOIN agent_plan_actions a ON p.id=a.plan WHERE p.source||'-action-'||a.id=? AND p.owner=?",(mid,uid)).fetchone()

def wait_for_target(db,uid,mid,week,question):
 row=source_action(db,mid,uid)
 if not row:return
 payload=json.loads(row[3]);snapshot=[]
 if table(db,'meeting_drafts_v2'):
  from meeting_followup import version
  for n,owner,raw in db.execute("SELECT id,owner,payload FROM meeting_drafts_v2 WHERE state IN ('草稿','待核对','待安排','已提交')"):
   p=json.loads(raw)
   if p.get('目标周')==week and (uid==ADMIN or owner==uid):snapshot.append({'kind':'draft','id':n,'name':p.get('会议名称'),'version':version(db,n)})
 payload['_cancel_wait']={'来源消息':row[2],'最近提问消息':row[2],'目标周':week,'问题':question,'候选':snapshot}
 with db:db.execute("UPDATE agent_plan_actions SET state='待定位',payload=? WHERE plan=? AND id=?",(json.dumps(payload,ensure_ascii=False),row[0],row[1]))

def cached(db,uid,mid):
 if not table(db,'meeting_edit_receipts'):return None
 row=db.execute('SELECT result FROM meeting_edit_receipts WHERE source=? AND actor=?',('cancel:'+mid,uid)).fetchone()
 return row[0] if row else None

def withdraw(workflow,uid,mid,week,target,*,admin_intake_version=None):
 from meeting_access import allowed
 from meeting_followup import version
 from meeting_records import initialize as records,revision
 import meeting_policy
 db=workflow.db;old=cached(db,uid,mid)
 if old:return old
 admin_check=uid==ADMIN and admin_intake_version is not None
 kind=target.get('kind','draft')
 if kind not in ('draft','submission') or (kind=='submission' and not admin_check):return '撤回结果：请按对应提报的当前核对流程处理；原记录保留'
 if target['owner']!=uid and uid!=ADMIN:return '撤回结果：仅提报人或管理员可以撤回这份提报；原记录保留'
 if uid!=ADMIN and not allowed(db,uid,roles=getattr(workflow,'roles',{}).get(uid,())):return '撤回结果：当前账号未开通提报操作权限，请联系管理员处理；原记录保留'
 if not admin_check and meeting_policy.datetime.now(meeting_policy.TZ)>=meeting_policy.submission_deadline(week):return '撤回结果：该目标周已过提报截止，不能直接撤回提报；原记录保留'
 initialize_receipts(db);records(db)
 with db:
  db.execute('BEGIN IMMEDIATE')
  from intake_revision import read as intake_read,version as intake_version
  if admin_check and intake_version(db,kind,target['id'])!=admin_intake_version:return '撤回结果：会议版本或阶段已变化，请核对新版后再撤回'
  row=db.execute('SELECT owner,payload,state FROM meeting_drafts_v2 WHERE id=?',(target['id'],)).fetchone() if kind=='draft' else intake_read(db,kind,target['id'])
  allowed_states=('草稿','待核对','待安排','已提交') if kind=='draft' else ('待核对','待管理员核对','待安排','迟报待最高管理员核对')
  if not row or row[0]!=target['owner'] or row[2] not in allowed_states:return '撤回结果：记录状态已变化，本轮未撤回'
  from meeting_edit import draft_is_admitted
  if kind=='draft' and draft_is_admitted(db,target['id']):return '撤回结果：该提报已纳入排期，需按会议取消审批处理；本轮未直接撤回'
  if not admin_check and version(db,target['id'])!=target['version']:return '撤回结果：会议版本已变化，请核对新版后再撤回'
  if not admin_check and meeting_policy.datetime.now(meeting_policy.TZ)>=meeting_policy.submission_deadline(week):return '撤回结果：该目标周已过提报截止，原记录保留'
  data=json.loads(row[1]);data['已撤回']=True
  from meeting_query_scope import record_week
  if record_week(db,data,submission=target['id'] if kind=='submission' else None)!=week:return '撤回结果：原提报所属周不一致，未撤回其他周记录'
  drafts=[target['id']] if kind=='draft' else [r[0] for r in db.execute('SELECT draft FROM meeting_draft_submission WHERE submission=?',(target['id'],))]
  submissions=[r[0] for r in db.execute('SELECT submission FROM meeting_draft_submission WHERE draft=?',(target['id'],))] if kind=='draft' else [target['id']]
  v=1
  for draft in drafts:
   db.execute("UPDATE meeting_drafts_v2 SET state='已取消',payload=? WHERE id=?",(json.dumps(data,ensure_ascii=False),draft))
   if table(db,'meeting_followup_questions'):db.execute("UPDATE meeting_followup_questions SET state='已取消' WHERE draft=? AND state='待回复'",(draft,))
   v=revision(db,draft,data,mid)
  for submission in submissions:
   raw=db.execute('SELECT fields FROM meeting_submissions WHERE id=?',(submission,)).fetchone()[0]
   db.execute("UPDATE meeting_submissions SET status='已撤回' WHERE id=?",(submission,))
   db.execute('CREATE TABLE IF NOT EXISTS meeting_submission_revisions(submission INTEGER,version INTEGER,payload TEXT,source TEXT,PRIMARY KEY(submission,version))')
   latest=db.execute('SELECT MAX(version) FROM meeting_submission_revisions WHERE submission=?',(submission,)).fetchone()[0]
   if latest is None:db.execute('INSERT INTO meeting_submission_revisions VALUES(?,1,?,?)',(submission,raw,'before:'+mid));latest=1
   db.execute('INSERT INTO meeting_submission_revisions VALUES(?,?,?,?)',(submission,latest+1,json.dumps({**json.loads(raw),'已撤回':True},ensure_ascii=False),mid))
  answer='撤回结果：已撤回会议提报\n会议名称：'+str(data.get('会议名称'))+'\n目标周：'+week+'\n记录状态：不再纳入排期，历史记录保留'
  db.execute('INSERT INTO meeting_edit_receipts VALUES(?,?,?,?,?,?,?)',('cancel:'+mid,target['id'],uid,target['owner'],v,'已完成',answer))
 return answer

async def resume_target_reply(workflow,audit,uid,mid,text):
 db=workflow.db;receipt='cancel-followup:'+uid+':'+mid
 if table(db,'meeting_dialogue_receipts'):
  old=db.execute('SELECT reply FROM meeting_dialogue_receipts WHERE message_id=?',(receipt,)).fetchone()
  if old:return old[0]
 if not all(table(audit,n) for n in ('incoming_audit','reply_audit')):return None
 if not audit.execute('SELECT 1 FROM incoming_audit WHERE message_id=? AND sender=?',(mid,uid)).fetchone():return None
 name=re.sub(r'^会议名称\s*(?:为|是|[:：])\s*','',text.strip()).strip('“”\"。 ')
 if not name or len(name)>100:return None
 if not (table(db,'agent_plans') and table(db,'agent_plan_actions')):return None
 last=audit.execute("SELECT r.message_id FROM reply_audit r JOIN incoming_audit i ON i.message_id=r.message_id WHERE i.sender=? AND i.message_id!=? AND r.final=1 AND r.state='已发送' ORDER BY r.id DESC LIMIT 1",(uid,mid)).fetchone()
 if not last:return None
 choices=[]
 for plan,key,raw,state,result,week,source in db.execute("SELECT p.id,a.id,a.payload,a.state,a.result,p.week,p.source FROM agent_plans p JOIN agent_plan_actions a ON a.plan=p.id WHERE p.owner=? AND a.state IN ('待定位','待核验')",(uid,)):
  if table(db,'agent_plan_controls'):
   control=db.execute('SELECT state FROM agent_plan_controls WHERE plan=?',(plan,)).fetchone()
   if control and control[0]!='运行中':continue
  a=json.loads(raw)
  legacy=state=='待核验' and source==last[0] and '请说明需要取消哪场会议' in str(result)
  pending=state=='待定位' and a.get('_cancel_wait',{}).get('最近提问消息',source)==last[0]
  if a.get('工具')=='取消会议' and (pending or legacy):choices.append((plan,key,a,week))
 if not choices:return None
 from multi_meetings import initialize
 initialize(db)
 known=set()
 for _,_,a,_ in choices:known.update(c.get('name') for c in a.get('_cancel_wait',{}).get('候选',[]))
 if name not in known and not (name.endswith(('会','会议')) or text.strip().startswith('会议名称')):return None
 if name not in known and re.search(r'新增|新建|查询|查看|取消|撤回|修改|调整|为什么|怎么|发送|确认',name):return None
 if len(choices)!=1:return '待处理操作：取消会议\n待补信息：有多项取消请求等待对象，请说明对应的目标周'
 plan,key,original,week=choices[0]
 from meeting_edit import resolve
 action={'动作编号':'1','工具':'取消会议','目标周':week,'会议名称':name,'请求':'取消'+name}
 target,error=resolve(db,uid,week,action)
 if error:
  payload=dict(original);pending=dict(payload.get('_cancel_wait') or {},最近提问消息=mid,问题=error);payload['_cancel_wait']=pending
  answer='待处理操作：取消会议\n'+error
  with db:
   db.execute("UPDATE agent_plan_actions SET state='待定位',payload=?,result=? WHERE plan=? AND id=?",(json.dumps(payload,ensure_ascii=False),answer,plan,key))
   db.execute('INSERT OR IGNORE INTO meeting_dialogue_receipts VALUES(?,?)',(receipt,answer))
  return answer
 for candidate in original.get('_cancel_wait',{}).get('候选',[]):
  if candidate['kind']==target['kind'] and candidate['id']==target['id'] and candidate.get('version')!=target.get('version'):
   return '待处理操作：取消会议\n处理结果：该提报在等待期间已变化，请核对新版后再明确撤回；原记录保留'
 from durable_plan import run_plan,drain,display_action_result
 previous=dict(db.execute('SELECT id,state FROM agent_plan_actions WHERE plan=?',(plan,)))
 answer=await run_plan(workflow,audit,uid,mid,text,[action],{'目标周':week,'版本':None},None)
 newer=db.execute('SELECT a.state,a.receipt FROM agent_plans p JOIN agent_plan_actions a ON a.plan=p.id WHERE p.owner=? AND p.source=?',(uid,mid)).fetchone()
 if newer:
  with db:db.execute('UPDATE agent_plan_actions SET state=?,result=?,receipt=? WHERE plan=? AND id=?',(newer[0],answer,newer[1],plan,key))
  await drain(workflow,plan)
  for n,state,result in db.execute('SELECT id,state,result FROM agent_plan_actions WHERE plan=? ORDER BY ordinal',(plan,)):
   if n!=key and previous.get(n)=='待依赖' and state!='待依赖':answer+='\n\n'+display_action_result(n,state,result)
  from agent_state import event
  event(db,uid,'取消会议',plan,'补充对象续接',{'原动作':key,'补充消息':mid,'状态':newer[0]})
 with db:db.execute('INSERT OR IGNORE INTO meeting_dialogue_receipts VALUES(?,?)',(receipt,answer))
 return answer
