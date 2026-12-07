from runtime_settings import enabled,section
import asyncio, json, os, sqlite3, argparse, csv
from pathlib import Path
from datetime import datetime, timedelta, timezone
import meeting_group_timer as group_timer
import meeting_semantics
import meeting_intake
import meeting_dialogue
import conversation_router
import action_review
import agent_gateway
import weekly_orchestrator
import approval_jobs
import conversation_control
import special_inquiries
import admin_handoff
import task_failures
import meeting_collection
import lead_review
import published_changes
import re
import operations_digest
import operations_automation
ROOT=Path(__file__).resolve().parent
TZ=timezone(timedelta(hours=8))
def now(): return datetime.now(TZ)
class Store:
 def __init__(self,path):
  self.db=sqlite3.connect(path)
  self.db.executescript('''CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,owner TEXT,userid TEXT,port TEXT,kind TEXT,content TEXT,due TEXT,status TEXT,progress TEXT); CREATE TABLE IF NOT EXISTS messages(id TEXT PRIMARY KEY,userid TEXT,role TEXT,content TEXT); CREATE TABLE IF NOT EXISTS reminders(task TEXT,day TEXT,state TEXT,PRIMARY KEY(task,day));''')
  self.db.commit()
 def rows(self):
  self.db.row_factory=sqlite3.Row
  return [dict(r) for r in self.db.execute('SELECT * FROM tasks')]
 def export(self):
  rows=self.rows()
  with (ROOT/'tasks.csv').open('w',encoding='utf-8-sig',newline='') as f:
   w=csv.DictWriter(f,fieldnames=rows[0].keys());w.writeheader();w.writerows(rows)
 def save(self):self.db.commit();self.export()
def eligible(task,t):
 return task['status']!='已完成（负责人反馈）' and bool(task['userid']) and t.weekday()<5 and t.hour>=10 and (datetime.fromisoformat(task['due']).date()-t.date()).days<=3
def configure_wecom_proxy():
 # Keep CLI identity with the project so moving computers does not use a
 # different Windows user's global robot credentials.
 if (ROOT/'wecom-auth'/'credentials.enc').is_file():
  os.environ['WECOM_CLI_CONFIG_DIR']=str(ROOT/'wecom-auth')
 # Only bypass proxy for WeCom; retain model API proxy settings.
 current=os.environ.get('no_proxy') or os.environ.get('NO_PROXY','')
 entries=[x.strip() for x in current.split(',') if x.strip()]
 if 'openws.work.weixin.qq.com' not in entries:
  entries.append('openws.work.weixin.qq.com')
 value=','.join(entries)
 os.environ['NO_PROXY']=value
 os.environ['no_proxy']=value

async def run(config, proactive_test_user=None):
 configure_wecom_proxy()
 from aibot import WSClient,WSClientOptions,generate_req_id
 from openai import AsyncOpenAI
 from ledger import LedgerError
 from workflow import Workflow
 from bu_image import CONFIRM, confirm, followup as bu_followup, pending_preview, preview
 from scheduling_graph import ADMIN, COMMAND, RULE_COMMAND
 s=Store(ROOT/'tasks.db')
 group_timer.initialize(s.db)
 for taskid,uid in config.get('owner_bindings',{}).items():s.db.execute('UPDATE tasks SET userid=? WHERE id=?',(uid,taskid))
 s.save()
 llm=AsyncOpenAI(api_key=config['api_key'],base_url=config['base_url'],timeout=45,max_retries=0)
 workflow=Workflow(ROOT,config,llm)
 workflow.context_audit=s.db
 from agent_capabilities import validate as validate_capabilities
 print('Agent规则与处理流程已加载',json.dumps(validate_capabilities(),ensure_ascii=False),flush=True)
 from meeting_pending_router import VERSION as meeting_router_version
 print('会议上下文路由已加载',meeting_router_version,flush=True)
 workflow.audit_db=s.db
 meeting_intake.initialize(workflow.db)
 meeting_collection.initialize(workflow.db)
 lead_review.initialize(workflow.db)
 published_changes.initialize(workflow.db)
 from post_publication import migrate_pending
 migrate_pending(workflow.db)
 approval_jobs.initialize(workflow.db)
 s.db.executescript("""
 CREATE TABLE IF NOT EXISTS incoming_audit(
 message_id TEXT PRIMARY KEY, received_at TEXT, sender TEXT, chat_type TEXT, message_type TEXT, content TEXT);
 CREATE TABLE IF NOT EXISTS reply_audit(
 id INTEGER PRIMARY KEY, message_id TEXT, created_at TEXT, content TEXT, final INTEGER,
 state TEXT NOT NULL, error TEXT);
 """)
 def record_incoming(frame):
  body=frame.get('body') or {}
  with s.db:
   s.db.execute('INSERT OR IGNORE INTO incoming_audit VALUES (?,?,?,?,?,?)',
    (body.get('msgid'),now().isoformat(),(body.get('from') or {}).get('userid'),
     body.get('chattype'),body.get('msgtype'),json.dumps(body,ensure_ascii=False)))
  print('收件已入库',body.get('msgid'),flush=True)

 reply_prefixes={}
 async def tracked_reply(frame,stream,content,finish):
  mid=(frame.get('body') or {}).get('msgid','')
  if finish and mid in reply_prefixes:content=reply_prefixes.pop(mid)+'\n\n'+content
  with s.db:
   reply_id=s.db.execute('INSERT INTO reply_audit(message_id,created_at,content,final,state) VALUES (?,?,?,?,?)',
    (mid,now().isoformat(),content,int(finish),'发送中')).lastrowid
  try:
   await bot.reply_stream(frame,stream,content,finish)
  except Exception as error:
   with s.db:
    s.db.execute("UPDATE reply_audit SET state='失败待核对',error=? WHERE id=?",(str(error)[:500],reply_id))
   print('回复发送失败',mid,type(error).__name__,str(error)[:180],flush=True)
   return
  with s.db:
   s.db.execute("UPDATE reply_audit SET state='已发送' WHERE id=?",(reply_id,))
  if finish and (frame.get('body') or {}).get('chattype')=='single':
   try:
    from operations_query import record_delivery
    actor=((frame.get('body') or {}).get('from') or {}).get('userid')
    record_delivery(workflow.db,actor,mid,content)
   except Exception as error:print('事项查询回复关联待记录',type(error).__name__,flush=True)
  print('回复发送成功',mid,'完成' if finish else '处理中',flush=True)

 bot=WSClient(WSClientOptions(bot_id=config['bot_id'],secret=config['bot_secret'],max_reconnect_attempts=-1))
 workflow.notification_bot=bot
 lock=asyncio.Lock()
 user_locks={}
 def user_lock(uid):return user_locks.setdefault(uid,asyncio.Lock())
 @bot.on('message')
 async def audit_received(frame):
  record_incoming(frame)

 @bot.on('message.mixed')
 @bot.on('message.image')
 async def receive_image(frame):
  record_incoming(frame)
  if os.environ.get('MEETING_ACCEPTANCE_MODE')=='read_only':return
  body=frame.get('body',{})
  if body.get('chattype')!='single':
   return
  images=[item['image'] for item in (body.get('mixed') or {}).get('msg_item',[])
          if item.get('msgtype')=='image' and item.get('image')]
  if body.get('image'):
   images.append(body['image'])
  if not images:
   return
  stream=generate_req_id('stream')
  await tracked_reply(frame,stream,'收到图片和文字，正在识别内容。',False)
  try:
   if len(images)>4:
    await tracked_reply(frame,stream,'每条消息最多联合处理四张图片，请分批发送材料。',True)
    return
   image=images[0]
   data,_=await bot.download_file(image['url'],image['aeskey'])
   from bu_image import recognize
   ocr=await asyncio.to_thread(recognize,data)
   for extra_image in images[1:]:
    extra_data,_=await bot.download_file(extra_image['url'],extra_image['aeskey'])
    ocr=str(ocr)+'\n下一张图片：\n'+str(await asyncio.to_thread(recognize,extra_data))
   caption='\n'.join(i.get('text',{}).get('content','') for i in (body.get('mixed') or {}).get('msg_item',[]) if i.get('msgtype')=='text')
   sender=(body.get('from') or {}).get('userid','')
   task_failures.request.set({'uid':sender,'mid':body.get('msgid','')})
   from message_understanding import classify as classify_material
   understood=await classify_material(workflow,ocr,caption,admin_handoff.contexts(workflow.db) if sender==ADMIN else [])
   with s.db:
    s.db.execute('CREATE TABLE IF NOT EXISTS image_understanding(mid TEXT PRIMARY KEY,content TEXT)')
    s.db.execute('INSERT OR REPLACE INTO image_understanding VALUES(?,?)',(body.get('msgid'),json.dumps(understood,ensure_ascii=False)))
   if understood.get('类型')!='BU日程':
    async with user_lock(sender):
     handoff=await admin_handoff.handle(workflow,s.db,sender,body.get('msgid',''),caption,material=understood)
    if handoff is not None:
     await tracked_reply(frame,stream,handoff,True)
     return
    if understood.get('用途') in ('新增提报','发布后调整'):
     import copy
     converted=copy.deepcopy(frame)
     converted['body']['text']={'content':caption+'\n图片材料：'+str(understood.get('内容',''))}
     await receive(converted)
    else:
     await tracked_reply(frame,stream,'已联合读取图片和文字，保留为材料：'+str(understood.get('内容',''))+'\n尚未新增会议或改写当前排布。',True)
    return
   if len(images)!=1:
    await tracked_reply(frame,stream,'BU日程导入需明确一张完整排期图；本次多张图片已识别，尚未导入。',True)
    return
   if (body.get('from') or {}).get('userid')!=ADMIN:
    await tracked_reply(frame,stream,'已识别为BU日程材料；正式录入BU占用需要最高管理员核对，当前未修改排布。',True)
    return
   from schedule_preview_flow import active_week,material_state,now as preview_now
   from meeting_policy import target_week
   from bu_week_resolution import target_from_text
   collecting=active_week(workflow.db)
   material_week=target_from_text(caption,collecting or target_week({},preview_now())) or collecting or target_week({},preview_now())
   if collecting==material_week:material_state(workflow.db,material_week,'BU材料待核对','已收到图片，正在核验BU来源周与完整性。')
   async with user_lock(sender):
    answer=await preview(workflow,data,expected_week=material_week,caption=caption,message_id=body.get('msgid',''),actor=sender,ocr=ocr)
    imported=re.match(r'已登记 (\d{4}-\d{2}-\d{2})',answer)
    if imported and meeting_collection.bu_ready(workflow.db,imported[1]):
     week=imported[1]
     draft=await asyncio.to_thread(workflow.scheduling.run,'生成排期',week)
     with workflow.db:
      workflow.db.execute("UPDATE meeting_collection SET result='BU已收录' WHERE week=? AND topic='BU'",(week,))
     answer=answer.split('请发送',1)[0]+ '\n'+draft
  except Exception as error:
   print('BU 图片识别失败类型：',type(error).__name__,flush=True)
   task_failures.record(workflow.db,(body.get('from') or {}).get('userid',''),body.get('msgid',''),getattr(error,'node','图文识别或执行'),str(error),'图文输入处理：'+ '\n'.join(i.get('text',{}).get('content','') for i in (body.get('mixed') or {}).get('msg_item',[]) if i.get('msgtype')=='text')[:2000])
   answer='图片材料处理未完成，已保留原消息和失败节点；本次未确认完成业务修改。'
  await tracked_reply(frame,stream,answer,True)

 @bot.on('message.voice')
 async def receive_voice(frame):
  record_incoming(frame)
  import copy
  converted=copy.deepcopy(frame)
  converted.setdefault('body',{})['text']={'content':(frame.get('body',{}).get('voice') or {}).get('content','')}
  await receive(converted)

 @bot.on('message.text')
 async def receive(frame):
  record_incoming(frame)
  body=frame.get('body',{})
  if os.environ.get('MEETING_ACCEPTANCE_MODE')=='read_only':
   sender=(body.get('from') or {}).get('userid')
   if sender!=ADMIN or body.get('chattype')!='single':return
   async with user_lock(sender):
    answer=await agent_gateway.handle(workflow,s.db,sender,body.get('msgid',''),(body.get('text') or {}).get('content',''))
    await tracked_reply(frame,generate_req_id('stream'),answer or '请发送查询或状态问题；当前只读验收，不执行业务修改。',True)
   return
  chatid=body.get('chatid')
  if chatid==group_timer.MEETING_GROUP:
   message_id=body.get('msgid')
   content=(body.get('text') or {}).get('content')
   if message_id and content:
    with s.db:
     s.db.execute('CREATE TABLE IF NOT EXISTS meeting_group_inbox(message_id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, sender_id TEXT, content TEXT NOT NULL, received_at TEXT NOT NULL)')
     s.db.execute('INSERT OR IGNORE INTO meeting_group_inbox VALUES(?,?,?,?,?)',
                  (message_id,chatid,(body.get('from') or {}).get('userid'),content,now().isoformat()))
   print('会议群消息已保存',message_id,flush=True)
  if body.get('chattype')=='group':
   stream=generate_req_id('stream')
   content=((body.get('text') or {}).get('content') or '').strip()
   content=re.sub(r'^@[^\s]+\s*','',content).strip()
   await tracked_reply(frame,stream,'收到，正在核对。',False)
   try:
    async with asyncio.timeout(110):
     sender=(body.get('from') or {}).get('userid')
     task_failures.request.set({'uid':'group:'+str(chatid)+':'+str(sender),'mid':body.get('msgid','')})
     control=await conversation_control.handle(workflow,s.db,'group:'+str(chatid)+':'+str(sender),body.get('msgid',''),content)
     if control is not None:
      await tracked_reply(frame,stream,control,True)
      return
     # Group-visible answers use the ordinary member visibility boundary.
     answer=await meeting_semantics.answer(
      workflow,'group:'+str(sender),content,False,lambda:'请管理员私聊查询提醒配置。')
     if not answer:
      answer='请补充会议名称或具体问题。涉及个人事项和台账修改，请私聊我办理。'
    await tracked_reply(frame,stream,answer,True)
   except Exception as error:
    print('群问答失败',body.get('msgid'),type(error).__name__,flush=True)
    task_failures.record(workflow.db,'group:'+str(chatid)+':'+str((body.get('from') or {}).get('userid')),body.get('msgid',''),getattr(error,'node','群请求处理'),str(error),content)
    await tracked_reply(frame,stream,'这次核对未完成，消息已保存，请稍后再试或私聊管理员。',True)
   return
  sender=(body.get('from') or {}).get('userid')
  content=((body.get('text') or {}).get('content') or '').strip()
  rule_submission=content=='登记会议规则' or (
   content.startswith('登记会议规则') and content[len('登记会议规则'):len('登记会议规则')+1] in (' ', '\n', '：', ':'))
  intake_command=meeting_intake.ADMIN_COMMAND.fullmatch(content)
  group_command=group_timer.COMMAND.fullmatch(content)
  admin_private=body.get('chattype')=='single' and sender==ADMIN
  change_match=published_changes.CONFIRM.fullmatch(content) if admin_private else None
  published_confirmation=change_match[1] if change_match else None
  if admin_private and content.strip('。！ ') in {'确认','确认无误','发送会议群','发会议群','将这个信息发送到会议群'}:
   pending=workflow.db.execute("SELECT id FROM published_changes WHERE status='待管理员确认' ORDER BY id LIMIT 2").fetchall()
   if len(pending)==1:
    published_confirmation=str(pending[0][0])
   elif len(pending)>1:
    published_confirmation=''

  task_failures.request.set({'uid':sender,'mid':body.get('msgid','')})
  if body.get('chattype')=='single' and config.get('operations_automation_enabled',False):
   from operations_migration import handle as migration_reply
   async with lock:
    migration_answer=await migration_reply(workflow,sender,body.get('msgid',''),content)
   if migration_answer is not None:
    await tracked_reply(frame,generate_req_id('stream'),migration_answer,True)
    return
  if body.get('chattype')=='single':
   from meeting_pending_router import handle as pending_meeting_reply
   async with user_lock(sender):
    pending_reply=await pending_meeting_reply(workflow,bot,sender,body.get('msgid',''),content)
   if pending_reply is not None:
    await tracked_reply(frame,generate_req_id('stream'),pending_reply,True)
    return
   from meeting_route_scope import local_handoff
   if local_handoff(workflow.db,sender,body.get('msgid','')):
    async with user_lock(sender):
     answer=await agent_gateway.handle(workflow,s.db,sender,body.get('msgid',''),content)
    await tracked_reply(frame,generate_req_id('stream'),answer or '这条会议请求尚未形成可执行操作，原请求已保留；请补充需要调整的内容。',True)
    return
  if body.get('chattype')=='single':
   from meeting_duplicates import handle as duplicate_reply
   try:
    async with user_lock(sender):
     duplicate_answer=await duplicate_reply(workflow,bot,sender,body.get('msgid',''),content)
   except Exception as error:
    task_failures.record(workflow.db,sender,body.get('msgid',''),'同名会议重复核对',str(error),content)
    await tracked_reply(frame,generate_req_id('stream'),'同名会议核对尚未完成，原消息已保留；未合并、删除或修改会议。',True)
    return
   if duplicate_answer is not None:
    if duplicate_answer.get('remaining'):
     reply_prefixes[body.get('msgid','')]=duplicate_answer['reply'];content=duplicate_answer['remaining'];body['text']={'content':content}
    else:
     await tracked_reply(frame,generate_req_id('stream'),duplicate_answer['reply'],True)
     return
  if body.get('chattype')=='single':
   from bu_materials import handle as bu_material_reply
   async with user_lock(sender):
    material_reply=await bu_material_reply(workflow,sender,body.get('msgid',''),content)
   if material_reply is not None:
    await tracked_reply(frame,generate_req_id('stream'),material_reply,True)
    return
  if body.get('chattype')=='single' and sender==ADMIN:
   from schedule_preview_flow import reply as bu_flow_reply
   try:
    async with user_lock(sender):
     bu_answer=await bu_flow_reply(workflow,sender,body.get('msgid',''),content)
   except Exception as error:
    task_failures.record(workflow.db,sender,body.get('msgid',''),'BU排期前核对',str(error),content)
    await tracked_reply(frame,generate_req_id('stream'),'本轮BU信息尚未理解完成，原消息已保留；未将其当作无BU，也未开始排期。',True)
    return
   if bu_answer is not None:
    if bu_answer.get('remaining'):
     reply_prefixes[body.get('msgid','')]=bu_answer['reply'];content=bu_answer['remaining'];body['text']={'content':content}
    else:
     await tracked_reply(frame,generate_req_id('stream'),bu_answer['reply'],True)
     return
  if body.get('chattype')=='single' and config.get('operations_automation_enabled',False):
   async with lock:
    operations_reply=await operations_automation.handle(workflow,bot,sender,body.get('msgid',''),content)
   if operations_reply is not None:
    await tracked_reply(frame,generate_req_id('stream'),operations_reply,True)
    return
  if body.get('chattype')=='single':
   from post_publication import receive_form
   async with user_lock(sender):
    adjustment_reply=await receive_form(workflow,sender,body.get('msgid',''),content)
   if adjustment_reply is not None:
    await tracked_reply(frame,generate_req_id('stream'),adjustment_reply,True)
    return
  if body.get('chattype')=='single' and sender==ADMIN:
   try:
    async with user_lock(sender):
     handoff_reply=await admin_handoff.handle(workflow,s.db,sender,body.get('msgid',''),content)
    if handoff_reply is not None:
     await tracked_reply(frame,generate_req_id('stream'),handoff_reply,True)
     return
   except Exception as error:
    task_failures.record(workflow.db,sender,body.get('msgid',''),getattr(error,'node','管理员接管'),str(error),content)
    await tracked_reply(frame,generate_req_id('stream'),'管理员接管处理未完成，原指示已保留，尚未进入无关业务分支。',True)
    return
  from meeting_pending_router import pending_checks
  if body.get('chattype')=='single':
   try:
    approval_reply=await pending_checks(workflow,bot,sender,body.get('msgid',''),content)
    if approval_reply is not None:
     await tracked_reply(frame,generate_req_id('stream'),approval_reply,True)
     return
   except Exception as error:
    task_failures.record(workflow.db,sender,body.get('msgid',''),'专项核对回复',str(error),content)
    await tracked_reply(frame,generate_req_id('stream'),'专项核对回复处理未完成，原消息已保留；未转为整版审批或会议修改。',True)
    return
  try:
   control_reply=await conversation_control.handle(workflow,s.db,sender,body.get('msgid',''),content)
  except Exception as error:
   task_failures.record(workflow.db,sender,body.get('msgid',''),getattr(error,'node','交流层级判断'),str(error),content)
   await tracked_reply(frame,generate_req_id('stream'),'这次在理解请求阶段未能完成，已记录失败节点；未进入会议修改或查询。你可以追问处理原因。',True)
   return
  if control_reply is not None:
   await tracked_reply(frame,generate_req_id('stream'),control_reply,True)
   return
  bu_context=pending_preview(workflow.db) if admin_private else None
  try:
   semantic_route=await conversation_router.classify(workflow,s.db,sender,content,bu_context)
  except Exception as error:
   print('语义路由未完成',type(error).__name__,flush=True)
   task_failures.record(workflow.db,sender,body.get('msgid',''),getattr(error,'node','业务意图判断'),str(error),content)
   await tracked_reply(frame,generate_req_id('stream'),'本轮请求判断未完成，已记录具体失败；未继续查询或修改会议。',True)
   return
  lead_context=admin_private and (content==lead_review.START or (bool(re.search(r'本版核对|核对稿|核对图|草案|改为线上必选',content)) and workflow.db.execute(
   "SELECT 1 FROM schedule_lead_review WHERE userid=? AND status IN ('待发图','待核对')",(sender,)).fetchone()))
  reschedule=admin_private and any(word in content for word in ('调整到','调整至','改到','改至','移到','调到'))
  latest_schedule=admin_private and '最新' in content and '日程' in content and any(
   word in content for word in ('看','查','发'))
  ignore_bu_pending=bool(bu_context and '待定' in content
                         and any(word in content for word in ('忽略','跳过','不用排'))
                         and not any(word in content for word in ('不要忽略','不能忽略','不要跳过','吗','？','?')))
  admin_schedule_command=(body.get('chattype')=='single' and sender==ADMIN
                          and (COMMAND.fullmatch(content) or RULE_COMMAND.fullmatch(content) or CONFIRM.fullmatch(content) or group_command or rule_submission or intake_command or bu_context or latest_schedule or reschedule or lead_context or published_confirmation is not None))
  form_submission=body.get('chattype')=='single' and meeting_intake.LABEL.match(content)
  meeting_contact=body.get('chattype')=='single' and sender in meeting_collection.PEOPLE.values()
  if (ROOT/'auto-reply.paused').exists() and not (admin_schedule_command or form_submission or meeting_contact):
   if body.get('chattype')=='single':
    await tracked_reply(frame,generate_req_id('stream'),'机器人当前处于暂停处理状态，消息已保存，请联系管理员。',True)
   if chatid:
    s.db.execute('CREATE TABLE IF NOT EXISTS discovered_chats(chatid TEXT PRIMARY KEY)')
    s.db.execute('INSERT OR IGNORE INTO discovered_chats VALUES(?)',(chatid,))
    s.db.commit()
   return
  print('文字分流',body.get('msgid'),'模板',bool(form_submission),'管理员',admin_private,'BU上下文',bool(bu_context),flush=True)
  stream=generate_req_id('stream')
  await tracked_reply(frame,stream,'收到，正在处理。',False)
  try:
   async with user_lock(sender):
    body=frame.get('body',{});uid=body.get('from',{}).get('userid','');text=body.get('text',{}).get('content','');mid=body.get('msgid','')
    if not uid or not mid:raise ValueError('消息缺少用户或消息标识')
    if s.db.execute('SELECT 1 FROM messages WHERE id=?',(mid,)).fetchone():
     await tracked_reply(frame,stream,'该消息已处理，请查询当前进展。',True);return
    try:
     reviewed=await action_review.handle(workflow,uid,mid,content)
     if reviewed is not None:
      from durable_plan import resume
      await resume(workflow,uid)
      await tracked_reply(frame,stream,reviewed,True)
      return
     gateway_reply=await agent_gateway.handle(workflow,s.db,uid,mid,content)
     if gateway_reply is not None:
      await tracked_reply(frame,stream,gateway_reply,True)
      return
     match=CONFIRM.fullmatch(content)
     bu_revision=match.groups() if match else None
     if ignore_bu_pending and admin_schedule_command:
      bu_revision=bu_context
     if re.search(r'语音',content) and re.search(r'识别|听到|收到|听懂',content) and not re.search(r'登记|安排|开会|新增',content):
      await tracked_reply(frame,stream,'可以，我已收到这条消息。语音会通过企微转写为文字，我会提取会议时间、名称、参会人，并请你再次核对名称。请直接告诉我会议需求。',True)
      return
     if content in {'1','在吗','你好'}:
      await tracked_reply(frame,stream,'已收到你的消息，当前可以正常对话。请发送会议或事项需求。',True)
      return
     decision_reply=meeting_collection.bu_decision(workflow.db,uid,ADMIN,content,now())
     collection_reply=meeting_collection.reply(workflow.db,uid,content) if meeting_contact else None
     if decision_reply:
      ledger_answer=decision_reply
     elif published_confirmation is not None:
      from post_publication import legacy_request
      ledger_answer=(await legacy_request(workflow,published_confirmation)
                     if published_confirmation else '目前有多条待确认调整，请回复「确认发布后调整 #编号」。')
     elif lead_context and not (latest_schedule or intake_command or form_submission or rule_submission
                              or group_command or bu_revision or COMMAND.fullmatch(content) or RULE_COMMAND.fullmatch(content)):
      ledger_answer=await asyncio.to_thread(lead_review.handle_in_worker,workflow,uid,mid,content)
     elif reschedule:
      ledger_answer=await asyncio.to_thread(workflow.scheduling.reschedule,content)
     elif latest_schedule:
      record=workflow.db.execute('SELECT week FROM schedule_runs ORDER BY week DESC,rowid DESC LIMIT 1').fetchone()
      ledger_answer=await asyncio.to_thread(workflow.scheduling.run,'查看排期',record[0]) if record else '暂无排期草案。'
     elif collection_reply:
      ledger_answer=collection_reply
     elif intake_command:
      ledger_answer=meeting_intake.manage(workflow.db,uid,*intake_command.groups()) if admin_schedule_command else '请由管理员私聊管理会议提报。'
     elif form_submission:
      ledger_answer=meeting_intake.receive(workflow.db,uid,mid,content)
      submitted=re.search(r'会议提报 #(\d+)',ledger_answer or '')
      from post_publication import stage_submission
      if submitted and (review:=stage_submission(workflow,submitted[1])):
       ledger_answer=review
      if meeting_contact and ledger_answer:
       meeting_collection.submission(workflow.db,uid,ledger_answer)
     elif rule_submission:
      ledger_answer=meeting_semantics.register_rule(
       workflow.db,content.removeprefix('登记会议规则').lstrip(' ：:\n')
      ) if admin_schedule_command else '请由管理员私聊登记会议规则。'
     elif group_command:
      action,send_at=group_command.groups()
      ledger_answer=group_timer.configure(s.db,action or '查看',send_at) if admin_schedule_command else '请由管理员私聊管理会议群任务。'
     elif bu_revision:
      ledger_answer=confirm(workflow.db,*bu_revision,ignore_pending=ignore_bu_pending) if admin_schedule_command else '请由管理员私聊确认 BU 排期。'
      if admin_schedule_command and ledger_answer.startswith('已登记') and meeting_collection.bu_ready(workflow.db,bu_revision[0]):
       with workflow.db:
        workflow.db.execute("UPDATE meeting_collection SET result='BU已确认' WHERE week=? AND topic='BU'", (bu_revision[0],))
       from schedule_preview_flow import after_import
       ledger_answer+='\n'+await after_import(workflow,uid,bu_revision[0])
     elif bu_context and semantic_route=='BU回复' and not (COMMAND.fullmatch(content) or RULE_COMMAND.fullmatch(content)):
      ledger_answer=await bu_followup(workflow,*bu_context,content)
     elif semantic_route=='BU回复' and not bu_context:
      ledger_answer='BU预览当前已不在待确认状态。已录入的版本会继续保留，请查询最新BU录入结果；不会将此回复作为新增会议。'
     elif semantic_route=='不明确':
      ledger_answer='请确认：这是补充刚才的会议、回复BU日程核对，还是新的事项问题？'
     elif semantic_route=='会议补充' and (dialogue_reply:=await meeting_dialogue.handle(workflow,uid,mid,content)) is not None:
      ledger_answer=dialogue_reply
     else:
      ledger_answer=await workflow.handle(uid,text,mid)
     if ledger_answer is None and body.get('chattype')=='single':
      ledger_answer=await meeting_semantics.answer(
       workflow,uid,text,uid==ADMIN,lambda: group_timer.configure(s.db,'查看'))
     if ledger_answer is None and text.strip().startswith(("登记事项","确认登记","取消登记")):
      ledger_answer="新版请用“业务登记”或“运营登记”指定事项台账。"
     if ledger_answer is None and meeting_contact:
      ledger_answer='这个问题我目前无法核实，请联系管理员。'
    except LedgerError as e:
     ledger_answer=str(e)
    except Exception as error:
     print('业务处理失败',mid,type(error).__name__,str(error)[:300],flush=True)
     task_failures.record(workflow.db,uid,mid,getattr(error,'node','业务执行节点'),str(error),content)
     ledger_answer='这次处理未完成，原消息已留存，未确认成功的操作不会报为完成。请稍后重试；已有确认记录会用于避免重复执行。'
    if ledger_answer is not None:
     await tracked_reply(frame,stream,ledger_answer,True)
     return
    tasks=[t for t in s.rows() if t['userid']==uid]
    answer='我可以协助处理会议和中台事项，请补充具体需求。'
    if tasks:
     selected=[t for t in tasks if t['id'] in text]
     task=selected[0] if len(selected)==1 else tasks[0] if len(tasks)==1 else None
     if task is None:answer='请在消息中写明事项编号：'+','.join(t['id'] for t in tasks)
     else:
      if text.startswith('/进度 '):
       s.db.execute('UPDATE tasks SET progress=?,status=? WHERE id=?',(text[4:],'进行中',task['id']));answer='已记录进度。'
      elif text.strip() in ('/完成', '/完成 '+task['id']):
       s.db.execute('UPDATE tasks SET status=? WHERE id=?',('已完成（负责人反馈）',task['id']));answer='已标记完成，停止提醒。'
      else:
       answer='请发送会议相关问题，或用 /进度 内容、/完成 更新当前事项。'
    s.db.execute('INSERT INTO messages VALUES(?,?,?,?)',(mid,uid,'user',text));s.db.execute('INSERT INTO messages VALUES(?,?,?,?)',(mid+':reply',uid,'assistant',answer));s.save()
   await tracked_reply(frame,stream,answer,True)
  except Exception as e:
   print('处理失败类型：',type(e).__name__)
   await tracked_reply(frame,stream,'处理未完成，请稍后重试或联系管理员检查本机配置。',True)
 async def schedule():
  next_reminder_scan=0
  next_operations_scan=0
  next_calendar_scan=0
  while True:
   if os.environ.get('MEETING_ACCEPTANCE_MODE')=='read_only':
    await asyncio.sleep(1)
    continue
   if bot.is_connected:
    if enabled('group_registration'):
     await group_timer.dispatch(s.db,bot,now())
    async with lock:
     from decision_collection import tick as decision_tick
     if enabled('agenda_collection'):
      await decision_tick(workflow,bot,now())
     from bu_latest_policy import tick as latest_bu_tick
     if enabled('external_dependency'):
      latest_bu_tick(workflow,now())
     from late_submission_delivery import tick as late_delivery_tick
     if enabled('late_submission'):
      await late_delivery_tick(workflow,bot)
     from meeting_duplicates import tick as duplicate_tick
     if enabled('duplicate_checks'):
      await duplicate_tick(workflow)
     from review_scope import reconcile as reconcile_reviews
     reconcile_reviews(workflow.db)
     if enabled('approval_jobs'):
      await approval_jobs.tick(workflow,bot,now())
     from durable_plan import resume as resume_plans
     if enabled('task_recovery'):
      await resume_plans(workflow)
     from post_publication import dispatch_notices
     if enabled('post_publication'):
      await dispatch_notices(workflow)
     if enabled('calendar_sync') and asyncio.get_running_loop().time()>=next_calendar_scan:
      next_calendar_scan=asyncio.get_running_loop().time()+60
      from publication_calendar import tick as calendar_tick
      try:await calendar_tick(workflow,bot)
      except Exception as error:print('已发布企业日程同步待核对',type(error).__name__,flush=True)
     if enabled('external_dependency'):
      await weekly_orchestrator.tick(workflow,bot,ADMIN,now())
     if enabled('meeting_collection'):
      await meeting_collection.dispatch(workflow.db,bot,ADMIN,now())
     if config.get('operations_automation_enabled',False):
      try:await operations_automation.tick(workflow,bot,now())
      except Exception as error:print('事项自动任务待核对',type(error).__name__,flush=True)
    if not config.get('operations_automation_enabled',False) and config.get('operations_digest_at') and asyncio.get_running_loop().time()>=next_operations_scan:
     next_operations_scan=asyncio.get_running_loop().time()+300
     await operations_digest.dispatch(s.db,workflow.ledgers['运营'],bot,ADMIN,now(),config['operations_digest_at'])
   if config.get('enable_reminders',False) and bot.is_connected and asyncio.get_running_loop().time()>=next_reminder_scan:
    next_reminder_scan=asyncio.get_running_loop().time()+60
    async with lock:
     for task in s.rows():
      t=now();day=t.date().isoformat()
      if not eligible(task,t):continue
      if s.db.execute('SELECT 1 FROM reminders WHERE task=? AND day=?',(task['id'],day)).fetchone():continue
      s.db.execute('INSERT INTO reminders VALUES(?,?,?)',(task['id'],day,'pending'));s.db.commit()
      try:
       await bot.send_message(task['userid'],{'msgtype':'markdown','markdown':{'content':f"事项 {task['id']}：{task['content']}，截止 {task['due']}。请回复进度；保存请用 /进度 内容。"}})
       s.db.execute('UPDATE reminders SET state=? WHERE task=? AND day=?',('sent',task['id'],day));s.db.commit()
      except Exception:print('提醒发送结果不确定，请人工核对，不自动重发：',task['id'])
   await asyncio.sleep(10)
 if proactive_test_user:
  attempted=False

  @bot.on('authenticated')
  async def send_proactive_test():
   nonlocal attempted
   if attempted:
    return
   attempted=True
   try:
    await bot.send_message(proactive_test_user, {
     'msgtype':'markdown',
     'markdown':{'content':'验收-主动私聊-001：请核对是否收到这条任务提醒。'},
    })
    print('验收-主动私聊-001：发送已获企微确认。',flush=True)
   except Exception as error:
    print('验收-主动私聊-001：发送未确认，未自动重试。',type(error).__name__,flush=True)
 await bot.connect();await schedule()
if __name__=='__main__':
 from preflight import check
 errors=check()
 if errors: raise SystemExit('Configuration check failed:\n'+'\n'.join(errors))
 p=argparse.ArgumentParser();p.add_argument('--export',action='store_true')
 p.add_argument('--proactive-test-user',help='鉴权后向指定企微用户发送一次主动私聊验收消息')
 p.add_argument('--meeting-group', choices=['查看','设置','暂停'])
 p.add_argument('--at', help='北京时间 HH:MM')
 a=p.parse_args()
 if a.meeting_group:
  with sqlite3.connect(ROOT/'tasks.db') as db:
   group_timer.initialize(db)
   print(group_timer.configure(db,a.meeting_group,a.at))
 elif a.export:
  s=Store(ROOT/'tasks.db');s.export();print('已导出 tasks.csv')
 else:
  config=json.loads((ROOT/'config.local.json').read_text(encoding='utf-8-sig'))
  for k in ('bot_id','bot_secret','api_key','base_url','model'):
   if not config.get(k):raise SystemExit('请填写配置：'+k)
  asyncio.run(run(config,a.proactive_test_user))

