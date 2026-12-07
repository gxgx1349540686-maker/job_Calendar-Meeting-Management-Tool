"""Reconcile calendars from successfully published Shenzhen meeting snapshots."""
from message_templates import render as _message
import hashlib,json
from pathlib import Path
from datetime import datetime,timedelta
from datetime import timezone
CHINA_TZ=timezone(timedelta(hours=8))
from scheduling_graph import ADMIN

def now():return datetime.now(CHINA_TZ)

def enabled(workflow):
    path=getattr(getattr(workflow,'scheduling',None),'path',None)
    if not path:return False
    rules=Path(path).parent/'agent_rules.json'
    if not rules.exists():return False
    return json.loads(rules.read_text('utf-8-sig')).get('approval',{}).get('calendar_after_publication',{}).get('enabled') is True

def initialize(db):
    db.executescript('''CREATE TABLE IF NOT EXISTS publication_calendar_jobs(
      week TEXT,revision TEXT,meeting TEXT,state TEXT,result TEXT,
      PRIMARY KEY(week,revision,meeting));
      CREATE TABLE IF NOT EXISTS publication_calendar_notices(
      week TEXT,revision TEXT,fingerprint TEXT,state TEXT,
      PRIMARY KEY(week,revision,fingerprint));''');db.commit()

def authorized(db,week,revision,publication=None):
    tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if publication and 'publication_parts' in tables:
        from meeting_group_timer import MEETING_GROUP
        parts=dict(db.execute('SELECT part,state FROM publication_parts WHERE publication=? AND week=? AND revision=? AND target=?',(publication,week,revision,MEETING_GROUP)))
        if all(parts.get(p)=='已发送' for p in ('文字','图片')):return True
    return 'published_versions' in tables and db.execute('SELECT 1 FROM published_versions WHERE week=? AND revision=?',(week,revision)).fetchone() is not None

def sync(workflow,week,revision,publication=None):
    if not enabled(workflow):return ''
    db=workflow.db;initialize(db)
    if not authorized(db,week,revision,publication):return _message('publication_calendar.sync_01')
    run=db.execute('SELECT payload FROM schedule_runs WHERE week=? AND revision=?',(week,revision)).fetchone()
    if not run:return _message('publication_calendar.sync_02')
    state=json.loads(run[0]);rows={r['id']:r for r in state.get('rows',[])}
    meetings=dict(state.get('meetings',[]));pending=[];completed=0;expired=0
    from native_calendar import initialize as init_calendar,sync_meeting
    init_calendar(db)
    for key,meeting in meetings.items():
        # BU occupancy is not a Shenzhen invitation. Only actual local rows or explicit cancellations qualify.
        if key not in rows and not meeting.get('已取消'):continue
        title=meeting.get('名称') or rows.get(key,{}).get('title') or '会议'
        old=db.execute('SELECT state FROM publication_calendar_jobs WHERE week=? AND revision=? AND meeting=?',(week,revision,key)).fetchone()
        if old and old[0]=='已完成':completed+=1;continue
        row=rows.get(key)
        link=db.execute('SELECT state FROM native_calendar_links WHERE meeting=?',(key,)).fetchone()
        if row:
            try:
                start=datetime.fromisoformat(row['date']+' '+row['start']).replace(tzinfo=CHINA_TZ)
                end=datetime.fromisoformat(row['date']+' '+row['end']).replace(tzinfo=CHINA_TZ)
                valid=start<end and week<=row['date']<=(datetime.fromisoformat(week)+timedelta(days=6)).date().isoformat()
            except (KeyError,ValueError,TypeError):valid=False
            if not valid:
                message=_message('publication_calendar.sync_03')
                with db:db.execute('INSERT OR REPLACE INTO publication_calendar_jobs VALUES(?,?,?,?,?)',(week,revision,key,'待补资料',message))
                pending.append(title+'：'+message);continue
            if end<=now() and not link:
                with db:db.execute('INSERT OR REPLACE INTO publication_calendar_jobs VALUES(?,?,?,?,?)',(week,revision,key,'已过期','会议已结束，不追补历史邀请'))
                expired+=1;continue
        with db:db.execute('INSERT OR REPLACE INTO publication_calendar_jobs VALUES(?,?,?,?,?)',(week,revision,key,'同步中',''))
        try:
            result=sync_meeting(workflow,week,revision,key,published=True,publication=publication)
        except Exception as error:
            receipt=db.execute('SELECT state FROM native_calendar_links WHERE meeting=?',(key,)).fetchone()
            status='结果待核对' if receipt and receipt[0] not in ('已核验','已取消并核验') else '待补资料'
            message=str(error)
            with db:db.execute('UPDATE publication_calendar_jobs SET state=?,result=? WHERE week=? AND revision=? AND meeting=?',(status,message,week,revision,key))
            pending.append(title+'：'+message)
        else:
            with db:db.execute("UPDATE publication_calendar_jobs SET state='已完成',result=? WHERE week=? AND revision=? AND meeting=?",(result,week,revision,key))
            completed+=1
    result=_message('publication_calendar.sync_04', p0=f'{completed}')
    if expired:result+=_message('publication_calendar.sync_05', p0=f'{expired}')
    if pending:result+=_message('publication_calendar.sync_06', p0='；'.join(pending))
    return result

async def tick(workflow,bot):
    if not enabled(workflow):return
    db=workflow.db;initialize(db)
    monday=(now().date()-timedelta(days=now().weekday())).isoformat()
    has_pointer=db.execute("SELECT 1 FROM sqlite_master WHERE name='published_versions'").fetchone()
    targets={week:(revision,None) for week,revision in db.execute('SELECT week,revision FROM published_versions WHERE week>=?',(monday,))} if has_pointer else {}
    # Recover a crash after both group receipts but before the published pointer commit.
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='publication_parts'").fetchone():
        from meeting_group_timer import MEETING_GROUP
        receipts=db.execute("SELECT week,revision,publication,max(rowid) FROM publication_parts WHERE week>=? AND target=? AND publication NOT LIKE 'forward-%' GROUP BY publication,week,revision HAVING count(DISTINCT CASE WHEN state='已发送' THEN part END)=2 ORDER BY max(rowid)",(monday,MEETING_GROUP)).fetchall()
        for week,revision,publication,_ in receipts:
            targets[week]=(revision,publication)
    for week,(revision,publication) in targets.items():
        result=sync(workflow,week,revision,publication)
        waiting=db.execute("SELECT meeting,state,result FROM publication_calendar_jobs WHERE week=? AND revision=? AND state IN ('待补资料','结果待核对') ORDER BY meeting",(week,revision)).fetchall()
        if not waiting:continue
        fingerprint=hashlib.sha256(json.dumps(waiting,ensure_ascii=False).encode()).hexdigest()
        if db.execute('SELECT 1 FROM publication_calendar_notices WHERE week=? AND revision=? AND fingerprint=?',(week,revision,fingerprint)).fetchone():continue
        with db:db.execute('INSERT INTO publication_calendar_notices VALUES(?,?,?,?)',(week,revision,fingerprint,'发送结果待核对'))
        try:
            receipt=await bot.send_message(ADMIN,{'msgtype':'markdown','markdown':{'content':_message('publication_calendar.tick_01', p0=result)}})
            if not isinstance(receipt,dict) or any(r.get('success') is False or r.get('errcode',0) not in (0,None) for r in (receipt,receipt.get('body') or {})):raise ValueError(_message('publication_calendar.tick_02'))
        except Exception:continue
        with db:db.execute("UPDATE publication_calendar_notices SET state='已送达' WHERE week=? AND revision=? AND fingerprint=?",(week,revision,fingerprint))
