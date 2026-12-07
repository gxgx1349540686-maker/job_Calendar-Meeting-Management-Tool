"""Administrator-owned inquiry wording, bound to the original recipient and week."""
from message_templates import render as _message
import json,string
from scheduling_graph import ADMIN

def initialize(db):
    db.execute('CREATE TABLE IF NOT EXISTS collection_question_templates(topic TEXT PRIMARY KEY,template TEXT,source TEXT)')
    db.execute('CREATE TABLE IF NOT EXISTS inquiry_wording_revisions(action INTEGER,source TEXT,old_body TEXT,new_body TEXT,PRIMARY KEY(action,source))')
    db.commit()

def question(db,topic,week):
    initialize(db)
    from collection_defaults import defaults,question as default_question
    row=db.execute('SELECT template FROM collection_question_templates WHERE topic=?',(topic,)).fetchone()
    if not row:return default_question(topic,week)
    p=defaults(topic,week)
    return row[0].format_map({'目标周':week,'会议名称':topic,'默认时间':p['意向日期']+p['意向时段'],'默认参会人':p['必选参会人'],'顺序约束':p['顺序约束'] or '无'})

def preview(db,number):
    recipient,body=None,None
    raw=db.execute("SELECT payload FROM action_reviews WHERE id=? AND kind='发起审批请求' AND state='待确认'",(number,)).fetchone()
    if not raw:return _message('inquiry_drafts.preview_01')
    p=json.loads(raw[0]);default=p.get('超时默认')
    return _message('inquiry_drafts.preview_04', p0=p['接收人'], p1=p['问题'], p2=_message('inquiry_drafts.preview_02', p0=default['说明']) if default else _message('inquiry_drafts.preview_03'))

def revise(db,number,body,source,template=None):
    initialize(db)
    if not isinstance(body,str) or not body.strip():raise ValueError('请明确修改后的询问内容；原正文未改变。')
    if len(body.encode('utf-8'))>16000:raise ValueError('询问正文超过可发送长度；原正文未改变。')
    row=db.execute("SELECT payload FROM action_reviews WHERE id=? AND kind='发起审批请求' AND state='待确认'",(number,)).fetchone()
    if not row:raise ValueError('询问已开始处理，不能覆盖原发送内容。')
    p=json.loads(row[0]);old=p['问题'];p['问题']=body.strip()
    topic=(p.get('关联') or {}).get('topic')
    if template is not None:
        if not topic:raise ValueError('该核对没有会议类型，不能保存长期格式。')
        if not isinstance(template,str) or len(template.encode('utf-8'))>16000:raise ValueError('长期格式无效。')
        fields={field for _,field,spec,conversion in string.Formatter().parse(template) if field is not None}
        if fields-{'目标周','会议名称','默认时间','默认参会人','顺序约束'} or not {'目标周','会议名称'}<=fields:raise ValueError('长期格式需包含目标周与会议名称占位，不能保存固定旧周日期。')
        template.format_map(dict.fromkeys(fields,''))
    with db:
        db.execute('INSERT OR IGNORE INTO inquiry_wording_revisions VALUES(?,?,?,?)',(number,source,old,p['问题']))
        db.execute('UPDATE action_reviews SET payload=? WHERE id=? AND state=\'待确认\'',(json.dumps(p,ensure_ascii=False),number))
        if template is not None:db.execute('INSERT OR REPLACE INTO collection_question_templates VALUES(?,?,?)',(topic,template,source))
    return preview(db,number)

def authorized(db,reference,body):
    number=reference.get('administrator_action')
    if not number or not db.execute("SELECT 1 FROM sqlite_master WHERE name='action_reviews'").fetchone():return False
    row=db.execute("SELECT payload FROM action_reviews WHERE id=? AND userid=? AND kind='发起审批请求' AND state='已执行'",(number,ADMIN)).fetchone()
    if not row:return False
    p=json.loads(row[0]);scope=p.get('关联') or {}
    return p.get('问题')==body and all(scope.get(k)==reference.get(k) for k in ('week','topic'))

async def hold_unapproved(workflow,bot,job):
    """Retire legacy direct-send jobs and offer the administrator the actual body."""
    from action_review import initialize as action_schema,offer
    db=workflow.db;action_schema(db);ref=json.loads(job[6])
    payload={'接收人':job[3],'问题':job[4],'超时默认':None,'关联':{k:ref[k] for k in ('week','topic','purpose') if k in ref}}
    number=None
    for candidate,raw in db.execute("SELECT id,payload FROM action_reviews WHERE userid=? AND kind='发起审批请求' AND state='待确认'",(ADMIN,)):
        p=json.loads(raw);scope=p.get('关联') or {}
        if all(scope.get(k)==ref.get(k) for k in ('week','topic')):number=candidate;break
    if number is None:number=offer(db,ADMIN,'发起审批请求',payload,'held-collection-'+str(job[0]))
    with db:db.execute("UPDATE approval_jobs SET state='待管理员确认询问正文' WHERE id=?",(job[0],))
    try:await bot.send_message(ADMIN,{'msgtype':'markdown','markdown':{'content':preview(db,number)}})
    except Exception:pass
