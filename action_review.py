"""Version-bound, numbered meeting actions; no autonomous execution loop."""
import asyncio,json,re,hashlib
from datetime import date,timedelta
from scheduling_graph import ADMIN

def initialize(db):
    db.executescript("""CREATE TABLE IF NOT EXISTS action_reviews(id INTEGER PRIMARY KEY AUTOINCREMENT,userid TEXT,kind TEXT,payload TEXT,fingerprint TEXT,state TEXT DEFAULT '待确认',result TEXT);
    CREATE TABLE IF NOT EXISTS action_review_messages(mid TEXT PRIMARY KEY,reply TEXT);""")

def fingerprint(raw):
    return hashlib.sha256(raw.encode()).hexdigest()

def offer(db,uid,kind,payload,source):
    raw=json.dumps(payload,ensure_ascii=False)
    existing=db.execute("SELECT id FROM action_reviews WHERE userid=? AND kind=? AND payload=? AND fingerprint=? AND state='待确认'",(uid,kind,raw,fingerprint(source))).fetchone()
    if existing:return existing[0]
    with db:
        return db.execute('INSERT INTO action_reviews(userid,kind,payload,fingerprint) VALUES(?,?,?,?)',(uid,kind,raw,fingerprint(source))).lastrowid

def seed(db,uid):
    initialize(db);lines=[]
    for key,raw in db.execute("SELECT id,fields FROM meeting_submissions WHERE id IN (5,6) AND status='待管理员核对'").fetchall():
        f=json.loads(raw);n=offer(db,uid,'纳入会议',{'提报编号':key},raw)
        lines.append(f"确认{n}：将会议#{key}「{f.get('会议名称')}」纳入排期输入，时间：{f.get('预期开会时间')}。未明确的日期和时长继续标为待核对，不自动发布。")
    week='2026-11-23';n=offer(db,uid,'生成排期',{'周一日期':week},week)
    lines.append(f'确认{n}：使用已纳入会议及BU占用生成{week}当周排布草案；暂不向会议群发布最终会议日程、暂不创建正式会议邀请或预订会议室。请先确认需要纳入的会议。')
    return '\n\n'.join(lines)

async def handle(workflow,uid,mid,text):
    db=workflow.db;initialize(db)
    from post_publication import migrate_pending
    migrate_pending(db)
    cached=db.execute('SELECT reply FROM action_review_messages WHERE mid=?',(mid,)).fetchone()
    if cached:return cached[0]
    pending=db.execute("SELECT id,kind,payload FROM action_reviews WHERE userid=? AND state='待确认' ORDER BY id",(uid,)).fetchall()
    if not pending:return None
    action_context=[]
    has_meetings=bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='meetings'").fetchone())
    for n,kind,raw in pending:
        params=json.loads(raw);key=params.get('会议编号')
        meeting=db.execute('SELECT payload FROM meetings WHERE id=?',(key,)).fetchone() if key and has_meetings else None
        action_context.append({'编号':n,'动作':kind,'参数':{k:v for k,v in params.items() if k!='输入版本'},'当前会议':json.loads(meeting[0]) if meeting else None})
    parsed=await workflow.extract(
        '逐项理解本轮核对意见，不要求固定格式。返回 {"意见":[{"编号":1,"决定":"确认|拒绝|修改|预览|解释|待定","说明":"","变更":{},"清空字段":[],"超时默认":null,"询问正文":"","后续询问模板":null}],"后续动作":[{"工具":"重新生成排期","目标周":"YYYY-MM-DD"}],"其他请求":"","答复":""}。'
        '询问核对项是什么或包含哪些修改时，决定为解释，返回对应核对项的真实内容。要求生成/重新生成调整草案时，对于发布后调整决定为预览，不是确认正式修改；应执行只读试排工具而非回复继续等待。与待确认项无关的新任务不列为待定，放其他请求。'
        '管理员修改发起审批请求的询问措辞/格式时，询问正文必须返回修改后的完整内容；按接收人、会议类型关联，不把询问措辞写入会议业务字段。只编辑则决定修改；明确要求按修改后的正文发送才决定确认。修改范围覆盖多个已列询问时逐项返回，不修改接收人或关联目标周。'
        '只有管理员明确要求今后沿用格式时才返回后续询问模板；允许占位{目标周}、{会议名称}、{默认时间}、{默认参会人}、{顺序约束}，须包含目标周、会议名称，不固化本周日期。未要求长期保存返回null。'
        '管理员补充本次审批/核对三次未回复后的默认结果时，在超时默认填{"决定":"通过|拒绝|待定|保留原安排|指定处理","说明":"管理员明确的口径"}，不能自己猜默认；如同时要求发送，可确认原发送动作。所有人员核对每15分钟一次共3次，45分钟处理指定默认。'
        '按编号、会议名称或上下文匹配对象，支持一部分确认一部分拒绝。确认、同意、可以、照此办理等明确认可都可识别；不确认、否定、假设、引用和询问确认含义绝不是同意。'
        '针对审核修改方案，采纳新意见表示确认，保留原安排表示拒绝该修改，其他调整表示修改；结合冲突与变更参数理解，不要求用户重复编号。'
        '不清楚对象时不猜编号，在答复中追问；涉及某动作的疑问或调整，仅该项待定或修改，不阻止其他明确确认项。'
        '确认并重新生成布局、修改后刷新日程属于同一任务链：先确认已有修改，再在后续动作给出重新生成排期，使用修改后的当前资料。不要把该后续动作降为文字记录。'
        '用户明确要求执行已展示的生成排期预览时，可确认对应项；内部输入版本是程序字段，不要求用户提供。'
        '有确认同时附带独立请求时保留其他请求，不能丢弃。其他请求填用户要求的原意，不编造授权。'
        '答复解释疑问：暂不发布指暂不向会议群发布最终会议日程，暂不预约指暂不创建正式会议邀请或预订会议室。'
        '修改会议时在变更中给出名称、固定时间、时长分钟、必须参会人、拟用地点、备注、负责人、提报人、允许与BU并行等明确修改值，清空字段仅备注。不得编造未知参数。'
        '对发布后调整，如果管理员明确允许新日期与BU重叠，变更同时填允许与BU并行为true、本次授权为管理员本轮原意并带具体日期；这是新方案修改，不能当成确认旧参数。先展示新预览待确认。排会约束使用结构化对象，允许重叠会议使用真实编号数组。'
        '管理员针对参会冲突选定删人、分段或改期方向时，基于当前会议及待审变化构造新方案；只删除指定人员须保留其余完整名单与线上安排，不把被删人的名字误存为全部名单。信息不足只问必要缺项，不从头重报会议。'
        '答复只回答疑问，不预判执行结果、不重复内部版本标识。工具实际完成情况由程序回执决定。'
        '改动参数必须重新预览核对，不视为同意旧参数。',text,
        {'待确认动作':action_context})
    opinions=parsed.get('意见',[])
    if not isinstance(opinions,list):return '这次核对意见未能完整解析，请再说明需要同意或调整的会议。'
    available={n for n,_,_ in pending};answers=[];seen=set();changed_weeks=set();generated_weeks=set();blocked_weeks=set()
    direction_groups={}
    for item in opinions:
        if not isinstance(item,dict) or item.get('决定')!='确认':continue
        original=next((p for p in pending if p[0]==item.get('编号')),None)
        if original:
            group=json.loads(original[2]).get('核对组')
            if group:direction_groups.setdefault(group,set()).add(original[0])
    if any(len(ids)>1 for ids in direction_groups.values()):return '本轮同时选中了同一冲突的多个处理方向，请先明确采用哪个方向；当前未向相关人员发送。'
    for item in opinions:
        if not isinstance(item,dict):continue
        n=item.get('编号');decision=item.get('决定')
        if type(n) is not int or n not in available or n in seen:continue
        seen.add(n)
        if decision=='解释':
            from execution_status import action_details
            answers.append(action_details(db,uid,n))
        elif decision=='预览':
            kind=db.execute('SELECT kind FROM action_reviews WHERE id=?',(n,)).fetchone()[0]
            if kind=='发布后调整':
                from post_publication import preview
                answers.append(preview(workflow,uid,n))
            else:
                from execution_status import action_details
                answers.append(action_details(db,uid,n))
        elif decision in {'确认','拒绝'}:
            original_kind=db.execute('SELECT kind FROM action_reviews WHERE id=?',(n,)).fetchone()[0]
            if original_kind=='发起审批请求' and item.get('询问正文'):
                from inquiry_drafts import revise
                revise(db,n,item['询问正文'],mid,item.get('后续询问模板'))
            if decision=='确认' and isinstance(item.get('超时默认'),dict):
                kind,raw=db.execute('SELECT kind,payload FROM action_reviews WHERE id=?',(n,)).fetchone();params=json.loads(raw)
                from approval_jobs import default_result
                default=default_result(item['超时默认'])
                if kind=='发起专项核对':
                    for request in params['核对请求']:request['超时默认']=default
                elif kind in ('发送送审','发起审批请求'):params['超时默认']=default
                with db:db.execute('UPDATE action_reviews SET payload=? WHERE id=?',(json.dumps(params,ensure_ascii=False),n))
            from task_runtime import run_action
            reply=await run_action(workflow,uid,n,decision=='确认')
            answers.append(f'核对项{n}：'+reply)
            original=next((entry for entry in pending if entry[0]==n),None)
            params=json.loads(original[2]) if original else {}
            week=params.get('周一日期')
            if decision=='确认' and week:
                state=db.execute('SELECT state FROM action_reviews WHERE id=?',(n,)).fetchone()
                if original[1]=='修改会议' and state and state[0]=='已执行':changed_weeks.add(week)
                elif original[1]=='生成排期' and state and state[0]=='已执行':generated_weeks.add(week)
                else:blocked_weeks.add(week)
        elif decision=='修改':
            original_kind=db.execute('SELECT kind FROM action_reviews WHERE id=?',(n,)).fetchone()[0]
            if original_kind=='发起审批请求':
                from inquiry_drafts import revise
                try:answers.append(revise(db,n,item.get('询问正文'),mid,item.get('后续询问模板')))
                except ValueError as error:answers.append(str(error))
                continue
            with db:db.execute("UPDATE action_reviews SET state='待修改',result=? WHERE id=? AND userid=?",(str(item.get('说明','')),n,uid))
            original=db.execute('SELECT kind,payload FROM action_reviews WHERE id=? AND userid=?',(n,uid)).fetchone()
            params=json.loads(original[1]);meeting=params.get('会议编号') or (f"submission-{params['提报编号']}" if params.get('提报编号') else None)
            source=db.execute('SELECT week,payload FROM meetings WHERE id=?',(meeting,)).fetchone() if meeting else None
            allowed={'名称','固定时间','时长分钟','必须参会人','拟用地点','备注','负责人','提报人','允许与BU并行'}
            if params.get('审核反馈') or params.get('接管任务'):allowed.update({'本次授权','参会安排'})
            if original[0]=='发布后调整':
                from post_publication import ALLOWED
                allowed.update(ALLOWED)
            changes=item.get('变更',{});changes={k:v for k,v in changes.items() if k in allowed and (isinstance(v,(str,int,bool)) or (k in ('排会约束','允许重叠会议') and isinstance(v,(dict,list))))} if isinstance(changes,dict) else {}
            clear=item.get('清空字段',[]);clear=[k for k in clear if k=='备注'] if isinstance(clear,list) else []
            if source and (changes or clear):
                next_params={'会议编号':meeting,'周一日期':source[0],'变更':changes,'清空字段':clear}
                if params.get('审核反馈') or params.get('接管任务') or params.get('终审回改'):
                    next_params.update({k:params[k] for k in ('审核反馈','接管任务','终审回改','重新生成并发送','排布版本') if k in params})
                    next_params['变更']={**params.get('变更',{}),**changes}
                if original[0]=='发布后调整':
                    from post_publication import propose
                    answers.append(propose(workflow,uid,meeting,source[0],{**params.get('变更',{}),**changes},mid=mid,raw=text,parent_action=n))
                    continue
                updated=offer(db,uid,'修改会议',next_params,source[1])
                answers.append(f'旧核对项{n}已停止执行。新核对项{updated}：'+json.dumps(changes,ensure_ascii=False)+'；清空'+str(clear)+'。请核对新预览后确认。')
            else:
                answers.append(f'核对项{n}已记录调整要求：'+str(item.get('说明',''))+'。旧预览已停止执行；修改对象或参数尚未明确，请补充。')
        else:
            from execution_status import action_details
            answers.append(action_details(db,uid,n))
    followups=parsed.get('后续动作',[])
    if isinstance(followups,list) and uid==ADMIN:
        for follow in followups[:4]:
            if not isinstance(follow,dict) or follow.get('工具')!='重新生成排期':continue
            week=follow.get('目标周')
            if not week and len(changed_weeks)==1:week=next(iter(changed_weeks))
            if week in changed_weeks and week not in blocked_weeks and week not in generated_weeks:
                # One explicitly requested dependent action, never an autonomous loop.
                outcome=await asyncio.to_thread(workflow.scheduling.run,'生成排期',week)
                answers.append('已按本轮确认后的最新会议信息重新生成排布：\n'+outcome)
                generated_weeks.add(week)
    if generated_weeks:
        parsed['其他请求']='' if any(x in str(parsed.get('其他请求','')) for x in ('生成','布局','排期','排布')) else parsed.get('其他请求','')
    executed_opinions=any(isinstance(x,dict) and x.get('编号') in available and x.get('决定') in {'确认','拒绝','修改'} for x in opinions)
    # Execution results are exclusively supplied by tools, never model forecasts.
    if parsed.get('答复') and not generated_weeks and not executed_opinions:answers.append(str(parsed['答复']))
    extra=parsed.get('其他请求')
    if isinstance(extra,str) and extra.strip():
        # Dispatch remaining requests through the same service gates, once only.
        # No pre-execution model text is allowed to impersonate a tool result.
        from conversation_control import handle as control
        from agent_gateway import handle as business
        from types import SimpleNamespace
        audit=getattr(workflow,'audit_db',None)
        if audit is not None:
            follow=await control(workflow,audit,uid,mid,extra)
            if follow is None:follow=await business(workflow,audit,uid,mid,extra)
            if follow is not None:answers.append(follow)
            else:answers.append('附带请求已保留，但没有匹配到可执行工具；本次未对此请求执行操作，不会改写为会议补充。')
        else:
            answers.append('附带请求已保留，当前执行环境缺少对话记录连接，未擅自执行。')
    if not answers:return None
    answer='\n\n'.join(answers)
    with db:db.execute('INSERT OR IGNORE INTO action_review_messages VALUES(?,?)',(mid,answer))
    from agent_state import pending as save_pending
    save_pending(db,uid,'动作执行',str(mid),answer)
    return answer

async def execute(workflow,uid,number,approved):
    db=workflow.db
    match=('','确认' if approved else '取消',str(number))
    row=db.execute('SELECT kind,payload,fingerprint,state,result FROM action_reviews WHERE id=? AND userid=?',(match[2],uid)).fetchone()
    if not row:return '找不到属于你的这条核对项，请提供完整编号。'
    if row[3]!='待确认':return row[4] or '这条核对已处理，不会重复执行。'
    from durable_plan import review_allowed
    if not review_allowed(db,int(number)):return '该动作所属任务已暂停或取消，未执行。'
    if uid!=ADMIN:return '这项会议排布操作需要最高管理员确认。'
    if match[1]=='取消':
        with db:db.execute("UPDATE action_reviews SET state='已取消',result='已取消该动作。' WHERE id=?",(match[2],))
        if row[0]=='发布后调整':
            from post_publication import initialize_state
            initialize_state(db)
            with db:db.execute("UPDATE post_change_requests SET state='管理员未批准/已取消' WHERE action=?",(number,))
        return '已取消该动作。'
    payload=json.loads(row[1]);kind=row[0];terminal_basis=None
    if kind=='修订会议提报':
        from intake_revision import execute_review
        return execute_review(workflow,uid,int(number),payload)
    if kind=='发起专项核对':
        from approval_jobs import default_result
        try:
            for request in payload['核对请求']:default_result(request.get('超时默认'))
        except ValueError as error:return str(error)+'。补充默认口径后可继续原任务，当前未发送。'
        from special_inquiries import valid_anchor
        if not valid_anchor(db,payload['周一日期'],payload['排布版本']):return '会议版本已变化，请重新核对处理方向与问题，未发送。'
        for key,original in payload.get('会议原文',{}).items():
            current=db.execute('SELECT payload FROM meetings WHERE id=? AND week=?',(key,payload['周一日期'])).fetchone()
            if not current or current[0]!=original:return '会议信息已变化，请重新核对处理方向，未发送。'
        group=payload.get('核对组')
        if group:
            for other,raw in db.execute("SELECT id,payload FROM action_reviews WHERE userid=? AND kind='发起专项核对' AND state IN ('已执行','发送未确认','发送失败','待建立会话')",(uid,)):
                if other!=int(number) and json.loads(raw).get('核对组')==group:return '该冲突已有选定方向；如需改选，请先说明调整要求，当前未另发核对。'
        from special_inquiries import send
        result='已确认核对方向：'+str(payload.get('处理方向') or '所列专项核对')+'。\n'
        result+='\n'.join(send(workflow,uid,'action-'+str(number),payload['周一日期'],payload['排布版本'],x['会议编号'],x['接收人姓名'],x['核对事项'],x['问题'],explicit=True,required_fields=x.get('需确认参数'),default=x.get('超时默认')) for x in payload['核对请求'])
        result+='\n收到回复后反馈管理员决定；本次未修改会议。'
        if group:
            with db:
                for other,raw in db.execute("SELECT id,payload FROM action_reviews WHERE userid=? AND kind='发起专项核对' AND state='待确认'",(uid,)).fetchall():
                    if other!=int(number) and json.loads(raw).get('核对组')==group:db.execute("UPDATE action_reviews SET state='未选择',result='管理员已选择其他处理方向，本项未发送。' WHERE id=?",(other,))
    elif kind=='纳入会议':
        source=db.execute('SELECT fields,status,sender FROM meeting_submissions WHERE id=?',(payload['提报编号'],)).fetchone()
        if not source or fingerprint(source[0])!=row[2]:return '会议信息已变化，本次确认未执行，需要重新生成核对项。'
        from business_identity import defaults
        f=defaults(json.loads(source[0]),source[2]);when=f.get('预期开会时间','');day=re.search(r'20\d{2}-\d{2}-\d{2}',when)
        if day:
            d=date.fromisoformat(day[0]);week=(d-timedelta(days=d.weekday())).isoformat()
        else:week='2026-11-23'
        p={'名称':f['会议名称'],'必须参会人':f.get('必选参会人'),'固定时间':when,'负责人':f.get('组织人') or f.get('负责人',''),'提报人ID':source[2],'提报人':f.get('提报人'),'负责人来源':f.get('负责人来源'),'备注':f.get('备注',''),'状态':'已审批，待排会','拟用地点':'待定','来源收件':payload['提报编号']}
        # Do not invent unknown duration or convert ambiguous dates silently.
        t=re.search(r'(\d{1,2})[:：](\d{2}).*?(\d{1,2})[:：](\d{2})',when)
        if t:
            a,b,c,d=map(int,t.groups());p['时长分钟']=(c*60+d)-(a*60+b)
        with db:
            db.execute('INSERT OR REPLACE INTO meetings VALUES(?,?,?,?)',(f"submission-{payload['提报编号']}",week,source[2],json.dumps(p,ensure_ascii=False)))
            db.execute("UPDATE meeting_submissions SET status='已核对' WHERE id=?",(payload['提报编号'],))
        result=f"会议#{payload['提报编号']}已纳入排期输入。日期或时长未明确的部分会在排布时提示核对；尚未发布。"
    elif kind=='修改日程展示':
        from conversation_control import view_state
        week=payload['周一日期'];current,version=view_state(db,week)
        latest=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
        if not latest or latest[0]!=payload['排布版本'] or version!=payload['展示版本']:return '日程图或展示设置已变化，需重新核对展示预览。'
        current.update(payload['设置'])
        with db:db.execute('INSERT OR REPLACE INTO schedule_view_settings VALUES(?,?,?)',(week,json.dumps(current,ensure_ascii=False),version+1))
        from schedule_delivery import send_image
        result='展示设置已更新；'+send_image(workflow,uid,week)
    elif kind=='发送送审':
        from review_queue import send
        result=send(workflow,uid,payload['周一日期'],payload['版本'],payload.get('超时默认'))
    elif kind=='发起审批请求':
        from approval_jobs import track,default_result
        from special_inquiries import contacts
        default=default_result(payload.get('超时默认'));recipient=contacts(db).get(payload['接收人'])
        if not recipient:return '接收人账号尚未核实，当前未发送，请管理员处理。'
        reference=payload.get('关联',{});reference['kind']='custom';reference['administrator_action']=int(number)
        n=track(db,'custom-action-'+str(number),recipient,payload['接收人'],payload['问题'],default,reference)
        result=f'审批事项{n}已登记，按15分钟、最多3次发送；未回复按本次指定默认处理。待实际发送回执，不将登记视作已送达。'
    elif kind=='创建企业日程':
        from native_calendar import execute as write_calendar
        result=write_calendar(workflow,uid,payload)
    elif kind=='发布后调整':
        from post_publication import apply
        result=await apply(workflow,uid,int(number))
        if not result.startswith('发布后调整已由管理员批准'):return result
    elif kind=='修改会议':
        if payload.get('审核反馈') or payload.get('接管任务') or payload.get('终审回改'):
            from final_amendments import basis
            terminal_basis=basis(db,payload['周一日期'],payload.get('排布版本'))
        if payload.get('排布版本'):
            current=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(payload['周一日期'],)).fetchone()
            if not current or current[0]!=payload['排布版本']:return '排布版本已变化，需要重新核对审核修改方案。'
        key=payload['会议编号'];source=db.execute('SELECT payload FROM meetings WHERE id=? AND week=?',(key,payload['周一日期'])).fetchone()
        if not source or fingerprint(source[0])!=row[2]:return '原会议信息已变化，需要重新生成修改预览。'
        from meeting_identity_updates import apply as apply_identity,sync as sync_identity,invalidate_preview_checks
        origin=db.execute('SELECT owner FROM meetings WHERE id=?',(key,)).fetchone()[0]
        updated=apply_identity(db,json.loads(source[0]),payload['变更'],origin)
        if payload.get('议题收件'):
            db.execute('CREATE TABLE IF NOT EXISTS meeting_agenda_links(meeting TEXT,submission INTEGER,PRIMARY KEY(meeting,submission))')
        if payload['变更'].get('允许与BU并行') is True:updated['并行授权已核对']=True
        for field in payload.get('清空字段',[]):updated.pop(field,None)
        if '时长分钟' in updated and (type(updated['时长分钟']) is not int or not 1<=updated['时长分钟']<=480):return '会议时长需为1至480分钟，本次未执行。'
        from meeting_lifecycle import prepare,sync_sources
        updated=prepare(updated,payload['周一日期'],actor=uid,source='review-'+str(number),confirmed=True)
        with db:
            db.execute('UPDATE meetings SET payload=? WHERE id=?',(json.dumps(updated,ensure_ascii=False),key))
            sync_sources(db,key,updated,'review-'+str(number))
            if any(k in payload['变更'] for k in ('负责人','提报人')):sync_identity(db,key,updated,'review-'+str(number))
            invalidate_preview_checks(db,payload['周一日期'])
            for submission in payload.get('议题收件',[]):db.execute('INSERT OR IGNORE INTO meeting_agenda_links VALUES(?,?)',(key,submission))
            db.execute('CREATE TABLE IF NOT EXISTS schedule_dirty(week TEXT PRIMARY KEY,reason TEXT)')
            db.execute('INSERT OR REPLACE INTO schedule_dirty VALUES(?,?)',(payload['周一日期'],'已确认会议修改，排布尚未重新生成'))
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_admin_confirmations'").fetchone():db.execute('DELETE FROM schedule_admin_confirmations WHERE week=?',(payload['周一日期'],))
            if not terminal_basis and db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_review_queue'").fetchone():
                db.execute("UPDATE schedule_review_queue SET state='会议信息已变更，需重新送审' WHERE week=?",(payload['周一日期'],))
            if payload.get('接管任务'):
                db.execute("UPDATE agent_handoffs SET state='业务已更新，待新版核对' WHERE id=?",(payload['接管任务'],))
                handoff=db.execute('SELECT payload FROM agent_handoffs WHERE id=?',(payload['接管任务'],)).fetchone()
                inquiry=json.loads(handoff[0]).get('核对编号') if handoff else None
                if inquiry:db.execute("UPDATE special_inquiries SET state='已由管理员确认完成' WHERE id=?",(inquiry,))
        from agent_state import event
        event(db,uid,'会议',key,'已确认修改',payload)
        result=('终审回改已保存，保留原审批记录；新版经管理员确认后仅再送组织负责人，通过后发布，不重送部门领导。' if terminal_basis else '会议修改已保存，旧整体确认已失效；请重新生成排布，当前未发布新日程。')
    elif kind=='生成排期':
        from agent_state import input_version
        if payload.get('输入版本') and payload['输入版本']!=input_version(db,payload['周一日期']):
            with db:db.execute("UPDATE action_reviews SET state='已失效' WHERE id=?",(match[2],))
            return '会议或BU输入已变化，旧预览已失效，请重新生成排期动作预览。'
        from schedule_preview_flow import request
        result=await request(workflow,uid,'review-'+str(number),payload['周一日期'])
        state=workflow.db.execute('SELECT state FROM preview_flows WHERE week=?',(payload['周一日期'],)).fetchone()[0]
        with db:db.execute('UPDATE action_reviews SET state=?,result=? WHERE id=?',('已执行' if state=='待管理员核对' else '待BU确认',result,number))
        return result
    else:return '此动作类型尚未支持，未执行。'
    final_state='已执行'
    if kind=='发起专项核对':
        receipts=db.execute('SELECT state FROM special_inquiries WHERE source=?',('action-'+str(number),)).fetchall()
        if len(receipts)!=len(payload['核对请求']) or any(r[0] not in ('待回复','已回复') for r in receipts):
            final_state='待建立会话' if receipts and all(r[0]=='待建立会话' for r in receipts) else ('发送失败' if receipts and all(r[0]=='发送失败' for r in receipts) else '发送未确认')
    with db:db.execute('UPDATE action_reviews SET state=?,result=? WHERE id=?',(final_state,result,match[2]))
    if kind=='修改会议' and payload.get('重新生成并发送'):
        try:
            generated=await asyncio.to_thread(workflow.scheduling.run,'生成排期',payload['周一日期'])
            if terminal_basis:
                from final_amendments import register
                revision=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(payload['周一日期'],)).fetchone()[0]
                register(db,payload['周一日期'],revision,terminal_basis)
            from schedule_delivery import send_image
            result+='\n'+str(generated)+'\n'+send_image(workflow,uid,payload['周一日期'])+('\n请管理员核对终审回改后的新版整体日程，确认后仅再送组织负责人，通过后发布，不重送部门领导。' if terminal_basis else '\n请核对新版整体排布；确认后再按部门领导、组织负责人顺序送审。')
        except Exception as error:
            result+='\n会议修改已保存，但刷新排布或发送图片未完成：'+type(error).__name__+'。需继续处理，尚未重新送审。'
            from task_failures import record,request
            record(db,uid,request.get().get('mid') or 'action-'+str(number),'修改后生成物',str(error),json.dumps(payload,ensure_ascii=False))
        with db:db.execute('UPDATE action_reviews SET result=? WHERE id=?',(result,match[2]))
    return result
