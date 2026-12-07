from runtime_settings import section
"""Fifteen-minute, three-attempt approvals with administrator-chosen defaults."""
from message_templates import render as _message
import json
from datetime import datetime,timedelta,timezone
from scheduling_graph import ADMIN
TZ=timezone(timedelta(hours=8))
def now():return datetime.now(TZ)
def initialize(db):
    db.executescript('''CREATE TABLE IF NOT EXISTS approval_jobs(
      id INTEGER PRIMARY KEY,source TEXT,recipient TEXT,name TEXT,question TEXT,
      default_result TEXT,reference TEXT,attempts INTEGER DEFAULT 0,next_at TEXT,
      state TEXT DEFAULT '待发送',UNIQUE(source,recipient));
    CREATE TABLE IF NOT EXISTS approval_job_replies(mid TEXT,job INTEGER,raw TEXT,result TEXT,PRIMARY KEY(mid,job));
    CREATE TABLE IF NOT EXISTS review_default_policies(week TEXT,revision TEXT,role TEXT,result TEXT,PRIMARY KEY(week,revision,role));''')
    db.execute('CREATE TABLE IF NOT EXISTS approval_job_reply_receipts(mid TEXT PRIMARY KEY,userid TEXT,reply TEXT)');db.commit()

def default_result(value):
    if value is None:return {'决定':'待定','说明':_message('approval_jobs.default_result_01'),'未指定默认':True}
    if not isinstance(value,dict) or not isinstance(value.get('决定'),str) or not value.get('说明'):raise ValueError(_message('approval_jobs.default_result_02'))
    if value['决定'] not in ('通过','拒绝','待定','保留原安排','指定处理'):raise ValueError('不支持的默认决定')
    return value

def track(db,source,recipient,name,question,default,reference,*,sent=False,current=None):
    initialize(db);default=default_result(default) if default is not None else {'决定':'待定','说明':_message('approval_jobs.default_result_01'),'未指定默认':True};t=current or now()
    with db:db.execute('INSERT OR IGNORE INTO approval_jobs(source,recipient,name,question,default_result,reference,attempts,next_at,state) VALUES(?,?,?,?,?,?,?,?,?)',(source,recipient,name,question,json.dumps(default,ensure_ascii=False),json.dumps(reference,ensure_ascii=False),1 if sent else 0,(t+timedelta(minutes=section('inquiries')['interval_minutes']) if sent else t).isoformat(),'待回复' if sent else '待发送'))
    return db.execute('SELECT id FROM approval_jobs WHERE source=? AND recipient=?',(source,recipient)).fetchone()[0]

def finish(db,source):
    initialize(db)
    with db:db.execute("UPDATE approval_jobs SET state='已回复' WHERE source=? AND state IN ('待回复','待发送')",(source,))

def manage(db,uid,number,operation):
    if uid!=ADMIN:return '仅管理员可操作委托核对任务。'
    initialize(db);row=db.execute('SELECT state,attempts FROM approval_jobs WHERE id=?',(number,)).fetchone()
    if not row:return '未找到对应委托核对。'
    if operation=='恢复' and row[0]!='暂停':return '只有已暂停的核对可恢复；失败或未知回执需先核查，不重复发送。'
    if row[0] not in ('待回复','待发送','暂停'):return '该核对当前为'+row[0]+'，未改变或重复发送。'
    state={'暂停':'暂停','取消':'取消','恢复':'待回复' if row[1] else '待发送'}.get(operation)
    if not state:return '不支持的任务操作。'
    with db:db.execute('UPDATE approval_jobs SET state=?,next_at=? WHERE id=?',(state,(now()+timedelta(minutes=section('inquiries')['interval_minutes'])).isoformat(),number))
    return '委托核对已'+operation+'；其他任务不受影响。'

def question_text(n,name,question,default,attempt):
    return _message('approval_jobs.question_text_01', p0=f'{name}', p1=f'{n}', p2=f'{attempt}', p3=f'{question}', p4=f"{default['说明']}")

async def apply(workflow,bot,job,decision,detail,origin,mid):
    db=workflow.db;n,source,recipient,name,question,raw_default,raw_ref=job[:7];ref=json.loads(raw_ref)
    if ref.get('kind')=='decision_collection':
        from decision_collection import materialize,revise
        if decision=='通过' and origin=='联系人本人回复':ref={**ref,'explicit_open':True,'collection_actor':recipient,'source_mid':mid}
        if decision=='修改':result=await revise(workflow,job,detail)
        else:result=materialize(db,ref) if decision in ('通过','指定处理') else _message('approval_jobs.apply_01')
    elif ref.get('kind')=='formal_review':
        import review_feedback
        result=await review_feedback.handle(workflow,bot,recipient,mid,_message('approval_jobs.apply_02', p0=detail) if origin=='管理员指定超时默认' else detail,ADMIN,parsed={'是审核回复':True,'周次':ref['week'],'版本':ref['revision'],'意见':decision if decision in ('通过','修改','拒绝','待定') else '待定','说明':origin+'：'+detail},trusted_default=origin=='管理员指定超时默认')
    elif ref.get('kind')=='special':
        state='已按管理员默认处理' if origin=='管理员指定超时默认' else '已回复'
        with db:db.execute('UPDATE special_inquiries SET state=? WHERE id=?',(state,ref['inquiry']))
        result=_message('approval_jobs.apply_03', p0=decision, p1=detail)
    else:
        result=_message('approval_jobs.apply_04', p0=decision, p1=detail)
        if ref.get('purpose')=='decision_topic_check':
            from decision_collection import check_topic_reply
            result=check_topic_reply(db,ref,decision,detail)
        if ref.get('purpose')=='preview_admin_review':
            if decision=='通过':
                db.execute('CREATE TABLE IF NOT EXISTS schedule_admin_confirmations(week TEXT,revision TEXT,userid TEXT,source TEXT,PRIMARY KEY(week,revision))')
                with db:db.execute('INSERT OR IGNORE INTO schedule_admin_confirmations VALUES(?,?,?,?)',(ref['week'],ref['revision'],ADMIN,mid))
                result=_message('approval_jobs.apply_05')
            elif decision=='修改':
                from preview_revision import prepare
                result=await prepare(workflow,recipient,mid,detail,ref)
            else:result=_message('approval_jobs.apply_06', p0=detail)
        if ref.get('purpose')=='meeting_collection':
            from collection_defaults import record
            result+='\n'+await record(workflow,{**ref,'actual_question':question,'collection_actor':recipient,'collection_job':n},decision,detail,mid)
            with db:db.execute('UPDATE meeting_collection SET result=? WHERE week=? AND topic=?',(origin+'：'+decision+'；'+detail,ref['week'],ref['topic']))
        if decision=='通过' and ref.get('on_approve_action'):
            from task_runtime import run_action
            result+=_message('approval_jobs.apply_07', p0=await run_action(workflow, ADMIN, ref['on_approve_action'], True))
    await bot.send_message(ADMIN,{'msgtype':'markdown','markdown':{'content':_message('approval_jobs.apply_08', p0=f'{n}', p1=f'{name}', p2=f'{question}', p3=f'{origin}', p4=f'{result}')}})
    return result

async def tick(workflow,bot,current=None):
    db=workflow.db;initialize(db);t=current or now()
    rows=db.execute("SELECT * FROM approval_jobs WHERE state IN ('待发送','待回复') AND next_at<=? ORDER BY next_at LIMIT 10",(t.isoformat(),)).fetchall()
    for row in rows:
        n,source,recipient,name,question,raw_default,raw_ref,attempts,next_at,state=row;default=json.loads(raw_default);ref=json.loads(raw_ref)
        if ref.get('purpose')=='meeting_collection':
            from inquiry_drafts import authorized,hold_unapproved
            if not authorized(db,ref,question):
                await hold_unapproved(workflow,bot,row)
                continue
        if ref.get('kind')=='special':
            inquiry=db.execute('SELECT state FROM special_inquiries WHERE id=?',(ref['inquiry'],)).fetchone()
            if not inquiry or inquiry[0]!='待回复':
                with db:db.execute("UPDATE approval_jobs SET state='原核对已停止' WHERE id=?",(n,))
                continue
        if ref.get('week') and ref.get('revision'):
            from special_inquiries import valid_anchor
            if not valid_anchor(db,ref['week'],ref['revision']):
                with db:db.execute("UPDATE approval_jobs SET state='版本已变化，待管理员' WHERE id=?",(n,))
                await bot.send_message(ADMIN,{'msgtype':'markdown','markdown':{'content':_message('approval_jobs.tick_01', p0=f'{n}')}});continue
        if attempts>=3 and default.get('未指定默认'):
            with db:
                claimed=db.execute("UPDATE approval_jobs SET state='超时停止' WHERE id=? AND state='待回复'",(n,)).rowcount
            if not claimed:continue
            if recipient!=ADMIN and not ref.get('escalated_from'):
                track(db,'escalate-'+str(n),ADMIN,'管理员',_message('approval_jobs.tick_02', p0=question),None,{'kind':'custom','escalated_from':n,'original_reference':ref},current=t)
            continue
        if attempts>=3:
            with db:
                claimed=db.execute("UPDATE approval_jobs SET state='默认处理中' WHERE id=? AND state='待回复'",(n,)).rowcount
            if not claimed:continue
            try:
                await apply(workflow,bot,row,default['决定'],default['说明'],'管理员指定超时默认','default-'+str(n))
                with db:db.execute("UPDATE approval_jobs SET state='已按默认处理' WHERE id=?",(n,))
            except Exception as error:
                with db:db.execute("UPDATE approval_jobs SET state='处理失败，待管理员' WHERE id=?",(n,))
                await bot.send_message(ADMIN,{'msgtype':'markdown','markdown':{'content':_message('approval_jobs.tick_03', p0=f'{n}', p1=f'{type(error).__name__}')}})
            continue
        with db:
            claimed=db.execute("UPDATE approval_jobs SET state='发送结果待核对' WHERE id=? AND state IN ('待发送','待回复') AND attempts=?",(n,attempts)).rowcount
        if not claimed:continue
        outgoing=question if ref.get('purpose')=='meeting_collection' else question_text(n,name,question,default,attempts+1)
        payload={'chat_id':recipient,'msg_type':'markdown','markdown':{'content':outgoing}}
        try:
            import asyncio
            if ref.get('kind')=='formal_review':
                from review_scope import current
                if not current(db,ref['week'],ref['revision']):
                    with db:db.execute("UPDATE approval_jobs SET state='旧版已停止' WHERE id=?",(n,))
                    continue
                from review_attachments import deliver
                response=deliver(workflow,ref['week'],ref['revision'],recipient,payload['markdown']['content'],attempt=attempts+1)
            else:
                response=await asyncio.to_thread(workflow.ledgers['运营'].cli,['message','aibot','send','--json',json.dumps(payload,ensure_ascii=False)])
            if response.get('success') is not True:raise RuntimeError('未获发送成功回执')
            with db:db.execute("UPDATE approval_jobs SET attempts=?,next_at=?,state='待回复' WHERE id=? AND state='发送结果待核对'",(attempts+1,(t+timedelta(minutes=section('inquiries')['interval_minutes'])).isoformat(),n))
        except Exception as error:
            with db:db.execute("UPDATE approval_jobs SET state='联系失败，待管理员' WHERE id=?",(n,))
            await bot.send_message(ADMIN,{'msgtype':'markdown','markdown':{'content':_message('approval_jobs.tick_04', p0=f'{n}', p1=f'{str(error)}')}})

async def handle(workflow,bot,uid,mid,text):
    db=workflow.db;initialize(db)
    old=db.execute('SELECT reply FROM approval_job_reply_receipts WHERE mid=? AND userid=?',(mid,uid)).fetchone()
    if old:return old[0]
    if db.execute('SELECT 1 FROM approval_job_replies WHERE mid=?',(mid,)).fetchone():return '这条核对回复已登记，未重复执行；请以原处理回执为准。'
    jobs=db.execute("SELECT * FROM approval_jobs WHERE recipient=? AND state IN ('待发送','待回复','待补充')",(uid,)).fetchall()
    jobs=[row for row in jobs if json.loads(row[6]).get('kind') in ('custom','decision_collection')]
    from inquiry_drafts import authorized
    jobs=[row for row in jobs if json.loads(row[6]).get('purpose')!='meeting_collection' or authorized(db,json.loads(row[6]),row[4])]
    if not jobs:return None
    if len(jobs)>1 and text.strip().strip('。！! ') in ('可以','同意','通过','确认','好的'):
        return '当前有多项核对待回复，请说明所确认的事项；未批量通过。'
    result=await workflow.extract('理解本轮是否回复列出的具体审批/核对。返回 {"回复":[{"编号":1,"决定":"通过|修改|拒绝|待定","说明":""}]}。支持自然语言、部分确认、多个任务。只是收悉不当通过；提了新问题不要误认全部审批。',text,{'待回复':[{'编号':r[0],'问题':r[4]} for r in jobs]})
    replies=[]
    named={r[3] for r in jobs if r[3] and r[3] in text}
    for item in result.get('回复',[]):
        row=next((r for r in jobs if r[0]==item.get('编号')),None)
        if not row or item.get('决定') not in ('通过','修改','拒绝','待定'):continue
        from approval_guard import constrain
        decision,guard_reason=constrain(text,item['决定'],row[0])
        if json.loads(row[6]).get('kind')=='decision_collection' and decision in ('通过','修改'):
            import re
            if re.search(r'调整|修改|改为|改成',text):decision='修改'
        if json.loads(row[6]).get('purpose') in ('preview_admin_review','meeting_collection') and decision=='通过':
            import re
            if re.search(r'调整|修改|改为|改成|但是|但请',text):decision='修改'
        item=dict(item,决定=decision)
        if guard_reason:item['说明']=str(item.get('说明') or '')+'；'+guard_reason+'；原文：'+text
        with db:
            inserted=db.execute('INSERT OR IGNORE INTO approval_job_replies VALUES(?,?,?,?)',(mid,row[0],text,json.dumps(item,ensure_ascii=False))).rowcount
            if inserted:db.execute("UPDATE approval_jobs SET state=? WHERE id=?",('待补充' if decision=='待定' else '已回复',row[0]))
        if inserted:
            origin='联系人本人回复'
            full_text=json.loads(row[6]).get('kind')=='decision_collection' or json.loads(row[6]).get('purpose') in ('preview_admin_review','meeting_collection')
            replies.append(await apply(workflow,bot,row,item['决定'],text if full_text else item.get('说明') or text,origin,mid))
    answer='\n'.join(replies) if replies else None
    if answer:
        with db:db.execute('INSERT OR IGNORE INTO approval_job_reply_receipts VALUES(?,?,?)',(mid,uid,answer))
    return answer
