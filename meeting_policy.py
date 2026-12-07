from runtime_settings import section
"""Program-owned submission timing policy, in Beijing time."""
import re
from datetime import datetime,timedelta,timezone
TZ=timezone(timedelta(hours=section('policy')['utc_offset_hours']))

def submission_deadline(week):
    return datetime.fromisoformat(week).replace(tzinfo=TZ)-timedelta(days=section('policy')['deadline_days_before'])+timedelta(hours=section('policy')['deadline_hour'])
def cycle_week(current):
    if current.tzinfo is None:raise ValueError('需要带时区时间')
    current=current.astimezone(TZ)
    thursday=current.replace(hour=section('policy')['cycle_hour'],minute=0,second=0,microsecond=0)-timedelta(days=(current.weekday()-section('policy')['cycle_weekday'])%7)
    if current<thursday:thursday-=timedelta(days=7)
    return (thursday+timedelta(days=(7-section('policy')['cycle_weekday'])%7)).date()

def target_week(fields,current):
    raw=fields.get('预期开会时间','')
    m=re.search(r'(20\d{2})-(\d{2})-(\d{2})',raw)
    day=datetime(*map(int,m.groups()),tzinfo=TZ).date() if m else cycle_week(current)
    return (day-timedelta(days=day.weekday())).isoformat()
def classify(db,fields,current,delayed=False):
    current=current.astimezone(TZ);week=target_week(fields,current)
    monday=datetime.fromisoformat(week).replace(tzinfo=TZ)
    cutoff=submission_deadline(week)
    sunday=monday-timedelta(days=1)+timedelta(hours=17)
    completed=False
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_admin_confirmations'").fetchone():
        completed=bool(db.execute('SELECT 1 FROM schedule_admin_confirmations WHERE week=?',(week,)).fetchone())
    if delayed or completed or current>=sunday:return week,'迟报待最高管理员核对'
    return week,'常规提报' if current<cutoff else '迟报待最高管理员核对'
