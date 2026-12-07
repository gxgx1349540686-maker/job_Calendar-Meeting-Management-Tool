"""Read-only composition of completed query actions; receipts remain unchanged."""
import json,re
from scheduling_graph import ADMIN

QUERY_TOOLS={'会议查询','提报查询','业务决策事项查询'}

def business_status(text):
 return bool(re.search(r'会议|业务决策',text) and re.search(r'待核对|待补|资料|待审批|哪些.{0,8}核对',text) and not re.search(r'任务|执行|失败|报错|为什么|怎么没|发送.{0,5}(?:结果|回执)|工具|机器人.{0,8}进度',text))

def normalize_plan(actions,text):
 if not isinstance(actions,list) or not business_status(text):return actions
 result=[]
 for a in actions:
  if isinstance(a,dict) and a.get('工具')=='状态查询':
   a={**a,'工具':'提报查询','请求':'查询本轮普通会议提报及其待核对状态'}
  result.append(a)
 return result

def exists(db,name):return bool(db.execute('SELECT 1 FROM sqlite_master WHERE name=?',(name,)).fetchone())

def agendas(db,uid,week):
 from meeting_access import allowed
 from decision_agenda_query import person_name
 if not allowed(db,uid,'agenda'):return None
 if not exists(db,'meeting_submissions'):return []
 records={}
 for n,sender,raw,status in db.execute("SELECT id,sender,fields,status FROM meeting_submissions WHERE kind='业务决策会议事项提报' AND status NOT IN ('重复归档','已撤回','已取消') ORDER BY id"):
  f=json.loads(raw);topic=f.get('业务决策会议事项提报')
  if f.get('目标周')!=week or not isinstance(topic,str) or not topic.strip():continue
  extra=str(f.get('需新增参会人') or '默认参会人').strip('。；; \n')
  signature=(sender,topic.strip(),extra)
  if signature not in records:records[signature]={'议题':topic.strip(),'提报人':person_name(db,sender),'新增参会人':extra,'状态':status,'来源提报':n,'_ids':[n]}
  else:records[signature]['_ids'].append(n)
 return list(records.values())

def source_payload(db,week,parent):
 key=parent.get('会议编号') or parent.get('编号') or ('submission-'+str(parent['提报编号']) if parent.get('提报编号') else None)
 if parent.get('_formal') and exists(db,'published_versions') and exists(db,'schedule_runs'):
  row=db.execute('SELECT s.payload FROM schedule_runs s JOIN published_versions p ON p.week=s.week AND p.revision=s.revision WHERE p.week=?',(week,)).fetchone()
  return dict(json.loads(row[0]).get('meetings',[])).get(key,{}) if row else {}
 if parent.get('提报编号') and exists(db,'meeting_submissions'):
  row=db.execute('SELECT fields FROM meeting_submissions WHERE id=?',(parent['提报编号'],)).fetchone()
 elif key and exists(db,'meetings'):row=db.execute('SELECT payload FROM meetings WHERE id=? AND week=?',(key,week)).fetchone()
 elif parent.get('草稿编号') and exists(db,'meeting_drafts_v2'):row=db.execute('SELECT payload FROM meeting_drafts_v2 WHERE id=?',(parent['草稿编号'],)).fetchone()
 else:row=None
 return json.loads(row[0]) if row else {}

def parent_topics(db,parent,week):
 from decision_agenda_query import person_name
 p=source_payload(db,week,parent);out=[]
 for a in p.get('议题来源',[]) if isinstance(p.get('议题来源'),list) else []:
  if not isinstance(a,dict) or not a.get('议题'):continue
  out.append({'议题':a['议题'],'提报人':person_name(db,a.get('提报人')),'新增参会人':a.get('新增参会人') or '默认参会人','来源提报':a.get('来源提报')})
 names=p.get('议题') or []
 if isinstance(names,str):names=[names]
 for name in names if isinstance(names,list) else []:
  if isinstance(name,str) and not any(a['议题']==name for a in out):out.append({'议题':name})
 return out

def read_meeting_records(db,uid,week,tool,action):
 if tool=='提报查询':
  from multi_meetings import submissions
  records=[{**r,'_formal':r.get('已正式公布',False)} for r in submissions(db,uid,week)]
 else:
  from agent_gateway import read_meetings
  facts=read_meetings(db,uid,week);formal=str(facts.get('展示状态','')).startswith('正式已公布')
  records=[{**r,'_formal':formal} for r in facts['会议']]+[dict(r) for r in facts['其他未发布会议']]
 name=action.get('会议名称');key=action.get('会议编号')
 if key:records=[r for r in records if (r.get('会议编号') or r.get('编号') or ('submission-'+str(r['提报编号']) if r.get('提报编号') else None))==key]
 elif name:records=[r for r in records if name in str(r.get('名称') or '')]
 return records

def merge_records(records):
 from meeting_query_reply import when
 seen={}
 for r in records:
  # Same visible record across read tools is shown once; formal data wins only
  # when the stable business object matches, never merely because names match.
  key=r.get('会议编号') or r.get('编号') or ('submission-'+str(r['提报编号']) if r.get('提报编号') else None)
  identity=('object',key) if key else ('fields',r.get('名称'),when(r),json.dumps(r.get('参会人'),ensure_ascii=False,sort_keys=True),r.get('负责人'))
  prior=seen.get(identity)
  if prior is None or (r.get('_formal') and not prior.get('_formal')):seen[identity]=dict(r)
 return list(seen.values())

def topic_lines(items,admin=False,label='议题'):
 out=[]
 for i,a in enumerate(items,1):
  prefix=label+str(i);out.append(prefix+'：'+str(a['议题']))
  if a.get('提报人'):out.append(prefix+'提报人：'+str(a['提报人']))
  extra=a.get('新增参会人')
  if extra is not None:
   default=extra in ('默认参会人','默认','无','不新增','无需新增','无新增参会人','沿用默认参会人')
   out.append(prefix+'新增参会人：'+('无，沿用会议常驻名单' if default else str(extra)))
  if admin and a.get('状态'):out.append(prefix+'核对状态：'+str(a['状态']))
 return out

def render(db,uid,week,records,items,*,include_meetings=True,include_agenda=False):
 from meeting_query_reply import day_text,record_lines
 records=merge_records(records);ordinary=[r for r in records if '业务决策' not in str(r.get('名称') or '')];parents=[r for r in records if '业务决策' in str(r.get('名称') or '')]
 if include_agenda and not parents:
  # Locate a real parent even for an agenda-only query. No records are created.
  parents=[r for r in read_meeting_records(db,uid,week,'会议查询',{}) if '业务决策' in str(r.get('名称') or '')]
 parents=merge_records(parents)
 if include_agenda and items and not parents:parents=[{'名称':'业务决策会（议题汇总）','_virtual':True}]
 header=['目标周：'+str(week)+'当周']
 actual=len(ordinary)+sum(not p.get('_virtual') for p in parents)
 if include_meetings:header.append('会议数量：'+str(actual)+'场')
 if include_meetings and actual==0 and not items:header.append('查询结果：暂无已登记会议')
 header.append('发布状态：'+('已有正式日程，其他会议单独标明' if any(r.get('_formal') for r in records+parents) else '尚未正式公布'))
 if any(r.get('已登记待同步修改') or r.get('同步说明') for r in records):header.append('同步状态：有修改尚未同步到当前日程')
 sections=['\n'.join(header)]
 if include_meetings:
  sections.append('会议分类：普通会议（'+str(len(ordinary))+'场）')
  sections.extend('\n'.join(record_lines(r,admin=uid==ADMIN)) for r in ordinary)
  if not ordinary:sections.append('普通会议：该范围暂无会议记录')
 if parents:
  sections.append('会议分类：业务决策会议')
  for parent in parents:
   if parent.get('_virtual'):lines=['会议名称：'+parent['名称'],'会议状态：尚未生成整场会议，当前仅收集议题']
   else:lines=record_lines(parent,admin=uid==ADMIN)
   saved=parent_topics(db,parent,week) if not parent.get('_virtual') else []
   assigned=[]
   if include_agenda and items is not None:
    ids={a.get('来源提报') for a in saved if a.get('来源提报') is not None}
    assigned=list(items) if len(parents)==1 else [a for a in items if set(a['_ids']) & ids]
   if parent.get('_formal'):
    lines.append('已发布议题：'+(str(len(saved))+'项' if saved else '该正式快照未提供议题明细'))
    lines+=topic_lines(saved,uid==ADMIN)
    used={a.get('来源提报') for a in saved if a.get('来源提报') is not None}
    pending=[a for a in assigned if not set(a['_ids']) & used]
    if pending:lines+=['待核对议题：以下提报尚未核验属于正式快照']+topic_lines(pending,uid==ADMIN,'待核对议题')
   else:
    topics=assigned if include_agenda and items is not None else saved
    lines.append('会议议题：'+str(len(topics))+'项');lines+=topic_lines(topics,uid==ADMIN)
   sections.append('\n'.join(lines))
  if len(parents)>1 and include_agenda and items:
   known={a.get('来源提报') for p in parents for a in parent_topics(db,p,week)}
   unknown=[a for a in items if not set(a['_ids']) & known]
   if unknown:sections.append('\n'.join(['会议名称：业务决策会（议题归属待核对）','会议状态：存在多场会议，未自行分配议题']+topic_lines(unknown,uid==ADMIN)))
 elif include_agenda:sections.append('业务决策会议：该目标周暂无已提报的业务决策会议事项')
 from meeting_query_scope import collection_summary
 return '\n\n'.join(sections)+(collection_summary(db,uid,week,records) if include_meetings else '')

def compose(db,uid,rows):
 """Group successful reads by week; preserve failures and every write receipt."""
 # Do not re-read after a mixed write plan: that could replace an earlier query
 # with later business values. Such plans keep their original tool receipts.
 if any(json.loads(raw).get('工具') not in QUERY_TOOLS|{'状态查询','事项查询'} for _,_,_,raw in rows):return [],rows
 groups={};rest=[]
 for key,state,result,raw in rows:
  a=json.loads(raw);tool=a.get('工具');week=a.get('目标周')
  if state!='已完成' or tool not in QUERY_TOOLS or not week or a.get('_query_scope_error'):
   rest.append((key,state,result,raw));continue
  g=groups.setdefault(week,{'records':[],'include_meetings':False,'include_agenda':False})
  if tool=='业务决策事项查询':
   if agendas(db,uid,week) is None:rest.append((key,state,result,raw));continue
   g['include_agenda']=True
  else:g['include_meetings']=True;g['records']+=read_meeting_records(db,uid,week,tool,a)
 out=[]
 for week,g in groups.items():
  if g['include_meetings'] or g['include_agenda']:out.append(render(db,uid,week,g['records'],agendas(db,uid,week) if g['include_agenda'] else None,include_meetings=g['include_meetings'],include_agenda=g['include_agenda']))
 return out,rest
