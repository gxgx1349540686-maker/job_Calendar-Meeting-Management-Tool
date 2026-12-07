"""One persistent, exact-format template for scheduled and explicit notices."""
import hashlib
from dataclasses import dataclass
from datetime import date,datetime,timedelta
from pathlib import Path
from meeting_policy import TZ,submission_deadline
TEMPLATE=Path(__file__).resolve().parent/'templates'/'meeting-registration-notice.txt'

@dataclass(frozen=True)
class Notice:
    text:str
    template_hash:str

def render(week,current=None):
    monday=date.fromisoformat(week)
    if monday.weekday():raise ValueError('目标周需要有效周一日期')
    t=current or datetime.now(TZ)
    t=t.replace(tzinfo=TZ) if t.tzinfo is None else t.astimezone(TZ)
    this_monday=t.date()-timedelta(days=t.weekday())
    period='下周' if monday==this_monday+timedelta(days=7) else ('本周' if monday==this_monday else week+'当周')
    deadline=submission_deadline(week);deadline_label='本周五' if (deadline.date()-this_monday).days==4 else deadline.strftime('%m月%d日')+'（周五）'
    raw=TEMPLATE.read_bytes();template=raw.decode('utf8').rstrip('\r\n')
    text=template.format(period=period,year=monday.year,deadline_label=deadline_label)
    return Notice(text,hashlib.sha256(raw).hexdigest())

def record(db,source,notice):
    db.execute('CREATE TABLE IF NOT EXISTS meeting_notice_template_usage(source TEXT PRIMARY KEY,template_hash TEXT,content TEXT)')
    db.execute('INSERT OR IGNORE INTO meeting_notice_template_usage VALUES(?,?,?)',(source,notice.template_hash,notice.text))
