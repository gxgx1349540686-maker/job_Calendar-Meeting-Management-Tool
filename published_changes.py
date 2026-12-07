import json,re
from datetime import date,timedelta
from scheduling_graph import clock,minute
from meeting_group_timer import MEETING_GROUP

CONFIRM=re.compile(r'确认发布后调整\s*#?(\d+)')

def initialize(db):
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS published_versions(week TEXT PRIMARY KEY, revision TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS published_changes(id INTEGER PRIMARY KEY,week TEXT,revision TEXT,meeting TEXT,day TEXT,start TEXT,end TEXT,status TEXT)')

def stage(db,key):
    record=db.execute("SELECT fields,status FROM meeting_submissions WHERE id=? AND kind='会议提报'",(key,)).fetchone()
    if not record or record[1] not in ('待核对','待管理员核对'):
        return None
    f=json.loads(record[0])
    raw=f['预期开会时间']
    match=re.search(r'(\d{4})[-_/年](\d{1,2})[-_/月](\d{1,2}).*?(\d{1,2})[:：](\d{2})',raw)
    duration=re.fullmatch(r'\s*(\d+)\s*分钟\s*',f.get('预计时长',''))
    if not match or not duration:
        return None
    try:
        y,m,d,h,n=map(int,match.groups())
        day=date(y,m,d)
        start=minute(f'{h+12 if h<12 and "下午" in raw else h:02d}:{n:02d}')
        end=start+int(duration[1])
        if not start<end<1440:
            return None
    except ValueError:
        return None
    week=(day-timedelta(days=day.weekday())).isoformat()
    version=db.execute('SELECT revision FROM published_versions WHERE week=?',(week,)).fetchone()
    if not version:
        return None
    rev=version[0]
    state=load(db,week,rev)
    rows=[r for r in state['rows'] if r['title']==f['会议名称']]
    if len(rows)!=1:
        return None
    row=rows[0]
    if (row['date'],row['start'],row['end'])==(day.isoformat(),clock(start),clock(end)):
        return None
    with db:
        db.execute("INSERT INTO published_changes VALUES(?,?,?,?,?,?,?,'待管理员确认')",(key,week,rev,row['id'],day.isoformat(),clock(start),clock(end)))
        db.execute("UPDATE meeting_submissions SET status='发布后调整待管理员确认' WHERE id=?",(key,))
    return f'管理员，您好！请核对发布后调整 #{key}：{row["title"]}由 {row["date"]} {row["start"]}–{row["end"]} 拟改为 {day} {clock(start)}–{clock(end)}。无误请回复「确认发布后调整 #{key}」，机器人确认后发群。'

def load(db,week,rev):
    return json.loads(db.execute('SELECT payload FROM schedule_runs WHERE week=? AND revision=?',(week,rev)).fetchone()[0])

async def publish(workflow,bot,key):
    db=workflow.db
    record=db.execute("SELECT week,revision,meeting,day,start,end FROM published_changes WHERE id=? AND status='待管理员确认'",(key,)).fetchone()
    if not record:
        return '没有可确认的调整，或该调整已处理。'
    week,rev,mid,day,start,end=record
    if db.execute('SELECT revision FROM published_versions WHERE week=?',(week,)).fetchone()!=(rev,):
        return '已发布版本已变化，请先重新核对。'
    state=load(db,week,rev)
    row=next(r for r in state['rows'] if r['id']==mid)
    blocks=state['blocks']+[(r['date'],r['title'],r['start'],r['end']) for r in state['rows'] if r['id']!=mid]
    conflicts=[t for d,t,a,b in blocks if d==day and a<end and start<b]
    if conflicts:
        return '新时段有冲突：'+'、'.join(conflicts)
    old=f'{row["date"]} {row["start"]}–{row["end"]}'
    with db:
        db.execute("UPDATE published_changes SET status='发送结果待核对' WHERE id=?",(key,))
    text=f'本周示例城市会议调整如下，请查收。\n\n**{row["title"]}**\n原时间：{old}\n调整后：{day} {start}–{end}\n参会安排及必选参会人员沿用原通知。'
    try:
        await bot.send_message(MEETING_GROUP,{'msgtype':'markdown','markdown':{'content':text}})
    except Exception:
        return '企微未确认发送结果。请先核对群记录，避免重复通知。'
    with db:
        payload=json.loads(db.execute('SELECT payload FROM meetings WHERE id=?',(mid,)).fetchone()[0])
        payload.update({'固定时间':f'{day} {start}','管理员已确认时间':f'{day} {start}','时长分钟':minute(end)-minute(start),'允许与BU并行':False})
        db.execute('UPDATE meetings SET payload=? WHERE id=?',(json.dumps(payload,ensure_ascii=False),mid))
        row.update(date=day,start=start,end=end,time_confirmed=True)
        state['meetings']=workflow.scheduling.load(db,{'week':week})['meetings']
        state['issues']=[i for i in state['issues'] if not i.startswith('BU 并行：')]
        new=workflow.scheduling.persist(db,state)['revision']
        db.execute('UPDATE published_versions SET revision=? WHERE week=?',(new,week))
        db.execute("UPDATE published_changes SET status='已通知' WHERE id=?",(key,))
        db.execute("UPDATE meeting_submissions SET status='发布后调整已通知' WHERE id=?",(key,))
    return f'调整 #{key} 已写入日程，企微确认群通知已发送。'

