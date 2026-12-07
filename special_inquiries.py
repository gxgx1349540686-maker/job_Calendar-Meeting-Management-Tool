"""Administrator-delegated questions, separate from formal schedule approvals."""
from message_templates import render as _message
import json
from scheduling_graph import ADMIN
from business_identity import KNOWN_NAMES
from conflict_policy import policy

def initialize(db):
    db.executescript('''CREATE TABLE IF NOT EXISTS special_inquiries(
      id INTEGER PRIMARY KEY,source TEXT,week TEXT,revision TEXT,meeting TEXT,
      recipient TEXT,name TEXT,purpose TEXT,question TEXT,state TEXT,
      UNIQUE(source,recipient,purpose));
    CREATE TABLE IF NOT EXISTS special_inquiry_answers(
      mid TEXT,inquiry INTEGER,raw TEXT,summary TEXT,PRIMARY KEY(mid,inquiry));
    CREATE TABLE IF NOT EXISTS special_inquiry_delivery_errors(
      id INTEGER PRIMARY KEY,inquiry INTEGER,code TEXT,detail TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS special_inquiry_requirements(inquiry INTEGER PRIMARY KEY,fields TEXT);''')
    db.execute('CREATE TABLE IF NOT EXISTS special_inquiry_request_runs(source TEXT PRIMARY KEY,expected INTEGER,mode TEXT,result TEXT)');db.commit()
    db.execute('CREATE TABLE IF NOT EXISTS special_inquiry_answer_actors(mid TEXT,inquiry INTEGER,actual_sender TEXT,simulated_speaker TEXT,logical_recipient TEXT,mode TEXT,PRIMARY KEY(mid,inquiry))');db.commit()

def schedule_anchor(db,week):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_runs'").fetchone():return None
    return db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()

def valid_anchor(db,week,revision):
    if str(revision).startswith('duplicate:'):
        from meeting_duplicates import valid
        return valid(db,revision)
    if str(revision).startswith('intake:'):
        from intake_revision import anchor_valid
        return anchor_valid(db,week,revision)
    if revision=='collection:'+week:return True
    if str(revision).startswith('input:'):
        from agent_state import input_version
        return revision=='input:'+input_version(db,week)
    row=schedule_anchor(db,week)
    return bool(row and row[0]==revision)

def contacts(db):
    result={name:uid for uid,name in KNOWN_NAMES.items()}
    for table,sql in [('verified_contacts','SELECT name,userid FROM verified_contacts'),('review_recipients','SELECT name,userid FROM review_recipients WHERE verified=1')]:
        if db.execute('SELECT 1 FROM sqlite_master WHERE name=?',(table,)).fetchone():
            for name,uid in db.execute(sql):result[name]=uid
    result['管理员']=ADMIN  # Role alias cannot be overridden by an arbitrary contact name.
    return result

def send(workflow,uid,source,week,revision,meeting,name,purpose,question,*,explicit=False,required_fields=None,default=None,followup=None):
    if uid!=ADMIN:return '专项核对只能由最高管理员发起。'
    if not explicit:return '尚未取得管理员发送核对请求的明确指示，未发送。'
    from approval_jobs import default_result
    try:default=default_result(default)
    except ValueError as error:return str(error)+'；当前未发送。'
    db=workflow.db;initialize(db)
    recipient=contacts(db).get(name)
    if not recipient:
        from admin_handoff import register
        register(db,'专项核对','unverified-'+source+'-'+name+'-'+purpose,{'来源动作':source,'周次':week,'版本':revision,'会议编号':meeting,'联系人':name,'核对事项':purpose,'原问题':question,'阻塞原因':'尚未核实联系人账号','需确认参数':required_fields or []})
        return name+'：尚未核实企业微信账号，未发送；管理员可补充已验证账号，也可代确认或提交材料接管此任务。'
    latest=schedule_anchor(db,week)
    if not valid_anchor(db,week,revision):return '会议资料版本已变化，未发送旧版专项核对。'
    old=db.execute('SELECT id,state FROM special_inquiries WHERE source=? AND recipient=? AND purpose=?',(source,recipient,purpose)).fetchone()
    if old:return f'{name}：专项核对{old[0]}，{old[1]}，未重复发送。'
    with db:
        n=db.execute('INSERT INTO special_inquiries(source,week,revision,meeting,recipient,name,purpose,question,state) VALUES(?,?,?,?,?,?,?,?,?)',(source,week,revision,meeting,recipient,name,purpose,question,'发送结果待核对')).lastrowid
        if required_fields:db.execute('INSERT OR REPLACE INTO special_inquiry_requirements VALUES(?,?)',(n,json.dumps(required_fields,ensure_ascii=False)))
        db.execute('CREATE TABLE IF NOT EXISTS special_inquiry_defaults(inquiry INTEGER PRIMARY KEY,result TEXT)')
        db.execute('INSERT OR REPLACE INTO special_inquiry_defaults VALUES(?,?)',(n,json.dumps(default,ensure_ascii=False)))
    if followup:
        from inquiry_followup import attach
        attach(db,n,followup)
    return deliver(workflow,n)

def deliver(workflow,n):
    db=workflow.db
    recipient,name,week,revision,question=db.execute('SELECT recipient,name,week,revision,question FROM special_inquiries WHERE id=?',(n,)).fetchone()
    latest=schedule_anchor(db,week)
    if not valid_anchor(db,week,revision):
        with db:db.execute("UPDATE special_inquiries SET state='排布已变化，待重新核对' WHERE id=?",(n,))
        return _message('special_inquiries.deliver_01', p0=f'{name}', p1=f'{n}')
    with db:db.execute("UPDATE special_inquiries SET state='发送结果待核对' WHERE id=?",(n,))
    body=_message('special_inquiries.deliver_02', p0=f'{name}', p1=f'{week}', p2=f'{n}', p3=f'{question}')
    default=db.execute('SELECT result FROM special_inquiry_defaults WHERE inquiry=?',(n,)).fetchone() if db.execute("SELECT 1 FROM sqlite_master WHERE name='special_inquiry_defaults'").fetchone() else None
    if default:body+=_message('special_inquiries.deliver_03', p0=json.loads(default[0])['说明'])
    try:response=workflow.ledgers['运营'].cli(['message','aibot','send','--json',json.dumps({'chat_id':recipient,'msg_type':'markdown','markdown':{'content':body}},ensure_ascii=False)])
    except Exception as error:
        code=getattr(error,'code',None)
        state='待建立会话' if str(code)=='853008' else ('发送失败' if code else '发送结果待核对')
        with db:
            db.execute('INSERT INTO special_inquiry_delivery_errors(inquiry,code,detail) VALUES(?,?,?)',(n,str(code or ''),str(error)))
            db.execute('UPDATE special_inquiries SET state=? WHERE id=?',(state,n))
        from admin_handoff import sync_blocked
        sync_blocked(db)
        if state=='待建立会话':return _message('special_inquiries.deliver_04', p0=f'{name}', p1=f'{n}', p2=f'{name}')
        return _message('special_inquiries.deliver_05', p0=f'{name}', p1=f'{n}', p2='发送失败' if code else '发送未获确认', p3=str(error))
    if response.get('success') is True:
        with db:db.execute("UPDATE special_inquiries SET state='待回复' WHERE id=?",(n,))
        if default:
            from approval_jobs import track
            track(db,'special-'+str(n),recipient,name,question,json.loads(default[0]),{'kind':'special','inquiry':n,'week':week,'revision':revision},sent=True)
        return _message('special_inquiries.deliver_06', p0=f'{name}', p1=f'{n}')
    return _message('special_inquiries.deliver_07', p0=f'{name}', p1=f'{n}')

async def request(workflow,uid,mid,week,text,hint=None):
    if uid!=ADMIN:return '专项核对只能由最高管理员发起。'
    db=workflow.db;initialize(db)
    cached=db.execute('SELECT result FROM special_inquiry_request_runs WHERE source=?',(mid,)).fetchone()
    if cached and cached[0]:return cached[0]
    row=schedule_anchor(db,week)
    if not row:
        from agent_state import input_version
        row=('input:'+input_version(db,week),) if db.execute('SELECT 1 FROM meetings WHERE week=?',(week,)).fetchone() else ('collection:'+week,)
    from intake_inquiry import context,send_intake
    result=await workflow.extract(policy()+'\n整理管理员明确要求代发的专项核对，返回 {"请求":[{"会议编号":"","会议名称":"","接收人姓名":"","核对事项":"","问题":"","需确认参数":[],"会前征询":false,"同意后改期":false,"目标日期":"YYYY-MM-DD"}],"待澄清":""}。会议可能仍在草稿或待核对提报阶段，按上下文会议名称定位即可，不要求用户提供内部编号。询问日期可行性不必先取得具体时段；参数缺失仅阻止后续改期，不阻止先发核对。需保存明确的同意后改期要求；不因未排期当作不存在。询问本周是否需要开会属于会前征询；最多4项。未指定接收人或问题不发送，负责人不自动等同提报人。',text,{'目标周':week,'会议':context(db,week),'本轮动作定位':hint or {},'已验证联系人':list(contacts(db))})
    raw_requests=result.get('请求',[])
    if not isinstance(raw_requests,list) or len(raw_requests)>4 or any(not isinstance(x,dict) for x in raw_requests):return '专项核对请求结构或数量无效，本次未发送。'
    if not raw_requests and hint and hint.get('会议名称') and hint.get('接收人') and any(w in str(result.get('待澄清') or '') for w in ('编号','未找到','未排期')):
        raw_requests=[{'会议名称':hint['会议名称'],'接收人姓名':hint['接收人'],'核对事项':'管理员明确指定的专项核对','问题':text}]
    intake_answers=[]
    requests=[]
    for item in raw_requests:
        answer=send_intake(workflow,uid,mid,week,text,item,hint or {})
        if answer is not None:
            intake_answers.append(answer);continue
        key=item.get('会议编号')
        if not key and item.get('会前征询') is True:item['会议编号']='collection:'+week
        elif not db.execute('SELECT 1 FROM meetings WHERE id=? AND week=?',(key,week)).fetchone():continue
        if not all(isinstance(item.get(k),str) and item[k].strip() for k in ('接收人姓名','核对事项','问题')):continue
        requests.append(item)
    if not requests:
        answer='\n'.join(intake_answers) if intake_answers else result.get('待澄清') or '尚未形成明确的接收人与核对问题，本次未发送。'
        with db:db.execute('INSERT OR IGNORE INTO special_inquiry_request_runs VALUES(?,?,?,?)',(mid,len(raw_requests),'intake',answer))
        return answer
    from action_review import initialize as actions,offer
    actions(db)
    originals={x['会议编号']:db.execute('SELECT payload FROM meetings WHERE id=? AND week=?',(x['会议编号'],week)).fetchone()[0] for x in requests if not x['会议编号'].startswith('collection:')}
    n=offer(db,uid,'发起专项核对',{'周一日期':week,'排布版本':row[0],'核对请求':requests,'会议原文':originals},row[0])
    from task_runtime import run_action
    return '\n'.join(intake_answers+[await run_action(workflow,uid,n,True)])

async def handle(workflow,bot,uid,mid,text):
    db=workflow.db;initialize(db)
    if db.execute('SELECT 1 FROM special_inquiry_answers WHERE mid=?',(mid,)).fetchone():return _message('special_inquiries.handle_01')
    resumed=None
    waiting=db.execute("SELECT id FROM special_inquiries WHERE recipient=? AND state='待建立会话' ORDER BY id LIMIT 4",(uid,)).fetchall()
    if waiting:
        # An inbound member message satisfies the documented 853008 precondition.
        # Resume only explicitly selected inquiries; no timer or retry loop.
        results=[]
        for n, in waiting:
            source=db.execute('SELECT source FROM special_inquiries WHERE id=?',(n,)).fetchone()[0]
            if source.startswith('action-'):
                action=source.removeprefix('action-')
                approved=db.execute('SELECT state FROM action_reviews WHERE id=? AND userid=?',(action,ADMIN)).fetchone()
                if not approved or approved[0] not in ('待建立会话','已执行','发送未确认','发送失败'):continue
            results.append(deliver(workflow,n))
            if source.startswith('action-'):
                states=[r[0] for r in db.execute('SELECT state FROM special_inquiries WHERE source=?',(source,))]
                state='已执行' if all(x in ('待回复','已回复') for x in states) else '发送未确认'
                with db:db.execute('UPDATE action_reviews SET state=?,result=? WHERE id=?',(state,'\n'.join(results),action))
        if not results:return None
        await bot.send_message(ADMIN,{'msgtype':'markdown','markdown':{'content':_message('special_inquiries.handle_02', p0='\n'.join(results))}})
        resumed=_message('special_inquiries.handle_03', p0='\n'.join(results))
    rows=db.execute("SELECT id,week,revision,name,purpose,question FROM special_inquiries WHERE recipient=? AND purpose!='同名会议重复核对' AND state IN ('待回复','已回复') ORDER BY id DESC LIMIT 8",(uid,)).fetchall()
    if not rows:return resumed
    cached=db.execute('SELECT 1 FROM special_inquiry_answers WHERE mid=?',(mid,)).fetchone()
    if cached:return _message('special_inquiries.handle_01')
    result=await workflow.extract(policy()+'\n判断本轮是否回复专项核对。返回 {"回复":[{"编号":1,"摘要":"","同意":false,"变更":{}}]}。结合问题逐项关联；同意仅用于对该问题无条件认可，否定、如果、收悉和未决问题不得为true。变更仅提取本轮明确日期时间等参数，时间归一为YYYY-MM-DD HH:MM，不补造未知值。不将咨询、代询他人、确认会议修改等新任务误当核对回复；保留条件及未知部分。',text,{'待核对事项':[{'编号':r[0],'周次':r[1],'问题':r[5],'事项':r[4]} for r in rows]})
    out=[];continuations=[];available={r[0]:r for r in rows}
    for item in result.get('回复',[])[:8]:
        n=item.get('编号');summary=item.get('摘要')
        if n not in available or not isinstance(summary,str) or not summary.strip():continue
        with db:
            db.execute('INSERT OR IGNORE INTO special_inquiry_answers VALUES(?,?,?,?)',(mid,n,text,summary))
            db.execute("UPDATE special_inquiries SET state='已回复' WHERE id=?",(n,))
            recipient=db.execute('SELECT recipient FROM special_inquiries WHERE id=?',(n,)).fetchone()[0]
            db.execute('INSERT OR IGNORE INTO special_inquiry_answer_actors VALUES(?,?,?,?,?,?)',(mid,n,uid,uid,recipient,'实际联系人回复'))
        from approval_jobs import finish
        finish(db,'special-'+str(n))
        row=available[n]
        current=schedule_anchor(db,row[1])
        stale=_message('special_inquiries.handle_04') if not valid_anchor(db,row[1],row[2]) else ''
        source=db.execute('SELECT source FROM special_inquiries WHERE id=?',(n,)).fetchone()[0]
        peers=db.execute('SELECT name,purpose,state FROM special_inquiries WHERE source=? ORDER BY id',(source,)).fetchall()
        progress='；'.join(name+'（'+purpose+'）：'+state for name,purpose,state in peers)
        from inquiry_followup import after_reply
        continuation=after_reply(workflow,n,mid,text,item)
        if continuation:
            continuations.append(continuation)
            speaker=row[3]
            out.append(_message('special_inquiries.handle_05', p0=f'{n}', p1=f'{speaker}', p2=f'{text}', p3=continuation))
            continue
        speaker=row[3]
        out.append(_message('special_inquiries.handle_06', p0=f'{n}', p1=f'{speaker}', p2=f'{row[5]}', p3=f'{text}', p4=f'{summary}', p5=f'{progress}', p6=f'{stale}'))
    if not out:return resumed
    await bot.send_message(ADMIN,{'msgtype':'markdown','markdown':{'content':'\n\n'.join(out)}})
    from agent_state import pending
    pending(db,ADMIN,'专项核对',str(mid),'\n\n'.join(out))
    return _message('special_inquiries.handle_07', p0='\n'.join(continuations)) if continuations else _message('special_inquiries.handle_08')
