"""Resolve edit targets across intake drafts and scheduling records."""
import json
from scheduling_graph import ADMIN

def table(db,name):return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name=?",(name,)).fetchone())

def initialize_receipts(db):
 db.execute('CREATE TABLE IF NOT EXISTS meeting_edit_receipts(source TEXT PRIMARY KEY,draft INTEGER,actor TEXT,owner TEXT,version INTEGER,state TEXT,result TEXT)');db.commit()

def draft_is_admitted(db,draft):
 if not table(db,'meeting_draft_submission'):return False
 link=db.execute('SELECT submission FROM meeting_draft_submission WHERE draft=?',(draft,)).fetchone()
 if not link:return False
 if table(db,'meetings') and db.execute('SELECT 1 FROM meetings WHERE id=?',('submission-'+str(link[0]),)).fetchone():return True
 status=db.execute('SELECT status FROM meeting_submissions WHERE id=?',(link[0],)).fetchone() if table(db,'meeting_submissions') else None
 return bool(status and status[0]=='已核对')

def is_published(db,week,key):
 if not (table(db,'published_versions') and table(db,'schedule_runs')):return False
 row=db.execute('SELECT s.payload FROM schedule_runs s JOIN published_versions p ON p.week=s.week AND p.revision=s.revision WHERE p.week=?',(week,)).fetchone()
 return bool(row and any(r.get('id')==key for r in json.loads(row[0]).get('rows',[])))

def resolve(db,uid,week,action):
 from meeting_identity import catalog
 candidates=catalog(db,week)
 for candidate in candidates:
  if candidate['kind']=='meeting':candidate['published']=is_published(db,week,candidate['id'])
 key=action.get('会议编号');name=str(action.get('会议名称') or '').strip()
 if key:
  matched=[c for c in candidates if c['kind']=='meeting' and c['id']==key]
  matched += [c for c in candidates if c['kind']=='submission' and 'submission-'+str(c['id'])==str(key)]
  if not matched and str(key).startswith('submission-') and table(db,'meeting_draft_submission'):
   linked={r[0] for r in db.execute('SELECT draft FROM meeting_draft_submission WHERE CAST(submission AS TEXT)=?',(str(key)[11:],))}
   matched=[c for c in candidates if c['kind']=='draft' and c['id'] in linked]
  candidates=matched
 elif action.get('草稿编号') is not None:candidates=[c for c in candidates if c['kind']=='draft' and c['id']==action['草稿编号']]
 elif name:
  exact=[c for c in candidates if c['name']==name]
  candidates=exact or [c for c in candidates if name in str(c['name'] or '')]
 elif action.get('_requires_named_match'):
  request=action.get('_target_request') or action.get('_order_request') or action.get('请求') or ''
  candidates=[c for c in candidates if c['name'] and c['name'] in request]
 if uid!=ADMIN:
  allowed=[c for c in candidates if c['kind']=='meeting' or c['owner']==uid]
  if allowed:candidates=allowed
 if len(candidates)>1:
  # Time helps distinguish real separate meetings, never aliases of one object.
  source=action.get('_target_request') or action.get('请求') or ''
  locator=action.get('定位时间')
  changes=action.get('变更') or {}
  if not locator and not any(k in changes for k in ('固定时间','预期开会时间','时间')):
   times={c['time'] for c in candidates if c.get('time') and str(c['time']) in source}
   if len(times)==1:locator=next(iter(times))
  if locator:
   matches=[c for c in candidates if c.get('time')==locator]
   if len(matches)==1:
    from meeting_duplicates import blocked
    if not blocked(db,week,matches[0]['name']):candidates=matches
 if len(candidates)>1:
  options='；'.join(str(c['name'])+'（'+str(c['time'] or '时间待补充')+'）' for c in candidates[:5])
  return None,'匹配到独立同名记录：'+options+'。需先与负责人核对是否重复；如确属独立会议，可补充对应的时间，本轮未修改。'
 if not candidates:
  if action.get('_requires_named_match') and not name:
   return None,'目标周：'+week+'\n请求内容：'+str(action.get('_target_request') or action.get('_order_request') or action.get('请求') or '等待定位会议')[:500]+'\n处理结果：没有找到对应会议，未修改\n下一步：请确认该会议名称、是否已提报，或是否属于其他目标周'
  return None,'没有找到'+('“'+name+'”' if name else '这场会议')+'在该目标周的可修改记录；尚未修改，请核对目标周或会议时间。'
 target=candidates[0]
 if name and key and target['name']!=name:return None,'会议名称与所定位的记录不一致，本轮未修改；请核对目标会议。'
 if target['kind'] in ('draft','submission') and target['owner']!=uid and uid!=ADMIN:return None,'仅提报人或管理员可以修改这份提报，本轮未修改。'
 return target,None

async def edit_draft(workflow,uid,mid,text,week,target,action):
 from meeting_field_contract import normalize
 from meeting_followup import version
 from multi_meetings import handle
 import meeting_policy
 db=workflow.db
 if draft_is_admitted(db,target['id']):return '该提报已纳入排期，需要按会议审批变更流程处理；本轮未直接修改提报。'
 expected=action.get('草稿版本',action.get('对象版本',target['version']))
 if type(expected) is not int or expected!=version(db,target['id']):return '会议草稿版本已变化，请核对新版后再修改；本轮未写入。'
 current=meeting_policy.datetime.now(meeting_policy.TZ)
 cutoff=meeting_policy.submission_deadline(week)
 if current>=cutoff:return '该目标周已过提报截止，不能直接修改这份提报；原内容保留，本轮未修改。'
 changes=normalize(action.get('变更') or {})
 clear=action.get('清空字段') or []
 if not isinstance(clear,list) or any(k!='备注' for k in clear):return '核心必填信息不能清空；本轮未修改。'
 for k in clear:changes[k]=''
 if not changes:return '已定位到这场提报，请说明需要修改的字段；本轮未修改。'
 initialize_receipts(db)
 old=db.execute('SELECT state,result FROM meeting_edit_receipts WHERE source=?',(mid,)).fetchone()
 if old:return old[1] or '该次修改结果待核对，未重复执行。'
 with db:db.execute('INSERT INTO meeting_edit_receipts VALUES(?,?,?,?,?,?,?)',(mid,target['id'],uid,target['owner'],target['version'],'执行中',''))
 answer=await handle(workflow,target['owner'],mid,text,resolved_edit={'草稿编号':target['id'],'草稿版本':target['version'],'字段':changes},actor_uid=uid)
 row=db.execute('SELECT payload,name_checked FROM meeting_drafts_v2 WHERE id=? AND owner=?',(target['id'],target['owner'])).fetchone()
 data=json.loads(row[0]) if row else {}
 completed=bool(row) and all(data.get(k)==v for k,v in changes.items())
 state='已完成' if completed else '未执行'
 if completed:
  from meeting_query_reply import records_reply
  record={'名称':data.get('会议名称'),'时间':data.get('预期开会时间'),'参会人':data.get('必选参会人'),'负责人':data.get('负责人'),'地点':data.get('会议地点'),'名称已确认':bool(row[1])}
  summary='内容已一致，未重复修改' if version(db,target['id'])==target['version'] else '已更新'+ '、'.join(changes)
  answer='修改结果：'+summary+'\n\n'+records_reply(data.get('目标周') or week,[record])
 with db:db.execute('UPDATE meeting_edit_receipts SET version=?,state=?,result=? WHERE source=?',(version(db,target['id']),state,answer,mid))
 return answer
