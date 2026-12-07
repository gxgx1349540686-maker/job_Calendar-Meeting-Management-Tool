"""Program-owned meeting questions; model candidates cannot create tasks from short replies."""
import json,re

def exists(db,name):
 return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name=?",(name,)).fetchone())

def initialize(db):
 db.execute('''CREATE TABLE IF NOT EXISTS meeting_followup_questions(
 draft INTEGER,version INTEGER,source TEXT,question TEXT,state TEXT,
 PRIMARY KEY(draft,version))''')

def remember(db,draft,version,source,payload,checked):
 initialize(db)
 missing=[k for k in ('预期开会时间','必选参会人') if not payload.get(k)]
 question={'会议名称':payload['会议名称'],'待补字段':missing,'待核对名称':not checked}
 db.execute("UPDATE meeting_followup_questions SET state='已被新版替代' WHERE draft=? AND state='待回复' AND version!=?",(draft,version))
 db.execute('INSERT OR IGNORE INTO meeting_followup_questions VALUES(?,?,?,?,?)',(draft,version,source,json.dumps(question,ensure_ascii=False),'待回复' if missing or not checked else '已完成'))

def version(db,draft):
 if not exists(db,'meeting_draft_revisions'):return 0
 return db.execute('SELECT COALESCE(MAX(version),0) FROM meeting_draft_revisions WHERE draft=?',(draft,)).fetchone()[0]

def evidence(db,audit,uid,mid=''):
 result={'本人会议草稿':[],'上轮已发送回复':None,'说明':'仅供关联；确认只适用于具体会议与已展示版本，不授权其他审批或发布。'}
 if exists(db,'meeting_drafts_v2'):
  for n,raw,checked,state in db.execute("SELECT id,payload,name_checked,state FROM meeting_drafts_v2 WHERE owner=? AND state IN ('草稿','待核对','待安排','已提交') ORDER BY id",(uid,)):
   p=json.loads(raw);entry={'草稿编号':n,'版本':version(db,n),'字段':p,'名称已核对':bool(checked),'阶段':state}
   if exists(db,'meeting_followup_questions'):
    q=db.execute("SELECT version,source,question FROM meeting_followup_questions WHERE draft=? AND state='待回复' ORDER BY version DESC LIMIT 1",(n,)).fetchone()
    if q:entry['待回复问题']={'版本':q[0],'来源消息':q[1],'内容':json.loads(q[2])}
   result['本人会议草稿'].append(entry)
 if audit is not None and exists(audit,'incoming_audit') and exists(audit,'reply_audit'):
  q=audit.execute("SELECT r.message_id,r.content FROM reply_audit r JOIN incoming_audit i ON i.message_id=r.message_id WHERE i.sender=? AND r.final=1 AND r.state='已发送' AND i.message_id!=? ORDER BY r.id DESC LIMIT 1",(uid,mid)).fetchone()
  if q:result['上轮已发送回复']={'来源消息':q[0],'内容':q[1]}
 return result

def short_reply(text):
 return bool(re.fullmatch(r'(?:确认|确认无误|名称没问题|好的|是的|对|就按这个|按(?:照)?默认(?:时间|时长)|默认(?:时间|时长))\s*[。！!]*',text.strip()))

def locate(material,text):
 drafts=material['本人会议草稿']
 names=[d for d in drafts if d['字段'].get('会议名称') and d['字段']['会议名称'] in text]
 if len(names)==1:return names[0]
 if len(names)>1:return None
 previous=material.get('上轮已发送回复')
 if previous:
  names=[d for d in drafts if d['字段'].get('会议名称') and d['字段']['会议名称'] in previous['内容']]
  return names[0] if len(names)==1 else None
 return drafts[0] if len(drafts)==1 else None

def prepare(material,text):
 if not short_reply(text):return None,None
 target=locate(material,text)
 if not target:return None,'请明确这次回答对应哪场会议；本轮未创建或修改会议草稿。'
 question=target.get('待回复问题')
 if question and question['版本']!=target['版本']:return None,'会议草稿已变更，请核对最新信息后再确认；未应用旧版本回复。'
 if re.fullmatch(r'按(?:照)?默认时间[。！!]*|默认时间[。！!]*',text.strip()):
  p=target['字段']
  return None,p['会议名称']+'：已保留参会人'+str(p.get('必选参会人') or '待补')+'。请明确“默认时间”是指默认时长，还是开会日期和开始时间；未推定会议日期，也未新建草稿。'
 return target,None

def bind(items,target,text,seed=None):
 if target is None:return None
 if len(items)!=1:return '一个简短回复不能确认多场会议，请明确范围；本轮未修改。'
 from meeting_field_contract import normalize
 for item in items:
  if not isinstance(item,dict):return '追问解析格式不正确，本次未修改。'
  if item.get('草稿编号') not in (None,target['草稿编号']):return '回复对象与上轮问题不一致，本次未修改。'
  proposed={**normalize(item.get('字段') or {}),**normalize(seed or {})}
  name=proposed.get('会议名称')
  if name and name!=target['字段']['会议名称']:return '回复中的会议名称与上轮问题不一致，本次未改名或创建新会议。'
  if item.get('草稿版本') not in (None,target['版本']):return '回复对应旧版本，本次未修改会议。'
  if item.get('取消'):return '本轮未授权取消会议，本次未修改。'
  existing=normalize(target['字段'])
  allowed={'预计时长'} if '默认' in text and '时长' in text else set()
  if any(value and value!=existing.get(key) for key,value in proposed.items() if key not in allowed):return '简短确认不能同时变更会议资料，请明确修改内容；本轮未修改。'
  if allowed:item['名称确认']=False
  item['草稿编号']=target['草稿编号']
 return None
