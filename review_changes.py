"""Turn reviewer corrections into version-bound administrator decisions."""
from message_templates import render as _message
import json
from action_review import initialize,offer

async def propose(workflow,admin,mid,week,revision,text,*,requester=None,role=None):
    db=workflow.db;initialize(db)
    db.execute('CREATE TABLE IF NOT EXISTS review_change_requests(mid TEXT PRIMARY KEY,week TEXT,revision TEXT,requester TEXT,role TEXT,raw TEXT,state TEXT)')
    with db:db.execute('INSERT OR IGNORE INTO review_change_requests VALUES(?,?,?,?,?,?,?)',(mid,week,revision,requester,role,text,'待管理员核对'))
    from final_amendments import basis
    final_return=basis(db,week,revision)
    db.execute('CREATE TABLE IF NOT EXISTS review_change_proposals(mid TEXT PRIMARY KEY,reply TEXT)');db.commit()
    saved=db.execute('SELECT reply FROM review_change_proposals WHERE mid=?',(mid,)).fetchone()
    if saved:return saved[0]
    latest=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
    if not latest or latest[0]!=revision:return _message('review_changes.propose_01')
    sources=dict(db.execute('SELECT id,payload FROM meetings WHERE week=?',(week,)).fetchall())
    from conflict_policy import policy
    result=await workflow.extract(
        policy()+'\n把审核修改意见整理为管理员待核对方案，不执行。返回 {"修改":[{"会议编号":"","变更":{},"冲突说明":"","核对方向":""}],"待澄清":""}。'
        '只能匹配上下文真实会议。变更允许已取消（明确取消/删除会议时为true）、名称、固定时间、时长分钟、必须参会人、拟用地点、备注、负责人、允许与BU并行、本次授权。'
        '完整保留未要求变更的参会人和授权。比较现有本次授权、备注、参会人与新要求，发现冲突必须说明旧要求和新要求，请管理员选择采纳新意见、保留原安排或其他调整。'
        '如新意见推翻本次授权的一部分，提出对应本次授权的新完整文本并保留其余限制；仅针对该周该会议，不修改历史或长期规则。'
        '不得将未明确对象、未知值或推测写成修改。多会议分别列出；无法确定则待澄清。',text,
        {'目标周':week,'送审版本':revision,'会议':[{'会议编号':k,**json.loads(v)} for k,v in sources.items()]})
    lines=[]
    allowed={'已取消','名称','固定时间','时长分钟','必须参会人','拟用地点','备注','负责人','允许与BU并行','本次授权'}
    for item in result.get('修改',[])[:4]:
        key=item.get('会议编号');changes=item.get('变更')
        if key not in sources or not isinstance(changes,dict):continue
        changes={k:v for k,v in changes.items() if k in allowed and isinstance(v,(str,int,bool))}
        if not changes:continue
        original=json.loads(sources[key])
        payload={'会议编号':key,'周一日期':week,'排布版本':revision,'变更':changes,'审核反馈':mid,'重新生成并发送':True}
        n=offer(db,admin,'修改会议',payload,sources[key])
        details='；'.join(k+'：'+str(original.get(k,_message('common.unspecified')))+' → '+str(v) for k,v in changes.items())
        next_step=_message('review_changes.propose_02') if final_return else _message('review_changes.propose_03')
        lines.append(_message('review_changes.propose_06', p0=f"{original.get('名称', key)}", p1=f'{details}', p2=f"{original.get('本次授权') or _message('common.unrecorded')}", p3=str(item.get('冲突说明') or _message('review_changes.propose_04')), p4=str(item.get('核对方向') or _message('review_changes.propose_05')), p5=next_step))
    answer='\n\n'.join(lines) or _message('review_changes.propose_07')
    if result.get('待澄清'):answer+=_message('review_changes.propose_08', p0=str(result['待澄清']))
    with db:db.execute('INSERT OR IGNORE INTO review_change_proposals VALUES(?,?)',(mid,answer))
    return answer
