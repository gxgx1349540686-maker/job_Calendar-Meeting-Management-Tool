"""Weekly progress normalization; source rows never define business identity."""
import calendar
import re
from datetime import date, timedelta
from difflib import SequenceMatcher

def norm(value):
    return re.sub(r'\s+|[，。；：、,.;:]', '', str(value or '')).lower()

def similarity(a, b):
    return SequenceMatcher(None, norm(a), norm(b), autojunk=False).ratio()

def column_date(label, today):
    m = re.search(r'(?:(20\d{2})[-年/])?(\d{1,2})[-月/](\d{1,2})(?:日)?', label)
    if not m:
        return None
    years = [int(m[1])] if m[1] else [today.year-1,today.year,today.year+1]
    candidates=[]
    for year in years:
        try: candidates.append(date(year,int(m[2]),int(m[3])))
        except ValueError: pass
    return min(candidates,key=lambda d:abs((today-d).days)) if candidates else None

def weekly_progress(pairs, today):
    groups={}
    for label,value in pairs:
        if '进展' not in label: continue
        day=column_date(label,today)
        if not day: continue
        monday=day-timedelta(days=day.weekday())
        values=groups.setdefault(monday.isoformat(),[])
        text=str(value or '').strip()
        if text and text not in ('未填报','未填写') and text not in values: values.append(text)
    monday=today-timedelta(days=today.weekday())
    groups.setdefault(monday.isoformat(),[])
    return {week:'；'.join(values) or '未填报' for week,values in sorted(groups.items())}

def recent_progress(weeks,today):
    month=today.month-2; year=today.year
    if month<=0: month+=12;year-=1
    cutoff=date(year,month,min(today.day,calendar.monthrange(year,month)[1]))
    return '\n'.join(f'{week}至{date.fromisoformat(week)+timedelta(days=6)}进展：{value}' for week,value in sorted(weeks.items()) if date.fromisoformat(week)+timedelta(days=6)>=cutoff)

def match_candidates(incoming, existing):
    """Return every eligible identity; ambiguous results must not overwrite."""
    result=[]
    for key,old in existing.items():
        if any(norm(incoming.get(f))!=norm(old.get(f)) for f in ('端口','事项类型')):continue
        if similarity(incoming.get('事项内容'),old.get('事项内容'))<.8:continue
        new_history=incoming.get('_weeks',{});old_history=old.get('_weeks',{})
        common=[w for w in new_history.keys() & old_history.keys() if new_history[w]!='未填报' and old_history[w]!='未填报']
        if common and any(similarity(new_history[w],old_history[w])<.8 for w in common):continue
        if not common and norm(incoming.get('事项内容'))!=norm(old.get('事项内容')):continue
        result.append(key)
    exact=[key for key in result if norm(incoming.get('事项内容'))==norm(existing[key].get('事项内容'))]
    return exact or result
