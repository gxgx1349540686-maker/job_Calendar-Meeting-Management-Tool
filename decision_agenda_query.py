"""Read-only, target-week queries for submitted decision-meeting agenda items."""
import json,re
from datetime import date
from scheduling_graph import ADMIN

def table(db,name):return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name=?",(name,)).fetchone())

def normalize_action(action,original='',*,allow_original=True):
 if not isinstance(action,dict) or action.get('工具') not in ('提报查询','会议查询','业务决策事项查询'):return action
 result=dict(action);request=str(action.get('请求') or '')
 source=original if allow_original and '业务决策' in original else request or (original if allow_original else '')
 agenda='业务决策' in source and bool(re.search(r'事项|议题',source))
 if agenda:
  if re.search(r'(?:不查|不要查|别查|不看).{0,8}业务决策',source):
   if re.search(r'普通会议|会议安排',source):result['工具']='提报查询'
   else:result['_query_scope_error']='请明确这次要查看的内容，本轮未用普通会议替代业务决策事项。'
  elif re.search(r'(?:和|以及|还有|及)(?:所有)?普通会议|同时(?:查看|查询).{0,8}普通会议|另外(?:查看|查询)',source):
   result['_query_scope_error']='这轮同时包含业务决策事项和普通会议，请分别查询，或明确各自范围；本轮未混用两类记录。'
  else:result['工具']='业务决策事项查询'
 elif action.get('查询对象')=='业务决策事项':result['工具']='业务决策事项查询'
 return result

def normalize_plan(actions,original):
 if not isinstance(actions,list):return actions
 result=[]
 for action in actions:
  value=normalize_action(action,original,allow_original=len(actions)==1)
  if isinstance(value,dict) and value.get('工具') in ('提报查询','会议查询','业务决策事项查询'):value=dict(value,_query_scope_bound=True)
  result.append(value)
 return result

def person_name(db,uid):
 from business_identity import KNOWN_NAMES
 if uid in KNOWN_NAMES:return KNOWN_NAMES[uid]
 if table(db,'verified_contacts'):
  rows=db.execute('SELECT DISTINCT name FROM verified_contacts WHERE userid=?',(uid,)).fetchall()
  if len(rows)==1:return rows[0][0]
 return '待核验'

def query(db,uid,week):
 from meeting_access import allowed
 if not allowed(db,uid,'agenda'):return '查询结果：当前身份尚未核验业务决策事项访问范围，未返回事项内容。'
 monday=date.fromisoformat(week);header=[f'目标周：{monday.year}年{monday.month}月{monday.day}日当周','事项类型：业务决策会议议题']
 records=[];seen=set()
 if table(db,'meeting_submissions'):
  for sender,raw,status in db.execute("SELECT sender,fields,status FROM meeting_submissions WHERE kind='业务决策会议事项提报' AND status NOT IN ('重复归档','已撤回','已取消') ORDER BY id"):
   fields=json.loads(raw)
   if fields.get('目标周')!=week:continue
   topic=fields.get('业务决策会议事项提报')
   if not isinstance(topic,str) or not topic.strip():continue
   extra=str(fields.get('需新增参会人') or '默认参会人').strip('。；; \n')
   fingerprint=(sender,topic.strip(),extra)
   if fingerprint in seen:continue
   seen.add(fingerprint);records.append((sender,topic.strip(),extra,status))
 header.append(f'事项数量：{len(records)}项')
 if not records:return '\n'.join(header+['查询结果：该目标周暂无已提报的业务决策会议事项'])
 parts=['\n'.join(header)]
 for sender,topic,extra,status in records:
  default=extra in ('默认参会人','默认','无','不新增','无需新增','无新增参会人','沿用默认参会人')
  lines=['事项内容：'+topic,'提报人：'+person_name(db,sender),'新增参会人：'+('无，沿用会议常驻名单' if default else extra)]
  state=status if uid==ADMIN else ('资料待补齐' if status=='待补充' else ('已核对' if status=='已核对' else '已提报'))
  lines.append('事项状态：'+state);parts.append('\n'.join(lines))
 return '\n\n'.join(parts)
