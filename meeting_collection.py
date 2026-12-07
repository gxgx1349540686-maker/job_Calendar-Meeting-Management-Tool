from runtime_settings import section
from runtime_settings import topic
import json
import re
from datetime import datetime, time, timedelta


from organization import settings
PEOPLE = settings().get('inquiry_recipients', {})


GREETINGS = {
    topic('hr'): '负责人丙（综合支持部负责人），您好！',
    topic('decision'): '负责人乙（门店运营部运营管理），您好！',
    topic('operations'): '审批人乙（门店运营部负责人），您好！',
}

def extra_rules():
    from agent_capabilities import rules
    return [r for r in rules()['collection'].get('extra_inquiries',[]) if isinstance(r,dict) and isinstance(r.get('topic'),str) and isinstance(r.get('name'),str) and r.get('send_authorized') is True]

def recipients(db):
    result=dict(PEOPLE)
    from special_inquiries import contacts
    known=contacts(db)
    for rule in extra_rules():
        # Additional inquiry recipients require one verified contact; never guess IDs.
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='verified_contacts'").fetchone():
            matches={r[0] for r in db.execute('SELECT userid FROM verified_contacts WHERE name=?',(rule['name'],))}
            if len(matches)==1 and known.get(rule['name']) in matches:result[rule['topic']]=next(iter(matches))
    return result


def inquiry(topic, week, final):
    from collection_defaults import question
    return question(topic,week)


def initialize(db):
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS meeting_collection(
            week TEXT, topic TEXT, userid TEXT, attempts INTEGER DEFAULT 0,
            next_at TEXT, result TEXT, PRIMARY KEY(week,topic))""")


def reply(db, uid, content):
    if content not in {'需要开会', '本周不开会'}:
        return None
    with db:
        row = db.execute("""SELECT week,topic FROM meeting_collection
            WHERE userid=? AND topic!='BU' AND result IS NULL
            ORDER BY week DESC LIMIT 1""", (uid,)).fetchone()
        if not row:
            return None
        result = '需要开会' if content == '需要开会' else '明确不开'
        db.execute('UPDATE meeting_collection SET result=? WHERE week=? AND topic=?',
                   (result, *row))
    return ('已记录需要开会。请发送会议名称、负责人、必选参会人、预期开会时间和预计时长。'
            if result == '需要开会' else '已记录本周不开会。')


def submission(db, uid, answer):
    if '已收录，待核对' not in answer or not answer.startswith('会议提报 #'):
        return
    match = re.match(r'会议提报 #(\d+)', answer)
    if not match:
        return
    with db:
        row = db.execute('SELECT fields FROM meeting_submissions WHERE id=? AND sender=?',
                         (match[1], uid)).fetchone()
        if not row:
            return
        title = json.loads(row[0]).get('会议名称', '')
        topic = next((name for name, person in recipients(db).items() if person == uid), '')
        if not topic or (topic not in title and not (topic == topic('operations') and '中台会' in title)):
            return
        db.execute("""UPDATE meeting_collection SET result=?
            WHERE userid=? AND topic=? AND attempts>0
            AND (result IS NULL OR result='需要开会')
            AND week=(SELECT MAX(week) FROM meeting_collection)""", (answer, uid, topic))


async def dispatch(db, bot, admin, current):
    today = current.date()
    cfg=section('collection_schedule')
    if today.weekday() not in cfg['weekdays']:
        return
    monday = today + timedelta(days=7-today.weekday())
    week = monday.isoformat()
    cutoff_day = monday - timedelta(days=cfg['days_before_target'])
    cutoff = datetime.combine(cutoff_day, time(cfg['hour'],cfg['minute']), current.tzinfo)
    if current < cutoff:
        return
    interval = timedelta(minutes=cfg['interval_minutes'])
    limit = cfg['attempts']  # Initial inquiry plus two follow-ups.
    with db:
        db.executemany("""INSERT OR IGNORE INTO meeting_collection(week,topic,userid,next_at)
            VALUES(?,?,?,?)""", [(week, topic, uid, cutoff.isoformat()) for topic,uid in recipients(db).items()])
        pending = db.execute("""SELECT 1 FROM meeting_collection WHERE week=? AND topic!='BU'
            AND (result IS NULL OR result='需要开会')""", (week,)).fetchone()
        if section('external_dependency')['enabled'] and current.weekday()==section('external_dependency')['weekday'] and current.hour>=section('external_dependency')['hour']:
            db.execute("""INSERT OR IGNORE INTO meeting_collection(week,topic,userid,next_at)
                VALUES(?,'BU',?,?)""", (week,admin,current.isoformat()))
    rows = db.execute("""SELECT topic,userid,attempts FROM meeting_collection
        WHERE week=? AND result IS NULL AND next_at<=?""", (week,current.isoformat())).fetchall()
    for topic, uid, attempts in rows:
        if topic == 'BU':
            continue  # BU requests use fixed Sunday slots below.
        # Contact-specific default outcomes are no longer inferred from old rules.
        from action_review import offer,initialize as action_schema
        from business_identity import KNOWN_NAMES
        action_schema(db)
        from inquiry_drafts import question,preview
        extra=next((r for r in extra_rules() if r['topic']==topic),None)
        name=extra['name'] if extra else KNOWN_NAMES.get(uid)
        if not name:continue
        payload={'接收人':name,'问题':question(db,topic,week),'超时默认':None,'关联':{'week':week,'topic':topic,'purpose':'meeting_collection'}}
        number=offer(db,admin,'发起审批请求',payload,week+'-'+topic)
        with db:db.execute("UPDATE meeting_collection SET result='待管理员确认询问正文' WHERE week=? AND topic=?",(week,topic))
        await bot.send_message(admin,{'msgtype':'markdown','markdown':{'content':preview(db,number)}})
        continue


def bu_ready(db, week):
    return db.execute("""SELECT 1 FROM meeting_collection WHERE week=? AND topic='BU'
        AND (result IS NULL OR result='待管理员补BU图')""", (week,)).fetchone() is not None


async def dispatch_bu(db, bot, admin, current):
    """Request BU at 14:00/14:15/14:30; never burst missed slots."""
    if current.weekday()!=6 or current.hour!=14 or current.minute>=45:
        return
    slot=1400+(current.minute//15)*15
    week=(current.date()+timedelta(days=1)).isoformat()
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bu_admin_decisions'").fetchone():
        if db.execute('SELECT 1 FROM bu_admin_decisions WHERE week=?',(week,)).fetchone():
            return
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS bu_request_slots(week TEXT,hour INTEGER,state TEXT,PRIMARY KEY(week,hour))")
        db.execute("INSERT OR IGNORE INTO meeting_collection(week,topic,userid,next_at) VALUES(?,'BU',?,?)",(week,admin,current.isoformat()))
        result=db.execute("SELECT result FROM meeting_collection WHERE week=? AND topic='BU'",(week,)).fetchone()
        if result and result[0] in ('BU已收录','BU已确认'):
            return
        claimed=db.execute("INSERT OR IGNORE INTO bu_request_slots VALUES(?,?,'发送结果待核对')",(week,slot)).rowcount
    if not claimed:
        return
    message=(f'管理员，您好！请提供 {week} 当周的BU会议日程（可发送完整日程图）。'
             '我将结合已提报的示例城市会议生成下周排布草案；如日程尚未确定，请说明。'
             '周日14:00、14:15、14:30询问，共3次，确认收录后停止。17:00仍无管理员回复则按既定规则先排示例城市会议草案，再请管理员核对。')
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='meeting_submissions'").fetchone():
        from meeting_policy import target_week
        submissions=[]
        for key,raw in db.execute("SELECT id,fields FROM meeting_submissions WHERE kind='会议提报' AND status IN ('待核对','待管理员核对','已纳入待排布','已核对') ORDER BY id"):
            fields=json.loads(raw)
            if target_week(fields,current)==week:submissions.append(f'#{key} {fields.get("会议名称") or "名称待核对"}；{fields.get("预期开会时间") or "时间待核对"}')
        if submissions:message+='\n请同时核对本周拟纳入的示例城市会议：\n'+'\n'.join(submissions)+'\n如未明确排除，则按已提报资料默认纳入；迟报待核对项仍需管理员批准。'
    if current.hour==17:
        message += '\n截至最后一次询问，尚未确认收录BU日程。请决定：回复“暂不排布下周日程”，或“忽略BU排布下周示例城市会议”。若仍无回复，将默认不考虑BU生成示例城市会议草案，再请您确认。'
    try:
        await bot.send_message(admin,{'msgtype':'markdown','markdown':{'content':message}})
    except Exception as error:
        print('BU日程询问发送结果待核对',week,current.hour,type(error).__name__,flush=True)
        return
    with db:
        db.execute("UPDATE bu_request_slots SET state='已发送' WHERE week=? AND hour=?",(week,slot))


def bu_decision(db, uid, admin, text, current):
    if uid!=admin or text.strip('。！ ') not in {'暂不排布下周日程','忽略BU排布下周示例城市会议'}:
        return None
    week=(current.date()+timedelta(days=7-current.weekday())).isoformat()
    action='暂停排布' if text.startswith('暂不') else '仅排示例城市会议'
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS bu_admin_decisions(week TEXT PRIMARY KEY,action TEXT,userid TEXT,created_at TEXT)")
        db.execute('INSERT OR REPLACE INTO bu_admin_decisions VALUES(?,?,?,?)',(week,action,uid,current.isoformat()))
    return (f'已记录最高管理员指示：{week}当周{action}。'
            +('本轮停止自动询问BU，等待新的排布指示。' if action=='暂停排布' else '将按不使用BU约束准备示例城市会议排布；生成结果仍需核对，当前尚未完成排布。'))


async def dispatch_default_plan(db, bot, admin, current):
    if current.weekday()!=6 or current.hour<17:
        return
    week=(current.date()+timedelta(days=1)).isoformat()
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS bu_admin_decisions(week TEXT PRIMARY KEY,action TEXT,userid TEXT,created_at TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS default_shenzhen_plans(week TEXT PRIMARY KEY,payload TEXT,state TEXT)")
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='weekly_execution'").fetchone():
        if db.execute('SELECT 1 FROM weekly_execution WHERE week=?',(week,)).fetchone():
            return  # The bounded weekly orchestrator owns this week.
    decision=db.execute('SELECT action FROM bu_admin_decisions WHERE week=?',(week,)).fetchone()
    if decision and decision[0]=='暂停排布':
        return
    bu=db.execute("SELECT result FROM meeting_collection WHERE week=? AND topic='BU'",(week,)).fetchone()
    if bu and bu[0] in ('BU已收录','BU已确认'):
        return
    if db.execute('SELECT 1 FROM default_shenzhen_plans WHERE week=?',(week,)).fetchone():
        return
    rows=db.execute("SELECT id,fields FROM meeting_submissions WHERE kind='会议提报' AND status='待管理员核对' ORDER BY id").fetchall()
    lines=[]
    for key,raw in rows:
        f=json.loads(raw)
        when=f.get('预期开会时间','待核对')
        # Only include explicitly dated target-week submissions or mark unresolved dates.
        match=re.search(r'(\d{4})-(\d{2})-(\d{2})',when)
        if match:
            day=datetime.strptime(match[0],'%Y-%m-%d').date()
            if (day-timedelta(days=day.weekday())).isoformat()!=week:
                continue
        lines.append(f"#{key} {f.get('会议名称','未命名')}\n时间：{when}{'（具体日期待核对）' if not match else ''}\n参会人：{f.get('必选参会人','待核对')}\n备注：{f.get('备注') or '无'}")
    message=(f'管理员，您好！已到周日17:00，尚未确认收录BU日程，按约定先提供 {week} 当周示例城市会议排布核对稿（不考虑BU）。\n\n'
             +'\n\n'.join(lines)+'\n\n以上沿用提报时间，未明确日期、时长和人员冲突仍需核对；尚未发布或预约。请核对日期与时间，确认后再发布。')
    with db:
        db.execute("INSERT OR IGNORE INTO default_shenzhen_plans VALUES(?,?,'发送结果待核对')",(week,message))
    try:
        await bot.send_message(admin,{'msgtype':'markdown','markdown':{'content':message}})
    except Exception as error:
        print('示例城市会议核对稿发送待核对',type(error).__name__,flush=True)
        return
    with db:
        db.execute("UPDATE default_shenzhen_plans SET state='待管理员确认' WHERE week=?",(week,))
