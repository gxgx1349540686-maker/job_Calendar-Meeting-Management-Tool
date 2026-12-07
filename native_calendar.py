"""Approved enterprise-calendar invites with identity checks and write receipts."""
from message_templates import render as _message
import json,re,hashlib
from datetime import datetime,timedelta
from scheduling_graph import ADMIN

def initialize(db):
    db.execute('CREATE TABLE IF NOT EXISTS native_calendar_links(meeting TEXT PRIMARY KEY,schedule_id TEXT,payload TEXT,state TEXT,revision TEXT)');db.commit()
    db.execute('CREATE TABLE IF NOT EXISTS native_calendar_additions(meeting TEXT,userid TEXT,role TEXT,source TEXT,PRIMARY KEY(meeting,userid))');db.commit()
    db.execute('CREATE TABLE IF NOT EXISTS calendar_booking_blocks(meeting TEXT PRIMARY KEY,reason TEXT,payload TEXT,state TEXT)');db.commit()

def additional_members(db,key,ids):
    initialize(db)
    return sorted(set(ids)|{uid for uid, in db.execute('SELECT userid FROM native_calendar_additions WHERE meeting=?',(key,))})

def cli(workflow,verb,payload):
    return workflow.ledgers['运营'].cli(['calendar','schedules',*verb.split(),'--json',json.dumps(payload,ensure_ascii=False)])

def resolve(workflow,attendees,*,meeting_title=''):
    from special_inquiries import contacts
    known=contacts(workflow.db)
    from attendance_policy import calendar_attendees
    names=calendar_attendees(attendees,meeting_title)['names']
    ids=[];unresolved=[]
    for name in names:
        if not isinstance(name,str) or name.startswith('woHi') or any(x in name for x in ('全体','各','所有','及','和','大于','低于')):
            unresolved.append(str(name));continue
        if name in known:ids.append(known[name]);continue
        try:response=workflow.ledgers['运营'].cli(['contact','users','search','--keywords',name,'--search-mode','list'])
        except Exception as error:
            unresolved.append(name+'（通讯录查询未获成功）');continue
        data=response.get('data',response);users=data.get('users') or data.get('user_list') or []
        matches={u.get('userid') for u in users if re.split(r'[(（]',u.get('name',''),maxsplit=1)[0].strip()==name and u.get('userid')}
        if len(matches)==1:ids.append(next(iter(matches)))
        else:unresolved.append(name)
    return sorted(set(ids)),unresolved

def combined_attendees(required,online):
    def values(v):return v if isinstance(v,list) else ([v] if v else [])
    return '、'.join(str(v) for v in values(required)+values(online))

def prepare(workflow,uid,week,key=None):
    if uid!=ADMIN:return _message('native_calendar.prepare_01')
    from action_review import offer,initialize as actions
    from meeting_fields import normalize
    db=workflow.db;initialize(db);actions(db)
    latest=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
    if not latest:return _message('native_calendar.prepare_02')
    rows=[]
    for meeting,raw in db.execute('SELECT id,payload FROM meetings WHERE week=?',(week,)):
        if key and meeting!=key:continue
        p=normalize(json.loads(raw),week)
        match=re.fullmatch(r'(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2})',str(p.get('固定时间') or ''))
        duration=p.get('时长分钟')
        if not match or type(duration) is not int or not 1<=duration<=480:
            rows.append({'会议编号':meeting,'名称':p.get('名称') or meeting,'缺少时间':True});continue
        start=datetime.strptime(match[0],'%Y-%m-%d %H:%M');end=start+timedelta(minutes=duration)
        rows.append({'会议编号':meeting,'名称':p.get('名称') or meeting,'日期':match[1],'开始':match[2],'结束':end.strftime('%H:%M'),'参会人':p.get('必须参会人'),'线上参会人':p.get('线上参会人'),'地点':p.get('拟用地点'),'负责人':p.get('负责人'),'议题':p.get('议题',[]),'原文指纹':hashlib.sha256(raw.encode()).hexdigest()})
    if not rows:return _message('native_calendar.prepare_03')
    answers=[]
    for row in rows:
        if row.get('缺少时间'):answers.append(_message('native_calendar.prepare_04', p0=row['名称']));continue
        from attendance_policy import apply
        current=apply({'名称':row['名称'],'必须参会人':row.get('参会人'),'线上参会人':row.get('线上参会人')})
        from attendance_policy import calendar_attendees
        scope=calendar_attendees(combined_attendees(current.get('必须参会人'),current.get('线上参会人')),row['名称'])
        ids,unknown=resolve(workflow,scope['names'])
        ids=additional_members(db,row['会议编号'],ids)
        extra=[person for person, in db.execute('SELECT userid FROM native_calendar_additions WHERE meeting=?',(row['会议编号'],))]
        from business_identity import KNOWN_NAMES
        extra_names=[KNOWN_NAMES.get(person,person) for person in extra]
        if unknown or not ids:
            with db:db.execute('INSERT OR REPLACE INTO calendar_booking_blocks VALUES(?,?,?,?)',(row['会议编号'],'参与人范围尚未完整核实',json.dumps({'未知人员或范围':unknown,'已解析范围':scope,'会议':row},ensure_ascii=False),'待补充完整名单'))
            answers.append(_message('native_calendar.prepare_05', p0=str(row['名称']), p1='、'.join(unknown)));continue
        if not all(row.get(k) for k in ('日期','开始','结束')):answers.append(_message('native_calendar.prepare_06', p0=row['名称']));continue
        payload={'subject':row['名称'],'begin_time':row['日期']+' '+row['开始']+':00','end_time':row['日期']+' '+row['结束']+':00','location':row.get('地点') or _message('common.pending'),'description':_message('native_calendar.prepare_07', p0=str(row.get('负责人') or _message('common.pending'))),'attendees':[{'userid':u} for u in ids],'timezone':{'timezone_id':'Asia/Shanghai'},'is_all_day':False,'allow_self_join':False,'reminders':{'is_remind':False,'reminder_time':[]}}
        params={'周一日期':week,'排布版本':latest[0],'会议编号':row['会议编号'],'日程':payload,'原文指纹':row['原文指纹']}
        n=offer(db,uid,'创建企业日程',params,json.dumps(payload,ensure_ascii=False))
        answers.append(_message('native_calendar.prepare_10', p0=f'{n}', p1=f"{row['名称']}", p2=f"{payload['begin_time']}", p3=f"{payload['end_time']}", p4=f'{len(ids)}', p5='、'.join(scope['names']), p6=_message('native_calendar.prepare_08', p0='、'.join(extra_names)) if extra_names else '', p7=_message('native_calendar.prepare_09', p0='；'.join(scope['display_only'])) if scope['display_only'] else ''))
    return '\n'.join(answers)

def execute(workflow,uid,p):
    if uid!=ADMIN:raise ValueError('仅管理员可确认邀请')
    db=workflow.db;initialize(db);week=p['周一日期'];revision=p['排布版本'];key=p['会议编号'];desired=dict(p['日程'])
    desired['attendees']=[{'userid':uid} for uid in additional_members(db,key,[item['userid'] for item in desired['attendees']])]
    latest=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
    if p.get('发布同步'):
        from publication_calendar import enabled,authorized
        if not enabled(workflow) or not authorized(db,week,revision,p.get('发布编号')):raise ValueError('未核实本版群发布成功，未同步日程')
    elif not latest or latest[0]!=revision:raise ValueError('排布版本已变化，未创建日程')
    if p.get('原文指纹'):
        current=db.execute('SELECT payload FROM meetings WHERE id=? AND week=?',(key,week)).fetchone()
        if not current or hashlib.sha256(current[0].encode()).hexdigest()!=p['原文指纹']:raise ValueError('会议资料已变化，未执行旧预约预览')
    previous=db.execute('SELECT schedule_id,payload,state FROM native_calendar_links WHERE meeting=?',(key,)).fetchone()
    raw=json.dumps(desired,ensure_ascii=False,sort_keys=True)
    remote_before=None
    if previous and p.get('发布同步') and previous[0] and previous[2]!='已取消并核验':
        # A read is safe after an uncertain write. Never issue another write on mismatch.
        response=cli(workflow,'get',{'schedule_ids':[previous[0]]})
        records=response.get('schedule_list') or response.get('data',{}).get('schedule_list') or []
        actual=next((r for r in records if r.get('schedule_id')==previous[0]),None)
        if matches(actual,desired):
            with db:db.execute("UPDATE native_calendar_links SET payload=?,state='已核验',revision=? WHERE meeting=?",(raw,revision,key))
            return '企业微信日程已回读一致，未重复邀请。'
        if previous[2]!='已核验':raise ValueError('上次日程结果尚未核实一致，已保留编号，未重复写入')
        if not actual:raise ValueError('已有日程在平台回读中未找到，请管理员核对，未重新创建')
        remote_before=actual
    if previous and previous[2]!='已核验':raise ValueError('上次原生日程写入结果待核查，不重复创建')
    if previous and previous[1]==raw and not p.get('发布同步'):return '本会议原生日程已创建并核验，未重复邀请。'
    with db:db.execute('INSERT OR REPLACE INTO native_calendar_links VALUES(?,?,?,?,?)',(key,previous[0] if previous else '',raw,'写入结果待核查',revision))
    if previous:
        old=remote_before or json.loads(previous[1]);oldids={x['userid'] if isinstance(x,dict) else x for x in old['attendees']};newids={x['userid'] for x in desired['attendees']}
        request={k:v for k,v in desired.items() if k not in ('attendees','timezone','is_all_day','reminders')}
        request.update({'schedule_id':previous[0],'add_attendees':[{'userid':u} for u in sorted(newids-oldids)],'remove_attendees':[{'userid':u} for u in sorted(oldids-newids)]})
        cli(workflow,'update',request);sid=previous[0]
    else:
        response=cli(workflow,'create',desired);sid=response.get('schedule_id') or response.get('data',{}).get('schedule_id')
        if not sid:raise ValueError('创建未返回日程编号，请管理员核查')
    with db:db.execute('UPDATE native_calendar_links SET schedule_id=? WHERE meeting=?',(sid,key))
    response=cli(workflow,'get',{'schedule_ids':[sid]});records=response.get('schedule_list') or response.get('data',{}).get('schedule_list') or []
    actual=next((r for r in records if r.get('schedule_id')==sid),None)
    if not matches(actual,desired):raise ValueError('日程字段或参会人回读不一致，尚不能报告成功')
    with db:db.execute("UPDATE native_calendar_links SET state='已核验' WHERE meeting=?",(key,))
    with db:db.execute("UPDATE calendar_booking_blocks SET state='已完成' WHERE meeting=?",(key,))
    return '企业微信日程已保存并回读核验，已添加对应参会人。'

def matches(actual,desired):
    if not actual or any(actual.get(k)!=desired[k] for k in ('subject','begin_time','end_time','location','description')):return False
    actualids={a.get('userid') if isinstance(a,dict) else a for a in actual.get('attendees',[])}
    return actualids=={a['userid'] for a in desired['attendees']}

def sync_existing(workflow,week,revision,key):
    """An approved post-publication change updates an existing invitation only."""
    return sync_meeting(workflow,week,revision,key)

def sync_meeting(workflow,week,revision,key,*,published=False,publication=None):
    """Share snapshot projection for existing changes and authorized published creates."""
    db=workflow.db;initialize(db)
    if published:
        from publication_calendar import enabled,authorized
        if not enabled(workflow) or not authorized(db,week,revision,publication):raise ValueError(_message('native_calendar.sync_meeting_01'))
    previous=db.execute('SELECT payload FROM native_calendar_links WHERE meeting=?',(key,)).fetchone()
    if not previous and not published:return ''
    run=db.execute('SELECT payload FROM schedule_runs WHERE week=? AND revision=?',(week,revision)).fetchone()
    state=json.loads(run[0]);meeting=dict(state['meetings'])[key]
    if meeting.get('已取消'):
        if not previous:return _message('native_calendar.sync_meeting_02')
        link=db.execute('SELECT schedule_id,state FROM native_calendar_links WHERE meeting=?',(key,)).fetchone()
        if link[1]=='已取消并核验':return _message('native_calendar.sync_meeting_03')
        if published and link[1]=='取消结果待核查':
            response=cli(workflow,'get',{'schedule_ids':[link[0]]})
            records=response.get('schedule_list',response.get('data',{}).get('schedule_list'))
            if isinstance(records,list) and not any(r.get('schedule_id')==link[0] for r in records):
                with db:db.execute("UPDATE native_calendar_links SET state='已取消并核验',revision=? WHERE meeting=?",(revision,key))
                return _message('native_calendar.sync_meeting_04')
            raise ValueError(_message('native_calendar.sync_meeting_05'))
        if link[1]!='已核验':raise ValueError(_message('native_calendar.sync_meeting_06'))
        with db:db.execute("UPDATE native_calendar_links SET state='取消结果待核查' WHERE meeting=?",(key,))
        cli(workflow,'cancel',{'schedule_id':link[0]})
        response=cli(workflow,'get',{'schedule_ids':[link[0]]})
        records=response.get('schedule_list')
        if records is None:records=response.get('data',{}).get('schedule_list')
        if not isinstance(records,list) or any(r.get('schedule_id')==link[0] for r in records):raise ValueError('取消尚未完成回读核验')
        with db:db.execute("UPDATE native_calendar_links SET state='已取消并核验',revision=? WHERE meeting=?",(revision,key))
        return _message('native_calendar.sync_meeting_07')
    row=next(r for r in state['rows'] if r['id']==key)
    from attendance_policy import apply
    current=apply({'名称':row['title'],'必须参会人':row.get('attendees'),'线上参会人':meeting.get('线上参会人')})
    desired=json.loads(previous[0]) if previous else {'timezone':{'timezone_id':'Asia/Shanghai'},'is_all_day':False,'allow_self_join':False,'reminders':{'is_remind':False,'reminder_time':[]}}
    names,unknown=resolve(workflow,combined_attendees(current.get('必须参会人'),current.get('线上参会人')),meeting_title=row['title'])
    names=additional_members(db,key,names)
    if unknown or not names:raise ValueError(_message('native_calendar.sync_meeting_08', p0='、'.join(unknown)))
    desired.update({'subject':row['title'],'begin_time':row['date']+' '+row['start']+':00','end_time':row['date']+' '+row['end']+':00','location':row.get('room') or _message('common.pending'),'description':_message('native_calendar.prepare_07', p0=str(meeting.get('负责人') or _message('common.pending'))),'attendees':[{'userid':u} for u in names]})
    return execute(workflow,ADMIN,{'周一日期':week,'排布版本':revision,'会议编号':key,'日程':desired,'发布同步':published,'发布编号':publication})
