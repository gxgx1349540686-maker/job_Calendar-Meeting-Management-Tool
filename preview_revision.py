"""Translate preview change feedback into guarded business proposals, never a promise."""
import json
from scheduling_graph import ADMIN

def completed_edit(db,uid,mid,key,result):
 from meeting_edit import initialize_receipts
 initialize_receipts(db)
 row=db.execute('SELECT owner,payload FROM meetings WHERE id=?',(key,)).fetchone()
 if not row:return
 draft=None
 if db.execute("SELECT 1 FROM sqlite_master WHERE name='meeting_draft_submission'").fetchone():
  linked=db.execute('SELECT draft FROM meeting_draft_submission WHERE submission=?',(json.loads(row[1]).get('来源收件'),)).fetchone()
  if linked:draft=linked[0]
 with db:db.execute("INSERT INTO meeting_edit_receipts VALUES(?,?,?,?,?,?,?) ON CONFLICT(source) DO UPDATE SET state=excluded.state,result=excluded.result WHERE actor=excluded.actor",(mid,draft,uid,row[0],None,'已完成',result))

def active(workflow,uid,week):
 db=workflow.db
 if uid!=ADMIN:return None
 def table(name):return bool(db.execute('SELECT 1 FROM sqlite_master WHERE name=?',(name,)).fetchone())
 if not table('preview_flows') or not table('schedule_runs'):return None
 flow=db.execute('SELECT state,revision FROM preview_flows WHERE week=?',(week,)).fetchone()
 current=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
 if not flow or flow[0]!='待管理员核对' or not current or flow[1]!=current[0]:return None
 if table('published_versions') and db.execute('SELECT 1 FROM published_versions WHERE week=?',(week,)).fetchone():return None
 from final_amendments import current as final_current
 if final_current(db,week):return None
 return current[0]


async def apply_action(workflow,uid,mid,text,target,changes,clear):
 """Explicit administrator changes during their current preview check execute.
 Reuse the normal versioned writer; later approval/publication paths stay intact.
 """
 db=workflow.db;week=target['week'];basis=active(workflow,uid,week)
 if not basis:return None
 from approval_guard import constrain
 if constrain(text,'通过')[0]!='通过':return '已保留本轮说明；未将否定或未决条件作为会议修改授权。'
 source=db.execute('SELECT payload FROM meetings WHERE id=? AND week=?',(target['id'],week)).fetchone()
 if not source:return '对应会议已变化，请核对当前会议。'
 current_payload=json.loads(source[0])
 if all(current_payload.get(k)==v for k,v in changes.items()) and all(not current_payload.get(k) for k in clear):
  answer=str(current_payload.get('名称') or target.get('name'))+'：内容与当前记录一致，无需重复修改。'
  completed_edit(db,uid,mid,target['id'],answer)
  return answer
 from action_review import initialize,offer,execute
 initialize(db)
 params={'会议编号':target['id'],'周一日期':week,'变更':changes,'清空字段':clear,'排布版本':basis,'管理员预览修订':True,'来源消息':mid}
 number=offer(db,uid,'修改会议',params,source[0]);answer=await execute(workflow,uid,number,True)
 state=db.execute('SELECT state FROM action_reviews WHERE id=?',(number,)).fetchone()
 if not state or state[0]!='已执行':return answer
 completed_edit(db,uid,mid,target['id'],answer)
 parent=mid
 if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_plan_actions'").fetchone():
  row=db.execute("SELECT p.source FROM agent_plans p JOIN agent_plan_actions a ON a.plan=p.id WHERE p.source||'-action-'||a.id=? AND p.owner=?",(mid,uid)).fetchone()
  if row:parent=row[0]
 if '-preview-change-' in parent:parent=parent.rsplit('-preview-change-',1)[0]
 db.execute('CREATE TABLE IF NOT EXISTS preview_applied_changes(mid TEXT,meeting TEXT,parent TEXT,week TEXT,revision TEXT,action INTEGER,PRIMARY KEY(mid,meeting))')
 with db:db.execute('INSERT OR IGNORE INTO preview_applied_changes VALUES(?,?,?,?,?,?)',(mid,target['id'],parent,week,basis,number))
 from meeting_identity_updates import sync
 updated=json.loads(db.execute('SELECT payload FROM meetings WHERE id=?',(target['id'],)).fetchone()[0])
 if changes.get('已取消') is True:return str(updated.get('名称') or target.get('name'))+'已撤回，清单已更新；不再纳入新版会议地图。'
 fields='、'.join(changes) or '备注'
 return str(updated.get('名称') or target.get('name'))+'：已更新'+fields+'。'


async def refresh(workflow,uid,mid):
 db=workflow.db
 if uid!=ADMIN or not db.execute("SELECT 1 FROM sqlite_master WHERE name='preview_applied_changes'").fetchone():return ''
 rows=db.execute('SELECT DISTINCT week,revision FROM preview_applied_changes WHERE parent=?',(mid,)).fetchall()
 if not rows:return ''
 db.execute('CREATE TABLE IF NOT EXISTS preview_change_images(mid TEXT,week TEXT,state TEXT,result TEXT,PRIMARY KEY(mid,week))');db.commit()
 answers=[]
 for week,basis in rows:
  old=db.execute('SELECT state,result FROM preview_change_images WHERE mid=? AND week=?',(mid,week)).fetchone()
  if old:
   if old[0]=='由同批次生成动作完成':continue
   answers.append(old[1] or '会议信息已更新，图片处理结果待核查，未盲目重复发送。');continue
  current=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
  if not current or current[0]!=basis:
   flow=db.execute('SELECT state,source FROM preview_flows WHERE week=?',(week,)).fetchone()
   same_batch=flow and (flow[1]==mid or str(flow[1]).startswith(mid+'-action-'))
   if current and flow and flow[0]=='待管理员核对' and same_batch:
    # A dependent generate-map action already rebuilt and delivered this batch.
    with db:db.execute('INSERT OR IGNORE INTO preview_change_images VALUES(?,?,?,?)',(mid,week,'由同批次生成动作完成',''))
    continue
   answers.append('会议信息已更新，但排布版本随后有变化，请核对最新图。');continue
  with db:
   db.execute("INSERT INTO preview_change_images VALUES(?,?,'处理中','')",(mid,week))
   db.execute("UPDATE preview_flows SET generation=generation+1,source=?,state='可排期',result='' WHERE week=? AND state='待管理员核对'",(mid,week))
  try:
   from schedule_preview_flow import build
   await build(workflow,week)
   state,result=db.execute('SELECT state,result FROM preview_flows WHERE week=?',(week,)).fetchone()
   if state!='待管理员核对':result='会议信息已更新；新版地图尚未完成：'+str(result)
  except Exception as error:
   state='待核查';result='会议信息已更新；新版图片处理未完成，请核查回执后继续。'
  with db:db.execute('UPDATE preview_change_images SET state=?,result=? WHERE mid=? AND week=?',(state,result,mid,week))
  answers.append(result)
 return '\n'.join(answers)

async def prepare(workflow,uid,mid,text,ref):
 db=workflow.db
 db.execute('CREATE TABLE IF NOT EXISTS preview_revision_requests(mid TEXT PRIMARY KEY,week TEXT,raw TEXT,state TEXT,result TEXT)');db.commit()
 old=db.execute('SELECT state,result FROM preview_revision_requests WHERE mid=?',(mid,)).fetchone()
 if old:return old[1] or '本次预览修改处理结果待核查，未自动重复执行。'
 week=ref['week'];latest=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
 if uid!=ADMIN:return '已保留修改意见，业务修改需管理员核对；尚未改动会议。'
 if not latest or latest[0]!=ref['revision']:return '预览版本已变化，未将旧版意见直接应用到当前会议，请核对新版。'
 with db:db.execute('INSERT INTO preview_revision_requests VALUES(?,?,?,?,?)',(mid,week,text,'解析中',''))
 try:
  from meeting_identity import catalog
  candidate=await workflow.extract('将排期预览中的具体会议修改要求转为变更候选，返回 {"会议修改":[{"会议名称":"","会议编号":"","变更":{}}],"待补充":""}。名称、负责人、提报人、固定时间、拟用地点、必须参会人分别提取；负责人不默认提报人。完整保留本轮明确值，缺少具体对象或新值不编造。不把是否修改、否定、条件假设当执行授权。仅图片排版不变更业务。最多12项。',text,{'目标周':week,'当前会议':catalog(db,week)},max_tokens=4096)
  items=candidate.get('会议修改',[])
  if not isinstance(items,list) or len(items)>12:raise ValueError('变更候选结构无效')
  answers=[]
  from agent_gateway import execute_action
  from post_publication import ALLOWED
  for i,item in enumerate(items):
   if not isinstance(item,dict) or not isinstance(item.get('变更'),dict):raise ValueError('会议变更格式无效')
   changes=item['变更']
   if not changes or set(changes)-ALLOWED:raise ValueError('会议变更字段不完整或超出范围')
   action={'工具':'修改会议','会议名称':item.get('会议名称'),'会议编号':item.get('会议编号'),'变更':changes,'请求':text}
   answers+=await execute_action(workflow,uid,mid+'-preview-change-'+str(i),text,action,{'目标周':week},None)
  image=await refresh(workflow,uid,mid)
  if image:answers.append(image)
  result='\n'.join(answers) if answers else '修改意见已保留，尚未形成可执行变更：'+str(candidate.get('待补充') or '请说明具体会议及需要改成的值')+'；会议未修改，本版未通过核对。'
  state='已转变更处理' if answers else '待补充'
 except Exception as error:
  state='处理结果待核查';result='预览修改尚未完成：'+type(error).__name__+'；原请求及进度已保留，未将文字登记当作业务执行。'
 with db:db.execute('UPDATE preview_revision_requests SET state=?,result=? WHERE mid=?',(state,result,mid))
 return result
