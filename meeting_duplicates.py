"""Versioned same-name checks. Responsible people classify; no automatic deletion."""
import hashlib,json,re
from collections import defaultdict
from scheduling_graph import ADMIN
from meeting_identity import catalog,table

PURPOSE='同名会议重复核对'
def initialize(db):
 db.executescript('''CREATE TABLE IF NOT EXISTS meeting_duplicate_checks(id TEXT PRIMARY KEY,week TEXT,name TEXT,payload TEXT,state TEXT);
 CREATE TABLE IF NOT EXISTS meeting_duplicate_check_inquiries(inquiry INTEGER PRIMARY KEY,check_id TEXT,responsible TEXT,decision TEXT);
 CREATE TABLE IF NOT EXISTS meeting_duplicate_reply_receipts(mid TEXT,uid TEXT,payload TEXT,PRIMARY KEY(mid,uid));''')

def groups(db,week):
 groups=defaultdict(list)
 for c in catalog(db,week):
  if c.get('name'):groups[c['name']].append(c)
 return {n:sorted(v,key=lambda x:x['identity']) for n,v in groups.items() if len(v)>1}

def fingerprint(week,name,rows):
 return hashlib.sha256(json.dumps([week,name,rows],ensure_ascii=False,sort_keys=True).encode()).hexdigest()

def valid(db,ref):
 if not table(db,'meeting_duplicate_checks'):return False
 row=db.execute('SELECT week,name,payload FROM meeting_duplicate_checks WHERE id=?',(ref.removeprefix('duplicate:'),)).fetchone()
 return bool(row and fingerprint(row[0],row[1],groups(db,row[0]).get(row[1],[]))==ref.removeprefix('duplicate:'))

def retire_stale(db,week):
 for key, in db.execute("SELECT id FROM meeting_duplicate_checks WHERE week=? AND state!='资料已变化'",(week,)).fetchall():
  if valid(db,'duplicate:'+key):continue
  with db:
   db.execute("UPDATE meeting_duplicate_checks SET state='资料已变化' WHERE id=?",(key,))
   for n, in db.execute('SELECT inquiry FROM meeting_duplicate_check_inquiries WHERE check_id=?',(key,)).fetchall():
    db.execute("UPDATE special_inquiries SET state='排布已变化，待重新核对' WHERE id=? AND state='待回复'",(n,))
    if table(db,'approval_jobs'):db.execute("UPDATE approval_jobs SET state='资料已变化，停止旧核对' WHERE source=? AND state IN ('待发送','待回复','待补充')",('special-'+str(n),))

async def ensure(workflow,week,name=None):
 db=workflow.db;initialize(db);retire_stale(db,week);notes=[]
 from special_inquiries import send
 for title,rows in groups(db,week).items():
  if name and title!=name:continue
  key=fingerprint(week,title,rows)
  prior=db.execute('SELECT state FROM meeting_duplicate_checks WHERE id=?',(key,)).fetchone()
  if prior:
   if prior[0]!='已确认独立':notes.append(title+'：同名记录'+prior[0]+'，未自动合并或删除。')
   continue
  with db:
   db.execute("UPDATE meeting_duplicate_checks SET state='资料已变化' WHERE week=? AND name=? AND state NOT IN ('资料已变化')",(week,title))
   db.execute('INSERT INTO meeting_duplicate_checks VALUES(?,?,?,?,?)',(key,week,title,json.dumps(rows,ensure_ascii=False),'待负责人核对'))
  owners=sorted({c['responsible'] for c in rows if c.get('responsible')})
  if len(owners)<1 or any(not c.get('responsible') for c in rows):
   notes.append(title+'：存在独立同名记录，负责人信息不全，需管理员补充核对对象；未合并或删除。');continue
  detail='\n'.join('记录'+str(i+1)+'：'+str(c['time'] or '时间待补')+'；负责人：'+str(c['responsible'])+'；参会人：'+str(c['fields'].get('必选参会人') or '待补')+'；地点：'+str(c['fields'].get('会议地点') or '待补') for i,c in enumerate(rows))
  question='专项核对：同名会议是否重复\n目标周：'+week+'当周\n会议名称：'+title+'\n'+detail+'\n请说明这些记录是同一场会议的重复提报，还是分别需要开展的独立会议；如独立，请说明区别。仅回复“确认”不能判断重复关系。核对期间不会自动删除、合并或修改会议。'
  answers=[]
  for owner in owners:
   source='duplicate-check:'+key+':'+owner
   result=send(workflow,ADMIN,source,week,'duplicate:'+key,'duplicate:'+key,owner,PURPOSE,question,explicit=True)
   inquiry=db.execute('SELECT id FROM special_inquiries WHERE source=? AND purpose=?',(source,PURPOSE)).fetchone()
   if inquiry:
    with db:db.execute('INSERT OR IGNORE INTO meeting_duplicate_check_inquiries VALUES(?,?,?,NULL)',(inquiry[0],key,owner))
   answers.append(result)
  notes.append(title+'：存在独立同名记录，已登记负责人重复核对；'+ '；'.join(answers))
 return '\n'.join(notes)

def blocked(db,week,name=None):
 selected={n:r for n,r in groups(db,week).items() if name is None or n==name}
 if not table(db,'meeting_duplicate_checks'):return bool(selected)
 for name,rows in selected.items():
  row=db.execute('SELECT state FROM meeting_duplicate_checks WHERE id=?',(fingerprint(week,name,rows),)).fetchone()
  if not row or row[0]!='已确认独立':return True
 return False

async def guard(workflow,week,target):
 if not blocked(workflow.db,week,target.get('name')):return None
 note=await ensure(workflow,week,target.get('name'))
 return '同名会议尚未核对是否重复，本轮未修改或取消。\n'+note

async def tick(workflow):
 db=workflow.db;weeks=set()
 if table(db,'meetings'):weeks.update(w for w, in db.execute('SELECT DISTINCT week FROM meetings'))
 for tab,col in [('meeting_drafts_v2','payload'),('meeting_submissions','fields')]:
  if table(db,tab):
   for raw, in db.execute('SELECT '+col+' FROM '+tab):
    week=json.loads(raw).get('目标周')
    if isinstance(week,str):weeks.add(week)
 from meeting_policy import TZ
 import meeting_policy
 current=meeting_policy.datetime.now(TZ).date();current_monday=meeting_policy.cycle_week(meeting_policy.datetime.now(TZ)).isoformat()
 for week in sorted(w for w in weeks if w>=current_monday):await ensure(workflow,week)

async def handle(workflow,bot,uid,mid,text):
 db=workflow.db
 if not table(db,'meeting_duplicate_check_inquiries'):return None
 cached=db.execute('SELECT payload FROM meeting_duplicate_reply_receipts WHERE mid=? AND uid=?',(mid,uid)).fetchone()
 if cached:return json.loads(cached[0])
 rows=db.execute("SELECT i.id,i.recipient,i.name,i.question,c.check_id FROM special_inquiries i JOIN meeting_duplicate_check_inquiries c ON c.inquiry=i.id WHERE i.state='待回复' AND i.recipient=? ORDER BY i.id DESC LIMIT 8",(uid,)).fetchall()
 if not rows:return None
 result=await workflow.extract('理解是否在回答同名会议的重复核对，返回 {"回复":[{"核对编号":1,"判断":"重复|独立|不确定","说明":""}],"剩余请求":""}。只关联本轮明确回答的核对；泛指确认、条件、假设、收悉不判重复或独立。修改负责人等新任务不等于重复关系确认，不吞掉独立请求。',text,{'待核对':[{'核对编号':r[0],'负责人':r[2],'问题':r[3]} for r in rows]})
 remaining=result.get('剩余请求') if isinstance(result.get('剩余请求'),str) else ''
 available={r[0]:r for r in rows};answers=[]
 for item in result.get('回复',[]) if isinstance(result.get('回复',[]),list) else []:
  if not isinstance(item,dict):continue
  n=item.get('核对编号');decision=item.get('判断');row=available.get(n)
  if not row or decision not in ('重复','独立','不确定'):continue
  ref='duplicate:'+row[4]
  if not valid(db,ref):
   with db:db.execute("UPDATE special_inquiries SET state='排布已变化，待重新核对' WHERE id=?",(n,))
   answers.append('同名会议资料已变化，未使用旧版核对结论。');continue
  if decision=='不确定' or re.search(r'如果|假如|要是|不确定|不知道|还没|[?？]',text) or (decision=='重复' and re.search(r'不(?:是)?重复',text)) or text.strip('。！! ') in ('确认','同意','好的','是的'):
   answers.append('已保留待负责人核对状态，请说明是重复提报还是独立会议；本轮未合并或删除。');continue
  with db:
   db.execute('INSERT OR IGNORE INTO special_inquiry_answers VALUES(?,?,?,?)',(mid,n,text,json.dumps(item,ensure_ascii=False)))
   db.execute("UPDATE special_inquiries SET state='已回复' WHERE id=?",(n,))
   db.execute('UPDATE meeting_duplicate_check_inquiries SET decision=? WHERE inquiry=?',(decision,n))
   db.execute('INSERT OR IGNORE INTO special_inquiry_answer_actors VALUES(?,?,?,?,?,?)',(mid,n,uid,uid,row[1],'实际负责人回复'))
  from approval_jobs import finish
  finish(db,'special-'+str(n))
  decisions=[d for d, in db.execute('SELECT decision FROM meeting_duplicate_check_inquiries WHERE check_id=?',(row[4],))]
  payload=json.loads(db.execute('SELECT payload FROM meeting_duplicate_checks WHERE id=?',(row[4],)).fetchone()[0]);required={r['responsible'] for r in payload}
  respondents={r for r,d in db.execute('SELECT responsible,decision FROM meeting_duplicate_check_inquiries WHERE check_id=?',(row[4],)) if d=='独立'}
  state='疑似重复待管理员处理' if '重复' in decisions else ('已确认独立' if required<=respondents else '待负责人核对')
  with db:db.execute('UPDATE meeting_duplicate_checks SET state=? WHERE id=?',(state,row[4]))
  title=db.execute('SELECT name FROM meeting_duplicate_checks WHERE id=?',(row[4],)).fetchone()[0]
  answer='会议名称：'+title+'\n负责人核对：'+row[2]+'回复为'+decision+'\n当前状态：'+state+'\n处理边界：'+('保留各场会议，可按时间分别定位。' if state=='已确认独立' else '未删除、合并或修改；重复记录须由管理员明确保留哪条后处理。')
  await bot.send_message(ADMIN,{'msgtype':'markdown','markdown':{'content':answer}})
  answers.append(answer)
 if not answers:return None
 value={'reply':'\n\n'.join(answers),'remaining':remaining}
 with db:db.execute('INSERT OR IGNORE INTO meeting_duplicate_reply_receipts VALUES(?,?,?)',(mid,uid,json.dumps(value,ensure_ascii=False)))
 return value
