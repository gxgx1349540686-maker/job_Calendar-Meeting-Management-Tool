"""Provider proposal -> administrator decision -> updated image and publication."""
from message_templates import render as _message
import copy,json,hashlib,re
from contextlib import closing
from pathlib import Path
from scheduling_graph import ADMIN
from action_review import initialize,offer,fingerprint

ALLOWED={'已取消','名称','固定时间','时长分钟','必须参会人','线上参会人','拟用地点','负责人','提报人','备注','参会安排','排会约束','允许与BU并行','本次授权','允许重叠会议'}
def initialize_state(db):
    initialize(db)
    db.executescript('''CREATE TABLE IF NOT EXISTS post_change_audit(id INTEGER PRIMARY KEY,action INTEGER,stage TEXT,payload TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS post_change_previews(action INTEGER PRIMARY KEY,path TEXT,issues TEXT);
    CREATE TABLE IF NOT EXISTS post_change_commits(action INTEGER PRIMARY KEY,week TEXT,revision TEXT,stage TEXT);
    CREATE TABLE IF NOT EXISTS post_change_requests(id INTEGER PRIMARY KEY,mid TEXT,requester TEXT,meeting TEXT,action INTEGER,raw TEXT,changes TEXT,state TEXT,UNIQUE(mid,requester,meeting));
    CREATE TABLE IF NOT EXISTS post_change_notices(action INTEGER PRIMARY KEY,state TEXT,content TEXT,error TEXT);
    CREATE TABLE IF NOT EXISTS post_change_request_events(id INTEGER PRIMARY KEY,request INTEGER,event TEXT,detail TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP);''')

def propose(workflow,uid,key,week,changes,*,mid=None,raw=None,description=None,parent_action=None):
    db=workflow.db;initialize_state(db)
    source=db.execute('SELECT owner,payload FROM meetings WHERE id=? AND week=?',(key,week)).fetchone()
    if not source:return _message('post_publication.propose_01')
    if not uid or uid.startswith('group:'):return _message('post_publication.propose_02')
    base=db.execute('SELECT revision FROM published_versions WHERE week=?',(week,)).fetchone()
    if not base:return _message('post_publication.propose_03')
    clean={k:v for k,v in changes.items() if k in ALLOWED}
    if not clean and not description:return _message('post_publication.propose_04')
    if mid:
        previous=db.execute('SELECT action FROM post_change_requests WHERE mid=? AND requester=? AND meeting=?',(mid,uid,key)).fetchone()
        if previous:return request_receipt(db,previous[0],uid)
    old=json.loads(source[1])
    parent=db.execute('SELECT payload FROM action_reviews WHERE id=? AND userid=? AND kind=?',(parent_action,ADMIN,'发布后调整')).fetchone() if parent_action else None
    parent_payload=json.loads(parent[0]) if parent else {}
    if parent_payload and (parent_payload.get('会议编号')!=key or parent_payload.get('周一日期')!=week):return _message('post_publication.propose_05')
    previous=db.execute("SELECT a.payload FROM post_change_requests r JOIN action_reviews a ON a.id=r.action WHERE r.requester=? AND r.meeting=? AND a.state='待确认' ORDER BY r.id DESC LIMIT 1",(uid,key)).fetchone()
    if previous:
        existing=json.loads(previous[0]);clean={**existing.get('变更',{}),**clean}
        if not description:description=existing.get('调整说明')
    if parent_payload and not description:description=parent_payload.get('调整说明')
    identity='最高管理员代办' if uid==ADMIN else ('原记录提报人' if uid in (source[0],old.get('提报人ID')) else _message('post_publication.propose_06'))
    p={'会议编号':key,'会议名称':old.get('名称'),'周一日期':week,'基础发布版本':base[0],'变更':clean,'提报人ID':uid,'申请人ID':uid,'申请人关系':identity}
    if parent_payload:
        p.update({'原核对项':parent_action,'申请人ID':parent_payload.get('申请人ID') or parent_payload.get('提报人ID'),'当前操作人ID':uid})
        p['提报人ID']=p['申请人ID']
    if description:p['调整说明']=description
    n=offer(db,ADMIN,'发布后调整',p,source[1])
    with db:
        request=db.execute('INSERT INTO post_change_requests(mid,requester,meeting,action,raw,changes,state) VALUES(?,?,?,?,?,?,?)',(mid,uid,key,n,raw or json.dumps(changes,ensure_ascii=False),json.dumps(clean,ensure_ascii=False),'待管理员审批')).lastrowid
        db.execute('INSERT INTO post_change_request_events(request,event,detail) VALUES(?,?,?)',(request,'接收发布后调整',p.get('调整说明','')))
        if parent_payload:
            inherited=db.execute('SELECT id FROM post_change_requests WHERE action=?',(parent_action,)).fetchall()
            for reference, in inherited:
                db.execute('UPDATE post_change_requests SET action=? WHERE id=?',(n,reference))
                db.execute('INSERT INTO post_change_request_events(request,event,detail) VALUES(?,?,?)',(reference,'管理员调整方案承接原申请',json.dumps({'旧核对项':parent_action,'新核对项':n},ensure_ascii=False)))
        older=db.execute("SELECT DISTINCT r.action FROM post_change_requests r JOIN action_reviews a ON a.id=r.action WHERE r.requester=? AND r.meeting=? AND r.action!=? AND a.state='待确认'",(uid,key,n)).fetchall()
        older={r[0] for r in older}
        for previous,previous_raw in db.execute("SELECT id,payload FROM action_reviews WHERE kind='发布后调整' AND state='待确认' AND id!=?",(n,)).fetchall():
            before=json.loads(previous_raw);prior=before.get('变更',{})
            if before.get('会议编号')==key and before.get('基础发布版本')==base[0] and prior and all(k in clean and clean[k]==v for k,v in prior.items()):older.add(previous)
        for previous in older:
            db.execute("UPDATE action_reviews SET state='已被新申请替代',result=? WHERE id=?",(f'同一申请人已更新为核对项{n}，原申请不再执行。',previous))
            db.execute("UPDATE post_change_requests SET state='已被新申请替代' WHERE action=?",(previous,))
            db.execute("UPDATE post_change_notices SET state='已被新申请替代' WHERE action=? AND state='待发送'",(previous,))
            db.execute('INSERT INTO post_change_audit(action,stage,payload) VALUES(?,?,?)',(previous,'待审改动已完整合并至新申请',json.dumps({'新核对项':n,'申请人':uid},ensure_ascii=False)))
    summary=_message('post_publication.propose_07', p0=f'{n}', p1=f"{p['会议名称']}", p2=f"{p['申请人ID']}", p3=f'{identity}', p4='\n'.join((k + '：' + str(old.get(k) or _message('common.unspecified')) + ' → ' + str(v) for k, v in clean.items())))
    if parent_payload:summary+=_message('post_publication.propose_08', p0=f'{parent_action}')
    if description:summary+=_message('post_publication.propose_09', p0=description)
    if older:summary+=_message('post_publication.propose_10', p0='、'.join(map(str, sorted(older))))
    summary+=_message('post_publication.propose_11')
    if uid==ADMIN:
        with db:db.execute('INSERT OR IGNORE INTO post_change_notices VALUES(?,?,?,?)',(n,'管理员当前对话核对',summary,''))
        return summary
    notify_admin(workflow,n,summary)
    return request_receipt(db,n,uid)

def notify_admin(workflow,number,content):
    db=workflow.db
    with db:db.execute("INSERT OR IGNORE INTO post_change_notices VALUES(?,'待发送',?,'')",(number,content))

async def dispatch_notices(workflow):
    import asyncio
    db=workflow.db;initialize_state(db)
    rows=db.execute("SELECT action,content FROM post_change_notices WHERE state='待发送' ORDER BY action LIMIT 10").fetchall()
    for number,content in rows:await deliver_notice(workflow,number,content)

async def deliver_notice(workflow,number,content):
    import asyncio
    db=workflow.db
    action=db.execute('SELECT state FROM action_reviews WHERE id=?',(number,)).fetchone()
    if not action or action[0]!='待确认':
        with db:db.execute("UPDATE post_change_notices SET state='申请已关闭，未发送' WHERE action=? AND state='待发送'",(number,))
        return
    with db:
        claimed=db.execute("UPDATE post_change_notices SET state='发送结果待核对' WHERE action=? AND state='待发送'",(number,)).rowcount
    if not claimed:return
    try:
        response=await asyncio.to_thread(workflow.ledgers['运营'].cli,['message','aibot','send','--json',json.dumps({'chat_id':ADMIN,'msg_type':'markdown','markdown':{'content':content}},ensure_ascii=False)])
        if response.get('success') is not True:raise RuntimeError('未获发送成功回执')
        with db:db.execute("UPDATE post_change_notices SET state='已送达管理员' WHERE action=?",(number,))
    except Exception as error:
        with db:db.execute("UPDATE post_change_notices SET state='通知结果待核查',error=? WHERE action=?",(str(error),number))

def request_receipt(db,number,uid):
    action=db.execute('SELECT state,result FROM action_reviews WHERE id=?',(number,)).fetchone()
    if action and action[0] in ('已取消','已被新申请替代'):return action[1] or '该调整申请已关闭。'
    request=db.execute('SELECT state FROM post_change_requests WHERE action=? ORDER BY id DESC LIMIT 1',(number,)).fetchone()
    if request and request[0]=='已批准并重新发布':return f'调整申请（核对项{number}）已由管理员批准，正式会议文字与日程图已重新发布。'
    notice=db.execute('SELECT state FROM post_change_notices WHERE action=?',(number,)).fetchone()
    prefix=f'发布后调整申请已登记（核对项{number}），'
    if notice and notice[0]=='已送达管理员':prefix+='已发送最高管理员审批。'
    elif uid==ADMIN:prefix+='等待管理员核对。'
    else:prefix+='通知管理员尚未取得成功回执，已登记为通知待核查，不能视为已送达。'
    return prefix+'审批通过后更新并重新发布会议文字和日程图；未批准前正式日程不变。'

async def submit(workflow,uid,key,week,changes,**kwargs):
    result=propose(workflow,uid,key,week,changes,**kwargs)
    if uid==ADMIN:return result
    await dispatch_notices(workflow)
    mid=kwargs.get('mid')
    row=workflow.db.execute('SELECT action FROM post_change_requests WHERE requester=? AND meeting=? '+('AND mid=? ' if mid else '')+'ORDER BY id DESC LIMIT 1',(uid,key,mid) if mid else (uid,key)).fetchone()
    return request_receipt(workflow.db,row[0],uid) if row else result

async def receive_form(workflow,uid,mid,text):
    result=ingest_form(workflow,uid,mid,text)
    if result is None or uid==ADMIN:return result
    await dispatch_notices(workflow)
    row=workflow.db.execute('SELECT action FROM post_change_requests WHERE mid=? AND requester=?',(mid,uid)).fetchone()
    return request_receipt(workflow.db,row[0],uid) if row else result

def ingest_form(workflow,uid,mid,text):
    """A full form matching a published meeting is an adjustment, not a new draft."""
    fields={}
    labels=('会议名称','预期开会时间','必选参会人','负责人','预计时长','会议地点','备注','线上参会')
    matches=list(re.finditer(r'(?m)^\s*('+ '|'.join(labels)+r')\s*[:：]\s*([^\r\n]*)',text))
    if not matches or text[:matches[0].start()].strip():return None
    for match in matches:fields[match[1]]=match[2].strip()
    if not fields.get('会议名称') or len(fields)<2:return None
    db=workflow.db
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='published_versions'").fetchone():return None
    candidates=[]
    for week,revision in db.execute('SELECT week,revision FROM published_versions'):
        record=db.execute('SELECT payload FROM schedule_runs WHERE week=? AND revision=?',(week,revision)).fetchone()
        if not record:continue
        state=json.loads(record[0])
        for row in state.get('rows',[]):
            if row['title']==fields['会议名称']:candidates.append((week,row['id']))
    if not candidates:return None
    from meeting_fields import normalize
    from datetime import date,timedelta
    raw_time=fields.get('预期开会时间','');day=re.search(r'(20\d{2})[-_/年](\d{1,2})[-_/月](\d{1,2})',raw_time)
    if day:
        try:
            target=date(*map(int,day.groups()));target=(target-timedelta(days=target.weekday())).isoformat()
        except ValueError:return '调整申请中的日期无效，请补充准确日期；尚未修改正式日程。'
        candidates=[c for c in candidates if c[0]==target]
    if len(candidates)!=1:return '该名称对应多个周次或日期不在原发布周，请明确需要调整哪一周的会议；未修改正式日程。'
    week,key=candidates[0];mapping={'会议名称':'名称','预期开会时间':'固定时间','必选参会人':'必须参会人','负责人':'负责人','提报人':'提报人','会议地点':'拟用地点','备注':'备注','线上参会':'线上参会人'}
    changes={mapping[k]:v for k,v in fields.items() if k in mapping and v}
    normalized=normalize({'固定时间':raw_time,'预计时长':fields.get('预计时长'),'名称':fields['会议名称']},week)
    if raw_time:changes['固定时间']=normalized.get('固定时间') or raw_time
    if fields.get('预计时长'):changes['时长分钟']=normalized['时长分钟']
    return propose(workflow,uid,key,week,changes,mid=mid,raw=text)

def stage_submission(workflow,key):
    db=workflow.db
    row=db.execute("SELECT sender,fields FROM meeting_submissions WHERE id=? AND kind='会议提报'",(key,)).fetchone()
    if not row:return None
    fields=json.loads(row[1]);text='\n'.join(k+'：'+str(v) for k,v in fields.items() if k in ('会议名称','负责人','必选参会人','预期开会时间','预计时长','会议地点','备注','线上参会'))
    result=ingest_form(workflow,row[0],'submission-'+str(key),text)
    if result:
        with db:db.execute("UPDATE meeting_submissions SET status='发布后调整待管理员确认' WHERE id=?",(key,))
    return result

async def legacy_request(workflow,key):
    """Old reference numbers may be read, but never use the text-only publisher."""
    row=workflow.db.execute('SELECT status FROM published_changes WHERE id=?',(key,)).fetchone()
    if not row:return '未找到这条旧调整记录，请说明会议名称或当前调整内容。'
    if row[0]=='已通知':return '这条旧调整已有发布记录，未重复发送。新的调整请按当前会议提出。'
    result=stage_submission(workflow,key)
    await dispatch_notices(workflow)
    if result:
        with workflow.db:workflow.db.execute("UPDATE published_changes SET status='已转统一调整审批' WHERE id=?",(key,))
        return result+'旧入口已转入统一登记审批，请核对完整变化后确认，不再调用旧版仅发文字的流程。'
    return '旧调整记录尚未完整关联到当前正式会议，需管理员核对；没有直接修改或发布。'

def proposed_state(workflow,number):
    db=workflow.db;initialize_state(db)
    row=db.execute("SELECT payload,fingerprint FROM action_reviews WHERE id=? AND userid=? AND kind='发布后调整' AND state='待确认'",(number,ADMIN)).fetchone()
    if not row:raise ValueError('没有可预览的发布后调整')
    p=json.loads(row[0]);base=db.execute('SELECT revision FROM published_versions WHERE week=?',(p['周一日期'],)).fetchone()
    if not p.get('变更'):raise ValueError('该项为已登记的冲突反馈，尚无明确变更方案；请管理员确定处理方向，不能直接发布')
    if not base or base[0]!=p['基础发布版本']:raise ValueError('正式版本已变化，需重新核对调整')
    original=db.execute('SELECT payload FROM meetings WHERE id=?',(p['会议编号'],)).fetchone()
    if not original or fingerprint(original[0])!=row[1]:raise ValueError('原会议输入已变化，需重新核对')
    with closing(__import__('sqlite3').connect(workflow.scheduling.path)) as read:
        state=workflow.scheduling.load(read,{'week':p['周一日期']})
    state=copy.deepcopy(state);state['week']=p['周一日期'];p_old=dict(state['meetings'])[p['会议编号']]
    changed=dict(p['变更'])
    if '拟用地点' in changed:p_old.pop('会议地点',None)
    if '时长分钟' in changed:p_old.pop('预计时长',None)
    if '固定时间' in changed:p_old.pop('管理员已确认时间',None)
    if '固定时间' in changed and not changed.get('本次授权'):
        # A one-occurrence parallel exception must not silently follow a changed date.
        p_old.pop('本次授权',None);p_old.pop('并行授权已核对',None);p_old['允许与BU并行']=False
    from meeting_identity_updates import apply as apply_identity
    origin=db.execute('SELECT owner FROM meetings WHERE id=?',(p['会议编号'],)).fetchone()[0]
    p_old.update(apply_identity(db,p_old,changed,origin))
    from meeting_fields import normalize
    state['meetings']=[(k,normalize(v,p['周一日期'])) for k,v in state['meetings']]
    state['资料试排会议']=[p['会议编号']]
    state.update(workflow.scheduling.plan(state));state['week']=p['周一日期']
    return p,state

def preview(workflow,uid,number):
    if uid!=ADMIN:return '发布后调整草案由管理员核对。'
    try:p,state=proposed_state(workflow,number)
    except ValueError as error:return '调整预览尚未生成：'+str(error)
    from schedule_delivery import decorate
    from lead_review import render
    decorate(workflow.db,state,p['周一日期'])
    path=Path(workflow.scheduling.path).parent/'outputs'/f'发布后调整草案-{number}.png';path.parent.mkdir(exist_ok=True)
    render(state,'调整草案',path)
    media=workflow.ledgers['运营'].cli(['media','upload','--type','image','--file-path',str(path)])
    mid=media.get('media_id') or (media.get('data') or {}).get('media_id')
    if not mid:return '草案已生成，但上传未返回图片编号，尚未发送。'
    response=workflow.ledgers['运营'].cli(['message','aibot','send','--json',json.dumps({'chat_id':ADMIN,'msg_type':'image','image':{'media_id':mid}})])
    if response.get('success') is not True:return '草案发送未获成功回执，正式日程未变。'
    with workflow.db:workflow.db.execute('INSERT OR REPLACE INTO post_change_previews VALUES(?,?,?)',(number,str(path),json.dumps(state['issues'],ensure_ascii=False)))
    return '调整草案已发送管理员，正式日程尚未改变。'+ ('\n需核对：'+'；'.join(state['issues']) if state['issues'] else '\n管理员确认后更新正式日程并发布，不重走其他审批。')

async def apply(workflow,uid,number):
    if uid!=ADMIN:return '发布后调整仅管理员可以批准。'
    db=workflow.db;initialize_state(db)
    committed=db.execute('SELECT week,revision,stage FROM post_change_commits WHERE action=?',(number,)).fetchone()
    if committed:
        if committed[2]=='业务写入中':return '上次调整在写入期间中断，需要核查业务记录；未重复修改或发布。'
        return complete_publication(workflow,number,committed[0],committed[1])
    try:p,state=proposed_state(workflow,number)
    except ValueError as error:return '尚未批准执行：'+str(error)
    if state['issues']:return '调整草案仍有冲突或缺项，请管理员明确处理方式后继续：'+'；'.join(state['issues'])
    key=p['会议编号'];updated=dict(state['meetings'])[key]
    from meeting_lifecycle import prepare,sync_sources
    updated=prepare(updated,p['周一日期'],actor=uid,source='post-change-'+str(number),confirmed=True)
    state['meetings']=[(k,updated if k==key else v) for k,v in state['meetings']]
    with db:db.execute('INSERT INTO post_change_commits VALUES(?,?,?,?)',(number,p['周一日期'],'','业务写入中'))
    with db:
        db.execute('UPDATE meetings SET payload=? WHERE id=?',(json.dumps(updated,ensure_ascii=False),key))
        sync_sources(db,key,updated,'post-change-'+str(number))
        if any(k in p.get('变更',{}) for k in ('负责人','提报人')):
            from meeting_identity_updates import sync as sync_identity
            sync_identity(db,key,updated,'post-change-'+str(number))
        db.execute('INSERT INTO post_change_audit(action,stage,payload) VALUES(?,?,?)',(number,'管理员批准调整',json.dumps(p,ensure_ascii=False)))
    outcome=workflow.scheduling.persist(db,state);revision=outcome['revision']
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS schedule_admin_confirmations(week TEXT,revision TEXT,userid TEXT,source TEXT,PRIMARY KEY(week,revision))')
        db.execute('INSERT OR REPLACE INTO schedule_admin_confirmations VALUES(?,?,?,?)',(p['周一日期'],revision,ADMIN,'发布后调整核对项'+str(number)))
        db.execute("UPDATE post_change_commits SET revision=?,stage='待发布' WHERE action=?",(revision,number))
    return complete_publication(workflow,number,p['周一日期'],revision)

def complete_publication(workflow,number,week,revision):
    db=workflow.db
    from native_calendar import sync_existing
    proposal=db.execute('SELECT payload FROM action_reviews WHERE id=?',(number,)).fetchone()
    from sync_journal import step,copy_reviewers,reconcile
    reconcile(db,number,revision,json.loads(proposal[0])['会议编号'])
    latest=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
    if not latest or latest[0]!=revision:raise ValueError('同步目标版本已变化，未执行旧版同步')
    from publication_calendar import enabled as auto_calendar,sync as sync_published_calendar
    if not auto_calendar(workflow):
        step(db,number,revision,'已有企业日程',lambda:sync_existing(workflow,week,revision,json.loads(proposal[0])['会议编号']))
    from publication_bundle import send
    result=step(db,number,revision,'群图文',lambda:send(workflow,ADMIN,week,revision,'post-change-'+str(number)))
    if auto_calendar(workflow) and '企业微信日程' not in result:
        result+=sync_published_calendar(workflow,week,revision,'post-change-'+str(number))
    with db:
        db.execute('INSERT OR REPLACE INTO published_versions VALUES(?,?)',(week,revision))
        db.execute("UPDATE schedule_runs SET status='已发布' WHERE week=? AND revision=?",(week,revision))
        db.execute("UPDATE post_change_commits SET stage='已发布' WHERE action=?",(number,))
        db.execute("UPDATE post_change_requests SET state='已批准并重新发布' WHERE action=?",(number,))
        db.execute('INSERT INTO post_change_audit(action,stage,payload) VALUES(?,?,?)',(number,'正式版本和图文已发布',result))
    missing=copy_reviewers(workflow,number,week,revision)
    if missing:return '调整业务、正式版本及群图文已更新；领导抄送尚未全部完成：'+'；'.join(missing)+'。成功部分不会重复发送。'
    return '发布后调整已由管理员批准，业务数据、正式版本、文字通知和日程图均已更新。'+result

def migrate_pending(db):
    initialize_state(db)
    for n,raw in db.execute("SELECT id,payload FROM action_reviews WHERE kind='修改会议' AND state='待确认'").fetchall():
        p=json.loads(raw);week=p.get('周一日期')
        base=db.execute('SELECT revision FROM published_versions WHERE week=?',(week,)).fetchone() if db.execute("SELECT 1 FROM sqlite_master WHERE name='published_versions'").fetchone() else None
        if not base:continue
        source=db.execute('SELECT payload FROM meetings WHERE id=?',(p.get('会议编号'),)).fetchone()
        if not source:continue
        # Review-feedback amendments retain their original approval provenance.
        if p.get('审核反馈') or p.get('接管任务') or p.get('终审回改'):continue
        p.update({'基础发布版本':base[0],'会议名称':json.loads(source[0]).get('名称'),'提报人ID':ADMIN})
        with db:
            db.execute("UPDATE action_reviews SET kind='发布后调整',payload=? WHERE id=?",(json.dumps(p,ensure_ascii=False),n))
            db.execute('INSERT INTO post_change_audit(action,stage,payload) VALUES(?,?,?)',(n,'旧核对项迁移至发布后调整',raw))
