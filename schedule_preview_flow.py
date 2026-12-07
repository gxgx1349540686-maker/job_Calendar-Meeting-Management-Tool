from runtime_settings import section
"""BU collection -> draft schedule -> image -> administrator check. Production policy."""
from message_templates import render as _message
import asyncio,hashlib,json,re
from datetime import datetime,timedelta
from scheduling_graph import ADMIN
from meeting_policy import TZ,target_week
RUNNING=set()

def now():
 import meeting_policy
 return meeting_policy.datetime.now(TZ)

def bu_deadline(week,t,source=''):
 sunday=datetime.fromisoformat(week).replace(tzinfo=TZ)-timedelta(days=1)+timedelta(hours=section('external_dependency')['fallback_hour'])
 if str(source).startswith('timer:'):return sunday
 return max(sunday,t+timedelta(minutes=section('inquiries')['timeout_minutes'])) if t>=sunday else sunday

def exists(db,name):return bool(db.execute('SELECT 1 FROM sqlite_master WHERE name=?',(name,)).fetchone())

def initialize(db):
 db.executescript('''CREATE TABLE IF NOT EXISTS preview_flows(week TEXT PRIMARY KEY,generation INTEGER,source TEXT,state TEXT,bu_state TEXT,attempts INTEGER,next_at TEXT,deadline TEXT,revision TEXT,result TEXT);
 CREATE TABLE IF NOT EXISTS preview_flow_deliveries(week TEXT,generation INTEGER,part TEXT,state TEXT,PRIMARY KEY(week,generation,part));
 CREATE TABLE IF NOT EXISTS preview_flow_events(id INTEGER PRIMARY KEY,week TEXT,generation INTEGER,event TEXT,payload TEXT);''')
 db.execute('CREATE TABLE IF NOT EXISTS preview_reply_receipts(mid TEXT PRIMARY KEY,uid TEXT,payload TEXT)');db.commit()

def log(db,week,g,event,payload):
 with db:db.execute('INSERT INTO preview_flow_events(week,generation,event,payload) VALUES(?,?,?,?)',(week,g,event,json.dumps(payload,ensure_ascii=False)))

def active_week(db):
 if not exists(db,'preview_flows'):return None
 rows=db.execute("SELECT week FROM preview_flows WHERE state IN ('等待BU','BU材料待核对','可排期')").fetchall()
 return rows[0][0] if len(rows)==1 else None

async def send(workflow,week,g,part,text):
 db=workflow.db
 with db:claimed=db.execute("INSERT OR IGNORE INTO preview_flow_deliveries VALUES(?,?,?,'发送结果待核对')",(week,g,part)).rowcount
 if not claimed:
  return db.execute('SELECT state FROM preview_flow_deliveries WHERE week=? AND generation=? AND part=?',(week,g,part)).fetchone()[0]=='已发送'
 try:
  result=await asyncio.to_thread(workflow.ledgers['运营'].cli,['message','aibot','send','--json',json.dumps({'chat_id':ADMIN,'msg_type':'markdown','markdown':{'content':text}},ensure_ascii=False)])
  if result.get('success') is not True:raise ValueError('无成功回执')
 except Exception:
  return False
 with db:db.execute("UPDATE preview_flow_deliveries SET state='已发送' WHERE week=? AND generation=? AND part=?",(week,g,part))
 return True

def bu_confirmed(db,week):
 if not exists(db,'schedule_week_rules'):return False
 row=db.execute('SELECT payload FROM schedule_week_rules WHERE week=?',(week,)).fetchone()
 if not row:return False
 rules=json.loads(row[0])
 if not rules.get('BU已核对') or rules.get('忽略BU'):return False
 return exists(db,'bu_schedule_import') and bool(db.execute('SELECT 1 FROM bu_schedule_import WHERE week_start=?',(week,)).fetchone())

def input_version(db,week):
 data={'meetings':db.execute('SELECT id,payload FROM meetings WHERE week=? ORDER BY id',(week,)).fetchall()}
 data['submissions']=[(n,raw,status) for n,raw,status in db.execute("SELECT id,fields,status FROM meeting_submissions WHERE kind='会议提报' ORDER BY id") if json.loads(raw).get('目标周')==week]
 if exists(db,'bu_schedule_import'):data['bu']=db.execute('SELECT meeting_date,title,starts,ends FROM bu_schedule_import WHERE week_start=? ORDER BY meeting_date,title',(week,)).fetchall()
 return hashlib.sha256(json.dumps(data,ensure_ascii=False,sort_keys=True).encode()).hexdigest()

async def request(workflow,uid,source,week,current=None,*,force=False,refresh_sources=False):
 if uid!=ADMIN:return '生成排期预览需要管理员授权。'
 db=workflow.db;initialize(db);t=current or now()
 row=db.execute('SELECT state,result,bu_state FROM preview_flows WHERE week=?',(week,)).fetchone()
 if row and (row[0] in ('待管理员核对','资料待补') or (force and row[0] in ('失败待核查','待同名核对'))):
  previous=db.execute("SELECT payload FROM preview_flow_events WHERE week=? AND event='预览图与核对说明回执成功' ORDER BY id DESC LIMIT 1",(week,)).fetchone()
  changed=previous and json.loads(previous[0]).get('输入版本')!=input_version(db,week)
  if force or changed or row[0]=='资料待补':
   log(db,week,db.execute('SELECT generation FROM preview_flows WHERE week=?',(week,)).fetchone()[0],'重新预览前状态',{'状态':row[0],'原结果':row[1],'来源':source})
   has_material=exists(db,'bu_materials') and db.execute('SELECT 1 FROM bu_materials WHERE week=?',(week,)).fetchone()
   keep_no_bu=(row[0]=='资料待补' or (refresh_sources and not has_material)) and row[2]=='管理员确认无BU' and not bu_confirmed(db,week)
   with db:db.execute("UPDATE preview_flows SET generation=generation+1,source=?,state=?,bu_state=?,attempts=0,next_at=?,deadline=?,result='' WHERE week=?",(source,'可排期' if keep_no_bu else '等待BU','管理员确认无BU' if keep_no_bu else '重新核对BU',t.isoformat(),bu_deadline(week,t,source).isoformat(),week))
   await advance(workflow,week,t)
   return db.execute('SELECT result FROM preview_flows WHERE week=?',(week,)).fetchone()[0]
 if row:
  if row[0]=='等待BU':return '目标周：'+week+'当周\n当前状态：正在等待BU排期信息，已保留生成预览任务；可以直接说明是否有BU安排。'
  if row[0]=='BU材料待核对':return '目标周：'+week+'当周\n当前状态：已收到BU材料，需核对目标周及内容后再排期。'
  return row[1] or '当前排期预览状态：'+row[0]+'；未重复执行。'
 state='可排期' if bu_confirmed(db,week) else '等待BU'
 with db:db.execute('INSERT INTO preview_flows VALUES(?,1,?,?,?,?,?,?,?,?)',(week,source,state,'本周BU已确认' if state=='可排期' else '未知',0,t.isoformat(),bu_deadline(week,t,source).isoformat(),'',''))
 log(db,week,1,'已授权生成预览',{'来源':source,'不发布':True,'不预约':True})
 await advance(workflow,week,t)
 return db.execute('SELECT result FROM preview_flows WHERE week=?',(week,)).fetchone()[0] or '已保存任务，正在核对BU。'

async def advance(workflow,week,t):
 db=workflow.db;row=db.execute('SELECT generation,state,bu_state,attempts,next_at,deadline FROM preview_flows WHERE week=?',(week,)).fetchone()
 if not row:return
 g,state,bu,attempts,next_at,deadline=row
 if state=='可排期':await build(workflow,week);return
 if state!='等待BU':return
 if not section('external_dependency')['enabled']:
  with db:db.execute("UPDATE preview_flows SET result='外部排期依赖未启用；请管理员确认本次范围，不自动忽略外部安排。' WHERE week=?",(week,))
  return
 if bu_confirmed(db,week):
  with db:db.execute("UPDATE preview_flows SET state='可排期',bu_state='本周BU已确认' WHERE week=?",(week,))
  await build(workflow,week);return
 if t>=datetime.fromisoformat(deadline):
  if not section('external_dependency')['fallback_enabled']:
   with db:db.execute("UPDATE preview_flows SET result='外部资料超时，自动回退未授权，等待管理员处理。' WHERE week=?",(week,))
   return
  with db:db.execute("UPDATE preview_flows SET state='可排期',bu_state='超时默认无BU' WHERE week=? AND state='等待BU'",(week,))
  log(db,week,g,'按既定超时默认继续',{'依据':'周日17:00未收到有效本周资料，且未暂停；按既定默认先排示例城市','非管理员本人确认':True})
  await build(workflow,week);return
 if attempts>=section('collection_schedule')['attempts'] or t<datetime.fromisoformat(next_at):return
 text=_message('schedule_preview_flow.advance_01', p0=str(attempts + 1), p1=week)
 from multi_meetings import submissions
 from meeting_query_reply import records_reply
 local=submissions(db,ADMIN,week)
 if local:text+=_message('schedule_preview_flow.advance_02', p0=records_reply(week, local))
 ok=await send(workflow,week,g,'bu-'+str(attempts),text)
 with db:
  if ok:db.execute("UPDATE preview_flows SET attempts=?,next_at=?,result=? WHERE week=? AND state='等待BU'",(attempts+1,(t+timedelta(minutes=section('inquiries')['interval_minutes'])).isoformat(),'已询问'+week+'当周BU安排，等待回复；尚未生成排期图。',week))
  else:db.execute("UPDATE preview_flows SET state='BU询问发送待核对',result='BU询问未获确定发送回执，已停止自动重发；排期尚未执行。' WHERE week=?",(week,))

async def tick(workflow,current=None):
 db=workflow.db;initialize(db);t=current or now()
 if exists(db,'agent_plan_actions'):
  for owner,source,raw in db.execute("SELECT p.owner,p.source||'-action-'||a.id,a.payload FROM agent_plan_actions a JOIN agent_plans p ON p.id=a.plan WHERE a.state='待BU确认'").fetchall():
   a=json.loads(raw);week=a.get('目标周')
   if owner==ADMIN and a.get('工具')=='生成排期预览' and week and not db.execute('SELECT 1 FROM preview_flows WHERE week=?',(week,)).fetchone():await request(workflow,owner,source,week,t)
 for week, in db.execute("SELECT week FROM preview_flows WHERE state='生成中'").fetchall():
  if week not in RUNNING:
   with db:db.execute("UPDATE preview_flows SET state='生成结果待核查',result='上次生成中断，需核查排期及发送回执；未盲目重复执行。' WHERE week=?",(week,))
 if section('external_dependency')['enabled'] and t.weekday()==section('external_dependency')['weekday'] and (t.hour,t.minute)>=(section('external_dependency')['hour'],section('external_dependency')['minute']):
  week=(t.date()+timedelta(days=1)).isoformat()
  paused=exists(db,'bu_admin_decisions') and db.execute("SELECT 1 FROM bu_admin_decisions WHERE week=? AND action='暂停排布'",(week,)).fetchone()
  if paused:return
  approved=exists(db,'schedule_admin_confirmations') and db.execute('SELECT 1 FROM schedule_admin_confirmations WHERE week=?',(week,)).fetchone()
  if not approved and not db.execute('SELECT 1 FROM preview_flows WHERE week=?',(week,)).fetchone():await request(workflow,ADMIN,'timer:'+week,week,t)
 for week, in db.execute("SELECT week FROM preview_flows WHERE state='待同名核对'").fetchall():
  from meeting_duplicates import blocked
  if not blocked(db,week):
   with db:db.execute("UPDATE preview_flows SET state='可排期' WHERE week=? AND state='待同名核对'",(week,))
 for week, in db.execute("SELECT week FROM preview_flows WHERE state IN ('等待BU','可排期')").fetchall():await advance(workflow,week,t)

async def _reply(workflow,uid,mid,text):
 if uid!=ADMIN:return None
 db=workflow.db;initialize(db);week=active_week(db)
 if not week:return None
 value=await workflow.extract('理解本轮是否回答当前排期前的BU问题，不要求固定用语。返回 {"决定":"无关|本周无BU|本次忽略BU|有BU待提供|稍后|暂停|确认本周预览|需澄清","目标周":"YYYY-MM-DD","说明":"","剩余请求":""}。没安排/下周没有BU等肯定无BU可继续；没拿到、不知道、还未定不是无BU。历史/上周资料不是当前周BU。解释、假设、引用不构成执行授权。含其他独立请求时保留剩余请求；只是问进度不要当作确认。',text,{'目标周':week,'当前BU状态':db.execute('SELECT bu_state FROM preview_flows WHERE week=?',(week,)).fetchone()[0]})
 decision=value.get('决定')
 if decision=='无关' or decision is None:return None
 remaining=value.get('剩余请求') if isinstance(value.get('剩余请求'),str) else ''
 if decision in ('本周无BU','本次忽略BU') and re.search(r'如果我(?:回复|说)|假如我|要是我|(?:解释|讨论).{0,8}规则',text):return {'reply':'已保留为规则说明，仍等待本目标周的实际BU信息；未开始排期。','remaining':remaining}
 if value.get('目标周')!=week:return {'reply':'BU核对的目标周不一致，请确认是否指'+week+'当周；尚未排期。','remaining':remaining}
 if decision in ('本周无BU','本次忽略BU'):
  if decision=='本周无BU' and re.search(r'不是没有|还没.{0,5}(?:拿到|收到|出来)|不确定|不知道|如果|假如|要是|？|\?',text):return {'reply':'当前还不能据此确认无BU，继续保留等待状态；未开始排期。','remaining':remaining}
  with db:db.execute("UPDATE preview_flows SET state='可排期',bu_state=? WHERE week=?",('管理员确认无BU' if decision=='本周无BU' else '管理员仅本次忽略BU',week))
  log(db,week,1,'管理员BU决定',{'消息':mid,'原文':text,'决定':decision})
  await build(workflow,week)
 elif decision=='确认本周预览':
  from bu_image import pending_preview,confirm
  draft=pending_preview(db)
  if not draft or draft[0]!=week:return {'reply':'没有找到该目标周可确认的BU预览，请提供本周材料；未采用历史资料。','remaining':remaining}
  result=confirm(db,*draft)
  if not result.startswith('已登记'):return {'reply':result,'remaining':remaining}
  await after_import(workflow,uid,week)
 elif decision=='暂停':
  with db:db.execute("UPDATE preview_flows SET state='已暂停',result='管理员要求暂停，未继续排期。' WHERE week=?",(week,))
 else:return {'reply':'已保留本轮说明，继续等待'+week+'当周BU信息；“暂未拿到”未视为无BU。','remaining':remaining}
 return {'reply':db.execute('SELECT result FROM preview_flows WHERE week=?',(week,)).fetchone()[0],'remaining':remaining}

async def reply(workflow,uid,mid,text):
 if uid!=ADMIN:return None
 db=workflow.db;initialize(db);cached=db.execute('SELECT payload FROM preview_reply_receipts WHERE mid=? AND uid=?',(mid,uid)).fetchone()
 if cached:return json.loads(cached[0])
 result=await _reply(workflow,uid,mid,text)
 if result is not None:
  with db:db.execute('INSERT OR IGNORE INTO preview_reply_receipts VALUES(?,?,?)',(mid,uid,json.dumps(result,ensure_ascii=False)))
 return result

def material_state(db,week,state,detail):
 if not exists(db,'preview_flows'):return
 with db:db.execute('UPDATE preview_flows SET state=?,result=? WHERE week=? AND state IN (\'等待BU\',\'BU材料待核对\',\'待管理员核对\',\'可排期\')',(state,detail,week))

async def after_import(workflow,uid,week):
 db=workflow.db;initialize(db)
 if not bu_confirmed(db,week):return '本周BU尚未确认完整，未开始排期。'
 row=db.execute('SELECT week FROM preview_flows WHERE week=?',(week,)).fetchone()
 if not row:return await request(workflow,uid,'bu-confirm:'+week,week)
 with db:db.execute("UPDATE preview_flows SET state='可排期',bu_state='本周BU已确认' WHERE week=? AND state IN ('等待BU','BU材料待核对','可排期')",(week,))
 await build(workflow,week)
 return db.execute('SELECT result FROM preview_flows WHERE week=?',(week,)).fetchone()[0]

def admit(db,week):
 from business_identity import defaults
 from meeting_fields import normalize
 notes=[]
 for n,sender,raw,status in db.execute("SELECT id,sender,fields,status FROM meeting_submissions WHERE kind='会议提报' AND status IN ('待核对','待管理员核对','待安排','已核对','已纳入待排布') ORDER BY id").fetchall():
  f=json.loads(raw)
  if f.get('目标周')!=week:continue
  current=db.execute('SELECT payload FROM meetings WHERE id=? AND week=?',('submission-'+str(n),week)).fetchone()
  if current:
   p_current=json.loads(current[0])
   from meeting_lifecycle import POLICY,stage
   if p_current.get('阶段规则')!=POLICY or stage(p_current,week)=='待安排':continue
  from meeting_intake_control import decision_ready
  if not decision_ready(db,week,f):
   notes.append(_message('schedule_preview_flow.admit_01', p0=str(f.get('会议名称'))));continue
  if any(not f.get(k) for k in ('会议名称','预期开会时间','必选参会人')):
    notes.append(_message('schedule_preview_flow.admit_02', p0=str(f.get('会议名称') or '未命名会议'), p1='、'.join((k for k in ('会议名称', '预期开会时间', '必选参会人') if not f.get(k)))));continue
  from meeting_lifecycle import stage
  if stage(f,week,status)!='待安排':
   notes.append(_message('schedule_preview_flow.admit_03', p0=str(f.get('会议名称'))));continue
  from meeting_fields import from_submission
  p=from_submission(f,sender,n,week)
  with db:db.execute('INSERT OR IGNORE INTO meetings VALUES(?,?,?,?)',('submission-'+str(n),week,sender,json.dumps(p,ensure_ascii=False)))
 from meeting_agenda_sync import link
 link(db,week)
 return notes

async def build(workflow,week):
 db=workflow.db
 previous_revision=db.execute('SELECT revision FROM preview_flows WHERE week=?',(week,)).fetchone()
 with db:claimed=db.execute("UPDATE preview_flows SET state='生成中' WHERE week=? AND state='可排期'",(week,)).rowcount
 if not claimed:return
 RUNNING.add(week)
 g,bu=db.execute('SELECT generation,bu_state FROM preview_flows WHERE week=?',(week,)).fetchone()
 try:
  from meeting_duplicates import ensure,blocked
  duplicate_note=await ensure(workflow,week)
  if blocked(db,week):
   with db:db.execute("UPDATE preview_flows SET state='待同名核对',result=? WHERE week=?",('排期预览：发现独立同名记录，等待负责人确认是否重复；未生成含疑似重复会议的新版图。\n'+duplicate_note,week))
   return
  notes=admit(db,week)
  if not db.execute('SELECT 1 FROM meetings WHERE week=?',(week,)).fetchone():
   from meeting_intake_control import prompt
   detail=prompt(db,ADMIN,week,'preview:'+str(g))
   result=_message('schedule_preview_flow.build_02', p0=detail or '\n'.join(notes) or _message('schedule_preview_flow.build_01'))
   with db:db.execute("UPDATE preview_flows SET state='资料待补',result=? WHERE week=?",(result,week))
   return
  db.execute('CREATE TABLE IF NOT EXISTS schedule_week_rules(week TEXT PRIMARY KEY,payload TEXT NOT NULL)')
  row=db.execute('SELECT payload FROM schedule_week_rules WHERE week=?',(week,)).fetchone();rules=json.loads(row[0]) if row else {}
  if bu!='本周BU已确认':rules.update({'忽略BU':True,'BU已核对':True,'忽略BU依据':bu})
  with db:db.execute('INSERT OR REPLACE INTO schedule_week_rules VALUES(?,?)',(week,json.dumps(rules,ensure_ascii=False)))
  await asyncio.to_thread(workflow.scheduling.run,'生成排期',week,notify=False)
  row=db.execute('SELECT revision,payload FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
  if not row:raise ValueError('没有排期版本回读')
  revision,state=row[0],json.loads(row[1])
  if not state.get('rows') and not state.get('unplaced'):
   detail='\n'.join(str(x) for x in state.get('issues',[]))
   with db:db.execute("UPDATE preview_flows SET state='资料待补',result=? WHERE week=?",('已执行排期，但尚无符合约束的可展示会议。\n'+detail,week))
   return
  with db:db.execute('UPDATE preview_flows SET revision=? WHERE week=?',(revision,week))
  from schedule_delivery import send_image
  from conversation_control import view_state
  settings,view_version=view_state(db,week)
  if '时间地点分行' not in settings:
   settings['时间地点分行']=True
   with db:db.execute('INSERT OR REPLACE INTO schedule_view_settings VALUES(?,?,?)',(week,json.dumps(settings,ensure_ascii=False),view_version+1))
  result=send_image(workflow,ADMIN,week,'preview-flow:'+week+':'+str(g))
  image=db.execute("SELECT 1 FROM schedule_image_delivery WHERE week=? AND state='已发送' AND recipient=? AND revision LIKE ?",(week,ADMIN,revision+'%')).fetchone()
  if not image:
   with db:db.execute("UPDATE preview_flows SET state='图片发送待核对',result=? WHERE week=?",(str(result),week))
   return
  issues=state.get('issues',[])
  question=_message('schedule_preview_flow.build_03', p0=week, p1=bu)
  if issues:question+=_message('schedule_preview_flow.build_04', p0='；'.join((str(x) for x in issues)))
  if state.get('planning_notes'):question+=_message('schedule_preview_flow.build_05', p0='\n'.join(state['planning_notes']))
  if state.get('alternatives'):question+=_message('schedule_preview_flow.build_07', p0='\n'.join((_message('schedule_preview_flow.build_06', p0=str(r.get('日期')), p1=str(r.get('开始')), p2=str(r.get('结束'))) for r in state['alternatives'])))
  if notes:question+=_message('schedule_preview_flow.build_08', p0='；'.join(notes))
  from meeting_intake_control import prompt
  pending=prompt(db,ADMIN,week,'preview:'+str(g))
  if pending:question+='\n'+pending
  ok=await send(workflow,week,g,'admin-review',question)
  if not ok:
   with db:db.execute("UPDATE preview_flows SET state='核对通知发送待核对',result='图已发送，配套核对说明发送结果待核查；未重复发送。' WHERE week=?",(week,))
   return
  from approval_jobs import track
  if previous_revision and previous_revision[0] and previous_revision[0]!=revision:
   from meeting_identity_updates import invalidate_preview_checks
   invalidate_preview_checks(db,week)
  from review_scope import retire
  retire(db,week,revision)
  track(db,'preview-admin:'+week+':'+revision,ADMIN,'管理员',question,None,{'kind':'custom','purpose':'preview_admin_review','week':week,'revision':revision},sent=True,current=now())
  answer=_message('schedule_preview_flow.build_09', p0=week, p1=bu)
  with db:db.execute("UPDATE preview_flows SET state='待管理员核对',result=? WHERE week=?",(answer,week))
  log(db,week,g,'预览图与核对说明回执成功',{'版本':revision,'图片已发送':True,'核对说明已发送':True,'输入版本':input_version(db,week)})
  if exists(db,'agent_plan_actions'):
   for plan,key,raw,state in db.execute("SELECT plan,id,payload,state FROM agent_plan_actions WHERE state IN ('待BU确认','待核验','执行中')").fetchall():
    a=json.loads(raw)
    if a.get('工具')=='生成排期预览' and a.get('目标周')==week:
     with db:db.execute("UPDATE agent_plan_actions SET state='已完成',result=? WHERE plan=? AND id=?",(answer,plan,key))
  from agent_state import pending
  pending(db,ADMIN,'排期预览',revision,question)
 except Exception as e:
  log(db,week,g,'生成或发送失败',{'类型':type(e).__name__,'原因':str(e)[:300]})
  with db:db.execute("UPDATE preview_flows SET state='失败待核查',result=? WHERE week=?",('排期预览尚未完成：'+type(e).__name__+'；已保留进度，未自动重复执行。',week))
 finally:RUNNING.discard(week)
