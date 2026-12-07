"""Versioned intake object snapshots and explicitly authorized revisions."""
import hashlib,json,re
from datetime import datetime,timedelta
from scheduling_graph import ADMIN
from meeting_edit import table

def read(db,kind,key):
 if kind=='draft':row=db.execute('SELECT owner,payload,state FROM meeting_drafts_v2 WHERE id=?',(int(key),)).fetchone()
 elif kind=='submission':row=db.execute('SELECT sender,fields,status FROM meeting_submissions WHERE id=?',(int(key),)).fetchone()
 else:return None
 if not row or row[2] in ('已取消','已撤回','重复归档','测试失败隔离','已核对','发布后调整已通知','发布后调整待管理员确认'):return None
 if kind=='draft':
  from meeting_edit import draft_is_admitted
  if draft_is_admitted(db,int(key)):return None
 elif table(db,'meetings') and db.execute('SELECT 1 FROM meetings WHERE id=?',('submission-'+str(key),)).fetchone():return None
 return row

def version(db,kind,key):
 row=read(db,kind,key)
 return hashlib.sha256(json.dumps(row,ensure_ascii=False).encode()).hexdigest() if row else None

def anchor(db,target):return 'intake:'+target['kind']+':'+str(target['id'])+':'+str(version(db,target['kind'],target['id']))

def anchor_valid(db,week,ref):
 try:
  _,kind,key,expected=ref.split(':',3);row=read(db,kind,key)
  return bool(row and json.loads(row[1]).get('目标周')==week and version(db,kind,key)==expected)
 except (ValueError,TypeError):return False

def payload(db,target):
 row=read(db,target['kind'],target['id']);return json.loads(row[1]) if row else None

def validate_changes(changes,week):
 from meeting_field_contract import normalize
 if not isinstance(changes,dict):raise ValueError('修改参数格式不完整')
 c=normalize(changes)
 if not c or any(k not in ('会议名称','预期开会时间','必选参会人','预计时长','会议地点','负责人','提报人','备注') for k in c):raise ValueError('修改字段超出提报范围')
 if any(not isinstance(v,str) or (k!='备注' and not v.strip()) or len(v)>2000 for k,v in c.items()):raise ValueError('核心信息不能清空或使用无效参数')
 if '预期开会时间' in c:
  from meeting_fields import normalize as normalize_time
  p=normalize_time({'预期开会时间':c['预期开会时间']},week)
  c['预期开会时间']=p.get('固定时间') or c['预期开会时间']
  value=c['预期开会时间']
  if not re.fullmatch(r'\d{4}-\d{2}-\d{2}(?:\s+(?:[01]\d|2[0-3]):[0-5]\d|\s*(?:上午|下午|全天))',value):raise ValueError('时间应含目标周日期及明确时刻或上午/下午意向')
  day=datetime.fromisoformat(value[:10]).date();monday=datetime.fromisoformat(week).date()
  if not monday<=day<monday+timedelta(days=7):raise ValueError('调整时间不属于原目标周，需要重新核对跨周申请')
 return c

def apply(db,uid,target,expected,changes,source,*,name_checked=False,material_checked=False):
 if uid!=ADMIN:return False,'仅管理员可以执行截止后的提报核对修订；原记录保留。'
 row=read(db,target['kind'],target['id'])
 if not row:return False,'提报已纳入排期、撤回或状态变化，请按当前会议审批流程处理。'
 old=json.loads(row[1])
 from meeting_query_scope import record_week
 week=record_week(db,old,submission=target['id'] if target['kind']=='submission' else None)
 if not week:return False,'原提报所属周尚未核实，未套用当前周修改历史记录。'
 try:c=validate_changes(changes,week)
 except (ValueError,TypeError) as e:return False,str(e)+'；本轮未修改。'
 from meeting_records import initialize,revision
 initialize(db)
 db.execute('CREATE TABLE IF NOT EXISTS meeting_submission_revisions(submission INTEGER,version INTEGER,payload TEXT,source TEXT,PRIMARY KEY(submission,version))');db.commit()
 with db:
  db.execute('BEGIN IMMEDIATE')
  if version(db,target['kind'],target['id'])!=expected:return False,'会议提报版本已变化，原授权不适用于新版；本轮未修改。'
  from meeting_identity_updates import apply as apply_identity
  data=apply_identity(db,old,c,row[0])
  data['目标周']=week
  if '待补字段' in data:data['待补字段']=[k for k in ('会议名称','预期开会时间','必选参会人') if not data.get(k)]
  if c.get('会议名称') and c['会议名称']!=old.get('会议名称'):data['名称已核对']=False
  actual_change=any(old.get(k)!=v for k,v in c.items())
  if name_checked or material_checked or actual_change:data['名称已核对']=True
  from meeting_lifecycle import prepare
  data=prepare(data,week,actor=uid,source=source,confirmed=material_checked or actual_change)
  if data==old:return True,'内容已一致，未重复修改。'
  if target['kind']=='draft':
   n=target['id'];checked=bool(data.get('名称已核对'));raw=json.dumps(data,ensure_ascii=False)
   missing=[k for k in ('会议名称','预期开会时间','必选参会人') if not data.get(k)]
   db.execute('UPDATE meeting_drafts_v2 SET payload=?,name_checked=?,state=? WHERE id=?',(raw,int(checked),data['会议阶段'],n));v=revision(db,n,data,source)
   from meeting_followup import remember
   remember(db,n,v,source,data,checked)
   link=db.execute('SELECT submission FROM meeting_draft_submission WHERE draft=?',(n,)).fetchone()
   if link:db.execute('UPDATE meeting_submissions SET fields=?,status=? WHERE id=?',(raw,data['会议阶段'],link[0]))
   elif not missing:
    from meeting_policy import classify,TZ
    status='迟报待最高管理员核对' if classify(db,data,datetime.now(TZ))[1]=='迟报待最高管理员核对' else '待管理员核对'
    new=db.execute("INSERT INTO meeting_submissions(sender,kind,fields,status) VALUES(?,'会议提报',?,?)",(row[0],raw,status)).lastrowid
    db.execute('INSERT INTO meeting_draft_submission VALUES(?,?)',(n,new))
  else:
   n=target['id'];latest=db.execute('SELECT MAX(version) FROM meeting_submission_revisions WHERE submission=?',(n,)).fetchone()[0]
   if latest is None:db.execute('INSERT INTO meeting_submission_revisions VALUES(?,1,?,?)',(n,row[1],'before:'+source));latest=1
   db.execute('UPDATE meeting_submissions SET fields=?,status=? WHERE id=?',(json.dumps(data,ensure_ascii=False),data['会议阶段'],n));db.execute('INSERT INTO meeting_submission_revisions VALUES(?,?,?,?)',(n,latest+1,json.dumps(data,ensure_ascii=False),source))
   if table(db,'meeting_draft_submission'):
    for draft, in db.execute('SELECT draft FROM meeting_draft_submission WHERE submission=?',(n,)).fetchall():
     db.execute('UPDATE meeting_drafts_v2 SET payload=?,name_checked=? WHERE id=?',(json.dumps(data,ensure_ascii=False),int(bool(data.get('名称已核对'))),draft));revision(db,draft,data,source)
 return True,'修改结果：已保存管理员核对修订\n会议名称：'+str(data['会议名称'])+'\n会议时间意向：'+str(data.get('预期开会时间') or '待补充')+'\n会议地点：'+str(data.get('会议地点') or '待确认')+'\n负责人：'+str(data.get('负责人') or '待确认')+'\n名称核对：'+('已确认' if data.get('名称已核对') else '待确认')+'\n会议状态：'+data['会议阶段']+'，未发布或预约'

async def edit_submission(workflow,uid,mid,text,week,target,action):
 db=workflow.db
 if uid!=ADMIN:return '该提报需要管理员核对修订；本轮未修改。'
 if action.get('对象版本',target['version'])!=target['version']:return '会议提报版本已变化，未按旧版本修改。'
 try:c=validate_changes(action.get('变更') or {},week)
 except (ValueError,TypeError) as e:return str(e)+'；本轮未修改。'
 current=payload(db,target)
 if not current:return '会议提报状态已变化，未修改。'
 # Default business-decision collection is itself awaiting the administrator's
 # check. This is that check, not a bypass of ordinary submission deadlines.
 if not current.get('汇总来源'):
  n=offer_review(db,target,c,mid)
  return f'待核对项{n}：已保存提报修订预览，请管理员确认后执行；原提报尚未修改。'
 expected=anchor(db,target)
 from meeting_edit import initialize_receipts
 initialize_receipts(db)
 cached=db.execute('SELECT result FROM meeting_edit_receipts WHERE source=? AND actor=?',(mid,uid)).fetchone()
 if cached:return cached[0]
 _,kind,key,h=expected.split(':',3)
 ok,result=apply(db,uid,target,h,c,mid,name_checked=bool(re.search(r'名称确认|确认.{0,5}名称',text) and not re.search(r'不确认|未确认|还没确认',text)))
 if ok:
  with db:db.execute('INSERT OR IGNORE INTO meeting_edit_receipts VALUES(?,?,?,?,?,?,?)',(mid,target['id'],uid,target['owner'],1,'已完成',result))
 return result

def offer_review(db,target,changes,source):
 from action_review import initialize,offer
 initialize(db);ref=anchor(db,target)
 return offer(db,ADMIN,'修订会议提报',{'提报对象':target,'对象锚点':ref,'会议名称':target['name'],'变更':changes,'来源指示':source},ref)

def execute_review(workflow,uid,number,p):
 db=workflow.db
 if not anchor_valid(db,payload(db,p['提报对象'])['目标周'] if payload(db,p['提报对象']) else '',p['对象锚点']):return '会议提报版本或阶段已变化，未执行旧修订。'
 ok,result=apply(db,uid,p['提报对象'],p['对象锚点'].split(':',3)[3],p['变更'],'review-'+str(number))
 if ok:
  with db:db.execute("UPDATE action_reviews SET state='已执行',result=? WHERE id=?",(result,number))
  if table(db,'special_inquiry_followups'):
   with db:db.execute("UPDATE special_inquiry_followups SET state='已完成',result=? WHERE json_extract(payload,'$.review')=?",(result,number))
 return result
