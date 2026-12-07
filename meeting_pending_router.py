"""Resolve an existing review or conflict question before generic conversation routing."""
import json,re
from pathlib import Path
from scheduling_graph import ADMIN
VERSION='2026-11-30.formal7'

def business_handoff(db,uid,mid):
 if not db.execute("SELECT 1 FROM sqlite_master WHERE name='meeting_interaction_trace'").fetchone():return False
 row=db.execute("SELECT detail FROM meeting_interaction_trace WHERE mid=? AND userid=? AND phase='意图候选' ORDER BY rowid DESC LIMIT 1",(mid,uid)).fetchone()
 return bool(row and json.loads(row[0]).get('意图')=='业务请求')

async def pending_checks(workflow,bot,uid,mid,text):
 if business_handoff(workflow.db,uid,mid):return None
 from approval_jobs import handle as approval_reply
 result=await approval_reply(workflow,bot,uid,mid,text)
 if result is not None:return result
 from special_inquiries import handle as inquiry_reply
 return await inquiry_reply(workflow,bot,uid,mid,text)

def conflict_answer(db,text,*,selected_names=None,week=None):
 from meeting_query_scope import query_week
 week=week or query_week(text)
 if not week:return '请明确要核对哪一周的时间重叠，不会用其他周的会议替代。'
 if not db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_runs'").fetchone():return '当前还没有排期，暂时无法核对具体时间重叠。'
 runs=db.execute('SELECT week,payload FROM schedule_runs WHERE week=? ORDER BY rowid DESC',(week,)).fetchall()
 if not runs:return week+'当周尚无已生成的会议排期，暂时无法核对时间重叠；不会用其他周的会议代替。'
 seen=set();matches=[]
 for week,raw in runs:
  if week in seen:continue
  seen.add(week);state=json.loads(raw)
  named=[r for r in state.get('rows',[]) if r.get('title') and (r['title'] in text or r['title'] in (selected_names or []))]
  if named:matches=[(week,state,named)];break
  if not matches:matches=[(week,state,state.get('rows',[]))]
 if selected_names and not any(r.get('title') in selected_names for _,_,selected in matches for r in selected):return week+'当周未找到所问会议，不会用其他会议或其他周的冲突代替。'
 if not matches:return '当前没有可解释的会议排布。'
 lines=[]
 for week,state,selected in matches:
  allrows=state.get('rows',[])
  for meeting in selected:
   others=[(d,t,a,b,'BU') for d,t,a,b in state.get('blocks',[])]+[(r['date'],r['title'],r['start'],r['end'],'示例城市会议') for r in allrows if r['id']!=meeting['id']]
   for day,title,start,end,kind in others:
    overlap_start=max(meeting['start'],start);overlap_end=min(meeting['end'],end)
    if day==meeting['date'] and overlap_start<overlap_end:
     lines.append(f"{meeting['title']}：{day} {meeting['start']}—{meeting['end']}，与{kind}“{title}”{start}—{end}重叠；重叠时段为{overlap_start}—{overlap_end}。")
 if not lines:return '当前排期中未查到所问会议的时间重叠，原提示可能来自旧版本；本次未改动会议。'
 return '\n'.join(dict.fromkeys(lines))+'\n这是时间重叠说明；是否构成人员冲突仍按实际参会名单核对。本次仅解释，未修改会议、批准重叠或启动送审。'

def context(db,uid):
 def exists(name):return bool(db.execute('SELECT 1 FROM sqlite_master WHERE name=?',(name,)).fetchone())
 drafts=[];reviews=[]
 if uid==ADMIN and exists('review_message_drafts'):
  drafts=[{'目标周':w,'版本':v,'实际正文':p} for w,v,p in db.execute("SELECT week,revision,content FROM review_message_drafts WHERE state IN ('等待管理员确认正文','发送未获确认')")]
 if uid==ADMIN and not drafts and exists('action_reviews'):
  for raw, in db.execute("SELECT payload FROM action_reviews WHERE userid=? AND kind='发送送审' AND state='待确认'",(uid,)):
   p=json.loads(raw)
   from review_queue import progress
   if not progress(db,p['周一日期'],p['版本']):drafts.append({'目标周':p['周一日期'],'版本':p['版本'],'实际正文':'尚未展示实际正文，先预览后确认，不自动发送'})
 if exists('schedule_review_queue'):
  from review_scope import tasks
  reviews=[{'目标周':w,'版本':v,'角色':r,'已通过':state=='已通过'} for w,v,r,state in tasks(db,uid)]
 if uid==ADMIN:
  from review_queue import progress
  from review_scope import current
  drafts=[d for d in drafts if current(db,d['目标周'],d['版本']) and not progress(db,d['目标周'],d['版本'])]
 recipients=[{'角色':r,'姓名':n} for r,n in db.execute('SELECT role,name FROM review_recipients WHERE verified=1')] if exists('review_recipients') else []
 schedules=[];seen=set()
 if exists('schedule_runs'):
  for week,revision,raw in db.execute('SELECT week,revision,payload FROM schedule_runs ORDER BY rowid DESC'):
   if week in seen:continue
   seen.add(week);p=json.loads(raw)
   schedules.append({'目标周':week,'版本':revision,'会议':p.get('rows',[]),'BU':p.get('blocks',[]),'冲突证据':p.get('conflicts',[]),'提示':p.get('issues',[])})
   if len(schedules)>=3:break
 sent=[]
 if uid==ADMIN and exists('schedule_review_queue'):
  from review_queue import progress
  for week,revision in db.execute('SELECT DISTINCT week,revision FROM schedule_review_queue'):
   from review_scope import current
   if not current(db,week,revision):continue
   status=progress(db,week,revision)
   if status:sent.append({'目标周':week,'版本':revision,'说明':status})
 inquiries=[]
 if uid==ADMIN and exists('action_reviews'):
  inquiries=[{'接收人':json.loads(raw).get('接收人'),'问题':json.loads(raw).get('问题')} for raw, in db.execute("SELECT payload FROM action_reviews WHERE userid=? AND kind='发起审批请求' AND state='待确认'",(uid,))]
 from meeting_query_scope import query_week
 intake_weeks=[r[0] for r in db.execute('SELECT DISTINCT week FROM meeting_collection')] if exists('meeting_collection') else []
 return {'日历本周':query_week('本周'),'有开展核对记录的目标周':intake_weeks,'待发送专项询问':inquiries,'当前角色':'最高管理员' if uid==ADMIN else [r['角色'] for r in reviews] or '会议联系人','待编辑送审':drafts,'已送审':sent,'本人已收待审核':reviews,'已核实审核人':recipients,'现有排期':schedules,'现成附件':'当前送审版本的会议日程地图，无需用户提供链接'}

async def understand(workflow,uid,text):
 evidence=context(workflow.db,uid)
 from meeting_intake_control import catalog,stored_prompt
 from meeting_query_scope import query_week
 weeks={query_week(text),query_week('本周')}
 shown=stored_prompt(workflow.db,uid) if uid==ADMIN else None
 if shown:weeks.add(shown[0]);evidence['当前提报名核对提示']={'目标周':shown[0],'对象':shown[1]}
 evidence['待核对提报和草稿']=[r for week in sorted(w for w in weeks if w) for r in catalog(workflow.db,week)] if uid==ADMIN else []
 audit=getattr(workflow,'audit_db',None)
 if audit is not None and audit.execute("SELECT 1 FROM sqlite_master WHERE name='reply_audit'").fetchone():
  evidence['最近已发送给本人的回复']=[r[0] for r in audit.execute('SELECT r.content FROM reply_audit r JOIN incoming_audit i ON i.message_id=r.message_id WHERE i.sender=? AND r.final=1 AND r.state=\'已发送\' ORDER BY r.id DESC LIMIT 3',(uid,))]
 if evidence['待发送专项询问'] and not evidence['待编辑送审'] and not evidence['待核对提报和草稿'] and not any(not r.get('已通过') for r in evidence['本人已收待审核']):return {'意图':'业务请求'}
 if not any(evidence[k] for k in ('待编辑送审','本人已收待审核','现有排期','待核对提报和草稿')):return {'意图':'无关'}
 # Only an unambiguous, unconditional acknowledgement has a safe no-model path.
 from approval_guard import constrain
 compact=text.strip().strip('。！!，, ')
 if re.fullmatch(r'(?:(?:这|本)?(?:两|二|2|所有|全部)(?:份|个|版)?(?:都|全部)?|都)?(?:通过|确认|确认通过|同意|审核通过|没问题|可以)(?:(?:本周|本版|会议|日程|内容|安排|发送))*',compact) and constrain(text,'通过')[0]=='通过':
  active=[r for r in evidence['本人已收待审核'] if not r.get('已通过')]
  if len(active)==1:
   task=active[0];return {'意图':'审核回复','目标周':task['目标周'],'审核意见':'通过'}
  if not active and len(evidence['本人已收待审核'])==1:
   task=evidence['本人已收待审核'][0];return {'意图':'审核回复','目标周':task['目标周'],'审核意见':'通过'}
  if uid==ADMIN and not evidence['待编辑送审'] and len(evidence['已送审'])==1:return {'意图':'送审进度','目标周':evidence['已送审'][0]['目标周']}
  if uid==ADMIN and len(evidence['待编辑送审'])==1:return {'意图':'送审编辑','操作':'发送','目标周':evidence['待编辑送审'][0]['目标周']}
 instruction=(Path(__file__).parent/'templates/meeting-context-router.txt').read_text('utf-8')
 return await workflow.extract(instruction,text,evidence,max_tokens=16384)

async def _dispatch(workflow,bot,uid,mid,text):
 from meeting_intake_control import pre_route
 routed=await pre_route(workflow,uid,mid,text)
 if routed is not None:return routed
 from meeting_query_scope import submission_query,query_week,submission_report
 if submission_query(text):
  week=query_week(text)
  return submission_report(workflow.db,uid,week) if week else '这条查询包含不同目标周，请明确要查看哪一周的提报情况。'
 return await dispatch_intent(workflow,bot,uid,mid,text,await understand(workflow,uid,text))

async def dispatch_intent(workflow,bot,uid,mid,text,intent):
 from meeting_query_scope import query_week
 kind=intent.get('意图');db=workflow.db
 if db.execute("SELECT 1 FROM sqlite_master WHERE name='meeting_interaction_trace'").fetchone():
  with db:db.execute('INSERT INTO meeting_interaction_trace VALUES(?,?,?,?,?)',(mid,uid,VERSION,'意图候选',json.dumps(intent,ensure_ascii=False)))
 from meeting_route_scope import material_confirmation
 if kind=='业务请求' and intent.get('会议名称') and material_confirmation(text):kind='资料核对'
 if kind in ('无关','业务请求') or not kind:return None
 if kind=='BU展示':
  from meeting_route_scope import show_bu
  return show_bu(workflow,uid,mid,intent.get('目标周') or query_week(text))
 if kind=='资料核对':
  from approval_guard import constrain
  from meeting_route_scope import material_authorized
  if not material_authorized(text) or constrain(text,'通过')[0]!='通过':return '已保留本轮说明，未将疑问、否定或假设当作资料确认。'
  from meeting_lifecycle import confirm
  return await confirm(workflow,uid,mid,intent.get('目标周') or query_week(text),intent.get('会议名称') or [])
 if kind=='排期请求':
  from meeting_intake_control import request_schedule
  from meeting_intake_control import replan_requested
  force=replan_requested(text) or intent.get('重新排布') is True
  if not replan_requested(text) and re.search('不需要.{0,6}排|不用.{0,6}排|不要.{0,6}排|无须.{0,6}排',text):force=False
  return await request_schedule(workflow,uid,mid,text,intent.get('目标周') or query_week(text),force=force,view_only=intent.get('地图模式')=='仅发送已有图')
 if kind=='排期流程追问':
  if uid!=ADMIN:return None
  from meeting_intake_control import status
  return status(db,uid,intent.get('目标周') or query_week(text))
 if kind in ('提报核对','提报调整'):
  from meeting_intake_control import apply_candidates
  return await apply_candidates(workflow,uid,mid,text,intent.get('目标周') or query_week(text),intent.get('提报操作') or [])
 if kind=='澄清':return intent.get('说明') or '请说明对应哪一周或哪场会议，我会接着当前任务处理。'
 if kind=='送审进度':
  from review_queue import progress
  sent=context(db,uid)['已送审'];matched=[r for r in sent if not intent.get('目标周') or r['目标周']==intent['目标周']]
  if len(matched)==1:return progress(db,matched[0]['目标周'],matched[0]['版本'])
  return '请明确要查看哪一周的送审情况。'
 if kind=='排期疑问':
  from meeting_query_scope import dated_weeks
  from datetime import datetime,timezone,timedelta
  explicit=dated_weeks(text,datetime.now(timezone(timedelta(hours=8))).year) or re.search('本周|这周|上周|下周',text)
  week=query_week(text) if explicit else intent.get('目标周') or query_week(text)
  return conflict_answer(db,text,selected_names=intent.get('会议名称'),week=week)
 if kind=='送审编辑':
  if uid!=ADMIN:return '送审正文由管理员确认；你可以直接提出本次会议的审核意见。'
  from review_message_draft import handle as edit
  from approval_guard import constrain
  if intent.get('操作')=='发送' and constrain(text,'通过')[0]!='通过':return '已保留你的意见，当前不发送；请明确需要修改或等待的内容。'
  return await edit(workflow,uid,mid,text,parsed=intent)
 if kind=='审核回复':
  tasks=context(db,uid)['本人已收待审核'];week=intent.get('目标周')
  candidates=[r for r in tasks if not week or r['目标周']==week]
  if len(candidates)!=1:return '请明确正在审核哪一周的会议安排，尚未记录通过。'
  task=candidates[0]
  from review_feedback import handle as feedback
  parsed={'是审核回复':True,'周次':task['目标周'],'版本':task['版本'],'意见':intent.get('审核意见'),'说明':text}
  return await feedback(workflow,bot,uid,mid,text,ADMIN,parsed=parsed)
 return None

async def handle(workflow,bot,uid,mid,text):
 db=workflow.db
 db.execute('CREATE TABLE IF NOT EXISTS meeting_interaction_receipts(mid TEXT,userid TEXT,reply TEXT,PRIMARY KEY(mid,userid))');db.commit()
 old=db.execute('SELECT reply FROM meeting_interaction_receipts WHERE mid=? AND userid=?',(mid,uid)).fetchone()
 from meeting_query_scope import submission_query
 if old and not submission_query(text):return old[0]
 db.execute('CREATE TABLE IF NOT EXISTS meeting_interaction_trace(mid TEXT,userid TEXT,version TEXT,phase TEXT,detail TEXT)');db.commit()
 with db:db.execute('INSERT INTO meeting_interaction_trace VALUES(?,?,?,?,?)',(mid,uid,VERSION,'入口已接收',text))
 # Conversation controls have priority over every pending business task.
 compact=re.sub(r'\s+','',text).strip('？?。！!，,；;')
 if re.fullmatch(r'(?:请|先|马上)?(?:停止|暂停|不要再|别再)(?:回复|重复回复|发正文|发送正文)',compact):
  result='已停止本次回复，不再重复发送正文。'
 else:result=await _dispatch(workflow,bot,uid,mid,text)
 if result is not None:
  with db:
   db.execute('INSERT OR IGNORE INTO meeting_interaction_receipts VALUES(?,?,?)',(mid,uid,result))
   db.execute('INSERT INTO meeting_interaction_trace VALUES(?,?,?,?,?)',(mid,uid,VERSION,'已完成回复',result))
 return result

