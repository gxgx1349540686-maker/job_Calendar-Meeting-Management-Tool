"""One announcement consists of approved text and image with separate receipts."""
from message_templates import render as _message
import hashlib,json
from datetime import date,timedelta
from pathlib import Path
from scheduling_graph import ADMIN
from meeting_group_timer import MEETING_GROUP
from agent_state import input_version

def announcement(state,template):
    monday=date.fromisoformat(state['week']);end=monday+timedelta(days=6)
    opening=template['opening'].format(week_start=monday.isoformat(),week_end=end.isoformat())
    lines=([ '<@all>' ] if template.get('mention_all') else [])+[opening]
    meetings=dict(state.get('meetings',[]))
    for row in sorted(state['rows'],key=lambda r:(r['date'],r['start'])):
        meeting=meetings.get(row['id'],{});day=date.fromisoformat(row['date'])
        lines.append(_message('publication_bundle.announcement_01', p0=f"{row['title']}", p1=f'{day.month}', p2=f'{day.day}', p3=f"{'一二三四五六日'[day.weekday()]}", p4=f"{row['start']}", p5=f"{row['end']}"))
        lines.extend([_message('publication_bundle.announcement_02', p0=str(row.get('room') or _message('common.pending'))),_message('publication_bundle.announcement_03', p0=str(meeting.get('负责人') or _message('common.pending'))),_message('publication_bundle.announcement_04', p0=str(row.get('attendees') or _message('common.pending')))])
        if meeting.get('线上参会人'):lines.append(_message('publication_bundle.announcement_05', p0=str(meeting['线上参会人'])))
        topics=meeting.get('议题',[])
        if isinstance(topics,str):topics=[topics]
        for topic in topics:
            if topic:lines.append(_message('publication_bundle.announcement_06', p0=str(topic)))
    for _,meeting in state.get('meetings',[]):
        if meeting.get('已取消'):lines.append(_message('publication_bundle.announcement_07', p0=str(meeting.get('名称') or '待核对')))
    lines.append(_message('publication_bundle.announcement_08'))
    return '\n'.join(lines)

def initialize(db):
    db.execute('''CREATE TABLE IF NOT EXISTS publication_parts(
      publication TEXT,week TEXT,revision TEXT,target TEXT,part TEXT,state TEXT,
      PRIMARY KEY(publication,part))''');db.commit()

def send(workflow,uid,week,revision,publication,parts=('文字','图片'),*,announcement_text=None):
    if uid!=ADMIN:raise ValueError('群发布需要管理员授权')
    db=workflow.db;initialize(db)
    if not parts or any(p not in ('文字','图片') for p in parts):raise ValueError('不支持的发布内容')
    row=db.execute('SELECT revision,payload FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
    if not row or row[0]!=revision:raise ValueError('排布版本已变化，未发布旧版')
    if not db.execute('SELECT 1 FROM schedule_admin_confirmations WHERE week=? AND revision=?',(week,revision)).fetchone():raise ValueError('当前版本尚未获管理员确认')
    state=json.loads(row[1])
    if state.get('issues'):raise ValueError('当前版本存在待处理排期问题')
    from schedule_delivery import decorate
    decorate(db,state,week)
    root=Path(workflow.scheduling.path).parent
    template=json.loads((root/'templates/group-message-format.json').read_text(encoding='utf-8-sig'))
    text=announcement(state,template) if announcement_text is None else announcement_text
    if not isinstance(text,str) or not text.strip():raise ValueError('会议通知文字不能为空')
    if len(text.encode())>20480:raise ValueError('群公告超过接口长度限制，尚未发送')
    cli=workflow.ledgers['运营'].cli
    for part in parts:
        previous=db.execute('SELECT state FROM publication_parts WHERE publication=? AND part=?',(publication,part)).fetchone()
        if previous:
            if previous[0]=='已发送':continue
            raise RuntimeError(part+'发送结果待核实，未重复发送')
        if part=='文字':payload={'chat_id':MEETING_GROUP,'msg_type':'markdown','markdown':{'content':text}}
        else:
            from lead_review import render
            folder=root/'outputs';folder.mkdir(exist_ok=True)
            path=folder/f'正式会议日程-{week}-{revision}.png';render(state,revision,path,for_group=True)
            media=cli(['media','upload','--type','image','--file-path',str(path)])
            mid=media.get('media_id') or (media.get('data') or {}).get('media_id')
            if not mid:raise RuntimeError('日程图上传未获成功回执')
            payload={'chat_id':MEETING_GROUP,'msg_type':'image','image':{'media_id':mid}}
        with db:db.execute('INSERT INTO publication_parts VALUES(?,?,?,?,?,?)',(publication,week,revision,MEETING_GROUP,part,'发送结果待核对'))
        result=cli(['message','aibot','send','--json',json.dumps(payload,ensure_ascii=False)])
        if result.get('success') is not True:raise RuntimeError(part+'未获发送成功回执')
        with db:db.execute("UPDATE publication_parts SET state='已发送' WHERE publication=? AND part=?",(publication,part))
    result='会议文字通知和正式日程图均已发送会议群。' if set(parts)=={'文字','图片'} else '会议文字通知已补发到会议群，未重发图片。'
    if set(parts)=={'文字','图片'}:
        from publication_calendar import sync
        try:result+=sync(workflow,week,revision,publication)
        except Exception:result+='企业微信日程同步尚未完成，已保留群发布回执，稍后继续核查。'
    return result

def supplement_text(workflow,uid,week):
    if uid!=ADMIN:return '补发会议通知需要最高管理员授权。'
    db=workflow.db;initialize(db)
    exists=db.execute("SELECT 1 FROM sqlite_master WHERE name='published_versions'").fetchone()
    published=db.execute('SELECT revision FROM published_versions WHERE week=?',(week,)).fetchone() if exists else None
    if not published:return '本周尚无正式发布版本，不能将草稿作为正式通知补发。'
    receipts=db.execute("SELECT state FROM publication_parts WHERE week=? AND revision=? AND part='文字'",(week,published[0])).fetchall()
    if any(r[0]=='已发送' for r in receipts):return '本版会议文字已有发送成功回执，未重复发送；图片沿用既有群发布记录。'
    if receipts:return '本版文字发送结果待核实，当前不重复补发。'
    return send(workflow,uid,week,published[0],'supplement-text-'+week+'-'+published[0],parts=('文字',))

def release(workflow,uid,week):
    if uid!=ADMIN:return '群发布需要最高管理员授权。'
    db=workflow.db
    latest=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
    if not latest:return '暂无可发布的会议版本。'
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='published_versions'").fetchone():
        old=db.execute('SELECT revision FROM published_versions WHERE week=?',(week,)).fetchone()
        if old and old[0]==latest[0]:return supplement_text(workflow,uid,week)
    from final_amendments import current,publish
    if current(db,week):return publish(workflow,uid,week)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_review_queue'").fetchone():return '首次发布需要已完成的部门领导、组织负责人审核，当前未发送。'
    roles=dict(db.execute('SELECT role,state FROM schedule_review_queue WHERE week=? AND revision=?',(week,latest[0])))
    if any(roles.get(role)!='已通过' for role in ('部门领导','组织负责人')):return '首次审批尚未完成，当前未发群。'
    result=send(workflow,uid,week,latest[0],'release-'+week+'-'+latest[0])
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS published_versions(week TEXT PRIMARY KEY,revision TEXT)')
        db.execute('INSERT OR REPLACE INTO published_versions VALUES(?,?)',(week,latest[0]))
        db.execute("UPDATE schedule_runs SET status='已发布' WHERE week=? AND revision=?",(week,latest[0]))
    return result

def template_version(root):return hashlib.sha256((Path(root)/'templates/group-message-format.json').read_bytes()).hexdigest()

def deliver_published(workflow,uid,week,request_id,recipient=None):
    """Forward an existing official snapshot; a new request may intentionally resend."""
    if uid!=ADMIN:return '发送正式日程需要管理员授权。'
    db=workflow.db;initialize(db)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='published_versions'").fetchone():return '该目标周没有正式日程，本次未把草稿当正式版发送。'
    published=db.execute('SELECT revision FROM published_versions WHERE week=?',(week,)).fetchone()
    if not published:return '该目标周没有正式日程，本次未发送。'
    row=db.execute('SELECT payload FROM schedule_runs WHERE week=? AND revision=?',(week,published[0])).fetchone()
    if not row:return '正式版记录对应的快照缺失，未发送。'
    target=MEETING_GROUP
    if recipient and recipient not in ('会议群','群','测试群'):
        from special_inquiries import contacts
        target=contacts(db).get(recipient)
        if not target:return '尚未核验接收人，请补充明确姓名，未发送。'
    publication='forward-'+hashlib.sha256((request_id+'|'+target+'|'+week).encode()).hexdigest()
    state=json.loads(row[0]);revision=published[0];root=Path(workflow.scheduling.path).parent
    template=json.loads((root/'templates/group-message-format.json').read_text(encoding='utf-8'))
    if target!=MEETING_GROUP:template=dict(template,mention_all=False)
    text=announcement(state,template);cli=workflow.ledgers['运营'].cli
    for part in ('文字','图片'):
        old=db.execute('SELECT state FROM publication_parts WHERE publication=? AND part=?',(publication,part)).fetchone()
        if old:
            if old[0]=='已发送':continue
            return part+'上次发送结果待核对，未重复发送。'
        if part=='文字':payload={'chat_id':target,'msg_type':'markdown','markdown':{'content':text}}
        else:
            from lead_review import render
            folder=root/'outputs';folder.mkdir(exist_ok=True);path=folder/('正式转发-'+publication+'.png')
            render(state,revision,path,for_group=True)
            media=cli(['media','upload','--type','image','--file-path',str(path)])
            media_id=media.get('media_id') or (media.get('data') or {}).get('media_id')
            if not media_id:return '正式文字已发送，图片上传尚未取得回执。'
            payload={'chat_id':target,'msg_type':'image','image':{'media_id':media_id}}
        with db:db.execute('INSERT INTO publication_parts VALUES(?,?,?,?,?,?)',(publication,week,revision,target,part,'发送结果待核对'))
        result=cli(['message','aibot','send','--json',json.dumps(payload,ensure_ascii=False)])
        if result.get('success') is not True:return part+'发送结果待核对，未报告全部完成。'
        with db:db.execute("UPDATE publication_parts SET state='已发送' WHERE publication=? AND part=?",(publication,part))
    return '已有正式日程的文字和图片已发送；使用正式快照，未重新审批或混入待核对修改。'
