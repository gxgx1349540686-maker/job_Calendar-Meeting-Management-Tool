"""Validate bounded plans before any side effect; never silently truncate requests."""
MAX_ACTIONS=12

def validate(actions):
 if not isinstance(actions,list):return '动作计划格式错误，本轮未执行。'
 if len(actions)>MAX_ACTIONS:return '本轮动作超过安全执行上限，未执行；需要拆分计划并保留全部请求。'
 ids=set()
 for index,action in enumerate(actions):
  if not isinstance(action,dict):return '动作计划包含无效动作，本轮未执行。'
  key=action.get('动作编号',str(index+1))
  if not isinstance(key,str) or not key or key in ids:return '动作编号无效或重复，本轮未执行。'
  dependencies=action.get('依赖',[])
  if not isinstance(dependencies,list) or any(not isinstance(d,str) or d not in ids for d in dependencies):return '动作依赖必须指向前序动作，本轮未执行。'
  ids.add(key)
 return None
