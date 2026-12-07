"""Apply explicit participant exclusions without altering agendas or evidence."""
import re

FIELDS=('必须参会人','必选参会人','可选参会人','线上参会人','线上参会')

def remove_names(value,names):
    def allowed(item):return re.split(r'[(（]',str(item).strip(),maxsplit=1)[0].strip() not in names
    if isinstance(value,list):return [item for item in value if allowed(item)]
    if not isinstance(value,str):return value
    parts=re.split(r'([、，,；;\n])',value)
    if all(allowed(parts[i]) for i in range(0,len(parts),2) if parts[i].strip()):return value
    # Keep non-name ranges and annotate only exact named-person entries.
    kept=[]
    for i in range(0,len(parts),2):
        if parts[i].strip() and allowed(parts[i]):kept.append(parts[i].strip())
    return '、'.join(kept)

def apply(payload,*,regular=False):
    from agent_capabilities import rules
    result=dict(payload);title=str(result.get('名称') or result.get('会议名称') or '')
    exclusions=set()
    for rule in rules().get('attendance',{}).get('permanent_exclusions',[]):
        if (regular and rule.get('regular_templates')) or any(word in title for word in rule.get('meeting_keywords',[])):exclusions.add(rule['name'])
    if exclusions:
        for field in FIELDS:
            if field in result:result[field]=remove_names(result[field],exclusions)
    return result

def calendar_attendees(value,title):
    """Expand confirmed groups for invitations; leave meeting display untouched."""
    from agent_capabilities import rules
    book=rules().get('attendance',{});names=value if isinstance(value,list) else [x.strip() for x in re.split(r'[、，,；;\n]',str(value or '')) if x.strip()]
    result=[];excluded=[];expanded={}
    for name in names:
        group=next((g for g in book.get('calendar_groups',[]) if name.casefold() in {label.casefold() for label in [g['label'],*g.get('aliases',[])]} and any(k in title for k in g['meeting_keywords'])),None)
        if group:
            result.extend(group['members']);expanded[name]=group['members']
            excluded.extend(x for x in group.get('display_only_components',[]) if x in name)
            continue
        ignored=any(any(k in title for k in r['meeting_keywords']) and any(name.startswith(prefix) for prefix in r['prefixes']) for r in book.get('calendar_display_only_ranges',[]))
        if ignored:excluded.append(name)
        else:result.append(name)
    return {'names':list(dict.fromkeys(result)),'display_only':excluded,'expanded':expanded}
