from runtime_settings import topic
import re
from datetime import date,timedelta

def default_duration(title):
    from agent_capabilities import rules
    durations=rules()['collection']['duration_minutes']
    if topic('hr') in title:return durations[topic('hr')]
    if '收缴' in title:return durations[topic('collection')]
    if '竞聘' in title:return durations['竞聘会']
    if any(x in title for x in ('店长月会','店长月度会')):return durations['店长月会']
    return durations['普通会议']

def normalize(fields,week):
    f=dict(fields);raw=str(f.get('固定时间') or f.get('预期开会时间') or '')
    d=re.search(r'(20\d{2})[-_/年](\d{1,2})[-_/月](\d{1,2})',raw)
    day=date(*map(int,d.groups())) if d else None
    wd=re.search(r'周([一二三四五六日天])',raw)
    if day is None and wd:day=date.fromisoformat(week)+timedelta(days='一二三四五六日天'.index(wd[1])%7)
    times=re.findall(r'(\d{1,2})[:：](\d{2})',raw)
    if day and times:
        h,m=map(int,times[0]);h=h+12 if '下午' in raw and h<12 else h
        if 0<=h<24 and 0<=m<60:f['固定时间']=f'{day} {h:02d}:{m:02d}'
        if len(times)>1:
            eh,em=map(int,times[1]);eh=eh+12 if '下午' in raw and eh<12 else eh
            duration=eh*60+em-h*60-m
            if 0<duration<=480:f['时长分钟']=duration
    if day and not times:
        period=next((part for part in ('上午','下午','全天') if part in raw),None)
        if period:
            f.pop('固定时间',None)
            f['偏好时间']=period
            constraints=dict(f.get('排会约束') or {})
            constraints['允许日期']=[day.isoformat()]
            if constraints.get('顺序约束'):constraints['排在之后']=constraints['顺序约束']
            f['排会约束']=constraints
    explicit=re.search(r'(\d+)\s*分钟',str(f.get('预计时长','')))
    if explicit and not f.get('时长分钟'):f['时长分钟']=int(explicit[1])
    if not f.get('时长分钟'):
        f['时长分钟']=max(60,len(f.get('议题',[]))*20) if '业务决策' in (f.get('名称') or f.get('会议名称','')) and isinstance(f.get('议题'),list) else default_duration(f.get('名称') or f.get('会议名称',''));f['时长来源']='未回复时采用默认规则'
    f['拟用地点']=f.get('拟用地点') or f.get('会议地点') or '待确认'
    return f


def from_submission(fields,sender,number,week):
    from business_identity import defaults
    f=defaults(fields,sender)
    p=normalize({'名称':f['会议名称'],'固定时间':f['预期开会时间'],'必须参会人':f['必选参会人'],'负责人':f.get('负责人'),'提报人ID':f.get('提报人ID') or sender,'提报人':f.get('提报人'),'负责人来源':f.get('负责人来源'),'预计时长':f.get('预计时长'),'会议地点':f.get('会议地点'),'议题':f.get('议题',[]),'议题来源':f.get('议题来源',[]),'备注':f.get('备注',''),'排会约束':f.get('排会约束',{}),'状态':'待核对','来源收件':number,'名称已核对':bool(f.get('名称已核对')),'开展已确认':bool(f.get('开展已确认')),'默认资料来源':f.get('默认资料来源'),'时间性质':f.get('时间性质')},week)
    from meeting_identity_updates import IDENTITY
    p.update({k:f[k] for k in IDENTITY if k in f})
    if f.get('提报人来源') and not f.get('提报人ID'):p.pop('提报人ID',None)
    p['默认资料核对']=f.get('默认资料核对')
    for field in ('阶段规则','会议阶段','资料核对'):
        if field in f:p[field]=f[field]
    if p.get('阶段规则'):
        from meeting_lifecycle import stage
        p['状态']=stage(p,week)
    return p


def time_intent(p):
    if p.get('固定时间') or p.get('预期开会时间'):return p.get('固定时间') or p['预期开会时间']
    days=(p.get('排会约束') or {}).get('允许日期') or []
    return (str(days[0])+str(p.get('偏好时间') or '')) if days else ''
