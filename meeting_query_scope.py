from runtime_settings import topic
"""Read-only query scope and week attribution; never inherit an old run's week."""
import json
import re
from message_templates import render as _message
from datetime import date,datetime,timedelta,timezone

TZ=timezone(timedelta(hours=8))


def dated_weeks(text,year):
    matches=[]
    for m in re.finditer(r'(?:(20\d{2})\s*[-/_.年]\s*)?(\d{1,2})\s*[-/_.月]\s*(\d{1,2})(?:日|号)?',str(text)):
        try:matches.append(date(int(m[1] or year),int(m[2]),int(m[3])))
        except ValueError:pass
    for m in re.finditer(r'(?<!\d)(\d{2})(\d{2})(?=\s*(?:这|那|当|本|这个|那个)?周)',str(text)):
        try:matches.append(date(year,int(m[1]),int(m[2])))
        except ValueError:pass
    return {(d-timedelta(days=d.weekday())).isoformat() for d in matches}


def query_week(text,current=None):
    current=current or datetime.now(TZ)
    if isinstance(current,datetime):current=current.astimezone(TZ).date()
    weeks=dated_weeks(text,current.year)
    if len(weeks)>1:return None
    if weeks:return next(iter(weeks))
    monday=current-timedelta(days=current.weekday())
    if re.search('下下周|下下星期',text):monday+=timedelta(days=14)
    elif re.search('下周|下星期',text):monday+=timedelta(days=7)
    elif re.search('上上周|上上星期',text):monday-=timedelta(days=14)
    elif re.search('上周|上星期',text):monday-=timedelta(days=7)
    return monday.isoformat()


def submission_query(text):
    """Unambiguous whole-list reads can bypass pending review interpreters.

    Mixed operations, conflicts and agenda-only queries remain with the model
    planner. This guard can select a read, and cannot authorize a write.
    """
    text=re.sub(r'\s+','',text)
    if re.search('BU|议题|决策事项|新增|新建|登记|补充|修改|取消|删除|撤回|发布|送审|审批|通过|确认发送|重叠|冲突|催办|提醒|发给|发送|安排|排会|我要提报|开始提报|为什么|为何|丢失|不见|报错|bug|能否|假如|如果',text,re.I):return False
    return bool(re.search(r'会议.{0,6}(?:提报|报送|提交)|(?:提报|报送|提交).{0,6}会议',text) and re.search(r'查|看|告诉|哪些|多少|情况|清单|信息|汇总|统计|列出|了吗|了没',text))


def exists(db,name):return bool(db.execute('SELECT 1 FROM sqlite_master WHERE name=?',(name,)).fetchone())


def record_week(db,payload,*,submission=None,created_at=None):
    explicit=payload.get('目标周') or payload.get('周一日期')
    if explicit:
        try:
            day=date.fromisoformat(explicit)
            return (day-timedelta(days=day.weekday())).isoformat()
        except (ValueError,TypeError):return None
    if submission is not None and exists(db,'meetings'):
        linked=[]
        for key,week,raw in db.execute('SELECT id,week,payload FROM meetings'):
            if key=='submission-'+str(submission) or str(json.loads(raw).get('来源收件'))==str(submission):linked.append(week)
        if len(set(linked))==1:return linked[0]
    year=datetime.now(TZ).year
    stamp=None
    if created_at:
        try:
            stamp=datetime.fromisoformat(created_at)
            if stamp.tzinfo is None:stamp=stamp.replace(tzinfo=timezone.utc)
            stamp=stamp.astimezone(TZ);year=stamp.year
        except (TypeError,ValueError):pass
    weeks=dated_weeks(payload.get('预期开会时间') or payload.get('固定时间') or '',year)
    if len(weeks)==1:return next(iter(weeks))
    if stamp:
        from meeting_policy import cycle_week
        return cycle_week(stamp).isoformat()
    return None


def submission_report(db,uid,week):
    from scheduling_graph import ADMIN
    from multi_meetings import submissions
    from meeting_query_reply import records_reply
    records=submissions(db,uid,week)
    records=[{**r,'_formal':r.get('已正式公布',False)} for r in records]
    answer=records_reply(week,records,published=any(r['_formal'] for r in records),admin=uid==ADMIN)
    return answer+collection_summary(db,uid,week,records)


def collection_summary(db,uid,week,records):
    from scheduling_graph import ADMIN
    if uid!=ADMIN:return ''
    answer=''
    intents=[]
    if exists(db,'meeting_collection'):
        topics=(topic('decision'),topic('operations'),topic('hr'),topic('collection'))
        for topic,result in db.execute('SELECT topic,result FROM meeting_collection WHERE week=? AND topic IN (?,?,?,?) ORDER BY rowid',(week,*topics)):
            person='';decision='';raw_reply=''
            if exists(db,'approval_jobs') and exists(db,'approval_job_replies'):
                for number,name,reference in db.execute('SELECT id,name,reference FROM approval_jobs ORDER BY id DESC'):
                    ref=json.loads(reference)
                    if ref.get('purpose')!='meeting_collection' or ref.get('week')!=week or ref.get('topic')!=topic:continue
                    person=name
                    reply=db.execute('SELECT raw,result FROM approval_job_replies WHERE job=? ORDER BY rowid DESC LIMIT 1',(number,)).fetchone()
                    if reply:raw_reply=reply[0];decision=json.loads(reply[1]).get('决定','')
                    break
            if not decision and not result:continue
            registered=any(topic in str(r.get('名称') or '') or (topic==topic('operations') and '中台会' in str(r.get('名称') or '')) for r in records)
            status=_message('meeting_query_scope.'+{'通过':'status_open','拒绝':'status_closed','修改':'status_changed','待定':'status_pending'}.get(decision,'status_unknown'))
            line=_message('meeting_query_scope.intent_line',topic=topic,person=_message('meeting_query_scope.person',name=person) if person else '',status=status)
            withdrawn=False
            if exists(db,'meeting_submissions'):
                withdrawn=any(json.loads(raw).get('目标周')==week and topic in str(json.loads(raw).get('会议名称') or '') for raw, in db.execute("SELECT fields FROM meeting_submissions WHERE kind='会议提报' AND status IN ('已撤回','已取消')"))
            if decision in ('通过','修改'):line+=_message('meeting_query_scope.registration',detail=_message('meeting_query_scope.'+('registered' if registered else 'withdrawn' if withdrawn else 'unregistered')))
            if raw_reply:line+=_message('meeting_query_scope.original_reply',reply=raw_reply)
            intents.append(line)
    if intents:answer+='\n\n'+(_message('meeting_query_scope.intent_heading') if len(intents)==4 else _message('meeting_query_scope.intent_heading_partial',count=str(len(intents))))+'\n'+'\n'.join(intents)
    if exists(db,'bu_schedule_import'):
        blocks=db.execute('SELECT title FROM bu_schedule_import WHERE week_start=?',(week,)).fetchall()
        concrete=sum('暂定保守占用' not in r[0] for r in blocks);pending=len(blocks)-concrete
        answer+='\n\n'+_message('meeting_query_scope.bu_summary',concrete=str(concrete),pending=str(pending))
    return answer
