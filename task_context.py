"""Bounded, sender-scoped evidence assembly; historical material is never authorization."""
import json

def exists(db,name):
 return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone())

def decode(raw):
 try:return json.loads(raw)
 except (ValueError,TypeError):return {'解析状态':'材料不可解析'}

def assemble(db,audit,uid,mid,text="",workflow=None):
 result={'历史材料用途':'仅用于关联与查证，不代表本轮授权','消息':[],'任务事件':[],'缺失材料':[]}
 if exists(audit,'incoming_audit'):
  rows=audit.execute('SELECT message_id,message_type,content FROM incoming_audit WHERE sender=? ORDER BY received_at DESC,rowid DESC LIMIT 20',(uid,)).fetchall()
  for key,kind,raw in reversed(rows):
   body=decode(raw);parts=[]
   for field in ('text','voice'):
    value=body.get(field)
    if isinstance(value,dict) and value.get('content'):parts.append(value['content'])
   for item in (body.get('mixed') or {}).get('msg_item',[]):
    if item.get('msgtype')=='text':parts.append(item.get('text',{}).get('content',''))
   entry={'消息编号':key,'类型':kind,'内容':'\n'.join(parts)[:6000],'本轮':key==mid}
   if exists(audit,'image_understanding'):
    image=audit.execute('SELECT content FROM image_understanding WHERE mid=?',(key,)).fetchone()
    if image:entry['图片理解']=decode(image[0])
   if exists(audit,'reply_audit'):
    entry['回复及送达']=audit.execute('SELECT content,state FROM reply_audit WHERE message_id=? AND final=1 ORDER BY id DESC LIMIT 2',(key,)).fetchall()
   result['消息'].append(entry)
 else:result['缺失材料'].append('入站消息审计')
 if exists(db,'agent_task_events'):
  result['任务事件']=[{'领域':d,'对象':r,'事件':e,'回执':decode(p)} for d,r,e,p in db.execute('SELECT domain,reference,event,payload FROM agent_task_events WHERE userid=? ORDER BY id DESC LIMIT 20',(uid,))]
 for name in ('meeting_drafts',):
  if exists(db,name):
   row=db.execute('SELECT payload FROM '+name+' WHERE owner=?',(uid,)).fetchone()
   result[name]=decode(row[0]) if row else None
 result['事项草稿']=[]
 if exists(db,'item_collection_drafts'):
  result['事项草稿']=[{'草稿编号':k,'内容':decode(raw),'版本':v,'状态':state} for k,raw,v,state in db.execute("SELECT id,payload,version,state FROM item_collection_drafts WHERE owner=? ORDER BY rowid DESC LIMIT 30",(uid,))]
 enrich(db,audit,uid,mid,text,result,workflow)
 return result

def enrich(db,audit,uid,mid,text,result,workflow):
 from datetime import datetime,timezone,timedelta
 result['环境']={'当前时间':datetime.now(timezone(timedelta(hours=8))).isoformat(),'时区':'Asia/Shanghai','用户':uid,'权限':list(getattr(workflow,'roles',{}).get(uid,[])) if workflow else []}
 result['本轮请求']={'消息编号':mid,'原文':text,'来源':'当前入口参数'}
 result['候选任务']=[];result['召回消息']=[];result['事项预览']=[];result['最近失败']=[]
 sources=[]
 if exists(db,'agent_jobs'):
  # All owner tasks are searchable; the prompt receives only relevant plus active candidates.
  cursor=db.execute('SELECT id,kind,payload,version,state,result,source FROM agent_jobs WHERE owner=? ORDER BY rowid DESC',(uid,))
  active=[];matched=[]
  for key,kind,raw,version,state,receipt,source in cursor:
   payload=decode(raw)
   values=[key]+[str(payload.get(f) or '') for f in ('会议名称','事项内容','会议编号','任务编号')]
   hit=any(len(v)>=2 and v in text for v in values)
   entry={'任务编号':key,'类型':kind,'内容':payload,'版本':version,'状态':state,'执行回执':receipt,'来源消息':source,'关联依据':'明确对象匹配' if hit else '未结束任务候选','已确定关联':False}
   if hit and len(matched)<10:matched.append(entry)
   elif state not in ('已完成','取消','已取消') and len(active)<10:active.append(entry)
  result['候选任务']=matched+[e for e in active if e['任务编号'] not in {m['任务编号'] for m in matched}]
  sources=[e['来源消息'] for e in matched]
 else:result['缺失材料'].append('独立任务记录')
 if exists(audit,'incoming_audit'):
  existing={m['消息编号'] for m in result['消息']}
  for source in sources:
   if source in existing:continue
   row=audit.execute('SELECT content,received_at FROM incoming_audit WHERE sender=? AND message_id=?',(uid,source)).fetchone()
   if row:result['召回消息'].append({'消息编号':source,'原始材料':decode(row[0]),'时间':row[1],'依据':'候选任务来源消息'})
 if exists(db,'agent_failures'):
  result['最近失败']=[{'来源消息':m,'节点':n,'错误':e,'请求':t,'时间':created} for m,n,e,t,created in db.execute('SELECT mid,node,error,task,created_at FROM agent_failures WHERE userid=? ORDER BY id DESC LIMIT 3',(uid,))]
 if workflow:
  for kind,ledger in workflow.ledgers.items():
   if exists(ledger.db,'preview_owners'):
    result['事项预览'].extend({'台账':kind,**p} for p in ledger.previews(uid))
 meetings={d['内容'].get('来源会议编号') for d in result['事项草稿'] if isinstance(d['内容'],dict)}-{None,''}
 result['会议事项快照']=[]
 if exists(db,'meeting_item_snapshots'):
  for meeting in sorted(meetings)[:10]:
   row=db.execute('SELECT id,payload,created_at FROM meeting_item_snapshots WHERE meeting=? ORDER BY rowid DESC LIMIT 1',(meeting,)).fetchone()
   if row:
    # Only include items visible through this user's own drafts, never leak other owners via aggregate snapshots.
    allowed={d['草稿编号'] for d in result['事项草稿']}
    items=decode(row[1])
    result['会议事项快照'].append({'会议编号':meeting,'快照编号':row[0],'时间':row[2],'事项':[i for i in items if isinstance(i,dict) and i.get('草稿编号') in allowed] if isinstance(items,list) else [],'范围':'本人可见事项，非全会议统计'})
 result['持久动作计划']=[]
 from meeting_followup import evidence as meeting_evidence
 result['会议追问关联']=meeting_evidence(db,audit,uid,mid)
 if exists(db,'agent_plans') and exists(db,'agent_plan_actions'):
  result['持久动作计划']=[{'任务编号':p,'动作编号':a,'参数':decode(raw),'状态':state,'回执':receipt} for p,a,raw,state,receipt in db.execute('SELECT p.id,a.id,a.payload,a.state,a.result FROM agent_plans p JOIN agent_plan_actions a ON a.plan=p.id WHERE p.owner=? ORDER BY p.rowid DESC,a.ordinal LIMIT 24',(uid,))]
 result['材料说明']={'候选任务':'仅候选，不构成本轮执行授权','最近失败':'不一定属于当前任务，回答原因前须核对关联','缺失':'未提供的材料不能当作查无记录','预算':'每类有界；摘要不得替代确认原文'}
 bound(result)

def bound(result):
 # Per-field bounds preserve identifiers, versions and explicit truncation signals.
 def visit(value):
  if isinstance(value,str) and len(value)>4000:return value[:4000]+'[材料截断，需查原记录]'
  if isinstance(value,list):return [visit(v) for v in value[:40]]
  if isinstance(value,dict):return {k:visit(v) for k,v in value.items()}
  return value
 for key in list(result):
  if key!='本轮请求':result[key]=visit(result[key])
