"""Control-plane intent is classified without injecting meeting business facts."""
import json
from scheduling_graph import ADMIN
from task_failures import latest
from action_review import initialize,offer

def view_state(db,week):
    db.execute('CREATE TABLE IF NOT EXISTS schedule_view_settings(week TEXT PRIMARY KEY,payload TEXT,version INTEGER)');db.commit()
    r=db.execute('SELECT payload,version FROM schedule_view_settings WHERE week=?',(week,)).fetchone()
    return (json.loads(r[0]),r[1]) if r else ({},0)

async def handle(workflow,audit,uid,mid,text):
    from meeting_cancel import resume_target_reply
    continued=await resume_target_reply(workflow,audit,uid,mid,text)
    if continued is not None:return continued
    workflow.db.execute('CREATE TABLE IF NOT EXISTS presentation_requests(mid TEXT PRIMARY KEY,userid TEXT,state TEXT,reply TEXT)');workflow.db.commit()
    cached=workflow.db.execute('SELECT state,reply FROM presentation_requests WHERE mid=? AND userid=?',(mid,uid)).fetchone()
    if cached:return cached[1] or '这条展示修改正在处理，未重复执行。'
    failure=latest(workflow.db,uid)
    last=audit.execute('SELECT r.content,r.message_id FROM reply_audit r JOIN incoming_audit i ON i.message_id=r.message_id WHERE i.sender=? AND r.final=1 ORDER BY r.id DESC LIMIT 1',(uid,)).fetchone()
    recent=[]
    for oldmid,raw in audit.execute('SELECT message_id,content FROM incoming_audit WHERE sender=? ORDER BY rowid DESC LIMIT 6',(uid,)).fetchall()[::-1]:
        body=json.loads(raw);turn={'用户':((body.get('text') or body.get('voice') or {}).get('content',''))[:3000]}
        previous=audit.execute('SELECT content FROM reply_audit WHERE message_id=? AND final=1 ORDER BY id DESC LIMIT 1',(oldmid,)).fetchone()
        if previous:turn['机器人']=previous[0][:1800]
        if audit.execute("SELECT 1 FROM sqlite_master WHERE name='image_understanding'").fetchone():
            visual=audit.execute('SELECT content FROM image_understanding WHERE mid=?',(oldmid,)).fetchone()
            if visual:turn['图片识别材料']=visual[0][:2500]
        recent.append(turn)
    task=workflow.db.execute('SELECT domain,reference,question FROM agent_pending_context WHERE userid=?',(uid,)).fetchone() if workflow.db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_pending_context'").fetchone() else None
    bu_task=workflow.db.execute('SELECT week,revision FROM bu_image_drafts ORDER BY rowid DESC LIMIT 1').fetchone() if uid==ADMIN and workflow.db.execute("SELECT 1 FROM sqlite_master WHERE name='bu_image_drafts'").fetchone() else None
    related_failure=failure if failure and last and failure[0]==last[1] else None
    from task_context import assemble
    evidence=assemble(workflow.db,audit,uid,mid,text,workflow)
    result=await workflow.extract(
        '若同句话含多个独立请求，例如改图片同时查询事项，层级返回业务请求，交统一工具规划器拆分；不因优先处理某个请求丢弃其他请求。'
        '判断本轮交流的对象层级，返回 {"层级":"任务追问|核对项解释|展示修改|获取生成物|业务请求|需要澄清","对象":"会议日程图|其他|不明确","核对项编号":null,"接收对象":"本人|会议群|指定人员|不明确","内容版本":"正式|草稿|未指定"}。'
        '询问核对项是什么、具体修改内容、等待确认的内容时选择核对项解释并提取编号；没有编号则查看当前待确认项，不用泛化成任务失败。要求重新生成调整草案属于业务请求，应交给核对执行器读取待修改参数进行试排。'
        '核对项解释只用于实际询问解释，不能泛指所有核对相关输入。用户纠正“刚才只是讨论规则，还没有确认本版”、撤销或否认已确认状态，属于业务请求，应保留否定原意交业务执行器核查，不输出核对项说明代替纠错。'
        '获取生成物指查看、索取、发送或重发已有图表、日程图、报告或文件；对象字段必须识别具体生成物类型，日程图或会议日程地图统一为会议日程图，不能把报告或其他文件当成日程图。仅说生成物名称通常在索取该生成物，不是要求修改展示。请发送给我应结合最近索取对象理解，不是追问失败。'
        '要求发到会议群、按既定格式发布、沿用上周文字格式补发通知，均为业务请求，不能归到个人获取生成物或任务追问。包含没有文字吗以及明确补发/沿用格式的句子，要保留后续执行要求。'
        '任务追问指询问机器人上一步为什么失败、没完成、没执行、回复错误、要求解释处理结果；这不是查询会议数据。'
        '展示修改指对已有生成物（日程图、图片、报告等）的排版、分行、显示隐藏文字、例外说明、字体、布局呈现提出调整；这不是会议草稿补充或业务备注修改。'
        '调整某场会议参会人姓名的顺序/次序属于会议字段请求，未明确图片、图上或仅显示时交业务请求，不因“顺序”误当排版。明确仅改图片则保留展示范围，不能改业务名单。'
        '对已展示核对项的明确确认、取消交业务请求，由核对执行器处理。'
        '要求向他人发送核对请求、代询参会安排并反馈管理员属于业务请求，不是追问机器人失败，也不是确认修改。'
        '纠正查询范围、说明一句话在回答哪轮业务问题，应承接完整问答与任务状态，属于业务请求；不要因它没有重复具体字段就要求从头澄清。只有确实不清楚对象且上下文也不能定位才需要澄清。'
        '只有确实查询或改变会议/事项本身的时间地点人员等业务内容才是业务请求。疑问与图片修改混合时优先任务追问。不要把因为上轮谈过会议就把所有输入视作会议查询。',
        text,{'任务关联证据':evidence,'上次机器人回复':last[0][:3000] if last else None,'最近完整问答':recent,'当前任务状态':task,'实际待核对BU预览':bu_task,'本轮关联的失败任务':related_failure[3] if related_failure else None})
    level=result.get('层级')
    from participant_order import business_order
    if level in ('展示修改','需要澄清','获取生成物') and business_order(text):return None
    if level=='核对项解释':
        from post_publication import migrate_pending
        from execution_status import action_details
        migrate_pending(workflow.db)
        number=result.get('核对项编号')
        return action_details(workflow.db,uid,number if type(number) is int else None)
    if level=='业务请求':return None
    if level=='获取生成物':
        if result.get('接收对象') in ('会议群','指定人员') or result.get('内容版本')=='正式':return None
        if not workflow.db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_runs'").fetchone():return None
        if result.get('对象')!='会议日程图':return '已理解为索取文件；尚未定位到具体可发送生成物，未替换成会议草稿或其他文件。请说明文件名称。'
        if uid!=ADMIN:return '日程图目前先由最高管理员核对；本周会议信息可以通过文字查询。'
        from agent_gateway import active_week
        from schedule_delivery import send_image
        return send_image(workflow,uid,active_week(workflow.db),request_id=mid)
    if level=='需要澄清' and (task or bu_task or evidence.get('候选任务') or evidence.get('持久动作计划')):
        return None # Delegate ambiguous business references; this layer must not guess an object or authorize writes.
    if level=='需要澄清' or level not in {'任务追问','展示修改'}:
        return '我还不能确定你是在追问上次处理结果、调整图片展示，还是修改会议本身。请指出要处理的对象，本次未修改数据。'
    if level=='任务追问':
        from execution_status import status
        if failure and last and failure[0]!=last[1]:
            return '本轮没有关联到该条旧失败记录。已核查当前执行回执：\n'+status(workflow.db,uid)
        if not failure:return status(workflow.db,uid)
        return '上次未完成的任务：'+failure[3]+'\n失败节点：'+failure[1]+'\n记录到的错误：'+failure[2]+'\n该任务未完成；不能将留存消息当作工具已执行。当前未修改会议信息，也不会返回会议草稿代替原因。'
    if uid!=ADMIN:return '已理解为图片展示调整；修改公共日程图需要最高管理员核对，未改动会议信息。'
    from agent_gateway import active_week
    week=active_week(workflow.db);r=workflow.db.execute('SELECT revision,payload FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
    if not r:return '没有找到可调整展示的日程图版本，未创建会议草稿。'
    current,version=view_state(workflow.db,week)
    from artifact_manifest import schedule_elements
    manifest=schedule_elements(json.loads(r[1]),current)
    proposal=await workflow.extract(
        '提取图片展示设置，返回 {"执行意愿":"执行|咨询|待定","设置":{},"元素操作":[{"类型":"例外说明","操作":"隐藏","会议名称":""}],"说明":""}。当前工具支持日程图展示设置。若用户修改其他生成物，只在说明中指出其对象和未接入的工具，不能伪装成已处理日程图。只允许：时间地点分行（布尔）、显示提报人（布尔）、隐藏例外会议（会议编号数组）。'
        '明确的删除、隐藏、调整请求执行意愿为执行；询问能否、假设、否定或要求暂不执行时为咨询或待定，不执行。图片中只有一处匹配说明时无需额外核对内部编号。本次例外不用展示是隐藏该会议例外说明，不删除授权、不改变参会人和时间地点。保留已有设置；依据图片可见元素的文字、类型及所属会议定位。若用户引用“本次例外”“这部分说明”，且图中只有一个例外说明，就已能唯一定位，不得要求用户提供内部编号。多个候选时用会议名称追问。'
        '需要其他尚未支持的展示调整时在说明中明确，不改成业务备注。',
        text,{'已有设置':current,'图片可见元素':manifest})
    settings=proposal.get('设置',{});clean={}
    if not isinstance(settings,dict):return '展示要求解析失败，未修改业务或图片。'
    for k in ('时间地点分行','显示提报人'):
        if type(settings.get(k)) is bool:clean[k]=settings[k]
    ids={x['id'] for x in json.loads(r[1]).get('rows',[])}
    hidden=settings.get('隐藏例外会议')
    if isinstance(hidden,list) and all(x in ids for x in hidden):clean['隐藏例外会议']=hidden
    operations=proposal.get('元素操作',[])
    if isinstance(operations,list):
        for op in operations:
            if not isinstance(op,dict) or op.get('类型')!='例外说明' or op.get('操作')!='隐藏':continue
            candidates=[element for element in manifest if element['类型']=='例外说明' and (not op.get('会议名称') or op['会议名称']==element['会议名称'])]
            if len(candidates)==1:
                clean['隐藏例外会议']=sorted(set(current.get('隐藏例外会议',[])+clean.get('隐藏例外会议',[])+[candidates[0]['会议编号']]))
            elif len(candidates)>1:
                return '图中有多处例外说明，请说明要隐藏哪场会议的说明：'+'、'.join(x['会议名称'] for x in candidates)+'。不需要提供内部编号。'
    if not clean:return str(proposal.get('说明') or '请说明希望调整哪部分图片展示，本次未修改会议资料。')
    initialize(workflow.db)
    n=offer(workflow.db,uid,'修改日程展示',{'周一日期':week,'排布版本':r[0],'展示版本':version,'设置':clean},json.dumps({'排布':r[0],'展示':version}))
    names={x['id']:x['title'] for x in json.loads(r[1]).get('rows',[])}
    descriptions=[]
    if clean.get('隐藏例外会议'):descriptions.append('隐藏'+ '、'.join(names.get(key,'对应会议') for key in clean['隐藏例外会议'])+'的例外说明')
    if '时间地点分行' in clean:descriptions.append('时间和地点分别成行' if clean['时间地点分行'] else '时间地点合并展示')
    if '显示提报人' in clean:descriptions.append('显示提报人' if clean['显示提报人'] else '隐藏提报人')
    if proposal.get('执行意愿')!='执行':
        return '展示调整方案：'+'；'.join(descriptions)+'。当前未执行；如需修改，请明确确认。'
    # Explicit, uniquely resolved presentation-only edits are reversible and already authorized.
    with workflow.db:
        claimed=workflow.db.execute("INSERT OR IGNORE INTO presentation_requests VALUES(?,?,'执行中','')",(mid,uid)).rowcount
    if not claimed:return '这条展示修改已在处理中，未重复执行。'
    from action_review import execute
    try:
        outcome=await execute(workflow,uid,n,True)
    except Exception:
        with workflow.db:workflow.db.execute("UPDATE presentation_requests SET state='未完成',reply='展示修改未完成，不能确认图片已发送；请查看本轮失败记录。' WHERE mid=?",(mid,))
        raise
    delivered='发送最高管理员' in outcome
    reply=('已完成：'+'；'.join(descriptions)+'，修改后的日程图已发送。') if delivered else ('本次处理结果：'+outcome)
    with workflow.db:workflow.db.execute('UPDATE presentation_requests SET state=?,reply=? WHERE mid=?',('已完成' if delivered else '未确认完成',reply,mid))
    return reply
