"""Capture version-bound review feedback without publishing automatically."""
import json
async def handle(workflow,bot,uid,mid,text,admin,*,parsed=None,trusted_default=False):
    db=workflow.db
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_review_queue'").fetchone():return None
    from review_scope import tasks
    rows=[r[:3] for r in tasks(db,uid)]
    if not rows:
        if parsed and db.execute('SELECT 1 FROM schedule_review_queue WHERE week=? AND revision=? AND recipient=?',(parsed.get('周次'),parsed.get('版本'),uid)).fetchone():return '会议版本已更新，本次未记为新版审核通过。'
        return None
    context={'待审核':rows,'交互背景':'机器人已向该用户发送这些版本的会议日程，并请其核对本版、提出修改意见。当前是在接收审核反馈。'}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_review_requests'").fetchone():
        context['实际送审内容']=[{'周次':r[0],'版本':r[1],'内容':r[2]} for r in db.execute('SELECT week,revision,content FROM schedule_review_requests WHERE recipient=?',(uid,)) if any(r[:2]==x[:2] for x in rows)]
    result=parsed if parsed is not None else await workflow.extract('判断用户是否回复已送达的会议审核。返回 {"是审核回复":false,"周次":"","版本":"","意见":"通过|修改|拒绝|待定","说明":""}。'
        '接收过送审的人即使已经通过，后续明确取消、删除或调整会议仍是修改意见，应转管理员而非权限拒绝。结合送审交互背景理解自然语言，不要求固定口令。当只有一个当前待审核版本时，用户针对送审回复“确认”“可以”“没问题”等肯定语，表示审核通过，不因没有写“通过”而记为待定。'
        '必须识别否定、条件和范围：“不确认”“暂不确认”“确认收到但还没看”不表示通过；针对本版日程提出改时间、地点、参会人等调整属于审核回复，意见为修改，即使同时说确认，也不能标成普通新增需求或通过。带待核实条件时意见待定。与送审无关的普通咨询或新增任务不是审核回复。多版本无法唯一关联时请求澄清，不猜测。',text,context)
    if result.get('是审核回复') is not True:return None
    week=result.get('周次');revision=result.get('版本');match=[r for r in rows if r[:2]==(week,revision)]
    if len(match)!=1:return '请说明要核对的会议周次或版本，当前未记录审核通过。'
    latest=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
    if not latest or latest[0]!=revision:return '会议版本已更新，本次未记为新版审核通过。'
    decision=result.get('意见');states={'通过':'已通过','修改':'要求修改','拒绝':'未通过','待定':'待补充审核意见'}
    if not trusted_default:
        from approval_guard import constrain
        decision,guard_reason=constrain(text,decision)
        if guard_reason:result=dict(result,说明=str(result.get('说明',''))+'；'+guard_reason+'；原文：'+text)
    if decision not in states:return '请说明审核意见，本次未记为通过。'
    previous=db.execute('SELECT state FROM schedule_review_queue WHERE week=? AND revision=? AND recipient=?',(week,revision,uid)).fetchone()
    if decision=='通过' and previous and previous[0]=='已通过':return '你对这版会议的审核已记录，无需重复确认；如有新的修改意见，可以直接说明。'
    if match[0][2]=='组织负责人':
        lead=db.execute("SELECT state FROM schedule_review_queue WHERE week=? AND revision=? AND role='部门领导'",(week,revision)).fetchone()
        if not lead or lead[0]!='已通过':return '本版需先由部门领导审核通过，再提交组织负责人审核；当前未记录组织负责人审批通过。'
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS schedule_reviewer_feedback(mid TEXT PRIMARY KEY,week TEXT,revision TEXT,userid TEXT,decision TEXT,detail TEXT)')
        inserted=db.execute('INSERT OR IGNORE INTO schedule_reviewer_feedback VALUES(?,?,?,?,?,?)',(mid,week,revision,uid,decision,str(result.get('说明','')))).rowcount
        if not inserted:return '这条审核意见已记录，未重复处理。'
        db.execute('UPDATE schedule_review_queue SET state=? WHERE week=? AND revision=? AND recipient=?',(states[decision],week,revision,uid))
    from approval_jobs import finish
    finish(db,'formal-'+week+'-'+revision+'-'+match[0][2])
    progress=''
    if decision=='修改':
        from review_changes import propose
        try:progress=await propose(workflow,admin,mid,week,revision,text,requester=uid,role=match[0][2])
        except Exception as error:progress='修改意见已保存，但管理员修改方案生成未完成：'+type(error).__name__+'。需继续处理，会议未修改。'
    if match[0][2]=='部门领导' and decision=='通过':
        from review_queue import send
        progress=send(workflow,admin,week,revision)
    if match[0][2]=='组织负责人' and decision=='通过':
        from final_amendments import current,publish
        if current(db,week):progress=publish(workflow,admin,week)
        else:
            from publication_bundle import release
            try:progress=release(workflow,admin,week)
            except Exception as error:
                db.execute('CREATE TABLE IF NOT EXISTS publication_blockers(week TEXT,revision TEXT,reason TEXT,PRIMARY KEY(week,revision))')
                with db:db.execute('INSERT OR REPLACE INTO publication_blockers VALUES(?,?,?)',(week,revision,str(error)))
                blocked=db.execute('SELECT payload FROM schedule_runs WHERE week=? AND revision=?',(week,revision)).fetchone()
                problems=json.loads(blocked[0]).get('issues',[]) if blocked else []
                progress='审核通过，但尚未发布。'+('排期仍有待管理员处理的问题：'+'；'.join(problems) if problems else '原因：'+str(error))+'。未将其标为发布成功。'
    db.execute('CREATE TABLE IF NOT EXISTS review_feedback_deliveries(mid TEXT PRIMARY KEY,state TEXT,receipt TEXT)');db.commit()
    old=db.execute('SELECT state FROM review_feedback_deliveries WHERE mid=?',(mid,)).fetchone()
    sent=bool(old and old[0]=='已确认发送')
    name=db.execute('SELECT name FROM review_recipients WHERE userid=?',(uid,)).fetchone() if db.execute("SELECT 1 FROM sqlite_master WHERE name='review_recipients'").fetchone() else None
    notice=f"收到{name[0] if name else match[0][2]}对{week}当周会议的意见：{text}。\n"+progress
    if decision=='修改':notice+='\n请管理员确认是否采纳或调整。确认前会议保持不变。'
    if not old:
        with db:db.execute('INSERT INTO review_feedback_deliveries VALUES(?,?,?)',(mid,'发送未获确认',''))
        try:
            receipt=await bot.send_message(admin,{'msgtype':'markdown','markdown':{'content':notice}})
            body=receipt.get('body',{}) if isinstance(receipt,dict) else {}
            sent=isinstance(receipt,dict) and receipt.get('success') is not False and body.get('success') is not False and receipt.get('errcode',body.get('errcode',0)) in (0,None)
            if sent:
                with db:db.execute('UPDATE review_feedback_deliveries SET state=?,receipt=? WHERE mid=?',('已确认发送',json.dumps(receipt,ensure_ascii=False),mid))
        except Exception:sent=False
    if decision=='修改':
        return '你的修改意见已发送给管理员核对，管理员确认前会议不变。' if sent else '你的修改意见已保存，但尚未确认送达管理员；当前会议未修改，发送情况需继续核对。'
    return '已记录你的审核意见。'+progress+('；已通知管理员。' if sent else '；尚未确认通知管理员。')
