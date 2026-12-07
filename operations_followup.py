"""Durable operations-only plans, scoped replies and bounded dependencies."""
import json,re
from pathlib import Path
from datetime import datetime
from message_templates import render as message
from meeting_policy import TZ

ROOT=Path(__file__).resolve().parent

def initialize(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS operations_plans(actor TEXT,mid TEXT,raw TEXT,parsed TEXT,notes TEXT,PRIMARY KEY(actor,mid));
    CREATE TABLE IF NOT EXISTS operations_conversations(actor TEXT,mid TEXT,role TEXT,text TEXT,created TEXT DEFAULT CURRENT_TIMESTAMP,PRIMARY KEY(actor,mid,role));
    CREATE TABLE IF NOT EXISTS operations_action_meta(request TEXT PRIMARY KEY,actor TEXT,mid TEXT,kind TEXT,title TEXT,depends TEXT,condition TEXT);
    CREATE TABLE IF NOT EXISTS operations_reply_decisions(request TEXT PRIMARY KEY,mid TEXT,decision TEXT,summary TEXT);
    CREATE TABLE IF NOT EXISTS operations_reply_receipts(actor TEXT,mid TEXT,parsed TEXT,PRIMARY KEY(actor,mid));
    ''');db.commit()

def remember(db,actor,mid,role,text):
    with db:db.execute('INSERT OR IGNORE INTO operations_conversations(actor,mid,role,text) VALUES(?,?,?,?)',(actor,mid,role,text))

def history(db,actor):
    rows=db.execute("SELECT role,text FROM operations_conversations WHERE actor=? AND created>=datetime('now','-7 days') ORDER BY rowid DESC LIMIT 12",(actor,)).fetchall()
    return [{'角色':r,'内容':t} for r,t in reversed(rows)]

def progress(db,actor,mid):
    rows=db.execute('SELECT m.title,m.kind,r.state FROM operations_action_meta m JOIN operations_requests r ON r.id=m.request WHERE m.actor=? AND m.mid=? ORDER BY m.rowid',(actor,mid)).fetchall()
    labels={'待回复':'sent','已回复':'answered','等待前置核对':'waiting','条件未满足':'condition_failed','发送待核对':'unknown','待发送':'queued','超时停止待负责人指示':'expired','资料已变化待核对':'scope_changed'}
    lines=[message('operations_followup.'+labels.get(state,'unknown'),title=str(title),kind=str(kind)) for title,kind,state in rows]
    note=db.execute('SELECT notes FROM operations_plans WHERE actor=? AND mid=?',(actor,mid)).fetchone()
    if note:lines.extend(json.loads(note[0]))
    return '\n'.join(lines) or None

def prepare(db,actor,mid,text,parsed,items,contacts,admin):
    if db.execute('SELECT 1 FROM operations_plans WHERE actor=? AND mid=?',(actor,mid)).fetchone():return
    notes=[];seen={};prepared=[]
    actions=parsed.get('动作',[])
    if not isinstance(actions,list):actions=[]
    for n,a in enumerate(actions[:24]):
        if not isinstance(a,dict):notes.append(message('operations_followup.invalid'));continue
        kind=a.get('类型');item=items.get(a.get('事项编号'));code=str(a.get('动作编号') or n+1)
        if code in seen or kind not in ('催办','调整','新增','核对') or (kind!='新增' and not item):notes.append(message('operations_followup.invalid'));continue
        summary=a.get('转述');title=str((item or {}).get('事项内容') or a.get('事项名称') or summary or '')
        if not isinstance(summary,str) or not summary.strip() or not title:notes.append(message('operations_followup.invalid'));continue
        owner=(item or {}).get('责任人') or a.get('责任人');recipient=contacts.get(owner)
        if item and a.get('责任人') not in (None,'',owner):notes.append(message('operations_followup.owner_conflict',title=title));continue
        if not recipient:notes.append(message('operations_automation.handle_08',p0=str(owner or '责任人')));continue
        dependencies=a.get('依赖动作',[]);condition=a.get('触发条件') or ''
        if not isinstance(dependencies,list) or any(str(d) not in seen for d in dependencies) or (dependencies and condition not in ('同意','已更新')):
            notes.append(message('operations_followup.invalid_dependency',title=title));continue
        # A conditional modification cannot become an immediate action merely
        # because a semantic candidate forgot to encode the dependency.
        conditional=bool(re.search(r'只有|如果|回复.{0,10}(?:可行|同意).{0,10}(?:后|再)',text))
        span=a.get('原文片段') or summary
        if kind in ('调整','新增') and not dependencies and conditional and (re.search(r'只有|如果|回复.{0,10}(?:后|再)',span) or any(p[1]=='核对' and p[2]==a.get('事项编号') for p in prepared)):
            notes.append(message('operations_followup.invalid_dependency',title=title));continue
        key=f'{mid}:{n}';seen[code]=key;identifier=a.get('事项编号') if item else '新增-'+key
        requester='管理员' if actor==admin else '审批人乙'
        if kind=='核对':question=message('operations_followup.check_question',requester=requester,summary=summary)
        else:question=message('operations_automation.handle_11',requester=requester,p0=message('operations_automation.handle_09') if kind=='催办' else message('operations_automation.handle_10',p0=kind),p1=summary)
        question+='\n'+message('operations_followup.scope',title=title,item_id=str(identifier),owner=str(owner),deadline=str((item or {}).get('截止日期') or message('common.pending')))
        prepared.append((key,kind,identifier,recipient,question,title,[seen[str(d)] for d in dependencies],condition))
    if len(actions)>24:notes.append(message('operations_followup.too_many'))
    if parsed.get('待澄清'):notes.append(message('operations_followup.clarify',detail=str(parsed['待澄清'])))
    with db:
        db.execute('INSERT INTO operations_plans VALUES(?,?,?,?,?)',(actor,mid,text,json.dumps({**parsed,'_snapshot':items},ensure_ascii=False),json.dumps(notes,ensure_ascii=False)))
        for key,kind,identifier,recipient,question,title,dependencies,condition in prepared:
            db.execute('INSERT OR IGNORE INTO operations_requests(id,requester,recipient,item,question,state,answer) VALUES(?,?,?,?,?,?,?)',(key,actor,recipient,identifier,question,'等待前置核对' if dependencies else '待发送',''))
            db.execute('INSERT OR IGNORE INTO operations_action_meta VALUES(?,?,?,?,?,?,?)',(key,actor,mid,kind,title,json.dumps(dependencies),condition))

async def execute_ready(workflow,bot,deliver,*,actor=None,mid=None):
    db=workflow.db
    sql="SELECT r.id,r.recipient,r.question,r.state,m.depends,m.condition,r.item,m.actor,m.mid FROM operations_requests r JOIN operations_action_meta m ON m.request=r.id WHERE r.state IN ('待发送','等待前置核对')"
    args=[]
    if actor is not None:sql+=' AND m.actor=? AND m.mid=?';args=[actor,mid]
    rows=db.execute(sql+' ORDER BY m.rowid',args).fetchall()
    for key,recipient,question,state,raw,condition,item,plan_actor,plan_mid in rows:
        dependencies=json.loads(raw)
        if dependencies:
            parents=[db.execute('SELECT state FROM operations_requests WHERE id=?',(d,)).fetchone() for d in dependencies]
            if any(p and p[0] in ('超时停止待负责人指示','条件未满足') for p in parents):
                with db:db.execute("UPDATE operations_requests SET state='条件未满足' WHERE id=?",(key,))
                continue
            decisions=[db.execute('SELECT decision FROM operations_reply_decisions WHERE request=?',(d,)).fetchone() for d in dependencies]
            if any(d and d[0] in ('拒绝','原因') for d in decisions):
                with db:db.execute("UPDATE operations_requests SET state='条件未满足' WHERE id=?",(key,))
                continue
            if not all(d and d[0]==condition for d in decisions):continue
            saved=db.execute('SELECT parsed FROM operations_plans WHERE actor=? AND mid=?',(plan_actor,plan_mid)).fetchone()
            original=json.loads(saved[0]).get('_snapshot',{}).get(item) if saved else None
            current=db.execute('SELECT payload FROM operations_items WHERE id=?',(item,)).fetchone()
            if original is not None and (not current or any(json.loads(current[0]).get(k)!=original.get(k) for k in ('事项内容','责任人','截止日期'))):
                with db:db.execute("UPDATE operations_requests SET state='资料已变化待核对' WHERE id=?",(key,))
                continue
        # Claim before external effects. A crash/unknown result is never
        # automatically treated as an unsent request on reconnect.
        with db:claimed=db.execute("UPDATE operations_requests SET state='发送待核对' WHERE id=? AND state IN ('待发送','等待前置核对')",(key,)).rowcount
        if not claimed:continue
        try:await deliver(db,bot,'request:'+key,recipient,question)
        except Exception:continue
        with db:
            db.execute("UPDATE operations_requests SET state='待回复' WHERE id=?",(key,))
            db.execute('INSERT OR IGNORE INTO operations_request_timers VALUES(?,?,?)',(key,datetime.now(TZ).isoformat(),1))

async def reply(workflow,bot,sender,mid,text,pending,deliver,admin):
    db=workflow.db;saved=db.execute('SELECT parsed FROM operations_reply_receipts WHERE actor=? AND mid=?',(sender,mid)).fetchone()
    contexts=[{'核对编号':r[0],'事项编号':r[1],'问题':r[2]} for r in pending]
    result=json.loads(saved[0]) if saved else await workflow.extract((ROOT/'templates/operations-replies.txt').read_text('utf-8'),text,{'待回复':contexts},max_tokens=8192)
    entries=result.get('回复')
    if not isinstance(entries,list):
        # Accept legacy single-item candidates only when the target is unique.
        matches=[r for r in pending if r[1]==result.get('事项编号')]
        entries=[{'核对编号':matches[0][0],**result}] if len(matches)==1 and result.get('类型')!='其他' else []
    available={r[0]:r for r in pending};accepted=[]
    from approval_guard import constrain
    for candidate in entries:
        key=str(candidate.get('核对编号') or '');kind=candidate.get('类型')
        if key not in available or kind not in ('已更新','原因','同意','拒绝'):continue
        span=candidate.get('原文片段') or text
        if span not in text:continue
        if kind=='同意' and (constrain(span,'通过')[0]!='通过' or re.search(r'但是|不过|但需|但要|前提',span)):continue
        if kind=='已更新' and re.search(r'未更新|没(?:有)?更新|尚未|将(?:会)?更新|稍后|待会|准备更新|计划更新|尽快更新',span):continue
        if key in [a[0] for a in accepted]:continue
        accepted.append((key,kind,str(candidate.get('转述') or text),available[key]))
    if not accepted:
        if not entries and ('回复' in result or result.get('类型')=='其他'):return None
        return message('operations_automation.handle_01')
    with db:
        db.execute('INSERT OR IGNORE INTO operations_reply_receipts VALUES(?,?,?)',(sender,mid,json.dumps({'回复':entries,'原文':text},ensure_ascii=False)))
        for key,kind,summary,row in accepted:
            db.execute("UPDATE operations_requests SET state='已回复',answer=? WHERE id=? AND recipient=?",(text,key,sender))
            db.execute('INSERT OR REPLACE INTO operations_reply_decisions VALUES(?,?,?,?)',(key,mid,kind,summary))
    answers=[]
    for key,kind,summary,row in accepted:
        description=message('operations_automation.handle_03') if kind=='已更新' else message('operations_followup.reply_summary',kind=kind,summary=summary)
        task=db.execute('SELECT kind FROM operations_action_meta WHERE request=?',(key,)).fetchone()
        body=message('operations_followup.feedback',item_id=str(row[1]),kind=task[0] if task else '核对',summary=description)
        try:
            await deliver(db,bot,'answer:'+mid+':'+key,row[3],body)
            answers.append(message('operations_automation.handle_06',requester='管理员' if row[3]==admin else '审批人乙'))
        except Exception:answers.append(message('operations_followup.feedback_unknown'))
    await execute_ready(workflow,bot,deliver)
    return '\n'.join(dict.fromkeys(answers))

async def handle(workflow,bot,sender,mid,text,*,admin,leader,deliver,report_query=None):
    db=workflow.db;initialize(db)
    pending=db.execute("SELECT id,item,question,requester FROM operations_requests WHERE recipient=? AND state='待回复' ORDER BY rowid",(sender,)).fetchall()
    saved_reply=db.execute('SELECT parsed FROM operations_reply_receipts WHERE actor=? AND mid=?',(sender,mid)).fetchone()
    if pending or saved_reply:
        if saved_reply:
            saved_content=json.loads(saved_reply[0])
            if saved_content.get('原文',text)!=text:return message('operations_followup.message_conflict')
            keys=[str(a.get('核对编号')) for a in saved_content.get('回复',[])]
            pending += [r for r in db.execute('SELECT id,item,question,requester FROM operations_requests WHERE recipient=?',(sender,)) if r[0] in keys and r not in pending]
        answer=await reply(workflow,bot,sender,mid,text,pending,deliver,admin)
        if answer is not None:return answer
    if sender not in (leader,admin):return None
    prior=history(db,sender)
    saved=db.execute('SELECT parsed FROM operations_plans WHERE actor=? AND mid=?',(sender,mid)).fetchone()
    if saved and db.execute('SELECT raw FROM operations_plans WHERE actor=? AND mid=?',(sender,mid)).fetchone()[0]!=text:return message('operations_followup.message_conflict')
    if not saved and not prior and not any(word in text for word in ('催办','事项','进展','新增','调整','中台','运营','台账','周报')):return None
    items={k:json.loads(raw) for k,raw in db.execute('SELECT id,payload FROM operations_items')}
    if saved:result=json.loads(saved[0])
    else:
        result=await workflow.extract((ROOT/'templates/operations-intents.txt').read_text('utf-8'),text,{'事项':items,'操作者身份':'管理员' if sender==admin else '中台负责人','最近事项对话':prior},max_tokens=8192)
        if result.get('相关') is False:return None
        remember(db,sender,mid,'用户',text)
    requested=result.get('查看进展') is True
    if requested and sender!=admin and not result.get('动作'):return None
    query_text=None
    if requested and sender==admin and report_query:
        span=result.get('查询原文') or text
        veto=r'(?:不要|不用|暂不|先别)[^，,；;。]{0,8}(?:查看|查询|获取|刷新|看)|(?:假如|如果)[^，,；;。]{0,8}(?:查看|查询|要看|获取|刷新)'
        if span in text and not re.search(veto,span):query_text=await report_query(result.get('统计周') or '本周')
    if not saved:
        # A refresh may have changed source details; validate instruction
        # targets against the refreshed database before preparing tasks.
        items={k:json.loads(raw) for k,raw in db.execute('SELECT id,payload FROM operations_items')}
        from special_inquiries import contacts
        prepare(db,sender,mid,text,result,items,contacts(db),admin)
    await execute_ready(workflow,bot,deliver,actor=sender,mid=mid)
    answer=progress(db,sender,mid)
    if query_text:return query_text+('\n\n'+answer if answer else '')
    if not answer and result.get('相关') is True:answer=message('operations_followup.background_saved')
    if answer:remember(db,sender,mid,'机器人',answer)
    return answer
