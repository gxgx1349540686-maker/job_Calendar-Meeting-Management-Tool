"""Durable conditional continuation tied to one intake object and authority."""
import json,re
from datetime import datetime
from scheduling_graph import ADMIN

def initialize(db):
 db.execute('CREATE TABLE IF NOT EXISTS special_inquiry_followups(inquiry INTEGER PRIMARY KEY,payload TEXT,state TEXT,result TEXT,reply_source TEXT)');db.commit()

def attach(db,n,payload):
 initialize(db)
 with db:db.execute("INSERT OR IGNORE INTO special_inquiry_followups VALUES(?,?,'等待联系人回复','',NULL)",(n,json.dumps(payload,ensure_ascii=False)))

def after_reply(workflow,n,mid,text,item):
 db=workflow.db;initialize(db);row=db.execute('SELECT payload,state,result FROM special_inquiry_followups WHERE inquiry=?',(n,)).fetchone()
 if not row:return None
 if row[1] in ('已完成','已拒绝','待管理员确认','版本已变化','结果待核对'):return row[2] or '后续改期状态：'+row[1]
 p=json.loads(row[0]);target=p['target']
 from intake_revision import anchor_valid,payload,apply,offer_review
 if not anchor_valid(db,p['week'],p['anchor']):
  result='后续改期：会议资料版本或阶段已变化，未按旧核对结果改期'
  with db:db.execute("UPDATE special_inquiry_followups SET state='版本已变化',result=?,reply_source=? WHERE inquiry=?",(result,mid,n))
  return result
 negative=bool(re.search(r'不可以|不能|不同意|不行|无法|不方便|拒绝',text))
 conditional=bool(re.search(r'如果|前提|待.{0,12}(?:确认|核实)|等.{0,15}(?:后|再)|？|\?',text))
 if negative:
  result='后续改期：联系人未同意，原会议保持不变'
  with db:db.execute("UPDATE special_inquiry_followups SET state='已拒绝',result=?,reply_source=? WHERE inquiry=?",(result,mid,n))
  return result
 if conditional or item.get('同意') is not True or not re.search(r'可以|同意|可行|没问题|确认',text):
  return '后续改期：尚未取得无条件同意，已保留核对意见，原会议未修改'
 current=payload(db,target);changes=item.get('变更') or {}
 if not isinstance(changes,dict):changes={}
 from meeting_field_contract import normalize
 changes=normalize(changes)
 when=changes.get('预期开会时间')
 if not when and re.search(r'原时间.{0,5}(?:不变|保持|沿用)|时间不变|沿用原时间',text) and p.get('date'):
  old=current.get('预期开会时间','');clock=re.search(r'\b\d{2}:\d{2}\b',old)
  if clock:when=p['date']+' '+clock[0];changes['预期开会时间']=when
 if not when:
  result='后续改期：已确认日期可行，仍待明确具体开始时间或确认沿用原时间；原会议未修改'
  with db:db.execute("UPDATE special_inquiry_followups SET state='待补充具体时间',result=?,reply_source=? WHERE inquiry=?",(result,mid,n))
  return result
 try:
  requested=datetime.strptime(when,'%Y-%m-%d %H:%M')
  if not re.search(r'\d{1,2}[:：]\d{2}|\d{1,2}点|原时间|时间不变',text):raise ValueError()
 except (ValueError,TypeError):return '后续改期：具体时间未核验，原会议保持不变'
 # New values beyond the original direction require an administrator check.
 beyond=not p.get('date') or requested.date().isoformat()!=p['date'] or any(k!='预期开会时间' for k in changes)
 with db:
  claimed=db.execute("UPDATE special_inquiry_followups SET state='执行中',reply_source=? WHERE inquiry=? AND state IN ('等待联系人回复','待补充具体时间')",(mid,n)).rowcount
 if not claimed:return '后续改期正在处理或已处理，未重复执行'
 try:
  if beyond:
   review=offer_review(db,target,changes,p['authorization_source']);p['review']=review;result=f'后续改期：回复提出了原授权以外的方案，已生成核对项{review}供管理员确认；原会议未修改';state='待管理员确认'
  else:
   ok,result=apply(db,ADMIN,target,p['anchor'].split(':',3)[3],changes,'inquiry-'+str(n)+'-'+mid)
   state='已完成' if ok else '待管理员处理'
   result='后续改期：'+result
 except Exception:
  state='结果待核对';result='后续改期：执行结果待核查，未自动重复执行'
 with db:db.execute('UPDATE special_inquiry_followups SET state=?,result=?,payload=? WHERE inquiry=?',(state,result,json.dumps(p,ensure_ascii=False),n))
 return result

def dependency_gate(db,plan,source,action,text):
 """Sending a question is not satisfaction of its conditional change."""
 if action.get('工具') in ('会议查询','提报查询','业务决策事项查询','状态查询','事项查询'):return None
 related=[]
 for dep in action.get('依赖',[]):
  row=db.execute('SELECT payload FROM agent_plan_actions WHERE plan=? AND id=?',(plan,dep)).fetchone()
  if not row or json.loads(row[0]).get('工具')!='发起专项核对':continue
  initialize(db)
  rows=db.execute('SELECT f.payload,f.state,f.result FROM special_inquiries i JOIN special_inquiry_followups f ON f.inquiry=i.id WHERE i.source=?',(source+'-action-'+dep,)).fetchall()
  if rows:related.extend(rows)
  elif re.search(r'(?:如果|若|如).{0,10}(?:可以|同意|可行).{0,12}(?:调整|改期|改)',text):return '待依赖','等待专项核对条件及后续参数，未执行后续变更'
 if not related:return None
 if any(s=='已拒绝' for _,s,_ in related):return '已取消','核对未同意，未执行后续变更'
 if any(s in ('版本已变化','结果待核对') for _,s,_ in related):return '待核验','核对版本或执行结果需要核查，未执行后续变更'
 if any(s!='已完成' for _,s,_ in related):return '待依赖','等待核对同意、具体时间及必要确认，未执行后续变更'
 if action.get('工具')=='修改会议':
  names={json.loads(p)['target']['name'] for p,_,_ in related}
  if len(names)==1 and action.get('会议名称') in names:return '已完成','\n'.join(result for _,_,result in related)
  return '待核验','后续修改对象未明确匹配已完成核对，本轮未重复修改'
 return None
