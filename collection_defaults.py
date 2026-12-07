from runtime_settings import topic
"""Persist displayed defaults and merge only explicit respondent changes."""
from message_templates import render as _message
import json,re
from pathlib import Path
from datetime import date,timedelta

def defaults(topic,week):
 rules=json.loads((Path(__file__).parent/'agent_rules.json').read_text('utf-8'))['collection']['inquiry_defaults']
 slot=rules['time_windows'][topic]
 slot=dict(slot)
 for override in rules.get('week_overrides',[]):
  if override.get('week')==week and override.get('topic')==topic:slot.update({k:v for k,v in override.items() if k in ('weekday','period','after')})
 from meeting_fields import default_duration
 from attendance_policy import apply
 people=rules['attendees'].get(topic,'') if rules.get('verified_topics',{}).get(topic) is True else ''
 if isinstance(people,list):people='、'.join(people)
 p={'会议名称':topic,'目标周':week,'意向日期':(date.fromisoformat(week)+timedelta(days=slot['weekday'])).isoformat(),'意向时段':slot['period'],'必选参会人':people,'顺序约束':slot.get('after',''),'时长分钟':default_duration(topic),'默认资料来源':rules.get('source','')}
 owner=rules.get('owners',{}).get(topic)
 if owner:p.update(负责人=owner,负责人来源='用户已确认会议默认负责人')
 if rules.get('admin_confirmation_authorized') is True:p['默认资料核对']={'result':'通过','source':rules['admin_confirmation']}
 return apply(p,regular=True)

def prefill_fields(p):
 day=date.fromisoformat(p['意向日期']);monday=date.fromisoformat(p['目标周'])
 if not monday<=day<monday+timedelta(days=7):raise ValueError('意向日期不在目标周，未形成提报')
 clock=p.get('具体开始时间');period=p.get('意向时段') or ''
 if type(p.get('时长分钟')) is not int or not 1<=p['时长分钟']<=480:raise ValueError('时长须为1至480分钟')
 if clock:
  found=re.search(r'(\d{1,2}):([0-5]\d)$',str(clock))
  if not found or int(found[1])>23:raise ValueError('具体开始时刻无效，默认占位保留待核对')
  hour=int(found[1])
  if (period=='上午' and hour>=12) or (period=='下午' and hour<12):raise ValueError('明确时刻与保留时段冲突，需核对该项，未套用矛盾默认')
  when=day.isoformat()+' '+f'{hour:02d}:{found[2]}'
 else:when=day.isoformat()+period
 return {'会议名称':p['会议名称'],'目标周':p['目标周'],'预期开会时间':when,'时间性质':'可调整意向，具体时刻待排期' if not clock else '联系人明确时刻','必选参会人':p.get('必选参会人',''),'预计时长':str(p['时长分钟'])+'分钟','负责人':p.get('负责人') or '待确认','负责人来源':p.get('负责人来源') or '待用户指定','会议地点':p.get('会议地点') or '待确认','排会约束':{'意向日期':day.isoformat(),'意向时段':period,'顺序约束':p.get('顺序约束',''),'默认日期可调整':not clock and '意向日期' not in p.get('明确变更字段',[]),'默认时段可调整':not clock and '意向时段' not in p.get('明确变更字段',[])},'默认资料来源':p.get('默认资料来源'),'默认资料核对':p.get('默认资料核对'),'收集主题':p['会议名称'],'开展已确认':True,'议题':p.get('议题') or (['待补充'] if '业务决策' in p['会议名称'] else []),'会议状态':'待核对','名称已核对':True}

def question(topic,week):
 p=defaults(topic,week)
 lines=[_message('collection_defaults.question_01', p0=f'{week}', p1=f'{topic}'),
 _message('collection_defaults.question_02', p0=p['会议名称']),
 _message('collection_defaults.question_03', p0=p['意向日期'], p1=p['意向时段'], p2=_message('collection_defaults.after_decision') if p.get('顺序约束') else ''),
 _message('collection_defaults.question_04', p0=p['必选参会人'] or _message('common.unverified')),
 _message('collection_defaults.question_05', p0=p['负责人']),
 _message('collection_defaults.question_06', p0=str(p['时长分钟'])),
 _message('collection_defaults.question_07'),
 _message('collection_defaults.question_08'),
 _message('collection_defaults.question_09')]
 if topic==topic('decision'):lines.append(_message('collection_defaults.question_10'))
 return '\n'.join(lines)

async def record(workflow,ref,decision,detail,mid):
 db=workflow.db
 db.execute('CREATE TABLE IF NOT EXISTS collection_default_intents(week TEXT,topic TEXT,payload TEXT,state TEXT,source TEXT,PRIMARY KEY(week,topic))');db.commit()
 topic=ref['topic'];week=ref['week']
 if decision not in ('通过','修改'):
  with db:db.execute('INSERT OR REPLACE INTO collection_default_intents VALUES(?,?,?,?,?)',(week,topic,'{}','不开或待明确',mid))
  return '未生成开展意向。'
 p=defaults(topic,week)
 old=db.execute('SELECT payload FROM collection_default_intents WHERE week=? AND topic=?',(week,topic)).fetchone()
 if old and json.loads(old[0]):
  prior=json.loads(old[0]);p={**p,**prior}
  if prior.get('负责人') in (None,'','待确认') and '负责人' not in prior.get('明确变更字段',[]):p.update({k:v for k,v in defaults(topic,week).items() if k in ('负责人','负责人来源')})
 changes=await workflow.extract('先读取管理员实际确认的询问正文，其中明确展示的默认时间和参会人优先于基础默认，再叠加联系人本轮明确变更；不要把仅格式修改推断为业务变更。提取需要覆盖基础默认的字段，返回 {"变更":{},"名称待核实":false,"名称已明确更换":false}。语音近音或名称歧义设名称待核实true，只有明确重命名才设名称已明确更换true，不自动将授奖会与收缴会合并。允许字段：会议名称、意向日期、意向时段、具体开始时间、必选参会人、负责人、时长分钟、会议地点。负责人未明确时不得默认回复人或提报人；只有下午不能补具体时刻。仅输出管理员实际问题与基础默认的明确差异，以及联系人明确修改；不补充未出现的信息。星期按目标周解析YYYY-MM-DD；适用于所有会议：只改星期或日期只修改意向日期，保留原时段；只改上午下午只修改意向时段，保留日期。参会人新增或移除须在已展示名单基础上计算完整新名单，明确整体替换才覆盖全名单。否定或假设不修改。',detail,{'基础默认':p,'管理员实际询问':ref.get('actual_question','')})
 allowed={'会议名称','意向日期','意向时段','具体开始时间','必选参会人','负责人','时长分钟','会议地点'}
 explicit=[]
 for key,value in changes.get('变更',{}).items():
  if key=='必选参会人' and isinstance(value,list):value='、'.join(value)
  if key in allowed and value not in (None,'') and value!=p.get(key):p[key]=value;explicit.append(key)
 if '负责人' in explicit:p['负责人来源']='联系人明确指定'
 if explicit:p['默认资料核对']={'result':'待核对','source':'联系人明确变更','变更字段':explicit}
 if '具体开始时间' in explicit and '意向时段' not in explicit and not re.search('上午|下午|中午|晚上|凌晨',detail):
  supplied=re.findall(r'(?<!\d)(\d{1,2})[:：]([0-5]\d)',detail)
  parsed=re.search(r'(\d{1,2}):([0-5]\d)$',str(p['具体开始时间']))
  if parsed and any((int(h),m)==(int(parsed[1]),parsed[2]) for h,m in supplied):p['意向时段']='上午' if int(parsed[1])<12 else '下午';explicit.append('意向时段')
 p['明确变更字段']=list(dict.fromkeys([*p.get('明确变更字段',[]),*explicit]))
 with db:db.execute('INSERT OR REPLACE INTO collection_default_intents VALUES(?,?,?,?,?)',(week,topic,json.dumps(p,ensure_ascii=False),'意向资料待核对',mid))
 alias=ref.get('confirmed_name_alias') or p.get('已确认名称纠正') or {}
 if changes.get('名称已明确更换') is not True and alias.get('heard')==p['会议名称'] and alias.get('canonical')==topic and alias.get('source'):
  p['会议名称']=topic
  p['已确认名称纠正']=alias
 elif changes.get('名称待核实') is True or (p['会议名称']!=topic and changes.get('名称已明确更换') is not True):
  with db:db.execute('UPDATE collection_default_intents SET state=? WHERE week=? AND topic=?',('名称歧义待核对',week,topic))
  return '原回复和预填意向已保存；会议名称需核实，未擅自合并或套用另一会议的默认资料。'
 with db:db.execute('UPDATE collection_default_intents SET payload=? WHERE week=? AND topic=?',(json.dumps(p,ensure_ascii=False),week,topic))
 if topic==topic('decision'):
  from decision_collection import materialize
  agenda=[]
  if db.execute("SELECT 1 FROM sqlite_master WHERE name='meeting_submissions'").fetchone():
   for number,sender,raw in db.execute("SELECT id,sender,fields FROM meeting_submissions WHERE kind='业务决策会议事项提报' AND status IN ('待核对','待管理员核对','已核对')"):
    f=json.loads(raw)
    if f.get('目标周')==week and f.get('业务决策会议事项提报'):agenda.append({'来源提报':number,'提报人':sender,'议题':f['业务决策会议事项提报'],'新增参会人':f.get('需新增参会人') or '默认参会人'})
  projected=prefill_fields(p)
  if '时长分钟' not in p.get('明确变更字段',[]):projected.pop('预计时长',None)
  if not agenda:
   projected.update(议题=['待补充'],议题来源=[])
  return materialize(db,{'week':week,'agenda':agenda,'collection_changes':projected,'explicit_open':True,'collection_actor':ref.get('collection_actor'),'source_mid':mid})
 sender=ref.get('collection_actor')
 from collection_prefill import save
 mapped={'会议名称':'会议名称','必选参会人':'必选参会人','负责人':'负责人','时长分钟':'预计时长','会议地点':'会议地点'}
 changed={mapped[k] for k in explicit if k in mapped}
 if any(k in explicit for k in ('意向日期','意向时段','具体开始时间')):changed.update(('预期开会时间','排会约束'))
 try:result=save(db,sender,topic,prefill_fields(p),mid,explicit=changed)
 except ValueError as error:return '已保存原回复与意向；'+str(error)+'。'
 linked=db.execute("SELECT 1 FROM sqlite_master WHERE name='collection_prefill_links'").fetchone() and db.execute('SELECT submission FROM collection_prefill_links WHERE week=? AND topic=? AND sender=?',(week,topic,sender)).fetchone()
 with db:db.execute('UPDATE collection_default_intents SET state=? WHERE week=? AND topic=?',('预填提报待核对' if linked and linked[0] else '预填资料待补齐或关联',week,topic))
 return result
