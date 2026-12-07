"""One administrator request, one refreshed report, one tracked chat reply."""
from datetime import datetime,timedelta,date
from meeting_policy import TZ
from message_templates import render as message

def today():return datetime.now(TZ).date()

def initialize(db):
    db.execute('CREATE TABLE IF NOT EXISTS operations_manual_reports(actor TEXT,mid TEXT,request TEXT,week TEXT,state TEXT,content TEXT,PRIMARY KEY(actor,mid))');db.commit()

def report_week(period,current):
    monday=current-timedelta(days=current.weekday())
    if not period or period=='本周':return monday
    if period=='上周':return monday-timedelta(days=7)
    value=date.fromisoformat(str(period))
    if value.weekday()!=0 or value>current:raise ValueError('invalid report week')
    return value

async def generate(workflow,actor,mid,text,period,*,admin):
    if actor!=admin:return None
    db=workflow.db;initialize(db)
    old=db.execute('SELECT request,state,content FROM operations_manual_reports WHERE actor=? AND mid=?',(actor,mid)).fetchone()
    if old:
        if old[0]!=text:return message('operations_followup.message_conflict')
        if old[1]=='已回复':return message('operations_query.already_replied')
        if old[1] in ('已生成','失败待核对'):return old[2]
        return message('operations_query.pending')
    current=today()
    try:week=report_week(period,current)
    except (TypeError,ValueError):return message('operations_query.invalid_week')
    with db:db.execute('INSERT INTO operations_manual_reports VALUES(?,?,?,?,?,?)',(actor,mid,text,week.isoformat(),'获取中',''))
    import operations_automation as ops
    stage=message('operations_query.refresh_stage')
    try:
        await ops.synchronize(workflow,current)
        stage=message('operations_query.render_stage')
        body=ops.digest(db,current,report_week=week)
    except Exception:
        body=message('operations_query.failed',stage=stage)
        with db:db.execute("UPDATE operations_manual_reports SET state='失败待核对',content=? WHERE actor=? AND mid=?",(body,actor,mid))
        return body
    with db:db.execute("UPDATE operations_manual_reports SET state='已生成',content=? WHERE actor=? AND mid=?",(body,actor,mid))
    return body

def record_delivery(db,actor,mid,content):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='operations_manual_reports'").fetchone():return False
    row=db.execute('SELECT state,content FROM operations_manual_reports WHERE actor=? AND mid=?',(actor,mid)).fetchone()
    if not row or row[0]!='已生成' or not row[1] or row[1] not in content:return False
    from operations_followup import remember
    with db:db.execute("UPDATE operations_manual_reports SET state='已回复' WHERE actor=? AND mid=?",(actor,mid))
    remember(db,actor,'manual-report:'+mid,'机器人',content)
    return True
