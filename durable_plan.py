"""Persisted bounded DAG; dependencies require receipts, never success-looking prose."""
import json,uuid
RUNNING=set()
READS={'会议查询','提报查询','业务决策事项查询','状态查询','事项查询'}
REVIEW_KINDS={'取消会议':'修改会议','修改会议':'修改会议','生成排期预览':'生成排期','创建企业日程':'创建企业日程','发起专项核对':'发起专项核对','发起审批请求':'发起审批请求','准备送审':'发送送审','登记发布后调整':'发布后调整'}

def initialize(db):
 db.execute('CREATE TABLE IF NOT EXISTS agent_plan_controls(plan TEXT PRIMARY KEY,state TEXT)')
 db.executescript("""CREATE TABLE IF NOT EXISTS agent_plans(id TEXT PRIMARY KEY,owner TEXT,source TEXT,raw TEXT,week TEXT,UNIQUE(owner,source));
 CREATE TABLE IF NOT EXISTS agent_plan_actions(plan TEXT,id TEXT,ordinal INTEGER,payload TEXT,state TEXT,result TEXT,receipt TEXT,PRIMARY KEY(plan,id));""")

def offers(db):
 if not db.execute("SELECT 1 FROM sqlite_master WHERE name='action_reviews'").fetchone():return []
 return db.execute('SELECT id,userid,kind,payload,state FROM action_reviews').fetchall()

def refresh(db,plan):
 for key, in db.execute("SELECT id FROM agent_plan_actions WHERE plan=? AND state='执行中'",(plan,)).fetchall():
  if (plan,key) not in RUNNING:
   db.execute("UPDATE agent_plan_actions SET state='结果待核对',result='上次执行中断，需核查工具回执，未重复执行。' WHERE plan=? AND id=?",(plan,key))
 for key,raw in db.execute("SELECT id,receipt FROM agent_plan_actions WHERE plan=? AND state='待确认'",(plan,)).fetchall():
  ids=json.loads(raw or '[]')
  states=[db.execute('SELECT state FROM action_reviews WHERE id=?',(n,)).fetchone() for n in ids]
  if states and all(s and s[0]=='已执行' for s in states):
   db.execute("UPDATE agent_plan_actions SET state='已完成' WHERE plan=? AND id=?",(plan,key))
  elif any(s and s[0] in ('已取消','取消','已拒绝') for s in states):
   db.execute("UPDATE agent_plan_actions SET state='已取消' WHERE plan=? AND id=?",(plan,key))
 db.commit()

async def run_plan(workflow,audit,uid,mid,text,actions,context,bu):
 from action_plan import validate
 error=validate(actions)
 if error:return error
 db=workflow.db;initialize(db)
 old=db.execute('SELECT id FROM agent_plans WHERE owner=? AND source=?',(uid,mid)).fetchone()
 plan=old[0] if old else uuid.uuid4().hex
 if not old:
  with db:
   db.execute('INSERT INTO agent_plans VALUES(?,?,?,?,?)',(plan,uid,mid,text,context['目标周']))
   for i,action in enumerate(actions):
    action=dict(action);action.setdefault('动作编号',str(i+1));action.setdefault('目标周',context['目标周'])
    if action.get('工具')=='取消会议':
     action['_cancel_request']=action.get('请求') or (text if len(actions)==1 else '')
     action['_cancel_scope_bound']=True
    if action.get('工具') in ('确认整体排布','发布会议日程','创建企业日程'):action['执行基准版本']=context.get('版本')
    db.execute('INSERT INTO agent_plan_actions VALUES(?,?,?,?,?,?,?)',(plan,action['动作编号'],i,json.dumps(action,ensure_ascii=False),'待依赖','','[]'))
 await drain(workflow,plan)
 rows=db.execute('SELECT id,state,result,payload FROM agent_plan_actions WHERE plan=? ORDER BY ordinal',(plan,)).fetchall()
 answer=display_plan_results(rows,workflow=workflow,uid=uid)
 from agent_state import pending
 pending(db,uid,'动作计划',plan,answer)
 return answer

def display_plan_results(rows,*,workflow=None,uid=None):
 seen_queries=set();answers=[]
 if workflow is not None and uid is not None:
  from meeting_overview import compose
  try:answers,rows=compose(workflow.db,uid,rows)
  except Exception as error:
   import logging
   logging.warning('会议展示装配失败，保留原工具回执：%s',type(error).__name__)
 for key,state,result,raw in rows:
  action=json.loads(raw)
  if state=='已完成' and action.get('工具') in ('会议查询','提报查询','业务决策事项查询'):
   if result in seen_queries:continue
   seen_queries.add(result)
  answers.append(display_action_result(key,state,result))
 return '\n\n'.join(answers)

def display_action_result(key,state,result):
 if state=='结果待核对':return '动作'+key+'：执行结果未知，已保留待核对状态，暂不重复执行；请先核查实际回执。'
 return result if result else '动作'+key+'：'+state

async def drain(workflow,plan,dispatcher=None):
 from agent_gateway import execute_action,context_for_action
 from bu_image import pending_preview
 db=workflow.db
 control=db.execute('SELECT state FROM agent_plan_controls WHERE plan=?',(plan,)).fetchone()
 if control and control[0]!='运行中':return
 refresh(db,plan)
 owner,source,text,week=db.execute('SELECT owner,source,raw,week FROM agent_plans WHERE id=?',(plan,)).fetchone()
 for key,raw,state in db.execute('SELECT id,payload,state FROM agent_plan_actions WHERE plan=? ORDER BY ordinal',(plan,)).fetchall():
  if state!='待依赖':continue
  action=json.loads(raw)
  states=dict(db.execute('SELECT id,state FROM agent_plan_actions WHERE plan=?',(plan,)))
  if any(states.get(dep)!='已完成' for dep in action.get('依赖',[])):continue
  from inquiry_followup import dependency_gate
  gate=dependency_gate(db,plan,source,action,text)
  if gate:
   with db:db.execute('UPDATE agent_plan_actions SET state=?,result=? WHERE plan=? AND id=?',(gate[0],gate[1],plan,key))
   continue
  if action.get('执行基准版本'):
   latest=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(action['目标周'],)).fetchone()
   if not latest or latest[0]!=action['执行基准版本']:
    with db:db.execute("UPDATE agent_plan_actions SET state='版本已变化',result='目标版本已变化，请核对新版后重新授权；未执行旧计划。' WHERE plan=? AND id=?",(plan,key))
    continue
  with db:claimed=db.execute("UPDATE agent_plan_actions SET state='执行中' WHERE plan=? AND id=? AND state='待依赖'",(plan,key)).rowcount
  if not claimed:continue
  prior={r[0] for r in offers(db)}
  RUNNING.add((plan,key))
  try:
   if dispatcher:answers=await dispatcher(action)
   else:answers=await execute_action(workflow,owner,source+'-action-'+key,text,action,context_for_action(db,owner,action,action.get('目标周') or week),pending_preview(db))
   result='\n'.join(answers or [])
   review_kind=REVIEW_KINDS.get(action.get('工具'))
   references=[n for n,u,k,p,s in offers(db) if n not in prior and k in ({'修改会议','发布后调整'} if action.get('工具')=='取消会议' else {review_kind}) and (u==owner or action.get('工具')=='登记发布后调整')]
   state='待确认' if references else '待核验'
   tracked=db.execute('SELECT state FROM agent_plan_actions WHERE plan=? AND id=?',(plan,key)).fetchone()
   if tracked and tracked[0]=='待定位':state='待定位'
   if action.get('工具')=='生成排期预览' and db.execute("SELECT 1 FROM sqlite_master WHERE name='preview_flows'").fetchone():
    flow=db.execute('SELECT state FROM preview_flows WHERE week=?',(action['目标周'],)).fetchone()
    if flow and flow[0] in ('等待BU','BU材料待核对'):state='待BU确认'
   if action.get('工具') in READS and result:state='已完成'
   if action.get('工具')=='确认整体排布' and db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_admin_confirmations'").fetchone():
    latest=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(action['目标周'],)).fetchone()
    if latest and db.execute('SELECT 1 FROM schedule_admin_confirmations WHERE week=? AND revision=? AND userid=?',(action['目标周'],latest[0],owner)).fetchone():state='已完成'
   if verified_completion(workflow,owner,action,source+'-action-'+key):state='已完成'
   with db:db.execute('UPDATE agent_plan_actions SET state=?,result=?,receipt=? WHERE plan=? AND id=?',(state,result,json.dumps(references),plan,key))
  except Exception as error:
   with db:db.execute("UPDATE agent_plan_actions SET state='结果待核对',result=? WHERE plan=? AND id=?",(type(error).__name__+': '+str(error),plan,key))
  finally:RUNNING.discard((plan,key))

async def resume(workflow,owner=None):
 db=workflow.db;initialize(db)
 query="SELECT id FROM agent_plans"+(' WHERE owner=?' if owner else '')
 for plan, in db.execute(query,(owner,) if owner else ()).fetchall():
  await drain(workflow,plan)

def manage(db,owner,plan,operation):
 initialize(db)
 if not db.execute('SELECT 1 FROM agent_plans WHERE id=? AND owner=?',(plan,owner)).fetchone():raise ValueError('无权操作该任务')
 if operation not in ('暂停','恢复','取消'):raise ValueError('不支持的任务操作')
 old=db.execute('SELECT state FROM agent_plan_controls WHERE plan=?',(plan,)).fetchone()
 if old and old[0]=='已取消':return '该任务已取消，不能恢复；已产生的外部结果保留。'
 if db.execute("SELECT 1 FROM agent_plan_actions WHERE plan=? AND state='执行中'",(plan,)).fetchone():return '任务中有执行中动作，不能保证撤回，请先核查结果。'
 state={'暂停':'已暂停','恢复':'运行中','取消':'已取消'}[operation]
 with db:db.execute('INSERT OR REPLACE INTO agent_plan_controls VALUES(?,?)',(plan,state))
 return '指定任务已'+operation+'；其他任务不受影响，已发送的消息或日程不会自动撤销。'

def review_allowed(db,number):
 if not db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_plan_controls'").fetchone():return True
 for raw, in db.execute("SELECT a.receipt FROM agent_plan_actions a JOIN agent_plan_controls c ON c.plan=a.plan WHERE c.state!='运行中'"):
  if number in json.loads(raw or '[]'):return False
 return True

def verified_completion(workflow,owner,action,action_mid):
 db=workflow.db;tool=action.get('工具');week=action.get('目标周')
 def exists(name):return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name=?",(name,)).fetchone())
 if tool=='发送会议提报通知' and exists('registration_notice_receipts'):
  return bool(db.execute("SELECT 1 FROM registration_notice_receipts WHERE source=? AND state='已发送'",(action_mid,)).fetchone())
 if tool=='修改会议' and exists('meeting_edit_receipts'):
  return bool(db.execute("SELECT 1 FROM meeting_edit_receipts WHERE source=? AND actor=? AND state='已完成'",(action_mid,owner)).fetchone())
 if tool in ('生成排期预览','生成日程图') and exists('schedule_image_delivery'):
  import hashlib
  suffix='-request-'+hashlib.sha256(action_mid.encode()).hexdigest()[:12]
  if db.execute("SELECT 1 FROM schedule_image_delivery WHERE week=? AND recipient=? AND state='已发送' AND substr(revision,-?)=?",(week,owner,len(suffix),suffix)).fetchone():return True
  if exists('preview_flows'):
   row=db.execute('SELECT state,revision,source,generation FROM preview_flows WHERE week=?',(week,)).fetchone()
   latest=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
   if row and latest and row[0]=='待管理员核对' and row[1]==latest[0] and row[2]==action_mid:
    suffix='-request-'+hashlib.sha256(('preview-flow:'+week+':'+str(row[3])).encode()).hexdigest()[:12]
    return bool(db.execute("SELECT 1 FROM schedule_image_delivery WHERE week=? AND recipient=? AND state='已发送' AND revision LIKE ? AND substr(revision,-?)=?",(week,owner,row[1]+'%',len(suffix),suffix)).fetchone())
 if tool=='发起专项核对' and exists('special_inquiry_request_runs'):
  run=db.execute('SELECT expected,mode FROM special_inquiry_request_runs WHERE source=?',(action_mid,)).fetchone()
  if run and run[0]>0 and run[1]=='intake':
   states=[r[0] for r in db.execute('SELECT state FROM special_inquiries WHERE source=?',(action_mid,))]
   return len(states)==run[0] and all(s in ('待回复','已回复') for s in states)
 if tool=='取消会议' and exists('meeting_edit_receipts'):
  return bool(db.execute("SELECT 1 FROM meeting_edit_receipts WHERE source=? AND actor=? AND state='已完成'",('cancel:'+action_mid,owner)).fetchone())
 if tool in ('发布会议日程','补发会议文字') and exists('published_versions') and exists('publication_parts'):
  published=db.execute('SELECT revision FROM published_versions WHERE week=?',(week,)).fetchone()
  latest=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
  if not published or published!=latest:return False
  parts={p for p,state in db.execute('SELECT part,state FROM publication_parts WHERE week=? AND revision=?',(week,published[0])) if state=='已发送'}
  return {'文字'}<=parts if tool=='补发会议文字' else {'文字','图片'}<=parts
 if tool=='事项登记预览' and exists('item_collection_drafts'):
  rows=db.execute('SELECT id,state FROM item_collection_drafts WHERE owner=? AND source=?',(owner,action_mid)).fetchall()
  if not rows:return False
  for key,state in rows:
   if state!='待确认':return False
   if not any(key==p['草稿编号'] for ledger in workflow.ledgers.values() for p in ledger.previews(owner)):return False
  return True
 return False
