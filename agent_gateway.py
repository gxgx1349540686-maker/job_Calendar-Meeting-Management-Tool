"""Bounded business tool selection with version-aware meeting reads."""
import json,os
from datetime import datetime,timedelta,timezone
from scheduling_graph import ADMIN
from action_review import offer,initialize
from agent_capabilities import TOOLS
import agent_state
from meeting_lifecycle import stage as meeting_stage

def table(db,name):return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone())
def active_week(db):
    r=db.execute('SELECT week FROM schedule_runs ORDER BY week DESC,rowid DESC LIMIT 1').fetchone() if table(db,'schedule_runs') else None
    from meeting_policy import target_week
    return r[0] if r else target_week({},datetime.now(timezone(timedelta(hours=8))))

def read_meetings(db,uid,week):
    published=db.execute('SELECT revision FROM published_versions WHERE week=?',(week,)).fetchone() if table(db,'published_versions') else None
    run=db.execute('SELECT revision,payload FROM schedule_runs WHERE week=? '+('AND revision=?' if published else 'ORDER BY rowid DESC LIMIT 1'),(week,published[0]) if published else (week,)).fetchone() if table(db,'schedule_runs') else None
    rows=[]
    if run:
        state=json.loads(run[1]);details=dict(state.get('meetings',[]))
        for r in state.get('rows',[]):
            p=details.get(r['id'],{});source=p.get('来源收件');sender=p.get('提报人ID') or p.get('提报人')
            if source and not sender:
                original=db.execute('SELECT sender FROM meeting_submissions WHERE id=?',(source,)).fetchone();sender=original[0] if original else None
            rows.append({'会议编号':r['id'],'名称':r['title'],'日期':r['date'],'开始':r['start'],'结束':r['end'],'参会人':r.get('attendees'),'地点':r.get('room') or '待确认','负责人':p.get('负责人'),'提报人':sender,'备注':p.get('备注',''),'阶段':meeting_stage(p,week)})
            if p.get('参会安排'):rows[-1]['参会安排']=p['参会安排']
            if p.get('线上参会人'):rows[-1]['线上参会人']=p['线上参会人']
    if not rows:
        for key,raw,owner in db.execute('SELECT id,payload,owner FROM meetings WHERE week=?',(week,)):
            p=json.loads(raw)
            if p.get('已取消') or p.get('已撤回'):continue
            from meeting_fields import time_intent
            rows.append({'编号':key,'名称':p.get('名称'),'时间':time_intent(p),'参会人':p.get('必须参会人'),'负责人':p.get('负责人'),'提报人':p.get('提报人ID') or owner,'地点':p.get('拟用地点') or '待确认','阶段':meeting_stage(p,week)})
    if run and not published:
        state=json.loads(run[1]);known={r.get('会议编号') or r.get('编号') for r in rows};details=dict(state.get('meetings',[]))
        from meeting_fields import time_intent
        for item in state.get('unplaced',[]):
            key=item['id'];p=details.get(key,{})
            if key in known or p.get('已取消'):continue
            rows.append({'会议编号':key,'名称':item['title'],'时间':time_intent(p),'参会人':p.get('必须参会人'),'负责人':p.get('负责人'),'阶段':'待安排','排期处理说明':item['reason']})
    if not published and table(db,'meeting_agenda_links'):
        for item in rows:
            agenda=[]
            key=item.get('会议编号') or item.get('编号')
            for raw, in db.execute('SELECT s.fields FROM meeting_agenda_links l JOIN meeting_submissions s ON s.id=l.submission WHERE l.meeting=? ORDER BY s.id',(key,)):
                f=json.loads(raw);agenda.append({'议题':f.get('业务决策会议事项提报'),'新增参会人':f.get('需新增参会人')})
            if agenda:item['业务决策议题']=agenda
    dirty=False
    if table(db,'schedule_dirty'):dirty=bool(db.execute('SELECT 1 FROM schedule_dirty WHERE week=?',(week,)).fetchone())
    for item in rows:
        key=item.get('会议编号') or item.get('编号')
        current=db.execute('SELECT payload FROM meetings WHERE id=? AND week=?',(key,week)).fetchone()
        if current and run:
            data=json.loads(current[0]);place=data.get('拟用地点') or data.get('会议地点')
            deltas={}
            snapshot=dict(json.loads(run[1]).get('meetings',[])).get(key,{})
            for field in ('名称','固定时间','时长分钟','必须参会人','拟用地点','负责人','备注','排会约束','议题','议题来源','已取消'):
                if data.get(field)!=snapshot.get(field):deltas[field]=data.get(field)
            if deltas:
                dirty=True;item['已登记待同步修改']=deltas
            old=item.get('地点')
            if place and place not in ('待定','待确认') and place!=old:
                dirty=True;item['已确认地点修改']=place;item['同步说明']='该地点修改尚未进入当前排布快照'
    other=[]
    if published:
        visible={r.get('会议编号') or r.get('编号') for r in rows}
        for key,raw in db.execute('SELECT id,payload FROM meetings WHERE week=?',(week,)):
            if key not in visible:
                p=json.loads(raw);other.append({'会议编号':key,'名称':p.get('名称'),'时间':p.get('固定时间'),'阶段':'已取消' if p.get('已取消') else '草稿，未进入正式版'})
        if table(db,'meeting_submissions'):
            from multi_meetings import submissions
            for item in submissions(db,uid,week):
                key='submission-'+str(item.get('提报编号'))
                if key not in visible and not any(i.get('会议编号')==key for i in other):other.append(item)
    if not published and table(db,'meeting_submissions'):
        from multi_meetings import submissions
        present={r.get('会议编号') or r.get('编号') for r in rows}
        other=[r for r in submissions(db,uid,week) if 'submission-'+str(r.get('提报编号')) not in present]
    return {'目标周':week,'版本':run[0] if run else None,'资料待同步':dirty,'展示状态':('正式已公布' if published else '草稿，尚未公布')+('；资料已修改，本排布待更新' if dirty else ''),'会议':rows,'其他未发布会议':other}

def routing_context(db,uid,week):
    rows=[]
    if table(db,'meetings'):
        for key,raw in db.execute('SELECT id,payload FROM meetings WHERE week=?',(week,)):
            payload=json.loads(raw);rows.append({'会议编号':key,'名称':payload.get('名称'),'时间':payload.get('固定时间')})
    return {'目标周':week,'版本':None,'会议':rows,'排期材料':'尚未读取；按选定工具需求加载'}

def context_for_action(db,uid,action,week):
    from decision_agenda_query import normalize_action
    action=normalize_action(action)
    independent={'发送会议提报通知','发送正式日程','状态查询','任务管理','事项查询','事项登记预览','业务决策事项提报','业务决策事项查询','会议提报','修改会议','取消会议','保存会议模板','发起专项核对','发起审批请求','提报查询'}
    if action.get('工具') in independent:return routing_context(db,uid,week)
    return read_meetings(db,uid,week)

async def handle(workflow,audit,uid,mid,text):
    db=workflow.db
    workflow.context_audit=audit
    from post_publication import receive_form
    received=None if os.environ.get('MEETING_ACCEPTANCE_MODE')=='read_only' else await receive_form(workflow,uid,mid,text)
    if received is not None:return received
    from meeting_policy import target_week
    context=routing_context(db,uid,target_week({},datetime.now(timezone(timedelta(hours=8)))))
    if uid==ADMIN:
        from task_runtime import task_list
        context['当前独立任务']=task_list(db,uid)
    from bu_image import pending_preview
    bu=pending_preview(db)
    if uid==ADMIN and bu:context['待核对BU版本']={'周次':bu[0],'版本':bu[1]}
    from task_context import assemble
    evidence=assemble(db,audit,uid,mid,text,workflow)
    recent=evidence['消息']
    agent_state.initialize(db)
    pending=db.execute('SELECT domain,reference,question FROM agent_pending_context WHERE userid=?',(uid,)).fetchone()
    from item_drafts import listing
    item_draft=listing(db,uid)
    proposal=await workflow.extract(
        '判断单任务或多任务，最多提出12个动作，不得截断或丢弃请求，返回 '+json.dumps({'动作':[{'动作编号':'1','依赖':[],'工具':'|'.join(TOOLS),'目标周':'YYYY-MM-DD','会议编号':'','会议名称':'','任务编号':'','操作':'查询|暂停|恢复|取消','变更':{},'调整说明':'','清空字段':[],'接收人':'姓名或会议群','台账':'业务或运营','事项操作':'新增|补充','请求':''}]},ensure_ascii=False)+'。'
        '配置中的默认值不代表现有会议已登记。管理员明确修改会议字段时，应输出修改会议动作交执行器写入并回读，不能只回答已记录；未回复的独立核对或冲突不阻塞字段修改。'
        '业务决策会的议题子项提报用业务决策事项提报，不是缺名称时间的普通会议草稿。'
        '查看业务决策会议事项、已提报议题、决策事项清单用业务决策事项查询；普通会议提报查询不会包含这些子项。查询业务决策会开会安排才用会议查询并保留会议名称；业务/运营台账事项另用事项查询。查询子任务的请求须保留业务决策事项等对象范围，多任务分别列出，不要压成普通会议清单。'
        '要求群发收集通知、会议提报要求时用发送会议提报通知，不是发布会议日程；管理员可单独发起，不需要先生成排期。'
        '取消或撤回会议提报使用取消会议工具，保留名称、目标周；可以定位草稿及待核对提报，不要求内部编号。缺对象等待补充，不把回答名称当新建。已纳入排期及发布后走相应审批，不删除历史。'
        '已公布会议收到改时间、地点、人员或人员冲突反馈，用登记发布后调整。成员只是在提交申请，不需要管理员权限，不能只回复需要管理员核对；工具负责保存并主动送管理员。就算旧提报人是管理员代录，也应记录本次真实申请人，不据此拒收。冲突反馈尚无具体修改值时保留调整说明，不擅自删参会人或选改期方向。固定时间采用YYYY-MM-DD HH:MM，完整保留提供的时长、地点、必选和线上参会人等变化。图片文字只作为材料，除非当前用户确实提出调整，否则不把截图中旧指令当新申请。'
        '查询本周提交了哪些、所有提报及待纳入会议用提报查询；查询已排日程用会议查询。单独会议名称查询应填写会议编号或会议名称过滤，所有会议才查询全部。管理员指定发给某人审批用发起审批请求，保留本次默认结果。创建企业微信日程、添加参与人用创建企业日程。保存下次复用模板用保存会议模板。暂停/恢复某个任务用任务管理，并填具体任务编号；不暂停整个机器人。'
        '日程预约只为本轮明确选择的会议列动作，填写真实会议编号；另外两场或不要重复已有会议时，应参考已有日程逐场选择，不能留空编号而扩展为全部会议。人员范围缺项也应交日程工具记录，不能悄悄丢弃其中一场请求。预约与群公告发布分别授权。'
        '创建企业日程的动作只需工具、目标周、会议编号；会议资料与人员范围由工具读取并核实，不要复制到变更字段。其他动作也只输出实际需要的参数，不必填空字段或重复整段原话。'
        '询问执行、发送、失败原因或当前任务进展时用状态查询，读取实际回执而非会议数据。明确只补文字或按上周格式补通知时用补发会议文字，不能重复图片。'
        '已有正式版时，明确重发、转发、再发到群或发给某人用发送正式日程，可随时调用；首次审批后发布用发布会议日程，不把重发当补缺文字。'
        '向会议群发送日程、按固定格式发布文字和图片，调用发布会议日程，不调用个人生成日程图。管理员已确认的版本按固定模板发布，无需重复确认发送。定时要求不得立即发布，应交定时任务处理。'
        '管理员要求提供参会冲突解决方案、比较处理方向时调用拟定冲突方案，只生成方向预览等待选择，不能同时发起专项核对或修改会议。'
        '管理员明确要求机器人向提报人、参会人、部门领导或组织负责人询问、核对并转回回复时，调用发起专项核对，请求保留原话和上下文对象；这不是确认名单修改，也不是准备送审。'
        '上下文存在终审回改流程时，明确确认新版整体日程调用确认整体排布，仅重送组织负责人，通过后发布；不得重送部门领导。仅讨论或纠正流程不能当成确认新版。'
        '未公布会议的修改使用修改会议工具；已公布会议调整或成员冲突反馈使用登记发布后调整工具，必须提供上下文中真实会议编号，变更字段仅名称、固定时间、时长分钟、必须参会人、拟用地点、备注、负责人、允许与BU并行；清空字段用于删除备注。新增草稿交原流程。查询业务或运营事项用事项查询；自然语言登记事项或补充已有事项用事项登记预览，台账不明确时保留空，不猜。事项操作必须区分新增与补充；已有草稿不代表本轮一定补充，明确新增不得合并旧草稿，不明确时留空询问。请求只保留该子任务要求，不混入同句会议或查询指令。用户明确认可BU预览或要求录入BU用确认BU。只在存在待核对BU时确认该版本；不允许丢弃未知会议。要求提报部门领导或组织负责人用准备送审；生成或索取个人日程图用生成日程图。用户明确确认新版并要求发布时，必须保留确认整体排布动作，再按依赖发布，不能仅发布而漏记确认。整体确认是写操作，只能在明确认可当前版本时提出，疑问、否定、假设不能视为确认。'
        '展示版式修改用修改日程展示，索取个人图用生成日程图，展示任务和查询并存时分别列动作，请求只含各自子任务原意。'
        '查询会议和业务决策事项时，待核对/待补齐指会议业务状态，直接读取提报和议题；不要额外调用状态查询输出历史任务流水。只有明确追问机器人执行、失败、工具回执或具体任务时才调用状态查询。展示由程序按普通会议和业务决策会议分组，议题挂到对应会议下。'
        '生成BU排期仅展示BU，生成会议地图展示示例城市及BU；两类均复用生成排期预览工具，多任务时分别保留动作，动作请求使用本轮原文对应子句。管理员在地图后修改某会议须关联原对象，不能转到BU图片。完整资料待核对，明确资料确认后待安排，管理员明确字段调整可按本次授权执行并同步清单与地图；单纯新增不冒充核对通过。自动调整固定时间必须有明确授权，保存在排会约束的允许自动调整时间及允许日期，不能擅自推断。'
        '按工具目录表达全部用户请求，工具负责检查权限、审批阶段、缺项和版本；不能因暂时缺乏执行条件而将已识别的请求丢成空数组。新增草稿及补充原始提报字段使用会议提报；同一句包含新增与查询须分别列出动作。仅确实没有对应工具时交回原流程。'
        '提报人与负责人是独立业务字段，不将提报人默认为负责人；负责人未指定则待确认。用户明确修改负责人或提报人时，用修改会议在变更中保存对应姓名；不得将实际消息发送者、提报人及负责人互相覆盖。修改会议也用于本人尚未纳入排期的草稿、待核对提报，提供会议名称和完整变更即可；不要求用户提供内部编号，不因排期库没有该对象而重复索要已给名称。已纳入排期和正式会议继续走既有审批；截止后不能直接修改提报。'
        '调整参会人顺序或次序且未明确图片时使用修改会议，变更用参会人顺序数组；只排序不隐含删人或新增。明确增删成员与排序同时提出时分别保留动作及依赖。只有明确图上排版才走修改日程展示。'
        '不得因存在历史草稿把查询作为补充。用户纠正所有会议或催促时承接最近查询。目标周参考当前业务目标周；明确指定其他周时按明确日期。',
        text,{'任务关联证据':evidence,'当前排布':context,'事项收集草稿':item_draft,'最近用户消息':recent,'当前任务及上轮回复':pending,'参会冲突处理规则':__import__('conflict_policy').policy()})
    actions=proposal.get('动作',[])
    from decision_agenda_query import normalize_plan
    actions=normalize_plan(actions,text)
    from participant_order import normalize_plan as order_plan
    actions=order_plan(actions,text)
    from meeting_overview import normalize_plan as overview_plan
    actions=overview_plan(actions,text)
    if not isinstance(actions,list) or not actions:return None
    from action_plan import validate as validate_plan
    plan_error=validate_plan(actions)
    if plan_error:return plan_error
    from durable_plan import run_plan
    answer=await run_plan(workflow,audit,uid,mid,text,actions,context,bu)
    from preview_revision import refresh
    image=await refresh(workflow,uid,mid)
    return answer+ ('\n\n'+image if image else '')

async def execute_action(workflow,uid,mid,text,action,context,bu):
    db=workflow.db
    answers=[]
    if not isinstance(action,dict):return answers
    from participant_order import normalize_action as order_action
    action=order_action(action,text,allow_original=not action.get('_order_scope_bound'))
    from decision_agenda_query import normalize_action
    action=normalize_action(action,text,allow_original=not action.get('_query_scope_bound') and not bool(action.get('请求')))
    if action.get('_query_scope_error'):return [action['_query_scope_error']]
    tool=action.get('工具');week=action.get('目标周') or context['目标周']
    if os.environ.get('MEETING_ACCEPTANCE_MODE')=='read_only' and tool not in {'会议查询','提报查询','业务决策事项查询','状态查询','事项查询'}:
        return ['当前为只读验收模式，本次未执行修改、审批、发送或预约。']
    if tool not in TOOLS:answers.append('模型选择了未登记工具，本次未执行该动作。');return answers
    try:
        day=datetime.strptime(week,'%Y-%m-%d').date()
        if day.weekday():return answers
    except (ValueError,TypeError):return answers
    if uid!=ADMIN and week!=context['目标周']:
        answers.append('当前共享查询仅开放正在排布目标周，历史会议查询需要核验权限。');return answers
    if tool=='发送会议提报通知':
        from registration_notice import send
        answers.append(send(workflow,uid,mid,week))
    elif tool=='登记发布后调整':
        from post_publication import submit,ALLOWED
        key=action.get('会议编号')
        if not key:
            found=[r for r in context['会议'] if action.get('会议名称') and action['会议名称'] in r.get('名称','')]
            key=found[0].get('会议编号') if len(found)==1 else None
        if not key:answers.append('请说明需要调整哪场已公布会议，当前未修改日程。');return answers
        values=action.get('变更',{})
        if not isinstance(values,dict):values={}
        changes={k:v for k,v in values.items() if k in ALLOWED}
        answers.append(await submit(workflow,uid,key,week,changes,mid=mid,raw=text,description=action.get('调整说明') or (action.get('请求') if not changes else None)))
    elif tool=='业务决策事项提报':
        from meeting_intake import receive
        request=action.get('请求') or text
        fields=await workflow.extract('只提取本次业务决策事项，返回决策事项、新增参会人；缺失为null，不猜议题，不把普通会议提报混入。',request)
        if not fields.get('决策事项'):return ['请补充业务决策事项内容，本次未建立空议题。']
        form='业务决策会议事项提报：'+str(fields['决策事项'])+'\n需新增参会人：'+str(fields.get('新增参会人') or '默认参会人')
        answers.append(receive(db,uid,mid,form))
        from meeting_agenda_sync import link
        link(db,week)
    elif tool=='业务决策事项查询':
        from decision_agenda_query import query
        answers.append(query(db,uid,week))
    elif tool=='会议提报':
        from multi_meetings import handle as intake
        seed=dict(action.get('变更') or {}) if isinstance(action.get('变更'),dict) else {}
        if action.get('会议名称'):seed['会议名称']=action['会议名称']
        result=await intake(workflow,uid,mid,action.get('请求') or text,extracted_fields=seed)
        if result:answers.append(result)
    elif tool=='提报查询':
        from meeting_query_scope import submission_report
        answers.append(submission_report(db,uid,week))
    elif tool=='保存会议模板':
        from multi_meetings import template_save
        answers.append(template_save(db,uid,action.get('会议编号')))
    elif tool=='任务管理':
        from task_runtime import TaskRunner,task_list
        key=action.get('任务编号');operation=action.get('操作','查询')
        if operation=='查询':answers.append(json.dumps(task_list(db,uid),ensure_ascii=False))
        elif isinstance(key,str) and key.startswith('审批-') and key[3:].isdigit():
            from approval_jobs import manage
            answers.append(manage(db,uid,int(key[3:]),operation))
        elif key and table(db,'agent_plans') and db.execute('SELECT 1 FROM agent_plans WHERE id=? AND owner=?',(key,uid)).fetchone():
            from durable_plan import manage,resume
            answers.append(manage(db,uid,key,operation))
            if operation=='恢复':await resume(workflow,uid)
        elif key:
            from pathlib import Path
            runner=TaskRunner(db,Path(workflow.scheduling.path).parent,{})
            answers.append(runner.manage(uid,key,operation))
        else:answers.append('请指明要操作的任务，未暂停其他任务。')
    elif tool=='发起审批请求':
        from delegated_approvals import request
        answers.append(await request(workflow,uid,mid,week,action.get('请求') or text))
    elif tool=='创建企业日程':
        from native_calendar import prepare
        answers.append(prepare(workflow,uid,week,action.get('会议编号')))
    elif tool=='发送正式日程':
        from publication_bundle import deliver_published
        answers.append(deliver_published(workflow,uid,week,mid,action.get('接收人')))
    elif tool=='发布会议日程':
        from publication_bundle import release
        answers.append(release(workflow,uid,week))
    elif tool=='补发会议文字':
        from publication_bundle import supplement_text
        answers.append(supplement_text(workflow,uid,week))
    elif tool=='状态查询':
        from execution_status import status
        answers.append(status(db,uid))
    elif tool=='拟定冲突方案':
        from conflict_directions import prepare
        answers.append(await prepare(workflow,uid,mid,week,action.get('请求') or text))
    elif tool=='发起专项核对':
        from special_inquiries import request
        answers.append(await request(workflow,uid,mid,week,action.get('请求') or text,hint=action))
    elif tool=='事项查询':
        roles=set(workflow.roles.get(uid,()))
        if not roles.intersection({'最高级审批员','部门领导','统筹人'}):answers.append('当前账号没有查询完整事项台账的权限。');return answers
        ledger=action.get('台账')
        if ledger not in ('业务','运营'):answers.append('请说明查询业务事项还是运营事项。');return answers
        import asyncio
        answers.append(await asyncio.to_thread(workflow.view_ledger,workflow.ledgers[ledger]))
    elif tool=='事项登记预览':
        roles=workflow.roles.get(uid,['事项参与人'])
        request=action.get('请求') or text
        mode=action.get('事项操作')
        if mode not in ('新增','补充'):
            answers.append('请说明是新增一条事项，还是补充当前事项。');return answers
        answers.append(await workflow.intake(uid,mode+'事项 '+request,mid,roles))
    elif tool=='会议查询':
        facts=read_meetings(db,uid,week)
        key=action.get('会议编号');name=action.get('会议名称')
        if key:facts['会议']=[r for r in facts['会议'] if (r.get('会议编号') or r.get('编号'))==key]
        elif name:facts['会议']=[r for r in facts['会议'] if name in str(r.get('名称',''))]
        if key:facts['其他未发布会议']=[r for r in facts['其他未发布会议'] if r.get('会议编号')==key or 'submission-'+str(r.get('提报编号'))==key]
        elif name:facts['其他未发布会议']=[r for r in facts['其他未发布会议'] if name in str(r.get('名称',''))]
        from meeting_query_reply import meeting_reply
        answers.append(meeting_reply(facts,admin=uid==ADMIN))
    elif tool=='确认BU':
        if uid!=ADMIN:answers.append('BU录入需要最高管理员确认。');return answers
        from bu_image import confirm
        if not bu:answers.append('当前无待录入BU预览，已录入数据保留，不重复写入。');return answers
        reply=confirm(db,bu[0],bu[1])
        if reply.startswith('已登记'):
            with db:db.execute("UPDATE meeting_collection SET result='BU已确认' WHERE week=? AND topic='BU'",(bu[0],))
            agent_state.event(db,uid,'BU',bu[1],'已确认录入',{'目标周':bu[0]})
            from schedule_preview_flow import after_import
            reply+='\n'+await after_import(workflow,uid,bu[0])
        answers.append(reply)
    elif tool=='准备送审':
        from review_queue import prepare
        result=prepare(db,uid,week);answers.append(result)
        if uid==ADMIN and '请核对接收人' in result:
            revision=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()[0]
            initialize(db);n=offer(db,uid,'发送送审',{'周一日期':week,'版本':revision},revision)
            from review_message_draft import preview as review_message_preview
            answers[-1]=review_message_preview(db,week,revision,n)
    elif tool=='修改日程展示':
        from conversation_control import handle as display_change
        # Dispatcher receives only this subtask; never feed the entire mixed request back into the control layer.
        answers.append(await display_change(workflow,workflow.context_audit,uid,mid,action.get('请求') or text) if hasattr(workflow,'context_audit') else '展示任务缺少入站审计上下文，未修改业务数据。')
    elif tool=='生成日程图':
        if uid!=ADMIN:answers.append('日程图目前由最高管理员核对后发布。');return answers
        from meeting_intake_control import request_schedule
        answers.append(await request_schedule(workflow,uid,mid,action.get('请求') or text,week))
    elif tool=='取消会议':
        if uid!=ADMIN and db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_review_queue'").fetchone():
            review=db.execute("SELECT revision FROM schedule_review_queue WHERE week=? AND recipient=? AND state IN ('已送达待审核','已通过','要求修改','待补充审核意见','未通过') ORDER BY rowid DESC LIMIT 1",(week,uid)).fetchone()
            published=db.execute('SELECT 1 FROM published_versions WHERE week=?',(week,)).fetchone() if db.execute("SELECT 1 FROM sqlite_master WHERE name='published_versions'").fetchone() else None
            if review and not published:
                bot=getattr(workflow,'notification_bot',None)
                if bot is not None:
                    from review_feedback import handle as reviewer_feedback
                    return [await reviewer_feedback(workflow,bot,uid,mid,action.get('请求') or text,ADMIN,parsed={'是审核回复':True,'周次':week,'版本':review[0],'意见':'修改','说明':action.get('请求') or text})]
                from review_changes import propose
                await propose(workflow,ADMIN,mid,week,review[0],action.get('请求') or text,requester=uid)
                return ['你的取消意见已保存待管理员核对；当前尚未确认送达管理员，会议未修改。']
        from meeting_cancel import cached,withdraw,wait_for_target
        old=cached(db,uid,mid)
        if old:return [old]
        from meeting_edit import resolve
        if not any(action.get(k) is not None for k in ('会议编号','草稿编号','会议名称')):
            request=action.get('_cancel_request','') if action.get('_cancel_scope_bound') else action.get('请求') or text
            action={**action,'_requires_named_match':True,'_target_request':request}
        target,error=resolve(db,uid,week,action)
        if error:
            if '仅提报人' not in error:wait_for_target(db,uid,mid,week,error)
            if '独立同名记录' in error:
                from meeting_duplicates import ensure
                note=await ensure(workflow,week,action.get('会议名称'))
                return [error+ ('\n'+note if note else '')]
            return [error]
        from meeting_duplicates import guard
        duplicate_guard=await guard(workflow,week,target)
        if duplicate_guard:return [duplicate_guard]
        if target['kind']=='draft':
            expected=action.get('草稿版本',action.get('对象版本',target['version']))
            if type(expected) is not int or expected!=target['version']:return ['撤回结果：会议版本已变化，请核对新版后再撤回']
            if uid==ADMIN:
                from intake_revision import version as intake_version
                return [withdraw(workflow,uid,mid,week,target,admin_intake_version=intake_version(db,'draft',target['id']))]
            return [withdraw(workflow,uid,mid,week,target)]
        if target['kind']=='submission':
            if uid!=ADMIN:return ['独立提报撤回需管理员核对；本次未取消。']
            from intake_revision import version as intake_version
            return [withdraw(workflow,uid,mid,week,target,admin_intake_version=intake_version(db,'submission',target['id']))]
        key=target['id'];source=db.execute('SELECT payload FROM meetings WHERE id=? AND week=?',(key,week)).fetchone()
        if target['published']:
            from post_publication import submit
            answers.append(await submit(workflow,uid,key,week,{'已取消':True},mid=mid,raw=text))
        elif uid==ADMIN:
            from preview_revision import apply_action
            applied=await apply_action(workflow,uid,mid,text,{**target,'week':week},{'已取消':True},[])
            if applied is not None:answers.append(applied);return answers
            initialize(db);n=offer(db,uid,'修改会议',{'会议编号':key,'周一日期':week,'变更':{'已取消':True},'清空字段':[]},source[0])
            answers.append(f'核对项{n}：取消这场会议并保留记录，确认后使原排布失效。')
        else:answers.append('取消未发布会议需管理员核对，本次未修改。')
    elif tool=='修改会议':
        from meeting_edit import resolve,edit_draft
        action={**action,'_target_request':action.get('请求') or text}
        target,error=resolve(db,uid,week,action)
        if error:
            from meeting_duplicates import ensure
            note=await ensure(workflow,week,action.get('会议名称')) if '独立同名记录' in error else ''
            return [error+ ('\n'+note if note else '')]
        from meeting_duplicates import guard
        duplicate_guard=await guard(workflow,week,target)
        if duplicate_guard:return [duplicate_guard]
        if target['kind']=='submission':
            from intake_revision import edit_submission
            return [await edit_submission(workflow,uid,mid,text,week,target,action)]
        from participant_order import prepare_changes
        action,error=await prepare_changes(workflow,target,action,text)
        if error:return [error]
        if target['kind']=='draft':return [await edit_draft(workflow,uid,mid,action.get('请求') or text,week,target,action)]
        key=target['id'];source=db.execute('SELECT payload FROM meetings WHERE id=? AND week=?',(key,week)).fetchone()
        from post_publication import ALLOWED
        allowed=ALLOWED
        changes=action.get('变更',{});clear=action.get('清空字段',[])
        if not isinstance(changes,dict) or not isinstance(clear,list):return answers
        changes={k:v for k,v in changes.items() if k in allowed and (isinstance(v,(str,int,bool)) or (k in ('排会约束','允许重叠会议') and isinstance(v,(dict,list))))}
        clear=[k for k in clear if k=='备注']
        if not changes and not clear:answers.append('请说明需要修改的内容。');return answers
        if target['published']:
            from post_publication import submit
            answers.append(await submit(workflow,uid,key,week,{**changes,**{field:'' for field in clear}},mid=mid,raw=text))
            return answers
        if uid!=ADMIN:answers.append('修改未发布排布需要最高管理员核对。');return answers
        from preview_revision import apply_action
        preview_result=await apply_action(workflow,uid,mid,action.get('请求') or text,{**target,'week':week},changes,clear)
        if preview_result is not None:return [preview_result]
        from final_amendments import current as final_current
        params={'会议编号':key,'周一日期':week,'变更':changes,'清空字段':clear}
        terminal=final_current(db,week)
        if terminal and terminal[1]!='已发布':params.update({'终审回改':True,'排布版本':terminal[0],'重新生成并发送':True})
        initialize(db);n=offer(db,uid,'修改会议',params,source[0])
        answers.append(f'待核对项{n}：修改{key}：'+json.dumps(changes,ensure_ascii=False)+'；清空：'+str(clear)+'。确认后更新会议并使原整体核对失效，需要重新生成排布草案。')
    elif tool=='确认整体排布':
        if uid!=ADMIN:answers.append('整体排布确认需要最高管理员核对。');return answers
        current=read_meetings(db,uid,week)
        if current.get('资料待同步'):
            answers.append('会议信息已经修改，当前排布尚未同步；请先重新生成新版再核对，本次未登记旧版确认或发布。');return answers
        latest=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
        if latest:current['版本']=latest[0]
        if not current['版本']:answers.append('当前没有可确认的排布版本。');return answers
        with db:
            db.execute('CREATE TABLE IF NOT EXISTS schedule_admin_confirmations(week TEXT,revision TEXT,userid TEXT,source TEXT,PRIMARY KEY(week,revision))')
            db.execute('INSERT OR REPLACE INTO schedule_admin_confirmations VALUES(?,?,?,?)',(week,current['版本'],uid,text))
        agent_state.event(db,uid,'排布',current['版本'],'管理员确认',{'周次':week,'原话':text})
        from final_amendments import current as final_current,publish
        if final_current(db,week):answers.append(publish(workflow,uid,week))
        else:answers.append(f"已登记整体排布确认：{week}，版本{current['版本']}。尚未向部门领导或组织负责人送审，也未发布最终会议日程。")
    elif tool=='生成排期预览':
        if uid!=ADMIN:answers.append('生成排期需要最高管理员核对。');return answers
        from meeting_route_scope import bu_display,show_bu
        request=action.get('请求') or text
        if request in text and bu_display(request):return [show_bu(workflow,uid,mid,week)]
        from meeting_intake_control import request_schedule
        answers.append(await request_schedule(workflow,uid,mid,request,week))
    return answers
