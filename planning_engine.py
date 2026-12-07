from runtime_settings import section
"""Deterministic candidate search with explicit people, room and BU constraints."""
import re
from datetime import date,timedelta
from scheduling_graph import minute,clock

def people(value):
    values=set(value) if isinstance(value,list) else {x.strip() for x in re.split('[、，,；;]',str(value or '')) if x.strip()}
    cfg=section('planning')
    return values if cfg['conflict_scope']=='all' else values & set(cfg['priority_people'])

def overlaps(a,b,c,d):return a<d and c<b
def room_key(value):return str(value or '').replace('会议室','').strip() if value not in ('待定','待确认',None,'线上参会') else None
def bu_required(title):
    return set(section('planning')['external_required_people'].get(title, []))
def references(value):return value if isinstance(value,list) else ([value] if value else [])

def plan(state):
    from meeting_lifecycle import POLICY,stage
    week=date.fromisoformat(state['week']);rules=state.get('rules',{});issues=list(state.get('issues',[]));rows=[];conflicts=[];alternatives=[];explanations=[]
    dates=[(week+timedelta(days=i)).isoformat() for i in section('planning')['workdays']]
    meetings={k:p for k,p in state.get('meetings',[]) if not p.get('已取消')};names={p.get('名称'):k for k,p in meetings.items()};assigned={};visiting=set();ordered=[];invalid=set()
    def predecessors(key):
        p=meetings[key];constraints=p.get('排会约束',{})
        refs=references(constraints.get('排在之后') or p.get('排在之后'))
        result=[]
        for ref in refs:
            target=ref if ref in meetings else names.get(ref)
            if target is None:
                clean=lambda name:re.sub(r'【[^】]*】|示例城市大区|示例城市城市|示例城市|\s','',str(name))
                candidates=[k for k,v in meetings.items() if clean(v.get('名称'))==clean(ref)]
                if len(candidates)==1:target=candidates[0]
            if target is None:issues.append(f'{p.get("名称",key)}的前置会议{ref}未定位，已检查本周会议与名称别名。');invalid.add(key)
            else:result.append(target)
        return result
    def visit(key):
        if key in visiting:invalid.update(visiting);issues.append('会议先后关系存在循环，需管理员核对。');return
        if key in ordered:return
        visiting.add(key)
        for dependency in predecessors(key):visit(dependency)
        visiting.discard(key)
        if key not in ordered:ordered.append(key)
    for key in sorted(meetings,key=lambda k:(not bool(meetings[k].get('固定时间')),k)):visit(key)
    blocks=[(d,t,minute(a),minute(b)) for d,t,a,b in state.get('blocks',[]) if a and b]
    def inspect(key,p,day,start,duration):
        end=start+duration;participants=people(p.get('重点参会人') or p.get('必须参会人'));hard=[];pending=[]
        constraints=p.get('排会约束',{})
        for dep in predecessors(key):
            earlier=assigned.get(dep)
            if not earlier:hard.append('前置会议尚未排入')
            elif (day,start)<(earlier['date'],minute(earlier['end'])):hard.append('未满足排在前置会议之后')
        for item in constraints.get('不可用时段',[]):
            if item.get('日期')==day and overlaps(start,end,minute(item['开始']),minute(item['结束'])):hard.append('处于已指定不可用时段')
        for person,slots in rules.get('重点人员忙闲',{}).items():
            if person not in participants:continue
            for slot in slots:
                if slot['日期']==day and overlaps(start,end,minute(slot['开始']),minute(slot['结束'])):hard.append(person+'原生日程冲突')
        for other in rows:
            if other['date']!=day or not overlaps(start,end,minute(other['start']),minute(other['end'])):continue
            shared=participants&people(meetings[other['id']].get('重点参会人') or meetings[other['id']].get('必须参会人'))
            same_room=room_key(p.get('拟用地点')) and room_key(p.get('拟用地点'))==room_key(other.get('room'))
            allowed=other['id'] in references(p.get('允许重叠会议'))
            if same_room:hard.append('与'+other['title']+'会议地点冲突')
            elif shared and not allowed:hard.append('与'+other['title']+'重点参会人冲突：'+'、'.join(sorted(shared)))
            elif not allowed:pending.append({'类型':'示例城市会议并行','对象':other['id'],'名称':other['title'],'人员':sorted(shared)})
        authorized=p.get('允许与BU并行') is True and bool(p.get('本次授权') or p.get('并行授权已核对'))
        for bday,title,a,b in blocks:
            if bday!=day or not overlaps(start,end,a,b):continue
            if authorized:
                continue
            scope=rules.get('BU参会范围',{}).get(day+' '+title,{})
            if scope.get('已核实') is True and isinstance(scope.get('参会人'),list):
                attendees=p.get('必须参会人') or []
                attendees=set(attendees if isinstance(attendees,list) else re.split('[、，,；;]',attendees))
                if not attendees&set(scope['参会人']):continue
            required=bu_required(title);shared=required&participants
            if shared:hard.append('BU'+title+'需要'+'、'.join(sorted(shared))+'参加')
            pending.append({'类型':'BU时间重叠','名称':title,'人员':sorted(shared),'参会范围':'已知示例成员006必到' if required else '其余人员要求待补充'})
        return hard,pending
    for key in ordered:
        p=meetings[key];title=p.get('名称') or key;duration=p.get('时长分钟');fixed=p.get('固定时间');constraints=p.get('排会约束',{})
        authorized=p.get('允许与BU并行') is True and bool(p.get('本次授权') or p.get('并行授权已核对'))
        if key in invalid:continue
        if p.get('阶段规则')==POLICY and stage(p,state['week'])!='待安排' and key not in state.get('资料试排会议',[]):issues.append(title+'资料尚未确认，仍处于待核对阶段。');continue
        if p.get('状态') not in ('待安排','待核对','已提报，待排会','已审批，待排会','预排期输入，待管理员核对'):issues.append(title+'尚未具备排期输入状态。');continue
        if not p.get('必须参会人') or type(duration) is not int or not 1<=duration<=section('planning')['max_duration_minutes']:issues.append(title+'需确认参会名单或时长。');continue
        if p.get('不可用时段') and not constraints.get('不可用时段'):issues.append(title+'含未结构化的不可用时段，请管理员核对。');continue
        limit=minute(p.get('最晚结束') or section('planning')['latest_end']);pref=p.get('偏好时间')
        windows=rules.get('可排时段') or section('planning')['windows']
        if rules.get('上午结束'):windows=[{'开始':rules.get('上午开始','09:00'),'结束':rules['上午结束']}]+windows
        base_windows=list(windows)
        if pref in ('上午','周一上午'):windows=[w for w in windows if minute(w['开始'])<720]
        if pref in ('下午','周一下午'):windows=[{**w,'开始':clock(max(720,minute(w['开始'])))} for w in windows if minute(w['结束'])>720]
        if not windows and constraints.get('默认时段可调整'):
            windows=base_windows;explanations.append(title+'：默认意向时段当前无可排窗口，已按可调整默认改用本周实际可排时段。')
        if not windows:issues.append(title+'的可排上午边界尚未指定，请管理员核对。');continue
        allowed_dates=constraints.get('允许日期') or dates
        if pref in ('周一下午','周一上午'):allowed_dates=dates[:1]
        preferred_day=constraints.get('意向日期') or (allowed_dates[0] if len(allowed_dates)==1 else None)
        if constraints.get('默认日期可调整'):allowed_dates=dates
        allowed_dates=[d for d in allowed_dates if week<=date.fromisoformat(d)<week+timedelta(days=7)]
        starts=[(d,t) for d in allowed_dates for w in windows for t in range(minute(w['开始']),min(minute(w['结束']),limit)-duration+1,section('planning')['step_minutes'])]
        ranked=[]
        for day,start in starts:
            hard,pending=inspect(key,p,day,start,duration)
            if not hard:ranked.append((len(pending),day,start,pending))
        if not ranked and constraints.get('默认时段可调整') and windows!=base_windows:
            starts=[(d,t) for d in allowed_dates for w in base_windows for t in range(minute(w['开始']),min(minute(w['结束']),limit)-duration+1,section('planning')['step_minutes'])]
            for day,start in starts:
                hard,pending=inspect(key,p,day,start,duration)
                if not hard:ranked.append((len(pending),day,start,pending))
            if ranked:explanations.append(title+'：默认时段无满足硬约束的方案，已继续搜索获授权的其他时段。')
        ranked.sort(key=lambda r:(r[0],bool(preferred_day and r[1]!=preferred_day),r[1],r[2]))
        if fixed and re.fullmatch(r'\d{4}-\d{2}-\d{2}',str(fixed)):
            # A requested day is a real constraint, not an invalid fixed clock time.
            requested=str(fixed)
            ranked=[item for item in ranked if item[1]==requested]
            fixed=None
        if fixed:
            match=re.fullmatch(r'(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})',str(fixed))
            if not match:issues.append(title+'固定时间需明确日期和开始时间。');continue
            day,start=match[1],minute(match[2])
            if not week<=date.fromisoformat(day)<week+timedelta(days=7) or start+duration>limit:issues.append(title+'固定时间不在目标周或超过最晚结束。');continue
            hard,pending=inspect(key,p,day,start,duration)
            if hard:
                if (p.get('允许自动调整时间') is True or constraints.get('允许自动调整时间') is True) and ranked:
                    reason='；'.join(hard);_,day,start,pending=ranked[0];hard=[]
                    explanations.append(title+'：原时段冲突（'+reason+'），已按明确的自动调整授权搜索可排时段，改排'+day+' '+clock(start)+'—'+clock(start+duration)+'。')
                else:
                    issues.append(title+'：'+'；'.join(hard)+'。已搜索其他可行时段；修改明确固定时间须先核对授权。')
                    alternatives.extend({'会议编号':key,'日期':d,'开始':clock(t),'结束':clock(t+duration),'需提报人确认':True,'待核对':pending_alt} for _,d,t,pending_alt in ranked[:3])
        elif ranked:
            _,day,start,pending=ranked[0];hard=[]
        else:issues.append(title+'已搜索本周全部获授权的日期和可排时段，未找到满足人员、地点、先后及时间约束的方案；需要扩大可排范围或确认调整固定条件。');continue
        if pending:
            conflicts.extend({'会议编号':key,'日期':day,'开始':clock(start),'结束':clock(start+duration),'需管理员确认':True,**item} for item in pending)
            issues.append(title+'与其他会议时间重叠，请管理员确认调整或允许重叠。')
            for item in pending:
                explanations.append(title+'：'+day+' '+clock(start)+'—'+clock(start+duration)+'与'+('BU' if item.get('类型')=='BU时间重叠' else '')+str(item.get('名称'))+'重叠；'+str(item.get('参会范围') or '本场并行条件尚未核实')+'，未把未知人员范围当作无冲突。')
            if fixed and not any(a['会议编号']==key for a in alternatives):
                alternatives.extend({'会议编号':key,'日期':d,'开始':clock(t),'结束':clock(t+duration),'需提报人确认':True,'待核对':pending_alt} for _,d,t,pending_alt in ranked[:3] if (d,t)!=(day,start))
        row={'id':key,'title':title,'date':day,'start':clock(start),'end':clock(start+duration),'room':p.get('拟用地点') or '待确认','attendees':p['必须参会人'],'需核对':bool(hard or pending)}
        rows.append(row);assigned[key]=row
        if preferred_day and day!=preferred_day:explanations.append(title+'：默认意向日期'+preferred_day+'存在冲突或可排条件不足，已按可调整默认改排'+day+'，未更改任何明确固定日期。')
        if not fixed:explanations.append(title+'：比较'+str(len(starts))+'个授权范围内的候选时段，按人员及地点无冲突优先，选择'+day+' '+clock(start)+'—'+clock(start+duration)+'。')
        if authorized and any(bday==day and overlaps(start,start+duration,a,b) for bday,_,a,b in blocks):explanations.append(title+'：与BU并行，依据管理员已核实的本次并行授权。')
        for bday,btitle,a,b in blocks:
            scope=rules.get('BU参会范围',{}).get(day+' '+btitle,{})
            if bday==day and overlaps(start,start+duration,a,b) and scope.get('已核实') is True and not hard and not pending:explanations.append(title+'：与BU'+btitle+'重叠；已核实参会范围及本场人员约束，无共同必到人员冲突。')
    visible={r['id'] for r in rows}
    unplaced=[{'id':k,'title':p.get('名称') or k,'reason':'；'.join(i for i in issues if str(p.get('名称') or k) in i) or '尚需核实排期条件','owner':p.get('负责人'),'attendees':p.get('必须参会人')} for k,p in meetings.items() if k not in visible and (p.get('阶段规则')!=POLICY or stage(p,state['week'])=='待安排') and p.get('状态') in ('待安排','待核对','已提报，待排会','已审批，待排会','预排期输入，待管理员核对')]
    return {'rows':sorted(rows,key=lambda r:(r['date'],r['start'])),'issues':list(dict.fromkeys(issues)),'conflicts':conflicts,'alternatives':alternatives,'unplaced':unplaced,'planning_notes':list(dict.fromkeys(explanations))}
