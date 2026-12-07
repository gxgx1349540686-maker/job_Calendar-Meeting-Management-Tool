from runtime_settings import section
from runtime_settings import topic
"""Durable Friday agenda check; collection default never approves publication."""
from message_templates import render as _message
import json,hashlib
from datetime import datetime,timedelta
from meeting_policy import TZ,target_week
from approval_jobs import track
from scheduling_graph import ADMIN

def initialize(db):
 db.execute("CREATE TABLE IF NOT EXISTS decision_weekly_checks(week TEXT PRIMARY KEY,agenda TEXT,job INTEGER,state TEXT)")
 db.execute('CREATE TABLE IF NOT EXISTS decision_collection_inquiries(week TEXT,scope TEXT,person TEXT,version TEXT,job INTEGER,PRIMARY KEY(week,scope,person,version))')
 db.commit()

def collection_submission(db,week):
 for n,sender,raw in db.execute("SELECT id,sender,fields FROM meeting_submissions WHERE kind='会议提报' AND sender=? ORDER BY id",(ADMIN,)):
  if json.loads(raw).get('汇总来源')=='decision-default-'+week:return n,sender,raw
 return None

def stop_unrequested_topic_checks(db):
 """Withdraw only the automatically added rule, retaining counts and history."""
 if not db.execute("SELECT 1 FROM sqlite_master WHERE name='approval_jobs'").fetchone():return []
 db.execute('CREATE TABLE IF NOT EXISTS decision_collection_corrections(job INTEGER PRIMARY KEY,old_state TEXT,attempts INTEGER,reason TEXT)')
 originals=[];rows=db.execute('SELECT id,source,reference,state,attempts FROM approval_jobs').fetchall()
 for n,source,raw,state,attempts in rows:
  ref=json.loads(raw)
  if source.startswith('decision-topic-v2-') and ref.get('purpose')=='decision_topic_check':originals.append(n)
 stopped=[]
 with db:
  for n,source,raw,state,attempts in rows:
   ref=json.loads(raw)
   if (n in originals or ref.get('escalated_from') in originals) and state in ('待发送','待回复','待补充','暂停'):
    db.execute('INSERT OR IGNORE INTO decision_collection_corrections VALUES(?,?,?,?)',(n,state,attempts,'误将整场负责人核对扩展为逐议题提报人确认；撤回未授权的自动步骤，原记录不删除'))
    db.execute("UPDATE approval_jobs SET state='已取消（误加逐议题核对）' WHERE id=? AND state=?",(n,state));stopped.append(n)
 return stopped

async def tick(workflow,bot,current):
 current=current.astimezone(TZ);week=target_week({},current)
 monday=datetime.fromisoformat(week).replace(tzinfo=TZ)
 start=monday-timedelta(days=3)+timedelta(hours=21)
 if not start<=current<monday:return
 db=workflow.db;initialize(db)
 stop_unrequested_topic_checks(db)
 if not db.execute("SELECT 1 FROM sqlite_master WHERE name='meeting_submissions'").fetchone():return
 agenda=[]
 for key,sender,raw,status in db.execute("SELECT id,sender,fields,status FROM meeting_submissions WHERE kind='业务决策会议事项提报' ORDER BY id"):
  f=json.loads(raw)
  if f.get('目标周')==week and status in ('待核对','待管理员核对','已核对') and f.get('业务决策会议事项提报'):
   agenda.append({'来源提报':key,'提报人':sender,'议题':f['业务决策会议事项提报'],'新增参会人':f.get('需新增参会人') or '默认参会人'})
 from decision_agenda_query import person_name
 from collection_defaults import defaults,prefill_fields
 default_time=prefill_fields(defaults(topic('decision'),week))['预期开会时间']
 lines=[_message('decision_collection.tick_01', p0=week),_message('decision_collection.tick_02'),_message('decision_collection.tick_03'),_message('decision_collection.tick_04'),_message('decision_collection.tick_05', p0=default_time),_message('decision_collection.tick_06', p0=str(max(60, len(agenda) * 20)))]
 for i,a in enumerate(agenda,1):
  lines.extend([_message('decision_collection.agenda_item',number=str(i),content=a['议题']),_message('decision_collection.tick_07', p0=person_name(db, a['提报人'])),_message('decision_collection.tick_08', p0=str(a['新增参会人']))])
 lines.extend([_message('decision_collection.tick_09'),_message('decision_collection.tick_10')])
 if not agenda:
  lines=[_message('decision_collection.tick_01', p0=week),_message('decision_collection.tick_02'),_message('decision_collection.tick_11')]
 lines.extend([_message('decision_collection.tick_12'),_message('decision_collection.tick_13'),_message('decision_collection.tick_14')])
 question='\n'.join(lines)
 from special_inquiries import contacts
 owner=contacts(db).get('负责人乙')
 if not owner:return
 version=hashlib.sha256(json.dumps(agenda,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
 question=_message('decision_collection.tick_15', p0=question)
 reference={'kind':'decision_collection','week':week,'agenda':agenda,'purpose':'decision_owner_check'}
 parent=collection_submission(db,week)
 if parent:
  from intake_revision import anchor
  data=json.loads(parent[2]);target={'kind':'submission','id':parent[0],'owner':parent[1],'name':data['会议名称']}
  reference.update(collection_target=target,collection_anchor=anchor(db,target))
  question=question.replace(_message('decision_collection.tick_05',p0=default_time),_message('decision_collection.tick_05',p0=str(data.get('预期开会时间') or default_time)))
 job=track(db,'decision-owner-v2-'+week+'-'+version[:12],owner,'负责人乙',question,({'决定':'指定处理','说明':_message('decision_collection.tick_16')} if agenda else None),reference,current=current)
 with db:db.execute('INSERT OR IGNORE INTO decision_collection_inquiries VALUES(?,?,?,?,?)',(week,'owner',owner,version,job))
 # Agenda submitters are provenance, not an extra mandatory approval stage.
 with db:db.execute('INSERT OR IGNORE INTO decision_weekly_checks VALUES(?,?,?,?)',(week,json.dumps(agenda,ensure_ascii=False),job,'待核对'))

def check_topic_reply(db,ref,decision,detail):
 if decision!='通过':return '议题核对意见已保存并反馈管理员：'+detail+'；原议题保留，未视为整场会议通过。'
 with db:
  for a in ref['agenda']:
   row=db.execute('SELECT sender,fields,status FROM meeting_submissions WHERE id=?',(a['来源提报'],)).fetchone()
   f=json.loads(row[1]) if row else {}
   if not row or row[2] in ('已撤回','已取消','重复归档') or f.get('目标周')!=ref['week'] or f.get('业务决策会议事项提报')!=a['议题'] or (f.get('需新增参会人') or '默认参会人')!=a['新增参会人']:return '议题版本或状态已变化，未将旧回复用于新议题。'
  for a in ref['agenda']:db.execute("UPDATE meeting_submissions SET status='已核对' WHERE id=?",(a['来源提报'],))
 return '议题提报信息已核对，原提报人和新增人员保留；整场会议仍按管理员审批流程处理。'

def materialize(db,ref):
 initialize(db)
 week=ref['week'];agenda=ref['agenda']
 if not agenda and not ref.get('explicit_open'):return '尚无有效事项提报且未明确确认开展，未创建会议；请补充议题或明确是否开展。'
 overrides=ref.get('collection_changes') or {}
 if ref.get('explicit_open'):
  from collection_defaults import defaults,prefill_fields
  from collection_prefill import save
  fields={**prefill_fields(defaults(topic('decision'),week)),**overrides}
  fields.update(议题=[a['议题'] for a in agenda] or ['待补充'],议题来源=agenda,汇总来源='decision-default-'+week)
  if '预计时长' not in overrides:fields['预计时长']=str(max(60,len(agenda)*20))+'分钟'
  extras=[a.get('新增参会人') for a in agenda if a.get('新增参会人') not in (None,'','默认参会人','无','不新增')]
  if extras:
   import re
   fields['必选参会人']='、'.join(dict.fromkeys(v.strip() for value in [fields.get('必选参会人',''),*extras] for v in re.split('[、，,；;]',value) if v.strip()))
  actor=ref.get('collection_actor')
  return save(db,actor,topic('decision'),fields,ref.get('source_mid') or 'explicit-open:'+week,explicit=set(overrides)|{'议题','议题来源'},aggregate=ref.get('purpose')=='decision_owner_check')
 existing=[]
 for key,raw in db.execute('SELECT id,payload FROM meetings WHERE week=?',(week,)):
  if '业务决策' in str(json.loads(raw).get('名称','')):existing.append(key)
 if len(existing)>1:return '目标周存在多场业务决策会，需管理员确定合并对象，未改写。'
 if existing:
  key=existing[0]
  if db.execute("SELECT 1 FROM sqlite_master WHERE name='published_versions'").fetchone() and db.execute('SELECT 1 FROM published_versions WHERE week=?',(week,)).fetchone():
   with db:db.execute("UPDATE decision_weekly_checks SET state='已发布会议待调整审批' WHERE week=?",(week,))
   return '目标周已发布，议题保留为待调整申请，正式会议未修改。'
  source_row=db.execute('SELECT payload FROM meetings WHERE id=? AND week=?',(key,week)).fetchone()
  payload=json.loads(source_row[0]);prior=payload.get('议题',[])
  if isinstance(prior,str):prior=[prior] if prior else []
  topics=list(dict.fromkeys([*[p for p in prior if p!='待补充'],*[a['议题'] for a in agenda]]))
  mapping={'会议名称':'名称','预期开会时间':'固定时间','会议地点':'拟用地点','必选参会人':'必须参会人'}
  changes={'议题':topics,'议题来源':agenda,**{mapping[k]:v for k,v in overrides.items() if k in mapping}}
  if not payload.get('时长分钟') or '默认' in str(payload.get('时长来源','')):
   changes['时长分钟']=max(60,len(topics)*20)
  from action_review import initialize as review_schema,offer
  review_schema(db)
  number=offer(db,ADMIN,'修改会议',{'会议编号':key,'周一日期':week,'变更':changes,'清空字段':[],'议题收件':[a['来源提报'] for a in agenda]},source_row[0])
  with db:db.execute("UPDATE decision_weekly_checks SET state='议题合并待管理员确认' WHERE week=?",(week,))
  return f'议题已合并为核对项{number}，确认后更新原会议，不重复建会；正式数据尚未修改。'
 source='decision-default-'+week
 found=collection_submission(db,week);row=(found[0],found[2]) if found else None
 from collection_defaults import defaults,prefill_fields
 fields=prefill_fields(defaults(topic('decision'),week))
 fields.update({'会议名称':topic('decision'),'负责人':section('meetings')['decision']['owner'],'预计时长':str(max(section('meetings')['decision']['minimum_minutes'],len(agenda)*section('meetings')['decision']['minutes_per_agenda']))+'分钟','议题':[a['议题'] for a in agenda],'议题来源':agenda,'汇总来源':source,**overrides})
 fields['负责人']='负责人乙'
 extras=[a.get('新增参会人') for a in agenda if a.get('新增参会人') not in (None,'','默认参会人','无','不新增')]
 if extras:
  import re
  fields['必选参会人']='、'.join(dict.fromkeys(v.strip() for value in [fields.get('必选参会人',''),*extras] for v in re.split('[、，,；;]',value) if v.strip()))
 from collection_prefill import save
 explicit=set(overrides)|{'议题','议题来源','预计时长'}
 if row and json.loads(row[1]).get('汇总来源')==source:explicit.add('预期开会时间')
 result=save(db,ADMIN,topic('decision'),fields,'decision-default-'+week,explicit=explicit,aggregate=True)
 if not result.startswith(('预填提报已保存','已复用原提报')):return result
 with db:db.execute("UPDATE decision_weekly_checks SET state='已默认提报待核对' WHERE week=?",(week,))
 saved=collection_submission(db,week)
 if not saved:return result
 return topic('decision')+('修订' if overrides else '默认')+'提报已保存，'+str(fields['预期开会时间'])+'为可调整意向；'+result

async def revise(workflow,job,text):
 """Low-frequency semantic candidate, validated before a collection-only write."""
 import asyncio
 from datetime import date
 db=workflow.db;ref=json.loads(job[6]);week=ref['week']
 try:
  async with asyncio.timeout(20):
   candidate=await workflow.extract('只提取本轮对业务决策汇总的明确字段修改，返回 {"变更":{"会议名称":null,"预期开会时间":null,"会议地点":null,"必选参会人":null}}。不包含未指定字段；预期开会时间保留目标周YYYY-MM-DD加明确时刻或上午/下午；只有下午时不能补造15:00；确认名称但未改名不需返回名称；不执行审批。',text,{'目标周':week,'原汇总':ref},max_tokens=768)
  changes=candidate.get('变更')
  if not isinstance(changes,dict):raise ValueError('修改参数不完整')
  changes={k:v for k,v in changes.items() if v is not None}
  if not changes or any(k not in ('会议名称','预期开会时间','会议地点','必选参会人') or not isinstance(v,str) or not v.strip() or len(v)>1000 for k,v in changes.items()):raise ValueError('修改参数不完整或超出汇总范围')
  if changes.get('预期开会时间'):
   day=date.fromisoformat(changes['预期开会时间'][:10]);monday=date.fromisoformat(week)
   if not monday<=day<monday+timedelta(days=7):raise ValueError('时间不在核对的目标周')
  fresh=db.execute('SELECT reference,state FROM approval_jobs WHERE id=?',(job[0],)).fetchone()
  if not fresh or fresh[0]!=job[6] or fresh[1]!='已回复':return '汇总版本或核对状态已变化，本轮未按旧信息修订。'
 except Exception:
  with db:db.execute("UPDATE approval_jobs SET state='待补充' WHERE id=? AND state='已回复' AND reference=?",(job[0],job[6]))
  return '汇总修改参数尚未核验完整，原回复已保存；未使用默认值覆盖修改意见，请明确本轮字段。'
 ref={**ref,'collection_changes':changes}
 initialize(db)
 db.execute('CREATE TABLE IF NOT EXISTS decision_collection_revisions(week TEXT,version INTEGER,payload TEXT,source TEXT UNIQUE,PRIMARY KEY(week,version))')
 # Existing default submission is not silently overwritten by a late reply.
 old=collection_submission(db,week)
 if old:
  from intake_revision import anchor_valid,apply
  target=ref.get('collection_target');basis=ref.get('collection_anchor')
  if not target or not basis or not anchor_valid(db,week,basis):return '该汇总已生成提报或版本已变化，修改意见保留；需针对当前提报核对，未覆盖旧记录。'
  ok,result=apply(db,ADMIN,target,basis.split(':',3)[3],changes,'decision-owner-reply-'+str(job[0]),name_checked=True)
  if ok:
   with db:
    v=db.execute('SELECT COALESCE(MAX(version),0)+1 FROM decision_collection_revisions WHERE week=?',(week,)).fetchone()[0]
    db.execute('INSERT INTO decision_collection_revisions VALUES(?,?,?,?)',(week,v,json.dumps(ref,ensure_ascii=False),'job-'+str(job[0])))
  return result
 with db:
  v=db.execute('SELECT COALESCE(MAX(version),0)+1 FROM decision_collection_revisions WHERE week=?',(week,)).fetchone()[0]
  db.execute('INSERT INTO decision_collection_revisions VALUES(?,?,?,?)',(week,v,json.dumps(ref,ensure_ascii=False),'job-'+str(job[0])))
  db.execute('UPDATE approval_jobs SET reference=? WHERE id=?',(json.dumps(ref,ensure_ascii=False),job[0]))
  result=materialize(db,ref)
 return result
