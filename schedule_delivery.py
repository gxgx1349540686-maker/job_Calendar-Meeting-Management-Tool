"""Create a versioned schedule image; send only to the requesting administrator."""
import json,hashlib
from pathlib import Path
from lead_review import render
from scheduling_graph import ADMIN

def publication_note(db,week,revision):
    exists=db.execute("SELECT 1 FROM sqlite_master WHERE name='published_versions'").fetchone()
    return '该版本已有会议群发布记录。' if exists and db.execute('SELECT 1 FROM published_versions WHERE week=? AND revision=?',(week,revision)).fetchone() else '尚未向会议群发布最终日程。'

def decorate(db,state,week):
    from conversation_control import view_state
    settings,view_version=view_state(db,week)
    state['展示设置']=settings
    state['blocks']=[(d,'暂定会议（全天占用）' if '全天' in t else t,a,b) for d,t,a,b in state.get('blocks',[])]
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='meeting_agenda_links'").fetchone():
        for key,meeting in state.get('meetings',[]):
            agenda=[]
            for raw, in db.execute('SELECT s.fields FROM meeting_agenda_links l JOIN meeting_submissions s ON s.id=l.submission WHERE l.meeting=?',(key,)):
                data=json.loads(raw);agenda.append(data.get('业务决策会议事项提报',''))
            if agenda:meeting['议题']=agenda
    return view_version

def generate(workflow,uid,week):
    if uid!=ADMIN:return '日程图生成需要最高管理员。'
    db=workflow.db
    from bu_latest_policy import refresh
    refresh(workflow,week)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_runs'").fetchone():return '尚无排期版本，未生成或发送日程图。'
    row=db.execute('SELECT revision,payload FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
    if not row:return '没有可生成日程图的排布版本。'
    revision,raw=row;state=json.loads(raw)
    view_version=decorate(db,state,week)
    artifact_revision=revision+('-view'+str(view_version) if view_version else '')
    root=Path(workflow.scheduling.path).parent
    folder=root/'outputs';folder.mkdir(exist_ok=True)
    path=folder/f'会议日程-{week}-{artifact_revision}.png';render(state,artifact_revision,path)
    return f'日程图已生成，版本{artifact_revision}。'+publication_note(db,week,revision)

def send_image(workflow,uid,week,request_id=None):
    result=generate(workflow,uid,week)
    if not result.startswith('日程图已生成'):return result
    db=workflow.db
    revision=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()[0]
    from conversation_control import view_state
    _,view_version=view_state(db,week)
    if view_version:revision+='-view'+str(view_version)
    db.execute('CREATE TABLE IF NOT EXISTS schedule_image_delivery(week TEXT,revision TEXT,recipient TEXT,state TEXT,PRIMARY KEY(week,revision,recipient))');db.commit()
    delivery_revision=revision+('-request-'+hashlib.sha256(str(request_id).encode()).hexdigest()[:12] if request_id else '')
    old=db.execute('SELECT state FROM schedule_image_delivery WHERE week=? AND revision=? AND recipient=?',(week,delivery_revision,uid)).fetchone()
    if old:return result+'\n该图已发送或发送结果待核对，未重复发送。'
    path=Path(workflow.scheduling.path).parent/'outputs'/f'会议日程-{week}-{revision}.png'
    cli=workflow.ledgers['运营'].cli
    media=cli(['media','upload','--type','image','--file-path',str(path)])
    mid=media.get('media_id') or (media.get('data') or {}).get('media_id')
    if not mid:return result+'\n上传未返回图片编号，未发送。'
    with db:db.execute("INSERT INTO schedule_image_delivery VALUES(?,?,?,'发送结果待核对')",(week,delivery_revision,uid))
    response=cli(['message','aibot','send','--json',json.dumps({'chat_id':uid,'msg_type':'image','image':{'media_id':mid}})])
    if response.get('success') is True:
        with db:db.execute("UPDATE schedule_image_delivery SET state='已发送' WHERE week=? AND revision=? AND recipient=?",(week,delivery_revision,uid))
        base=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()[0]
        return '日程图已生成并发送最高管理员，版本'+revision+'；'+publication_note(db,week,base)
    return result+'\n发送结果待核对。'
