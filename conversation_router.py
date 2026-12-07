"""Model proposes a route; code owns authorization and execution."""
import json

async def classify(workflow, audit, uid, text, bu_context):
    history=[]
    rows=audit.execute('SELECT message_id,content FROM incoming_audit WHERE sender=? ORDER BY received_at DESC LIMIT 8',(uid,)).fetchall()
    for mid,raw in reversed(rows):
        body=json.loads(raw)
        mixed='\n'.join(i.get('text',{}).get('content','') for i in body.get('mixed',{}).get('msg_item',[]) if i.get('msgtype')=='text')
        history.append({'用户':((body.get('text') or body.get('voice') or {}).get('content','') or mixed)[:6000]})
        if audit.execute("SELECT 1 FROM sqlite_master WHERE name='image_understanding'").fetchone():
            visual=audit.execute('SELECT content FROM image_understanding WHERE mid=?',(mid,)).fetchone()
            if visual:history.append({'图片识别':visual[0][:6000]})
        answer=audit.execute("SELECT content FROM reply_audit WHERE message_id=? AND final=1 ORDER BY id DESC LIMIT 1",(mid,)).fetchone()
        if answer: history.append({'机器人':answer[0][:2500]})
    from task_context import assemble
    evidence=assemble(workflow.db,audit,uid,'',text,workflow)
    result=await workflow.extract(
        '判断本轮输入与上下文的关系，只返回 {"路由":"会议补充|BU回复|事项问题|其他|不明确"}。'
        '先判断整句是单任务还是多任务，查询或整体确认不能作为单场草稿编辑；查询全部会议应走其他，不得走会议补充。'
        '存在会议草稿不代表本轮一定补充会议。结合最近机器人问题和用户消息；登记或新增会议及对会议字段的回答用会议补充；'
        '请回复、刚才那个呢等催促应关联最近未完成任务，最近在补会议则用会议补充，不要求用户重述。'
        'BU日程预览确认、忽略待定等回复用BU回复；运营业务事项查询进展用事项问题。判断不明确用不明确，禁止执行任何操作。',
        text,{'任务关联证据':evidence,'最近对话':history,'待确认BU版本':bu_context})
    route=result.get('路由')
    return route if route in {'会议补充','BU回复','事项问题','其他','不明确'} else '不明确'
