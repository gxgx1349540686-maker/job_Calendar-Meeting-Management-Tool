"""Administrator edits the actual review message; internal action IDs stay internal."""
from message_templates import render as _message
import json,re
from scheduling_graph import ADMIN

def initialize(db):
 db.execute('CREATE TABLE IF NOT EXISTS review_message_drafts(week TEXT,revision TEXT,content TEXT,state TEXT,action INTEGER,PRIMARY KEY(week,revision))');db.commit()

def compose(db,week,revision):
 raw=db.execute('SELECT payload FROM schedule_runs WHERE week=? AND revision=?',(week,revision)).fetchone()
 if not raw:raise ValueError('未找到当前会议排期')
 state=json.loads(raw[0]);meetings=dict(state.get('meetings',[]))
 lines=[_message('review_message_draft.compose_01', p0=f'{week}')]
 for row in state.get('rows',[]):
  meeting=meetings.get(row['id'],{})
  lines.append(_message('review_message_draft.compose_02', p0=f"{row['title']}", p1=f"{row['date']}", p2=f"{row['start']}", p3=f"{row['end']}", p4=f"{meeting.get('负责人') or _message('common.pending')}", p5=f"{row.get('attendees') or _message('common.pending')}", p6=f"{row.get('room') or _message('common.pending')}"))
 if state.get('issues'):lines.append(_message('review_message_draft.compose_03', p0='；'.join(state['issues'])))
 lines.append(_message('review_message_draft.compose_04'))
 lines.append(_message('review_message_draft.compose_05'))
 return '\n'.join(lines)

def preview(db,week,revision,action,*,reopen=False):
 initialize(db)
 from review_queue import progress
 already=progress(db,week,revision)
 if already:return already
 old=db.execute('SELECT content,state,action FROM review_message_drafts WHERE week=? AND revision=?',(week,revision)).fetchone()
 if old and old[1]=='管理员取消':
  if not reopen:return _message('review_message_draft.preview_01')
  latest=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
  if not latest or latest[0]!=revision:return _message('review_message_draft.preview_02')
  if db.execute("SELECT 1 FROM sqlite_master WHERE name='review_delivery_parts'").fetchone() and db.execute('SELECT 1 FROM review_delivery_parts WHERE week=? AND revision=?',(week,revision)).fetchone():return _message('review_message_draft.preview_03')
  with db:
   db.execute("UPDATE action_reviews SET state='已取消',result='管理员已撤回旧送审，重新准备使用新动作。' WHERE id=? AND state='待确认'",(old[2],))
   db.execute("UPDATE review_message_drafts SET state='等待管理员确认正文',action=? WHERE week=? AND revision=?",(action,week,revision))
 body=old[0] if old else compose(db,week,revision)
 if not old:
  with db:db.execute('INSERT INTO review_message_drafts VALUES(?,?,?,?,?)',(week,revision,body,'等待管理员确认正文',action))
 people=dict(db.execute('SELECT role,name FROM review_recipients WHERE verified=1'))
 from review_attachments import initialize as attachment_schema
 attachment_schema(db)
 option=db.execute('SELECT attach_map FROM review_send_options WHERE week=? AND revision=?',(week,revision)).fetchone()
 with db:db.execute('INSERT OR REPLACE INTO review_send_options VALUES(?,?,1)',(week,revision))
 attachment=_message('review_message_draft.preview_04')
 return _message('review_message_draft.preview_05', p0=f"{people.get('部门领导', '部门领导')}", p1=f"{people.get('组织负责人', '组织负责人')}", p2=f'{attachment}', p3=f'{body}')

def start_requested(text):
 if re.search(r'不要|暂不|先不|不用|别|是否|能否|怎么|如何|为什么|如果|假如|[？?]',text):return False
 return bool(re.search(r'(?:准备|开始|进入|重新|恢复|继续).{0,8}送审|重新.{0,8}(?:审核正文|审核文案)',text))

def confirm_current_map(db,uid,mid,text,week,revision,parsed):
 if uid!=ADMIN:return False
 from approval_guard import constrain
 if constrain(text,'通过')[0]!='通过' or re.search('未确认|没确认|不同意|不要确认|如果|假如|[？?]',text):return False
 scope=parsed.get('地图核对结果')=='通过' or bool(re.search(r'地图|日程|排期|管理员.{0,4}核对',text))
 if not scope or not re.search('核对无误|核对通过|核对确认|确认无误|确认通过',text):return False
 db.execute('CREATE TABLE IF NOT EXISTS schedule_admin_confirmations(week TEXT,revision TEXT,userid TEXT,source TEXT,PRIMARY KEY(week,revision))')
 columns={r[1] for r in db.execute('PRAGMA table_info(schedule_admin_confirmations)')}
 data={k:v for k,v in {'week':week,'revision':revision,'userid':uid,'source':mid}.items() if k in columns}
 with db:
  db.execute('INSERT OR IGNORE INTO schedule_admin_confirmations('+','.join(data)+') VALUES('+','.join('?' for _ in data)+')',tuple(data.values()))
  if db.execute("SELECT 1 FROM sqlite_master WHERE name='approval_jobs'").fetchone():
   for n,ref in db.execute("SELECT id,reference FROM approval_jobs WHERE recipient=? AND state IN ('待发送','待回复','待补充')",(uid,)).fetchall():
    p=json.loads(ref)
    if p.get('purpose')!='preview_admin_review' or p.get('week')!=week or p.get('revision')!=revision:continue
    db.execute("UPDATE approval_jobs SET state='已回复' WHERE id=?",(n,))
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='approval_job_replies'").fetchone():db.execute('INSERT OR IGNORE INTO approval_job_replies VALUES(?,?,?,?)',(mid,n,text,json.dumps({'编号':n,'决定':'通过','说明':'管理员确认本版地图并要求准备送审'},ensure_ascii=False)))
 return True

def start(workflow,uid,mid,text,parsed):
 if uid!=ADMIN:return '送审正文由管理员核对，本次未准备或发送。'
 from meeting_query_scope import query_week
 week=parsed.get('目标周') or query_week(text)
 if not week:return '请明确要准备哪一周的送审正文。'
 db=workflow.db;initialize(db)
 latest=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
 if not latest:return '该周没有可送审的排期，请先生成并核对会议地图。'
 revision=latest[0]
 from review_queue import progress,prepare
 already=progress(db,week,revision)
 if already:return already
 confirmed=confirm_current_map(db,uid,mid,text,week,revision,parsed)
 result=prepare(db,uid,week)
 if '请核对接收人' not in result:return result
 from action_review import initialize as actions,offer
 actions(db)
 draft=db.execute('SELECT state,action FROM review_message_drafts WHERE week=? AND revision=?',(week,revision)).fetchone()
 if draft and draft[0]=='发送未获确认':return '上次送审结果尚未核实，未重新准备或重发，请先核对原发送回执。'
 pending=db.execute("SELECT 1 FROM action_reviews WHERE id=? AND state='待确认'",(draft[1],)).fetchone() if draft else None
 number=draft[1] if draft and draft[0]=='等待管理员确认正文' and pending else offer(db,uid,'发送送审',{'周一日期':week,'版本':revision,'来源消息':mid},revision)
 result=preview(db,week,revision,number,reopen=True)
 return ('本版会议地图核对已确认。\n' if confirmed else '')+result

async def _handle(workflow,uid,mid,text,parsed):
 if uid!=ADMIN:return None
 db=workflow.db;initialize(db)
 if start_requested(text) and parsed.get('操作') in ('预览','发送'):return start(workflow,uid,mid,text,parsed)
 rows=db.execute("SELECT week,revision,content,state,action FROM review_message_drafts WHERE state IN ('等待管理员确认正文','发送未获确认') ORDER BY rowid DESC").fetchall()
 if parsed.get('目标周'):rows=[r for r in rows if r[0]==parsed['目标周']]
 if not rows:
  # Recover only the proven pre-send KeyError; never reopen unknown external effects.
  if db.execute("SELECT 1 FROM sqlite_master WHERE name='action_reviews'").fetchone():
   candidates=db.execute("SELECT id,payload FROM action_reviews WHERE userid=? AND kind='发送送审' AND state='待确认' ORDER BY id DESC",(uid,)).fetchall()
   candidates=[r for r in candidates if not parsed.get('目标周') or json.loads(r[1]).get('周一日期')==parsed['目标周']]
   if len(candidates)>1:return '有多项送审动作待处理，请明确目标周；未恢复或发送。'
   old=candidates[0] if candidates else None
   if old:
    params=json.loads(old[1])
    from review_queue import progress
    already=progress(db,params['周一日期'],params['版本'])
    if already:return already
    return preview(db,params['周一日期'],params['版本'],old[0])
 if not rows:
  cancelled=db.execute("SELECT week FROM review_message_drafts WHERE state='管理员取消'").fetchall()
  cancelled=[r for r in cancelled if not parsed.get('目标周') or r[0]==parsed['目标周']]
  if cancelled and parsed.get('操作') in ('发送','预览','取消'):
   return '这次送审已撤回，未恢复发送；如需重新开始，请明确重新准备送审正文。'
  return None
 if len(rows)!=1:return '有多周会议待送审，请说明要发送哪一周。'
 week,revision,body,state,action=rows[0]
 latest=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
 if not latest or latest[0]!=revision:
  with db:db.execute("UPDATE review_message_drafts SET state='旧正文已停止' WHERE week=? AND revision=?",(week,revision))
  return '会议安排已经变化，请基于最新日程重新准备送审正文。旧正文未发送。'
 decision=parsed.get('操作');newbody=parsed.get('正文')
 if decision=='预览':return preview(db,week,revision,action)
 if decision=='无关':return None
 if decision=='澄清' or not decision:return parsed.get('说明') or '请说明希望修改哪段送审正文。当前未发送。'
 if isinstance(parsed.get('附地图'),bool) and (decision=='修改附件' or (decision=='发送' and parsed.get('附地图') is True)):
  from review_attachments import initialize as attachment_schema
  attachment_schema(db)
  with db:db.execute('INSERT OR REPLACE INTO review_send_options VALUES(?,?,?)',(week,revision,int(parsed['附地图'])))
 if decision=='修改附件':return preview(db,week,revision,action)
 if decision=='取消':
  with db:
   db.execute("UPDATE review_message_drafts SET state='管理员取消' WHERE week=? AND revision=?",(week,revision))
   db.execute("UPDATE action_reviews SET state='已取消',result='管理员撤回本次送审，尚未发送。' WHERE id=? AND state='待确认'",(action,))
  return '已停止这次送审，未发送。'
 if decision=='修改正文':
  if not isinstance(newbody,str) or not newbody.strip():return '修改后的正文不完整，未覆盖原文。'
  with db:db.execute('UPDATE review_message_drafts SET content=? WHERE week=? AND revision=?',(newbody,week,revision))
  return preview(db,week,revision,action)
 if decision!='发送':return None
 if state=='发送未获确认':
  from review_attachments import resume_allowed
  recipient=db.execute("SELECT recipient FROM schedule_review_queue WHERE week=? AND revision=? AND role='部门领导'",(week,revision)).fetchone()
  if not recipient or not resume_allowed(db,week,revision,recipient[0]):return '上次送审尚未确认送达，为避免重复通知，暂不重发；需要先核对发送回执。'
 from review_queue import send
 result=send(workflow,uid,week,revision)
 delivered=db.execute("SELECT state FROM schedule_review_queue WHERE week=? AND revision=? AND role='部门领导'",(week,revision)).fetchone()
 if delivered and delivered[0]=='已送达待审核':
  with db:
   db.execute("UPDATE review_message_drafts SET state='已发送' WHERE week=? AND revision=?",(week,revision))
   db.execute("UPDATE action_reviews SET state='已执行',result=? WHERE id=?",('已发送部门领导，等待审核。',action))
  names=dict(db.execute('SELECT role,name FROM review_recipients WHERE verified=1'))
  return '已发送给'+names.get('部门领导','部门领导')+'，等待审核；通过后再提交'+names.get('组织负责人','组织负责人')+'。'
 with db:db.execute("UPDATE review_message_drafts SET state='发送未获确认' WHERE week=? AND revision=?",(week,revision))
 return '本次送审未确认送达，未继续发送给后续审核人。为避免重复通知，已暂停重发，需核对发送回执。'

async def handle(workflow,uid,mid,text,*,parsed=None):
 if uid!=ADMIN:return None
 if parsed is None:
  from meeting_pending_router import understand
  parsed=await understand(workflow,uid,text)
  if parsed.get('意图')!='送审编辑':return None
 return await _handle(workflow,uid,mid,text,parsed)
