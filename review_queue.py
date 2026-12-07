from runtime_settings import section
"""Prepare department/organization review, requiring verified recipient bindings."""
from message_templates import render as _message
import json
from scheduling_graph import ADMIN

def progress(db,week,revision):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_review_queue'").fetchone():return None
    rows=dict(db.execute('SELECT role,state FROM schedule_review_queue WHERE week=? AND revision=?',(week,revision)))
    names=dict(db.execute('SELECT role,name FROM review_recipients WHERE verified=1'))
    lead=rows.get('部门领导');org=rows.get('组织负责人')
    options=db.execute('SELECT attach_map FROM review_send_options WHERE week=? AND revision=?',(week,revision)).fetchone() if db.execute("SELECT 1 FROM sqlite_master WHERE name='review_send_options'").fetchone() else None
    if options and options[0] and lead in ('已送达待审核','待补充审核意见'):
        recipient=db.execute("SELECT recipient FROM schedule_review_queue WHERE week=? AND revision=? AND role='部门领导'",(week,revision)).fetchone()
        parts=dict(db.execute('SELECT part,state FROM review_delivery_parts WHERE week=? AND revision=? AND recipient=?',(week,revision,recipient[0]))) if db.execute("SELECT 1 FROM sqlite_master WHERE name='review_delivery_parts'").fetchone() else {}
        if parts.get('图片')!='已发送':
            return '已有本版送审任务，不会新建或重发正文。文字接口已有成功回执；日程地图尚无成功发送记录，完整图文送审未完成。'
    if any(s=='发送结果待核对' for s in rows.values()):return '已有本版送审任务，发送情况尚未核实；不会新建任务或重复发送，请先核对原发送回执。'
    if org=='已通过':return '本次会议审核已通过，不重复发起同版送审。'
    if org in ('已送达待审核','待补充审核意见','要求修改','未通过'):
        return '已提交'+names.get('组织负责人','组织负责人')+'审核，不重复发送。'
    if lead=='已通过':return '部门领导已通过；后续审核尚未完成，保留原送审任务，不重新创建。'
    if lead in ('已送达待审核','待补充审核意见','要求修改','未通过'):
        return '已有本版送审任务，发送接口已返回成功，当前等待'+names.get('部门领导','部门领导')+'审核；不会新建任务或重复发送正文。'
    return None

def prepare(db,uid,week):
    if uid!=ADMIN:return '送审需要最高管理员核对。'
    from final_amendments import current
    if current(db,week):return '当前为终审回改版本，保留原审批；管理员确认新版后仅重送组织负责人，不重送部门领导。'
    db.executescript("""CREATE TABLE IF NOT EXISTS review_recipients(role TEXT PRIMARY KEY,userid TEXT,name TEXT,verified INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS schedule_review_queue(week TEXT,revision TEXT,role TEXT,recipient TEXT,state TEXT,PRIMARY KEY(week,revision,role));""")
    for item in section('approval')['stages']:
        if item.get('user_id') and item.get('name'):
            db.execute('INSERT OR REPLACE INTO review_recipients VALUES(?,?,?,1)',(item['key'],item['user_id'],item['name']))
    db.commit()
    row=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
    if not row:return '没有排布版本。'
    already=progress(db,week,row[0])
    if already:return already
    from review_scope import retire
    retire(db,week,row[0])
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_admin_confirmations'").fetchone():return '当前排布尚未获得最高管理员确认。'
    if not db.execute('SELECT 1 FROM schedule_admin_confirmations WHERE week=? AND revision=?',(week,row[0])).fetchone():return '当前排布版本尚未获得最高管理员确认，未送审。'
    missing=[]
    with db:
        for role in ('部门领导','组织负责人'):
            recipient=db.execute('SELECT userid FROM review_recipients WHERE role=? AND verified=1',(role,)).fetchone()
            if not recipient:missing.append(role)
            initial=('等待部门领导通过' if role=='组织负责人' else '待确认发送') if recipient else '待核实接收人'
            db.execute('INSERT OR IGNORE INTO schedule_review_queue VALUES(?,?,?,?,?)',(week,row[0],role,recipient[0] if recipient else None,initial))
    return '送审队列已准备，版本'+row[0]+('；尚缺已验证接收人：'+'、'.join(missing)+'。不会猜测或发送给不确定账号。' if missing else '；请核对接收人与内容后确认发送。')


def send(workflow,uid,week,revision,defaults=None):
    if uid!=ADMIN:return _message('review_queue.send_01')
    db=workflow.db
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='review_message_drafts'").fetchone():
        draft_state=db.execute('SELECT state FROM review_message_drafts WHERE week=? AND revision=?',(week,revision)).fetchone()
        if draft_state and draft_state[0]=='管理员取消':return _message('review_queue.send_02')
    from approval_jobs import initialize as approval_schema,default_result,track
    approval_schema(db)
    if defaults:
        policies=defaults if '决定' not in defaults else {'部门领导':defaults,'组织负责人':defaults}
        with db:
            for role,value in policies.items():
                if role in ('部门领导','组织负责人'):db.execute('INSERT OR REPLACE INTO review_default_policies VALUES(?,?,?,?)',(week,revision,role,json.dumps(default_result(value),ensure_ascii=False)))
    from final_amendments import current
    # Final amendments reuse the verified department decision and send only organization review.
    if not db.execute('SELECT 1 FROM schedule_admin_confirmations WHERE week=? AND revision=?',(week,revision)).fetchone():return _message('review_queue.send_03')
    latest=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
    if not latest or latest[0]!=revision:return _message('review_queue.send_04')
    from review_scope import retire
    retire(db,week,revision)
    rows=db.execute("SELECT role,recipient,state FROM schedule_review_queue WHERE week=? AND revision=? ORDER BY CASE role WHEN '部门领导' THEN 0 ELSE 1 END",(week,revision)).fetchall()
    if len(rows)!=2 or any(not recipient for _,recipient,_ in rows):return _message('review_queue.send_05')
    from agent_gateway import read_meetings
    facts=read_meetings(db,uid,week)
    lines=[_message('review_queue.send_06', p0=f'{week}', p1=f'{revision}')]
    for meeting in facts['会议']:
        lines.append('\n'+'\n'.join(str(k)+'：'+(str(v) if v else '待确认') for k,v in meeting.items()))
    content=_message('review_queue.send_07', p0='\n'.join(lines))
    draft=None
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='review_message_drafts'").fetchone():
        draft=db.execute('SELECT content FROM review_message_drafts WHERE week=? AND revision=?',(week,revision)).fetchone()
        if draft:content=draft[0]

    db.execute('CREATE TABLE IF NOT EXISTS schedule_review_requests(week TEXT,revision TEXT,recipient TEXT,content TEXT,PRIMARY KEY(week,revision,recipient))');db.commit()
    result=[]
    for role,recipient,state in rows:
        if role=='组织负责人':
            lead=db.execute("SELECT state FROM schedule_review_queue WHERE week=? AND revision=? AND role='部门领导'",(week,revision)).fetchone()
            if not lead or lead[0]!='已通过':
                result.append(_message('review_queue.send_08'));continue
        from review_attachments import resume_allowed
        if state not in ('待确认发送','等待部门领导通过') and not (state=='发送结果待核对' and resume_allowed(db,week,revision,recipient)):result.append(_message('review_queue.send_09', p0=role));continue
        policy=db.execute('SELECT result FROM review_default_policies WHERE week=? AND revision=? AND role=?',(week,revision,role)).fetchone()
        policy=json.loads(policy[0]) if policy else {'决定':'待定','说明':_message('review_queue.send_10'),'未指定默认':True}
        name=db.execute('SELECT name FROM review_recipients WHERE role=?',(role,)).fetchone()
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='notification_exclusions'").fetchone():
            if db.execute('SELECT 1 FROM notification_exclusions WHERE userid=? OR name=?',(recipient,name[0] if name else '')).fetchone():
                result.append(_message('review_queue.send_11', p0=role));continue
        verified=db.execute('SELECT 1 FROM review_recipients WHERE role=? AND userid=? AND verified=1',(role,recipient)).fetchone()
        if not verified:result.append(_message('review_queue.send_12', p0=role));continue
        with db:
            db.execute('INSERT OR REPLACE INTO schedule_review_requests VALUES(?,?,?,?)',(week,revision,recipient,content))
            db.execute("UPDATE schedule_review_queue SET state='发送结果待核对' WHERE week=? AND revision=? AND role=?",(week,revision,role))
        try:
            outgoing=_message('review_queue.send_13', p0=content, p1=policy['说明'])
            if draft:outgoing=content
            from review_attachments import deliver
            response=deliver(workflow,week,revision,recipient,outgoing)
        except Exception as error:
            result.append(_message('review_queue.send_14', p0=role, p1=type(error).__name__));continue
        if response.get('success') is True:
            with db:db.execute("UPDATE schedule_review_queue SET state='已送达待审核' WHERE week=? AND revision=? AND role=?",(week,revision,role))
            track(db,'formal-'+week+'-'+revision+'-'+role,recipient,name[0] if name else role,content,policy,{'kind':'formal_review','week':week,'revision':revision,'role':role},sent=True)
            result.append(_message('review_queue.send_15', p0=role))
        else:result.append(role+'发送结果待核对')
    return '\n'.join(result)
