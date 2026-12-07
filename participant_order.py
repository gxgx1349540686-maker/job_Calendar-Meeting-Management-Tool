"""Participant ordering is distinct from picture layout and membership changes."""
import asyncio,json,re
ORDER_KEYS=('参会人顺序','参会人次序','参会人排序')
MEMBER_KEYS=('必选参会人','必须参会人','参会人')

def mentions_order(text):
 return bool(re.search(r'(?:参会人(?:员)?|参加人员|必选参会人).{0,8}(?:顺序|次序|排序|排列)',text))

def explicit_picture(text):
 material=re.sub(r'(?:不要|不用|不|不是)(?:修改|调整|改)?(?:图片|日程图|图上(?:的)?(?:显示|排序|问题)?)','',text)
 return bool(re.search(r'图片|日程图|图表|图上|图中|图里|排版|字体|布局|仅.{0,4}(?:显示|展示)',material))

def business_order(text):return mentions_order(text) and not explicit_picture(text)

def normalize_action(action,original='',*,allow_original=True):
 if not isinstance(action,dict) or action.get('工具') not in ('修改会议','会议提报','修改日程展示'):return action
 result=dict(action);source=str(original if allow_original and original else action.get('_order_request') or action.get('请求') or '')
 changes=action.get('变更') or {};has_order=isinstance(changes,dict) and any(k in changes for k in ORDER_KEYS)
 if not mentions_order(source) and not has_order:return result
 result['_order_request']=source
 new_meeting=bool(re.search(r'(?:新增|新建|提报|登记).{0,30}(?:会议|会)|需要开|要开',source))
 if action.get('工具')=='会议提报' and new_meeting:
  if has_order:
   values={k:v for k,v in changes.items() if k not in ORDER_KEYS}
   values.setdefault('必选参会人',next(changes[k] for k in ORDER_KEYS if k in changes));result['变更']=values
  return result
 if business_order(source) or (has_order and not explicit_picture(source)):
  result['工具']='修改会议';result['_order_request']=source
  if not action.get('会议名称') and not action.get('会议编号') and action.get('草稿编号') is None:result['_requires_named_match']=True
 return result

def normalize_plan(actions,original):
 if not isinstance(actions,list):return actions
 result=[]
 for action in actions:
  clean={k:v for k,v in action.items() if k not in ('_order_request','_order_scope_bound','_requires_named_match')} if isinstance(action,dict) else action
  value=normalize_action(clean,original,allow_original=len(actions)==1)
  if isinstance(value,dict) and value.get('工具') in ('修改会议','会议提报','修改日程展示'):value=dict(value,_order_scope_bound=True)
  result.append(value)
 return result

def members(value):
 if isinstance(value,str):values=re.split(r'[、,，;；\n]',value)
 elif isinstance(value,list):values=value
 else:raise ValueError('当前参会人名单格式不完整，未调整顺序')
 if any(not isinstance(v,str) for v in values):raise ValueError('参会人顺序格式不完整，未调整')
 return list(dict.fromkeys(v.strip() for v in values if v.strip()))

def reorder(current,requested):
 old=members(current);wanted=members(requested)
 if not old:raise ValueError('当前名单尚未明确，不能仅凭排序请求新增参会人')
 if not wanted:raise ValueError('希望的参会人顺序尚未明确，本次未修改')
 unknown=[name for name in wanted if name not in old]
 if unknown:raise ValueError('、'.join(unknown)+'不在当前参会人名单中；本次只调整顺序，未新增或删除人员')
 return '、'.join(wanted+[name for name in old if name not in wanted])

async def prepare_changes(workflow,target,action,original=''):
 db=workflow.db
 changes=action.get('变更') or {}
 if not isinstance(changes,dict):return action,'修改参数格式不完整，本轮未修改。'
 source=str(action.get('_order_request') or action.get('请求') or (original if not action.get('_order_scope_bound') else ''))
 order=next((changes[k] for k in ORDER_KEYS if k in changes),None)
 if order is None and not mentions_order(source):return action,None
 if explicit_picture(source):return action,'处理范围：仅图片展示\n处理结果：未修改会议参会人名单；图片排序需另行核对'
 if re.search(r'查看|查询|只看',source) and not re.search(r'调整|修改|改为|改成|重排',source):return action,'处理范围：查看参会人顺序\n处理结果：查询未授权改动，会议名单保持原样'
 if order is None:order=next((changes[k] for k in MEMBER_KEYS if k in changes),None)
 if target['kind']=='draft':
  row=db.execute('SELECT payload FROM meeting_drafts_v2 WHERE id=?',(target['id'],)).fetchone();field='必选参会人'
 else:row=db.execute('SELECT payload FROM meetings WHERE id=?',(target['id'],)).fetchone();field='必须参会人'
 if not row:return action,'会议记录已变化，本轮未调整。'
 payload=json.loads(row[0])
 if order is None:
  if target['kind']=='draft':
   import meeting_policy
   if meeting_policy.datetime.now(meeting_policy.TZ)>=meeting_policy.submission_deadline(payload['目标周']):return action,'该目标周已过提报截止，不能直接修改这份提报；原内容保留，本轮未修改。'
  try:
   async with asyncio.timeout(15):
    candidate=await workflow.extract('只提取当前请求明确指定的参会人先后次序，返回 {"参会人顺序":[]}。不得补进未指定顺序的人，不新增或删除名单，不执行操作；无法确定则返回空数组。',source,{'会议名称':payload.get('会议名称') or payload.get('名称'),'当前名单':payload.get(field)},max_tokens=512)
   order=candidate.get('参会人顺序')
   if not order:return action,'处理结果：顺序参数尚未解析完整，原请求已保留，会议名单未修改'
   if any(name not in source for name in members(order)):return action,'处理结果：顺序候选含本轮未指明的姓名，未修改会议名单'
  except Exception:return action,'处理结果：顺序参数解析未完成，原请求已保留，会议名单未修改'
  fresh=db.execute('SELECT payload FROM '+('meeting_drafts_v2' if target['kind']=='draft' else 'meetings')+' WHERE id=?',(target['id'],)).fetchone()
  if not fresh or fresh[0]!=row[0]:return action,'处理结果：名单在核对期间已变化，未按旧数据调整，请核对新版'
 try:ordered=reorder(payload.get(field),order)
 except ValueError as error:return action,str(error)
 values={k:v for k,v in changes.items() if k not in (*ORDER_KEYS,*MEMBER_KEYS)};values[field]=ordered
 return {**action,'变更':values},None
