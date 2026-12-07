"""One material-review stage, independent from scheduling conflicts and publication."""
from message_templates import render as _message
import hashlib,json,re
from scheduling_graph import ADMIN
POLICY='2026-11-30.lifecycle1'

def signature(p,week):
    from meeting_fields import normalize,time_intent
    f=normalize(p,week)
    values={'name':p.get('会议名称') or p.get('名称'),'time':time_intent(f),'people':p.get('必选参会人') or p.get('必须参会人'),'owner':p.get('负责人'),'duration':f.get('时长分钟'),'place':f.get('拟用地点'),'constraints':f.get('排会约束',{}),'notes':p.get('备注','')}
    return hashlib.sha256(json.dumps(values,ensure_ascii=False,sort_keys=True).encode()).hexdigest()

def missing(p):
    fields={'会议名称':p.get('会议名称') or p.get('名称'),'预期开会时间':p.get('预期开会时间') or p.get('固定时间') or ((p.get('排会约束') or {}).get('允许日期') and p.get('偏好时间')),'必选参会人':p.get('必选参会人') or p.get('必须参会人')}
    return [k for k,v in fields.items() if not v]

def stage(p,week,status=None):
    state=status or p.get('会议阶段') or p.get('状态') or ''
    if p.get('已取消') or p.get('已撤回') or state in ('已取消','已撤回','重复归档'):return '已撤回'
    if '迟报' in state:return state
    if missing(p):return '草稿'
    proof=p.get('资料核对') or {}
    if proof.get('actor')==ADMIN and proof.get('inputs')==signature(p,week) and proof.get('source'):return '待安排'
    defaults=p.get('默认资料核对') or {}
    if defaults.get('result')=='通过' and (defaults.get('inputs')==signature(p,week) or (not defaults.get('inputs') and p.get('阶段规则')!=POLICY)):return '待安排'
    if p.get('阶段规则')!=POLICY and state in ('待安排','已核对','已提报，待排会','已审批，待排会','预排期输入，待管理员核对'):return '待安排'
    return '待核对'

def prepare(p,week,*,actor=None,source=None,confirmed=False):
    result=dict(p);result['阶段规则']=POLICY
    defaults=dict(result.get('默认资料核对') or {})
    if defaults.get('result')=='通过' and not defaults.get('inputs'):
        defaults['inputs']=signature(result,week);result['默认资料核对']=defaults
    if confirmed and not missing(result):result['资料核对']={'actor':actor,'source':source,'inputs':signature(result,week)}
    result['会议阶段']=stage(result,week)
    if '名称' in result:result['状态']=result['会议阶段']
    return result

def table(db,name):return bool(db.execute('SELECT 1 FROM sqlite_master WHERE name=?',(name,)).fetchone())

def mark_dirty(db,week):
    db.execute('CREATE TABLE IF NOT EXISTS schedule_dirty(week TEXT PRIMARY KEY,reason TEXT)')
    # Existing databases may use a different auxiliary column; only week is contractual.
    db.execute('INSERT OR IGNORE INTO schedule_dirty(week) VALUES(?)',(week,))

def sync_sources(db,key,p,source):
    """The canonical business writer also projects current fields to linked intake records."""
    n=p.get('来源收件')
    if n is None or not table(db,'meeting_submissions'):return
    row=db.execute('SELECT fields,status FROM meeting_submissions WHERE id=?',(n,)).fetchone()
    if not row or row[1] in ('已撤回','已取消','重复归档'):return
    old=json.loads(row[0]);data=dict(old)
    fields={'名称':'会议名称','固定时间':'预期开会时间','必须参会人':'必选参会人','负责人':'负责人','时长分钟':'预计时长','拟用地点':'会议地点','备注':'备注','排会约束':'排会约束'}
    for a,b in fields.items():
        if a in p:data[b]=str(p[a])+'分钟' if a=='时长分钟' else p[a]
    if not p.get('固定时间'):
        from meeting_fields import time_intent
        data['预期开会时间']=time_intent(p)
    for field in ('会议阶段','阶段规则','资料核对','默认资料核对','名称已核对'):
        if field in p:data[field]=p[field]
    if p.get('已取消'):data['已撤回']=True
    raw=json.dumps(data,ensure_ascii=False)
    if data!=old:
        db.execute('CREATE TABLE IF NOT EXISTS meeting_submission_revisions(submission INTEGER,version INTEGER,payload TEXT,source TEXT,PRIMARY KEY(submission,version))')
        v=db.execute('SELECT MAX(version) FROM meeting_submission_revisions WHERE submission=?',(n,)).fetchone()[0] or 0
        if not v:db.execute('INSERT INTO meeting_submission_revisions VALUES(?,1,?,?)',(n,row[0],'before:'+source));v=1
        db.execute('INSERT INTO meeting_submission_revisions VALUES(?,?,?,?)',(n,v+1,raw,source))
        db.execute('UPDATE meeting_submissions SET fields=?,status=? WHERE id=?',(raw,stage(p,p.get('目标周') or p.get('周一日期') or old['目标周']),n))
    if table(db,'meeting_draft_submission'):
        from meeting_records import initialize,revision
        initialize(db)
        for draft, in db.execute('SELECT draft FROM meeting_draft_submission WHERE submission=?',(n,)).fetchall():
            prior=db.execute('SELECT payload,state FROM meeting_drafts_v2 WHERE id=?',(draft,)).fetchone()
            if prior and prior[1] not in ('已取消','已撤回') and json.loads(prior[0])!=data:
                db.execute('UPDATE meeting_drafts_v2 SET payload=?,state=? WHERE id=?',(raw,data.get('会议阶段','待核对'),draft));revision(db,draft,data,source)
                if data.get('已撤回') and table(db,'meeting_followup_questions'):db.execute("UPDATE meeting_followup_questions SET state='已停止' WHERE draft=? AND state='待回复'",(draft,))

async def confirm(workflow,uid,mid,week,names):
    if uid!=ADMIN:return _message('meeting_lifecycle.confirm_01')
    db=workflow.db;targets=[]
    compact=lambda name:re.sub(r'【[^】]*】|\s','',str(name or ''))
    for name in names:
        matches=[(key,json.loads(raw)) for key,raw in db.execute('SELECT id,payload FROM meetings WHERE week=?',(week,)) if compact(json.loads(raw).get('名称'))==compact(name) and not json.loads(raw).get('已取消')]
        if not matches:
            from meeting_intake_control import catalog
            entries=[r for r in catalog(db,week) if compact(r['名称'])==compact(name)]
            if len(entries)==1:
                r=entries[0]
                if r['待补字段']:return _message('meeting_lifecycle.confirm_02', p0=name, p1='、'.join(r['待补字段']))
                targets.append((None,r));continue
        if len(matches)!=1:return _message('meeting_lifecycle.confirm_03', p0=name)
        key,p=matches[0]
        if missing(p):return _message('meeting_lifecycle.confirm_02', p0=name, p1='、'.join(missing(p)))
        targets.append((key,p))
    if not targets:return _message('meeting_lifecycle.confirm_04')
    if table(db,'published_versions') and db.execute('SELECT 1 FROM published_versions WHERE week=?',(week,)).fetchone():return _message('meeting_lifecycle.confirm_05')
    for key,p in targets:
        if key is None:
            from intake_revision import apply
            ok,result=apply(db,uid,p['target'],p['版本'],{'会议名称':p['名称']},mid,name_checked=True,material_checked=True)
            if not ok:return result
            continue
        p=prepare(p,week,actor=uid,source=mid,confirmed=True)
        with db:
            db.execute('UPDATE meetings SET payload=? WHERE id=?',(json.dumps(p,ensure_ascii=False),key));sync_sources(db,key,p,mid);mark_dirty(db,week)
    from meeting_intake_control import request_schedule
    result=await request_schedule(workflow,uid,mid, '按最新资料生成会议地图',week)
    return _message('meeting_lifecycle.confirm_06', p0='、'.join((p.get('名称') for _, p in targets)), p1=result)
