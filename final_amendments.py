"""Final-review corrections retain their approval lineage, not fabricated new votes."""
import json
from pathlib import Path
from scheduling_graph import ADMIN
from agent_state import input_version

def initialize(db):
    db.execute('''CREATE TABLE IF NOT EXISTS final_review_amendments(
      week TEXT,revision TEXT,base TEXT,feedback TEXT,department_feedback TEXT,
      inputs TEXT,state TEXT,PRIMARY KEY(week,revision))''');db.commit()

def basis(db,week,revision):
    tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if 'final_review_amendments' in tables:
        inherited=db.execute("SELECT base,feedback,department_feedback FROM final_review_amendments WHERE week=? AND revision=? AND state!='已发布'",(week,revision)).fetchone()
        if inherited:return {'基础版本':inherited[0],'终审消息':inherited[1],'部门审批消息':inherited[2]}
    if not {'schedule_review_queue','schedule_reviewer_feedback'}<=tables:return None
    if not {'role','recipient','revision'}<={r[1] for r in db.execute('PRAGMA table_info(schedule_review_queue)')}:return None
    roles=dict(db.execute('SELECT role,recipient FROM schedule_review_queue WHERE week=? AND revision=?',(week,revision)))
    def latest(role):
        return db.execute('SELECT mid,decision FROM schedule_reviewer_feedback WHERE week=? AND revision=? AND userid=? ORDER BY rowid DESC LIMIT 1',(week,revision,roles.get(role))).fetchone()
    lead,final=latest('部门领导'),latest('组织负责人')
    if lead and lead[1]=='通过' and final and final[1]=='修改':return {'基础版本':revision,'终审消息':final[0],'部门审批消息':lead[0]}

def register(db,week,revision,origin):
    initialize(db)
    verified=basis(db,week,origin['基础版本'])
    if verified!=origin:raise ValueError('终审回改审批来源已变化，需重新核对')
    with db:
        db.execute('INSERT OR IGNORE INTO final_review_amendments VALUES(?,?,?,?,?,?,?)',(week,revision,origin['基础版本'],origin['终审消息'],origin['部门审批消息'],input_version(db,week),'待管理员确认'))
        # Historical decisions stay attached to their actual reviewed version.
        db.execute("UPDATE schedule_review_queue SET state=CASE role WHEN '部门领导' THEN '已通过' ELSE '要求修改' END WHERE week=? AND revision=?",(week,origin['基础版本']))

def current(db,week):
    initialize(db)
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_runs'").fetchone():return None
    return db.execute('SELECT a.revision,a.state FROM final_review_amendments a WHERE a.week=? AND a.revision=(SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1)',(week,week)).fetchone()

def publish(workflow,uid,week):
    if uid!=ADMIN:return '终审修订版需由最高管理员确认后发布。'
    db=workflow.db;initialize(db)
    row=db.execute('SELECT revision,inputs,state FROM final_review_amendments WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
    latest=db.execute('SELECT revision,payload FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
    if not row or not latest or row[0]!=latest[0]:return '没有当前版本的终审回改记录，未发布。'
    revision,inputs,status=row
    if status=='已发布':return '本版日程已发布，未重复发送。'
    if status=='发送结果待核对':return '该版发布结果待核实，当前不重复发送。'
    if inputs!=input_version(db,week):return '会议信息已变化，需重新核对修订版，未发布。'
    if not db.execute('SELECT 1 FROM schedule_admin_confirmations WHERE week=? AND revision=?',(week,revision)).fetchone():return '等待管理员确认新版整体日程，确认后即可发布，仅需组织负责人再次审批，不重送部门领导。'
    final=db.execute("SELECT state FROM schedule_review_queue WHERE week=? AND revision=? AND role='组织负责人'",(week,revision)).fetchone()
    if not final or final[0]!='已通过':
        original=db.execute('SELECT * FROM final_review_amendments WHERE week=? AND revision=?',(week,revision)).fetchone()
        base=original[2]
        verified=basis(db,week,base)
        if not verified:return '原审批依据不完整，未发送或发布。'
        recipients=db.execute('SELECT role,recipient FROM schedule_review_queue WHERE week=? AND revision=?',(week,base)).fetchall()
        if len(recipients)!=2:return '原审批接收人不完整，未发送。'
        with db:
            for role,recipient in recipients:
                db.execute('INSERT OR IGNORE INTO schedule_review_queue VALUES(?,?,?,?,?)',(week,revision,role,recipient,'已通过' if role=='部门领导' else '待确认发送'))
        from review_queue import send as send_review
        return send_review(workflow,uid,week,revision)
    state=json.loads(latest[1])
    if state.get('issues'):return '本版仍有排期待核对项，未发布。'
    from publication_bundle import send
    try:delivery=send(workflow,uid,week,revision,'release-'+week+'-'+revision)
    except Exception as error:return '日程发布未完整完成：'+str(error)+'。文字和图片回执分别保留，不会把部分完成报告为全部完成。'
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS published_versions(week TEXT PRIMARY KEY,revision TEXT)')
        db.execute('INSERT OR REPLACE INTO published_versions VALUES(?,?)',(week,revision))
        db.execute("UPDATE schedule_runs SET status='已发布' WHERE week=? AND revision=?",(week,revision))
        db.execute("UPDATE final_review_amendments SET state='已发布' WHERE week=? AND revision=?",(week,revision))
    return '终审回改版已由管理员确认，保留原审批记录，未重复送审。'+delivery
