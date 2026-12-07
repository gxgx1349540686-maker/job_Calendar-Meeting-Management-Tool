"""Durable native rebuild, administrator review, atomic switch and cleanup backlog."""
from message_templates import render as _message
import calendar,copy,hashlib,json,re
from datetime import date,timedelta
from smartsheet_migration import CLIBackend,semantic

VERSION='2026-11-30.migration2'

def initialize(db):
    db.executescript('''CREATE TABLE IF NOT EXISTS operations_migrations(
      slot TEXT PRIMARY KEY,stage TEXT,old_state TEXT,new_state TEXT,snapshot TEXT,source_digest TEXT,format_digest TEXT,review TEXT,detail TEXT);
    CREATE TABLE IF NOT EXISTS operations_migration_effects(slot TEXT,step TEXT,state TEXT,receipt TEXT,PRIMARY KEY(slot,step));
    CREATE TABLE IF NOT EXISTS operations_migration_archive(slot TEXT PRIMARY KEY,payload TEXT);
    CREATE TABLE IF NOT EXISTS operations_migration_replies(mid TEXT PRIMARY KEY,reply TEXT);''');db.commit()

def digest(value):return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()

def effect(db,slot,step,fn):
    old=db.execute('SELECT state,receipt FROM operations_migration_effects WHERE slot=? AND step=?',(slot,step)).fetchone()
    if old:
        if old[0]=='已确认':return json.loads(old[1])
        raise ValueError('上次'+step.split(':')[0]+'结果待核对，不重复执行')
    with db:db.execute('INSERT INTO operations_migration_effects VALUES(?,?,?,?)',(slot,step,'结果待核对',''))
    try:result=fn()
    except Exception as error:
        if str(getattr(error,'code',''))=='640027':
            with db:db.execute('UPDATE operations_migration_effects SET state=?,receipt=? WHERE slot=? AND step=?',('接口明确拒绝',json.dumps({'error_code':'640027'}),slot,step))
        raise
    if not isinstance(result,dict):raise ValueError('迁移操作未返回可核验结果')
    if result.get('errcode',0) or result.get('success') is False or result.get('error'):raise ValueError('迁移操作未返回成功')
    receipt={k:result[k] for k in ('docid','url','errcode','errmsg') if k in result}
    with db:db.execute('UPDATE operations_migration_effects SET state=?,receipt=? WHERE slot=? AND step=?',('已确认',json.dumps(receipt,ensure_ascii=False),slot,step))
    return receipt

def project(source,today):
    """Keep column structure; archive old values locally and hide old progress columns."""
    expected=copy.deepcopy(source);month=today.month-2;year=today.year
    if month<=0:month+=12;year-=1
    cutoff=date(year,month,min(today.day,calendar.monthrange(year,month)[1]))
    from operations_progress import column_date
    for sheet in expected['sheets']:
        old=[]
        for f in sheet['fields']:
            label=f['field_title'];day=column_date(label,today) if '进展' in label else None
            if day and day+timedelta(days=6-day.weekday())<cutoff:old.append(label)
        for row in sheet['rows']:
            for field in old:row[field]=''
        for view in sheet['views']:
            visibility=view.setdefault('property',{}).setdefault('field_visibility',{})
            for field in old:visibility[field]=False
    return expected

def backend(workflow):return getattr(workflow,'table_migration_backend',None) or CLIBackend(workflow.ledgers['运营'])

def prepare(workflow,slot,today):
    db=workflow.db;initialize(db);ledger=workflow.ledgers['运营'];existing=db.execute('SELECT stage FROM operations_migrations WHERE slot=?',(slot,)).fetchone()
    if existing:return existing[0]
    backlog=db.execute("SELECT slot,stage FROM operations_migrations WHERE stage!='已完成' ORDER BY slot LIMIT 1").fetchone()
    if backlog:return '已有迁移或旧表清理未完成，未重复创建新表'
    provider=backend(workflow);old=ledger.ensure();source=provider.snapshot(old['docid'])
    if source['name']!=ledger.title:raise ValueError('原表标题与当前有效台账不符，未创建')
    primary=next((s for s in source['sheets'] if s['title']==old['sheet_title'] and s['type']=='smartsheet'),None)
    if not primary:raise ValueError('原表缺少当前事项子表，未创建')
    ids=[r.get('事项编号') for r in primary['rows']]
    if any(not i for i in ids) or len(ids)!=len(set(ids)):raise ValueError('原表存在缺失或重复事项编号，先核对身份，未创建新表')
    expected=project(source,today);expected['primary']=primary['title'];fingerprint=digest(semantic(source));format_copy=semantic(expected)
    for s in format_copy:s.pop('rows')
    with db:
        db.execute('INSERT INTO operations_migration_archive VALUES(?,?)',(slot,json.dumps(source,ensure_ascii=False)))
        db.execute('INSERT INTO operations_migrations VALUES(?,?,?,?,?,?,?,?,?)',(slot,'新表创建中',json.dumps(old,ensure_ascii=False),'{}',json.dumps(expected,ensure_ascii=False),fingerprint,digest(format_copy),'{}',''))
    try:
        new=effect(db,slot,'create',lambda:provider.create(ledger.title+'-迁移核对-'+slot,next(s for s in expected['sheets'] if s['title']==primary['title'])))
        if not new.get('docid') or new['docid']==old['docid']:raise ValueError('未返回独立新表编号；创建结果需核对')
        with db:db.execute('UPDATE operations_migrations SET new_state=?,stage=? WHERE slot=?',(json.dumps({**old,**new},ensure_ascii=False),'新表数据迁移中',slot))
        complete_staging(workflow,slot)
    except Exception as error:
        with db:db.execute('UPDATE operations_migrations SET stage=?,detail=? WHERE slot=?',('迁移结果待核对',str(error),slot))
        raise
    return '待格式权限核对'

def complete_staging(workflow,slot):
    db=workflow.db;row=db.execute('SELECT old_state,new_state,snapshot,source_digest FROM operations_migrations WHERE slot=?',(slot,)).fetchone()
    old,new,expected=map(json.loads,row[:3]);provider=backend(workflow)
    provider.populate(new['docid'],expected,lambda step,fn:effect(db,slot,step,fn))
    if semantic(provider.snapshot(new['docid']))!=semantic(expected):raise ValueError('新表数据或可读取格式配置未通过逐项回读；原表继续使用')
    effect(db,slot,'administrator-access',lambda:provider.grant_administrator(new['docid']))
    if digest(semantic(provider.snapshot(old['docid'])))!=row[3]:raise ValueError('迁移期间原表发生变化，需要刷新新表后重新核对')
    with db:db.execute('UPDATE operations_migrations SET stage=?,detail=? WHERE slot=?',('待格式权限核对','数据、字段、视图及图表已回读；列宽、行高及共享权限仍需管理员实看核对',slot))

def resume(workflow,slot):
    """Resume a proven rejected operation with corrected parameters, never an unknown send."""
    db=workflow.db;initialize(db);row=db.execute('SELECT stage,new_state,snapshot,detail FROM operations_migrations WHERE slot=?',(slot,)).fetchone()
    if not row or row[0]!='迁移结果待核对':return '该迁移当前不需要恢复。'
    new=json.loads(row[1]);expected=json.loads(row[2])
    if not new.get('docid'):return '建表结果未知，先核对实际文档，不能重复创建。'
    pending=db.execute("SELECT step FROM operations_migration_effects WHERE slot=? AND state='结果待核对'",(slot,)).fetchall()
    # Compatibility for the first observed 640027 response, before explicit rejection receipts existed.
    if pending and '640027' in row[3] and all(step.startswith('view:') for step, in pending):
        actual=backend(workflow).snapshot(new['docid']);types={s['title']:[v['view_type'] for v in s['views']] for s in actual['sheets']}
        if all(types.get(s['title'])==[v['view_type'] for v in s['views']] for s in expected['sheets'] if s['type']=='smartsheet'):
            with db:
                for step, in pending:db.execute('UPDATE operations_migration_effects SET state=?,receipt=? WHERE slot=? AND step=?',('接口明确拒绝',json.dumps({'error_code':'640027','checked_view_type':True}),slot,step))
    if db.execute("SELECT 1 FROM operations_migration_effects WHERE slot=? AND state='结果待核对'",(slot,)).fetchone():return '仍有结果未知的操作，已停止恢复，先核查回执。'
    try:complete_staging(workflow,slot)
    except Exception as error:
        with db:db.execute('UPDATE operations_migrations SET stage=?,detail=? WHERE slot=?',('迁移结果待核对',str(error),slot))
        raise
    return notice(db,slot)

def notice(db,slot):
    row=db.execute('SELECT stage,new_state,detail FROM operations_migrations WHERE slot=?',(slot,)).fetchone()
    if not row:return ''
    stage,raw,detail=row;new=json.loads(raw)
    if stage=='待格式权限核对':
        return _message('operations_migration.notice_01', p0=new.get('url', ''))
    if stage=='已切换待清理旧表':return _message('operations_migration.notice_02', p0=new.get('url', ''))
    return _message('operations_migration.notice_03', p0=detail)

def switch(workflow,slot,*,format_ok=False,permissions_ok=False,source='',commit=True):
    db=workflow.db;initialize(db);row=db.execute('SELECT stage,old_state,new_state,snapshot,source_digest,review FROM operations_migrations WHERE slot=?',(slot,)).fetchone()
    if not row:return '没有待切换的新表。'
    if row[0]=='已切换待清理旧表':return notice(db,slot)
    if row[0]!='待格式权限核对':return '当前迁移尚未通过核对，未切换；请先处理已记录的问题。'
    old=json.loads(row[1]);new=json.loads(row[2]);expected=json.loads(row[3]);review=json.loads(row[5]);provider=backend(workflow);ledger=workflow.ledgers['运营']
    review.update({k:True for k,v in [('format',format_ok),('permissions',permissions_ok)] if v})
    if not commit:
        with db:db.execute('UPDATE operations_migrations SET review=? WHERE slot=?',(json.dumps(review),slot))
        return '已保存本次格式或权限核对，尚未切换；可以继续核对另一项，或明确要求切换使用新表。'
    if not (review.get('format') and review.get('permissions')):
        with db:db.execute('UPDATE operations_migrations SET review=? WHERE slot=?',(json.dumps(review),slot))
        return '已保存本次核对；仍需明确确认新表格式和共享权限均一致，当前原表继续使用。'
    if ledger.ensure()['docid']!=old['docid']:return '有效台账引用已变化，未覆盖当前引用。'
    if digest(semantic(provider.snapshot(old['docid'])))!=row[4]:return '原表资料已变化，不能切换旧快照。请刷新迁移后重新核对；当前仍使用原表。'
    if semantic(provider.snapshot(new['docid']))!=semantic(expected):return '新表内容或配置已变化，未按旧核对结果切换。'
    # Record intent before each external change; unknown results are never replayed.
    with db:db.execute('UPDATE operations_migrations SET stage=?,review=? WHERE slot=?',('切换结果待核对',json.dumps({**review,'source':source}),slot))
    try:
        effect(db,slot,'rename-old',lambda:provider.rename(old['docid'],ledger.title+'-待清理-'+slot))
        effect(db,slot,'rename-new',lambda:provider.rename(new['docid'],ledger.title))
        if provider.snapshot(new['docid'])['name']!=ledger.title:raise ValueError('新表改名未通过回读，原引用保留')
        state_path=ledger.root/f'ledger-state{ledger.suffix}.json'
        if json.loads(state_path.read_text('utf-8-sig'))['docid']!=old['docid']:raise ValueError('切换前引用已变化，未覆盖')
        temp=state_path.with_suffix('.migration.tmp');temp.write_text(json.dumps(new,ensure_ascii=False),'utf-8');temp.replace(state_path)
        with db:db.execute('UPDATE operations_migrations SET stage=?,detail=? WHERE slot=?',('已切换待清理旧表','新表引用已切换；整表删除需要客户端或后续真实删除接口，禁止把改名当删除',slot))
    except Exception as error:
        with db:db.execute('UPDATE operations_migrations SET detail=? WHERE slot=?',(str(error),slot))
        raise
    return notice(db,slot)

def refresh(workflow,slot,today):
    db=workflow.db;row=db.execute('SELECT stage,old_state,new_state FROM operations_migrations WHERE slot=?',(slot,)).fetchone()
    if not row or row[0] not in ('待格式权限核对','迁移结果待核对'):return '该迁移当前不能直接刷新，请先核查上次结果。'
    if db.execute("SELECT 1 FROM operations_migration_effects WHERE slot=? AND state!='已确认'",(slot,)).fetchone():return '上次迁移仍有未知操作，需先核对回执，当前不重复写入或创建。'
    old=json.loads(row[1]);new=json.loads(row[2]);provider=backend(workflow)
    if not new.get('docid') or workflow.ledgers['运营'].ensure()['docid']!=old.get('docid'):return '没有可安全刷新的迁移新表，当前引用保留。'
    source=provider.snapshot(old['docid']);expected=project(source,today);revision=digest(semantic(source))
    with db:db.execute('UPDATE operations_migrations SET stage=?,review=? WHERE slot=?',('新表刷新中','{}',slot))
    try:
        provider.refresh(new['docid'],expected,lambda step,fn:effect(db,slot,revision+':'+step,fn))
        if semantic(provider.snapshot(new['docid']))!=semantic(expected) or digest(semantic(provider.snapshot(old['docid'])))!=revision:raise ValueError('刷新回读或来源并发校验未通过')
        with db:
            db.execute('UPDATE operations_migrations SET stage=?,snapshot=?,source_digest=?,detail=? WHERE slot=?',('待格式权限核对',json.dumps(expected,ensure_ascii=False),revision,'已刷新原迁移新表，未创建额外副本；请核对最新资料',slot))
            db.execute('INSERT OR REPLACE INTO operations_migration_archive VALUES(?,?)',(slot+':'+revision,json.dumps(source,ensure_ascii=False)))
    except Exception as error:
        with db:db.execute('UPDATE operations_migrations SET stage=?,detail=? WHERE slot=?',('迁移结果待核对',str(error),slot))
        raise
    return notice(db,slot)

def confirm_cleanup(workflow,uid,slot,source,raw):
    from scheduling_graph import ADMIN
    if uid!=ADMIN:return '旧表清理仅接受管理员确认。'
    db=workflow.db;row=db.execute('SELECT stage,old_state,new_state,review FROM operations_migrations WHERE slot=?',(slot,)).fetchone()
    if not row or row[0]!='已切换待清理旧表':return '当前没有等待清理确认的旧表。'
    old=json.loads(row[1]);new=json.loads(row[2])
    if workflow.ledgers['运营'].ensure()['docid']!=new['docid'] or new['docid']==old['docid']:return '有效台账引用尚未核实，未关闭清理任务。'
    review=json.loads(row[3]);review['cleanup']={'source':'管理员人工完成反馈','message':source,'raw':raw}
    with db:db.execute('UPDATE operations_migrations SET stage=?,review=?,detail=? WHERE slot=?',('已完成',json.dumps(review,ensure_ascii=False),'管理员确认已在客户端删除旧表；非CLI删除回执，容量以账号页面为准',slot))
    return '已记录管理员完成旧表删除的反馈，解除下一周轮换限制；这不是CLI删除回执，容量释放仍以账号页面为准。'

async def tick(workflow,bot,current):
    db=workflow.db;initialize(db)
    from operations_rebuild import due
    slot=due(current).date().isoformat()
    pending=db.execute("SELECT slot FROM operations_migrations WHERE stage!='已完成' ORDER BY slot LIMIT 1").fetchone()
    if pending:slot=pending[0]
    elif not db.execute('SELECT 1 FROM operations_migrations WHERE slot=?',(slot,)).fetchone():
        try:prepare(workflow,slot,current.date())
        except Exception as error:
            if not db.execute('SELECT 1 FROM operations_migrations WHERE slot=?',(slot,)).fetchone():
                with db:db.execute('INSERT INTO operations_migrations VALUES(?,?,?,?,?,?,?,?,?)',(slot,'迁移预检未通过','{}','{}','{}','','','{}',str(error)))
    row=db.execute('SELECT stage FROM operations_migrations WHERE slot=?',(slot,)).fetchone()
    if not row or row[0]=='已完成':return
    from operations_automation import deliver
    from scheduling_graph import ADMIN
    try:await deliver(db,bot,'migration2:'+slot+':'+row[0],ADMIN,notice(db,slot))
    except Exception:pass

async def handle(workflow,uid,mid,text):
    from scheduling_graph import ADMIN
    if uid!=ADMIN or not re.search('迁移|新表|旧表|格式|权限|切换|清理',text):return None
    db=workflow.db;initialize(db);old=db.execute('SELECT reply FROM operations_migration_replies WHERE mid=?',(mid,)).fetchone()
    if old:return old[0]
    rows=db.execute("SELECT slot,stage FROM operations_migrations WHERE stage!='已完成'").fetchall()
    if not rows:return None
    result=await workflow.extract('判断是否针对事项表迁移回复，返回 {"相关":false,"格式已核对":false,"权限已核对":false,"切换":false,"刷新":false,"恢复":false,"已删除旧表":false,"说明":""}。只认可管理员已完成核对的明确事实；收到、将核对、假设、否定、询问都不能确认。只有明确要求使用新表才切换；格式和共享权限分别判断。刷新仅更新已有迁移新表，不建额外副本；明确要求继续已修复、已核对结果的中断迁移时用恢复，不等于切换。已删除旧表只能指管理员明确已在客户端完成删除，改名/隐藏/准备删除不是删除。不要把日程图格式或会议权限当成事项表核对。',text,{'待核对事项表迁移':rows})
    if result.get('相关') is not True:return None
    if len(rows)!=1:return '存在多份迁移记录，请明确需要核对的新表。'
    from approval_guard import constrain
    if constrain(text,'通过')[0]!='通过' or re.search('不一致|有问题|还没核对|尚未核对|未删除|没(?:有)?删除|尚未删除|还没清理|未清理|没有清理|[？?]',text):return '已保留你的意见，当前不切换；原表继续使用。'
    slot=rows[0][0]
    if result.get('刷新') is True:
        from meeting_policy import datetime,TZ
        answer=refresh(workflow,slot,datetime.now(TZ).date())
    elif result.get('恢复') is True:answer=resume(workflow,slot)
    elif result.get('已删除旧表') is True and re.search('已(?:经)?删除|已(?:经)?清理|删除(?:完|了)|清理(?:完|了)',text):answer=confirm_cleanup(workflow,uid,slot,mid,text)
    elif any(result.get(k) is True for k in ('切换','格式已核对','权限已核对')):answer=switch(workflow,slot,format_ok=result.get('格式已核对') is True,permissions_ok=result.get('权限已核对') is True,source=mid,commit=result.get('切换') is True)
    else:answer=notice(db,slot)
    with db:db.execute('INSERT OR IGNORE INTO operations_migration_replies VALUES(?,?)',(mid,answer))
    return answer
