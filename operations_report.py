"""Deterministic operations summary; no source edits or model calls."""
from pathlib import Path
from datetime import date,timedelta
from collections import Counter
import json,re
from operations_digest import DONE
from message_templates import render as message

def deadline_date(value,year):
    # A deadline is not a recent progress-column label. In December, an
    # undated April deadline must not move itself to next April.
    raw=str(value or '').strip()
    found=re.search(r'(?:(20\d{2})[-年/])?(\d{1,2})[-月/](\d{1,2})(?:日)?',raw)
    if not found:return None
    try:return date(int(found[1] or year),int(found[2]),int(found[3]))
    except ValueError:return None

def normalized(value):return str(value or '').strip()

def progress_updated(row,previous,week):
    weeks=row.get('_weeks') or {};weeks=weeks if isinstance(weeks,dict) else {}
    value=normalized(weeks.get(week))
    if not value or value in ('未填报','未填写'):return False
    old=(previous or {}).get('_weeks') or {};old=old if isinstance(old,dict) else {}
    return previous is None or value!=normalized(old.get(week) or '未填报')

def summarize(rows,baseline,today,week,*,deadline_year):
    unfinished=[];updated=0;followup_missing=0;ports=Counter();overdue=[];undated=0;implicit_year=0;paused=0;unknown_status=0
    for key,row in rows.items():
        status=normalized(row.get('状态'))
        if status in DONE:continue
        unfinished.append(key);changed=progress_updated(row,baseline.get(key),week)
        updated+=changed
        followup_missing+=status=='需持续跟进' and not changed
        paused+=status=='暂不推进';unknown_status+=not status
        if status in ('否','延期'):ports[normalized(row.get('端口')) or message('operations_report.missing_port')]+=1
        raw=row.get('截止日期');deadline=deadline_date(raw,deadline_year)
        if deadline is None:undated+=1;continue
        implicit_year+=not bool(re.search(r'20\d{2}[-年/]',str(raw)))
        if deadline<today:overdue.append({'id':key,'deadline':deadline,'row':row})
    overdue.sort(key=lambda x:(x['deadline'],str(x['id'])))
    return {'unfinished':len(unfinished),'updated':updated,'overdue':len(overdue),'followup_no_progress':followup_missing,
            'ports':sorted(ports.items(),key=lambda x:(-x[1],x[0]))[:3],'top_overdue':overdue[:3],
            'undated':undated,'implicit_year':implicit_year,'paused':paused,'unknown_status':unknown_status}

def digest(db,today,*,report_week=None):
    monday=report_week or today-timedelta(days=today.weekday());week=monday.isoformat()
    if monday.weekday()!=0:raise ValueError('统计周须从周一开始')
    if monday>today:raise ValueError('不能将未来周作为已发生进展统计')
    rows={key:json.loads(raw) for key,raw in db.execute('SELECT id,payload FROM operations_items')}
    previous=db.execute('SELECT payload FROM operations_observations WHERE day<=? ORDER BY day DESC LIMIT 1',(week,)).fetchone()
    baseline=json.loads(previous[0]) if previous else {}
    policy=json.loads((Path(__file__).parent/'agent_rules.json').read_text('utf-8'))['operations_automation'].get('summary_metrics',{})
    year=policy.get('undated_deadline_year',today.year)
    if type(year) is not int or not 2000<=year<=2100:raise ValueError('未写年份的截止日期需有效台账年度')
    result=summarize(rows,baseline,today,week,deadline_year=year)
    period=message('operations_automation.period_previous' if monday<today-timedelta(days=today.weekday()) else 'operations_automation.period_current')
    lines=[message('operations_report.header',sent_date=today.isoformat(),unfinished=str(result['unfinished']),updated=str(result['updated']),overdue=str(result['overdue']),followup_no_progress=str(result['followup_no_progress']),period=period),
           message('operations_automation.digest_05',p0=week,p1=(monday+timedelta(days=6)).isoformat())]
    if not baseline:lines.append(message('operations_report.no_baseline'))
    if result['paused'] or result['unknown_status']:lines.append(message('operations_report.status_note',paused=str(result['paused']),unknown=str(result['unknown_status'])))
    port_lines=[message('operations_report.port_line',port=port,count=str(count)) for port,count in result['ports']]
    lines.append(message('operations_report.ports_heading')+'\n'+'\n'.join(port_lines or [message('operations_automation.empty')]))
    ranking=[]
    for n,item in enumerate(result['top_overdue'],1):
        row=item['row'];ranking.append(message('operations_report.overdue_line',number=str(n),content=str(row.get('事项内容') or row.get('事项编号') or item['id']),owner=str(row.get('责任人') or message('common.pending')),deadline=item['deadline'].isoformat()))
    lines.append(message('operations_report.overdue_heading')+'\n'+'\n'.join(ranking or [message('operations_automation.empty')]))
    if result['undated']:lines.append(message('operations_report.undated_note',count=str(result['undated'])))
    if result['implicit_year']:lines.append(message('operations_report.year_note',year=str(year)))
    lines.append(message('operations_automation.digest_08'))
    return '\n\n'.join(lines)
