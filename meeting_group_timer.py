from runtime_settings import section
"""Weekly meeting registration reminder, configured by the administrator."""
import re
import json
from dataclasses import dataclass
from datetime import datetime,timedelta
from meeting_policy import TZ,submission_deadline

from organization import settings
MEETING_GROUP = settings().get('meeting_group_id', '')
COMMAND = re.compile(r'会议群任务(?: (查看|暂停|设置)(?: (.+))?)?')
TIME = re.compile(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]')

@dataclass(frozen=True)
class ReminderSlot:
    day: str
    planned: datetime
    week: str
    deadline: datetime
    kind: str

def initialize(db):
    db.executescript('''CREATE TABLE IF NOT EXISTS meeting_group_timer(id INTEGER PRIMARY KEY CHECK(id=1),send_at TEXT);
    
    CREATE TABLE IF NOT EXISTS meeting_registration_dispatch(day TEXT PRIMARY KEY,state TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS meeting_registration_details(day TEXT PRIMARY KEY,week TEXT,planned_at TEXT,attempted_at TEXT,kind TEXT,receipt TEXT,error TEXT);''')

    cfg=section('registration_schedule')
    db.execute('INSERT OR IGNORE INTO meeting_group_timer VALUES(1,?)',(f"{cfg['hour']:02d}:{cfg['minute']:02d}",))
    db.commit()

def configure(db,action,send_at=None):
    if action=='设置' and TIME.fullmatch(send_at or ''):
        with db:db.execute('INSERT OR REPLACE INTO meeting_group_timer VALUES(1,?)',(send_at,))
    elif action=='暂停' and send_at is None:
        with db:db.execute('UPDATE meeting_group_timer SET send_at=NULL WHERE id=1')
    elif action!='查看' or send_at is not None:return '格式：会议群任务 查看 / 会议群任务 设置 HH:MM / 会议群任务 暂停'
    row=db.execute('SELECT send_at FROM meeting_group_timer WHERE id=1').fetchone()
    status=('每周四、周五北京时间'+row[0]+'各发送一次会议提报提醒；当前周期截止前，开机或重连后补发未发送的时点。' if row and row[0] else '会议群任务已暂停。')
    last=db.execute('SELECT day,state FROM meeting_registration_dispatch ORDER BY day DESC LIMIT 1').fetchone()
    return status+(f' 最近发送记录：{last[0]} {last[1]}。' if last else '')

def slots(db,current):
    t=current.replace(tzinfo=TZ) if current.tzinfo is None else current.astimezone(TZ)
    row=db.execute('SELECT send_at FROM meeting_group_timer WHERE id=1').fetchone()
    if not row or not row[0] or not TIME.fullmatch(row[0]):return t,[]
    monday=t.date()-timedelta(days=t.weekday());week=(monday+timedelta(days=7)).isoformat();deadline=submission_deadline(week)
    hour,minute=map(int,row[0].split(':'));result=[]
    for offset in section('registration_schedule')['weekdays']:
        kind='提报提醒'
        day=monday+timedelta(days=offset);planned=datetime.combine(day,datetime.min.time(),TZ).replace(hour=hour,minute=minute)
        if planned<=t:result.append(ReminderSlot(day.isoformat(),planned,week,deadline,kind))
    return t,result

def message(slot,current):
    from notice_template import render
    return render(slot.week,current).text

def receipt_summary(value):
    if not isinstance(value,dict):raise RuntimeError('发送未返回可核实回执')
    body=value.get('body') or {}
    for obj in [value,body]:
        if isinstance(obj,dict) and (obj.get('success') is False or obj.get('errcode',0) not in (0,None)):raise RuntimeError('发送回执未确认成功')
    return json.dumps({'errcode':value.get('errcode',body.get('errcode',0)),'request_id':(value.get('headers') or {}).get('req_id')},ensure_ascii=False)

async def dispatch(db,bot,current):
    t,candidates=slots(db,current)
    # Catch-up is one current instruction, not a burst of identical old notices.
    if len(candidates)>1 and t<candidates[-1].deadline:
        for older in candidates[:-1]:
            old=db.execute('SELECT state FROM meeting_registration_dispatch WHERE day=?',(older.day,)).fetchone()
            if old and old[0]=='发送结果待核对':return
            if old is None:
                with db:db.execute("INSERT OR IGNORE INTO meeting_registration_dispatch VALUES(?,'已合并至最新提醒')",(older.day,))
        candidates=candidates[-1:]
    for slot in candidates:
        if t>=slot.deadline:
            with db:db.execute("INSERT OR IGNORE INTO meeting_registration_dispatch VALUES(?,'已过期，未补发')",(slot.day,))
            continue
        with db:
            claimed=db.execute("INSERT OR IGNORE INTO meeting_registration_dispatch SELECT ?,'发送结果待核对' FROM meeting_group_timer WHERE send_at=?",(slot.day,slot.planned.strftime('%H:%M'))).rowcount
            if claimed:db.execute('INSERT INTO meeting_registration_details VALUES(?,?,?,?,?,?,?)',(slot.day,slot.week,slot.planned.isoformat(),t.isoformat(),slot.kind,'',''))
        if not claimed:continue
        try:
            from notice_template import render,record
            notice=render(slot.week,t)
            with db:record(db,'timer:'+slot.day,notice)
            reply=await bot.send_message(MEETING_GROUP,{'msgtype':'markdown','markdown':{'content':notice.text}})
            receipt=receipt_summary(reply)
        except Exception as error:
            with db:db.execute('UPDATE meeting_registration_details SET error=? WHERE day=?',(type(error).__name__,slot.day))
            print('会议提报提醒发送结果待核对',slot.day,type(error).__name__,flush=True)
            continue
        with db:
            db.execute("UPDATE meeting_registration_dispatch SET state='已发送' WHERE day=?",(slot.day,))
            db.execute('UPDATE meeting_registration_details SET receipt=? WHERE day=?',(receipt,slot.day))
