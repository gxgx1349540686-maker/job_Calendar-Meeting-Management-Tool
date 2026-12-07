"""Read actual execution receipts, separate from meeting business snapshots."""
from scheduling_graph import ADMIN
import json
def action_details(db,uid,number=None):
    exists=db.execute("SELECT 1 FROM sqlite_master WHERE name='action_reviews'").fetchone()
    if not exists:return '没有可查询的核对项。'
    query='SELECT id,kind,payload,state FROM action_reviews WHERE userid=?'
    args=[uid]
    if number is not None:query+=' AND id=?';args.append(number)
    else:query+=" AND state IN ('待确认','待补充','管理员接管')"
    rows=db.execute(query+' ORDER BY id DESC LIMIT 3',args).fetchall()
    if not rows:return '未找到属于你的对应核对项。'
    out=[]
    for n,kind,raw,state in rows:
        p=json.loads(raw);key=p.get('会议编号');source=db.execute('SELECT payload FROM meetings WHERE id=?',(key,)).fetchone() if key else None;old=json.loads(source[0]) if source else {}
        name=p.get('会议名称') or old.get('名称') or p.get('接收人') or ''
        lines=[f'核对项{n}：{kind}，{name}；状态：{state}。']
        if state!='待确认':
            result=db.execute('SELECT result FROM action_reviews WHERE id=?',(n,)).fetchone()
            if result and result[0]:lines.append(result[0])
        for field,value in p.get('变更',{}).items():lines.append(field+'：'+str(old.get(field) or '未填写')+' → '+str(value))
        if p.get('问题'):lines.append('核对内容：'+p['问题'])
        if kind=='发布后调整':lines.append('下一步：可先生成调整草案；管理员确认后更新正式日程图并发布，不增加其他审批。')
        elif state=='待确认':lines.append('当前尚未执行这项变更；可以自然回复确认、调整或取消。')
        out.append('\n'.join(lines))
    return '\n\n'.join(out)
def status(db,uid):
    tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")};lines=[]
    if {'agent_plans','agent_plan_actions'}<=tables:
        lines.extend('任务'+p+' 动作'+a+'：'+state+'；'+(result or '等待依赖') for p,a,state,result in db.execute('SELECT p.id,a.id,a.state,a.result FROM agent_plans p JOIN agent_plan_actions a ON a.plan=p.id WHERE p.owner=? ORDER BY p.rowid DESC,a.ordinal LIMIT 20',(uid,)))
    if 'post_change_requests' in tables:
        for action,meeting,state in db.execute('SELECT action,meeting,state FROM post_change_requests '+('' if uid==ADMIN else 'WHERE requester=? ')+'ORDER BY id DESC LIMIT 5',() if uid==ADMIN else (uid,)):
            notice=db.execute('SELECT state FROM post_change_notices WHERE action=?',(action,)).fetchone()
            lines.append(f'发布后调整核对项{action}：{meeting}，{state}；管理员通知：'+(notice[0] if notice else '尚未发送'))
    if uid==ADMIN and 'agent_pending_context' in tables:
        p=db.execute('SELECT domain,question FROM agent_pending_context WHERE userid=?',(uid,)).fetchone()
        if p:lines.append('当前任务类型：'+p[0]+'。')
        pending=action_details(db,uid)
        if not pending.startswith(('没有','未找到')):lines.append(pending)
    if 'special_inquiries' in tables:
        rows=db.execute('SELECT id,name,purpose,state FROM special_inquiries '+('' if uid==ADMIN else 'WHERE recipient=? ')+'ORDER BY id DESC LIMIT 3',() if uid==ADMIN else (uid,)).fetchall()
        lines.extend(f'专项核对{n}：{name}，{purpose}，{state}。' for n,name,purpose,state in rows)
    if uid==ADMIN and 'publication_parts' in tables:
        rows=db.execute('SELECT week,part,state FROM publication_parts ORDER BY rowid DESC LIMIT 4').fetchall()
        lines.extend(f'{week}群发布：{part}—{state}。' for week,part,state in rows)
    if uid==ADMIN and 'published_versions' in tables:
        row=db.execute('SELECT week,revision FROM published_versions ORDER BY week DESC LIMIT 1').fetchone()
        if row:
            lines.append(row[0]+'已有群发布版本记录。')
            has_text='publication_parts' in tables and db.execute("SELECT 1 FROM publication_parts WHERE week=? AND revision=? AND part='文字' AND state='已发送'",row).fetchone()
            if not has_text:lines.append('尚未查到本版配套文字发送成功回执，不能认定文字和图片均完成。')
    if uid==ADMIN and 'scheduled_publications' in tables:
        r=db.execute('SELECT due_at,state FROM scheduled_publications ORDER BY rowid DESC LIMIT 1').fetchone()
        if r:lines.append('定时发布：'+r[0]+'，'+r[1]+'。')
    return '\n'.join(lines) if lines else '未查到与你本轮任务关联的执行回执；当前未执行重试或改写会议。'
