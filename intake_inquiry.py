"""Provide intake objects to the inquiry tool without admitting them to schedule."""
import json,re
from datetime import date
from scheduling_graph import ADMIN
from meeting_edit import table,resolve
from intake_revision import anchor,payload

def context(db,week):
 records=[]
 if table(db,'meetings'):
  records += [{'会议编号':k,'提报人ID':o,**json.loads(raw)} for k,o,raw in db.execute('SELECT id,owner,payload FROM meetings WHERE week=?',(week,))]
 if table(db,'meeting_submissions'):
  for n,raw,state in db.execute("SELECT id,fields,status FROM meeting_submissions WHERE kind='会议提报' AND status NOT IN ('已撤回','已取消','重复归档')"):
   p=json.loads(raw)
   if p.get('目标周')==week:records.append({'会议编号':'submission-'+str(n),'资料阶段':state,**p})
 if table(db,'meeting_drafts_v2'):
  for n,raw,state in db.execute("SELECT id,payload,state FROM meeting_drafts_v2 WHERE state IN ('草稿','待核对','已提交')"):
   p=json.loads(raw)
   if p.get('目标周')==week:records.append({'草稿编号':n,'资料阶段':state,**p})
 return records

def send_intake(workflow,uid,mid,week,text,item,hint):
 if uid!=ADMIN:return '专项核对只能由管理员发起。'
 if re.search(r'不要发送|先不发送|不要联系|先别联系',text):return '已保留暂不发送的指示，本次未发送核对。'
 # Explicit pre-meeting inquiries remain on the existing generic path.
 action={'会议名称':item.get('会议名称') or hint.get('会议名称'),'会议编号':item.get('会议编号') or None}
 if not action['会议名称'] and not action['会议编号']:
  if item.get('会前征询') is True:return None
  known=[r.get('会议名称') or r.get('名称') for r in context(workflow.db,week)]
  names=set(n for n in known if n and n in text)
  if len(names)==1:action['会议名称']=next(iter(names))
  else:return '没有唯一定位到需核对的会议，请说明名称或对应时间；本次未发送。'
 target,error=resolve(workflow.db,uid,week,action)
 if error:return error
 if target['kind']=='meeting':return None
 name=item.get('接收人姓名') or hint.get('接收人');question=item.get('问题');purpose=item.get('核对事项')
 if not all(isinstance(v,str) and v.strip() for v in (name,question,purpose)):return '已找到待核对会议，但尚缺明确接收人或核对问题；未发送。'
 p=payload(workflow.db,target);ref=anchor(workflow.db,target);followup=None
 if name not in text and not ('负责人' in text and p.get('负责人')==name):return '接收人与本轮明确指示不一致，请确认核对对象；本次未发送。'
 conditional=re.search(r'(?:如果|若|如).{0,10}(?:可以|同意|可行).{0,12}(?:调整|改期|改)',text)
 if conditional and not re.search(r'先不(?:改|调整)|不要(?:改|调整)|只(?:问|核对)',text):
  day=item.get('目标日期')
  if not day:
   dates=re.findall(r'(\d{1,2})月\s*(\d{1,2})日',text)
   if len(dates)==1:
    try:day=date(date.fromisoformat(week).year,*map(int,dates[0])).isoformat()
    except ValueError:pass
  try:
   d=date.fromisoformat(day)
   if not (day in text or re.search(str(d.month)+r'月\s*'+str(d.day)+r'日',text)):raise ValueError()
   monday=date.fromisoformat(week)
   if (d-monday).days not in range(7):raise ValueError()
  except (ValueError,TypeError):
   day=None;question+='\n后续调整日期仍待核验，本次先询问，不自动改期。'
  followup={'target':target,'anchor':ref,'week':week,'date':day,'authorization_source':mid,'original_authorization_text':text,'administrator_authorized':True}
  question+='\n原会议时间：'+str(p.get('预期开会时间') or '待补充')+'\n原会议地点：'+str(p.get('会议地点') or '待确认')+'\n请明确新日期的开始时间，或说明沿用原时间；其他字段未明确修改时保留。'
 from special_inquiries import send
 result=send(workflow,uid,mid,week,ref,target['kind']+':'+str(target['id']),name,purpose,question,explicit=True,required_fields=item.get('需确认参数'),default=item.get('超时默认'),followup=followup)
 if followup and workflow.db.execute('SELECT 1 FROM special_inquiry_followups f JOIN special_inquiries i ON i.id=f.inquiry WHERE i.source=?',(mid,)).fetchone():result+='\n后续任务：已保存“核对同意后改期”；具体时间未明确时先保留原安排，不阻止本次询问。'
 return result
