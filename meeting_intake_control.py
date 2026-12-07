"""Administrator intake checks and schedule requests share one scoped boundary."""
from message_templates import render as _message
import json,re
from scheduling_graph import ADMIN
from meeting_query_scope import query_week


def exists(db,name):return bool(db.execute('SELECT 1 FROM sqlite_master WHERE name=?',(name,)).fetchone())


def catalog(db,week):
    from intake_revision import read,version
    result=[];linked=set()
    if exists(db,'meeting_drafts_v2'):
        for number,checked in db.execute("SELECT id,name_checked FROM meeting_drafts_v2 WHERE state IN ('草稿','待核对','待安排','已提交') ORDER BY id"):
            row=read(db,'draft',number)
            if not row:continue
            p=json.loads(row[1])
            if p.get('目标周')!=week:continue
            result.append(entry('draft',number,row[0],p,row[2],version(db,'draft',number),checked))
            if exists(db,'meeting_draft_submission'):
                linked.update(r[0] for r in db.execute('SELECT submission FROM meeting_draft_submission WHERE draft=?',(number,)))
    if exists(db,'meeting_submissions'):
        from meeting_query_scope import record_week
        for number in (r[0] for r in db.execute("SELECT id FROM meeting_submissions WHERE kind='会议提报' ORDER BY id")):
            if number in linked:continue
            row=read(db,'submission',number)
            if not row:continue
            p=json.loads(row[1])
            if record_week(db,p,submission=number)==week:result.append(entry('submission',number,row[0],p,row[2],version(db,'submission',number),p.get('名称已核对',False)))
    return result


def entry(kind,number,owner,p,state,version,checked):
    from meeting_lifecycle import stage
    state=stage(p,p.get('目标周'),state) if p.get('目标周') else state
    return {'编号':kind+':'+str(number),'版本':version,'目标周':p.get('目标周'),'名称':p.get('会议名称'),'字段':p,'阶段':state,'名称已核对':bool(p.get('名称已核对',checked)),'待补字段':[k for k in ('会议名称','预期开会时间','必选参会人') if not p.get(k)],'target':{'kind':kind,'id':number,'owner':owner,'name':p.get('会议名称')}}


def decision_ready(db,week,p):
    if '业务决策' not in str(p.get('会议名称') or p.get('名称') or ''):return True
    if p.get('开展已确认') is True:return True
    if not exists(db,'meeting_submissions'):return False
    for raw, in db.execute("SELECT fields FROM meeting_submissions WHERE kind='业务决策会议事项提报' AND status IN ('待核对','待管理员核对','已核对')"):
        f=json.loads(raw)
        if f.get('目标周')==week and f.get('业务决策会议事项提报'):return True
    return False


def prompt(db,uid,week,source='',*,remember=True):
    if uid!=ADMIN:return ''
    items=catalog(db,week)
    pending=[r for r in items if r['阶段'] in ('草稿','待核对') or not r['名称已核对'] or r['待补字段']]
    lines=[]
    if pending:
        lines=[_message('meeting_intake_control.prompt_01', p0=week)]
        for r in pending:
            p=r['字段'];missing=(['会议名称确认'] if not r['名称已核对'] else [])+r['待补字段']+(['资料核对确认'] if r['阶段']=='待核对' else [])
            people=p.get('必选参会人') or '待补充'
            if isinstance(people,list):people='、'.join(str(v) for v in people)
            lines.append(_message('meeting_intake_control.prompt_02', p0=str(r['名称'] or '未命名会议'), p1=str(p.get('预期开会时间') or '待补充'), p2=str(people), p3=str(p.get('负责人') or '待确认'), p4='、'.join(missing)))
        lines.append(_message('meeting_intake_control.prompt_03'))
        if remember:
            db.execute('CREATE TABLE IF NOT EXISTS intake_admin_prompts(userid TEXT,week TEXT,targets TEXT,source TEXT,PRIMARY KEY(userid,week))')
            with db:db.execute('INSERT OR REPLACE INTO intake_admin_prompts VALUES(?,?,?,?)',(uid,week,json.dumps([{'编号':r['编号'],'版本':r['版本'],'名称':r['名称']} for r in pending],ensure_ascii=False),source))
    for r in items:
        if '迟报' in str(r['阶段']):lines.append(_message('meeting_intake_control.prompt_04', p0=str(r['名称'])))
        if not decision_ready(db,week,r['字段']):lines.append(_message('meeting_intake_control.prompt_05', p0=str(r['名称'])))
    return '\n'.join(lines)


def schedule_request(text):
    from meeting_route_scope import bu_display
    if bu_display(text):return False
    if re.search(r'为什么|为何|怎么|不(?:需要|要|用|必|能|再).{0,8}(?:生成|排|发)|无须|暂不|先不|如果|假如|是否|送审|审批|发布|会议群|事项|台账|提醒|通知|修改|改为|改到|改成|调整|取消|新增|补充',text):return False
    if not re.search('会议|日程|排期|排布',text):return False
    scope=re.search(r'日程|地图|排期|排布|(?:本周|这周|下周|上周|当周).{0,12}会议',text)
    return bool(scope and re.search(r'生成|排布|排会|安排|重排|排.{0,12}(?:会议|日程)|给.{0,6}(?:地图|日程)|发.{0,6}(?:地图|日程)|看.{0,6}(?:地图|日程)',text)) and not re.search('提报情况|提报的会议有哪些|提报清单',text)


def replan_requested(text):
    candidates=[]
    for m in re.finditer(r'重新.{0,3}(?:排布|排期|排会|安排|排一遍|排一次|排一下|排(?=本周|这周|下周|上周))|重排|再排布|重做.{0,6}排期',text):
        prefix=re.split('[，,。；;]',text[:m.start()])[-1][-10:]
        candidates.append(not bool(re.search('不需要|不用|无须|不必|不要|别|暂不|先不',prefix)))
    return candidates[-1] if candidates else False


def existing_only(text):
    explicit=re.search(r'(?:只|仅)(?:发(?:送)?|看|查看|展示).{0,5}(?:已有|现有|旧版|之前)|(?:只|仅)(?:把)?(?:已有|现有|旧版|之前).{0,12}(?:发|看|展示)|(?:不更新|不要更新|不用更新)',text)
    return bool(explicit and re.search('已有|现有|旧版|之前',text) and not re.search('新增|加入|增补|按最新|更新后|修改后',text))


def changed_inputs(current,snapshot):
    def encoded(value):return json.dumps(value,ensure_ascii=False,sort_keys=True)
    changes=[]
    if encoded(dict(current.get('meetings',[])))!=encoded(dict(snapshot.get('meetings',[]))):changes.append('会议资料或待纳入会议')
    if encoded(sorted(map(tuple,current.get('blocks',[]))))!=encoded(sorted(map(tuple,snapshot.get('blocks',[])))):changes.append('BU安排')
    if encoded(current.get('rules',{}))!=encoded(snapshot.get('rules',{})):changes.append('排期规则')
    return changes


async def request_schedule(workflow,uid,mid,text,week=None,*,force=None,view_only=False):
    if uid!=ADMIN:return '排期及日程图由管理员核对，请向管理员提出安排需求。'
    week=week or query_week(text)
    if not week:return '请明确要安排哪一周，不会用其他周的日程替代。'
    force=replan_requested(text) if force is None else force
    db=workflow.db
    view_only=not force and (view_only or existing_only(text)) and existing_only(text)
    if not force and exists(db,'schedule_runs'):
        row=db.execute('SELECT payload FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
        if row and json.loads(row[0]).get('rows'):
            snapshot=json.loads(row[0]);notes=[];changes=[]
            if not view_only:
                if exists(db,'preview_flows'):
                    flow=db.execute('SELECT state,result FROM preview_flows WHERE week=?',(week,)).fetchone()
                    if flow and flow[0] not in ('待管理员核对','资料待补','可排期','等待BU'):
                        return flow[1] or '当前排期任务需要先恢复或核查回执，未发送旧图冒充更新结果。'
                from schedule_preview_flow import admit
                notes=admit(db,week)
                # load adopts only authorized, valid latest-week BU material.
                # Compare what the planner actually consumes, not a model claim.
                inputs=workflow.scheduling.load(db,{'week':week})
                changes=changed_inputs(inputs,snapshot)
                if exists(db,'schedule_dirty') and db.execute('SELECT 1 FROM schedule_dirty WHERE week=?',(week,)).fetchone():changes.append('已登记待同步修改')
            if changes:
                from schedule_preview_flow import request
                return await request(workflow,uid,mid,week,force=True,refresh_sources=True)
            from schedule_delivery import send_image
            reply=send_image(workflow,uid,week,request_id=mid).replace('日程图已生成并发送最高管理员','现有会议日程图已发送管理员')
            if not view_only:reply='已核对最新排期输入，未发现需重新排期的变化。\n'+reply
            if notes:reply+='\n以下会议尚未纳入：'+'；'.join(notes)
            return reply
    if view_only:return '本周尚无可发送的现有日程图；可以要求生成会议地图。'
    from schedule_preview_flow import request
    return await request(workflow,uid,mid,week,force=force)


def flow_question(text):
    return bool(re.search('为什么|为何|怎么|什么原因',text) and re.search('(?:不|未|没|没有|尚未|还没).{0,5}(?:生成|排|地图|日程图)',text) and re.search('会议|日程|地图|排期',text) and not re.search('冲突|重叠|修改|改到|调整|事项|台账',text))


def status(db,uid,week):
    if uid!=ADMIN:return '排期核对进度由管理员处理；本轮未返回内部提报信息。'
    row=db.execute('SELECT state,result FROM preview_flows WHERE week=?',(week,)).fetchone() if exists(db,'preview_flows') else None
    text=(str(row[1]) if row and row[1] else '该周尚未启动排期流程，可以直接要求“排本周会议日程”。')
    return text+'\n'+prompt(db,uid,week,'flow-status')


def stored_prompt(db,uid):
    if not exists(db,'intake_admin_prompts'):return None
    rows=db.execute('SELECT week,targets FROM intake_admin_prompts WHERE userid=? ORDER BY rowid DESC',(uid,)).fetchall()
    return (rows[0][0],json.loads(rows[0][1])) if rows else None


async def confirm_reply(workflow,uid,mid,text):
    if uid!=ADMIN:return None
    compact=re.sub(r'\s+','',text).strip('。！!，,')
    saved=stored_prompt(workflow.db,uid)
    if not saved:return None
    week,items=saved
    named=[r for r in items if r['名称'] and r['名称'] in compact]
    remainder=compact
    for r in named:remainder=remainder.replace(r['名称'],'')
    remainder=re.sub('和|及|、|，|,','',remainder)
    if not re.fullmatch(r'(?:以上|这|本周|全部|所有|这?[两二三四1234](?:场|个))?(?:会议)?(?:名称|资料)?(?:全部|都)?(?:确认|确认无误|没问题)(?:名称|资料)?',remainder):return None
    if named:items=named
    explicit_name_scope='名称' in compact or '资料' in compact or bool(named)
    competing=False
    db=workflow.db
    if exists(db,'review_message_drafts'):
        competing=bool(db.execute("SELECT 1 FROM review_message_drafts WHERE state IN ('等待管理员确认正文','发送未获确认')").fetchone())
    if exists(db,'approval_jobs'):
        competing=competing or bool(db.execute("SELECT 1 FROM approval_jobs WHERE recipient=? AND state IN ('待回复','待补充') AND json_extract(reference,'$.purpose')='preview_admin_review'",(uid,)).fetchone())
    if competing and not explicit_name_scope:return None
    count=re.search('([两二三四1234])(?:场|个)',compact)
    if count:
        wanted=int(count[1]) if count[1].isdigit() else {'两':2,'二':2,'三':3,'四':4}[count[1]]
        if wanted!=len(items):return '当前提示有'+str(len(items))+'场待核对；请写出本次确认的'+str(wanted)+'场名称，不会将其余会议一起确认。\n'+prompt(workflow.db,uid,week,mid)
    # A single displayed question can cover several names. Plain confirmation
    # answers that batch; it does not grant any other review or publishing.
    return await apply_candidates(workflow,uid,mid,text,week,[{**r,'确认名称':True,'确认资料':'资料' in compact or '名称' not in compact,'变更':{}} for r in items])


async def apply_candidates(workflow,uid,mid,text,week,actions):
    if uid!=ADMIN:return '待核对提报由管理员修订，本轮未修改。'
    from approval_guard import constrain
    if re.search('只是讨论|假如|如果',text):return '已保留你的意见，未将否定或未决条件当成确认或修改。'
    db=workflow.db;items={r['编号']:r for r in catalog(db,week)}
    if not actions:return prompt(db,uid,week,mid)
    selected=[]
    from intake_revision import validate_changes,apply
    for action in actions:
        r=items.get(action.get('编号'))
        if not r or action.get('版本')!=r['版本']:return '对应提报已变化，未使用旧版确认；请核对当前内容。\n'+prompt(db,uid,week,mid)
        changes=dict(action.get('变更') or {})
        operation=action.get('操作') or '修改'
        # Old recorded model results used a boolean command in 变更. Decode it
        # once at this boundary; the business-field writer never sees a command.
        for key in ('删除草稿','撤回提报','取消会议'):
            if key in changes:
                value=changes.pop(key)
                if type(value) is not bool:return '撤回指令格式未核实，本轮未修改原记录。'
                if value:operation='撤回'
        if operation in ('删除草稿','撤回提报','取消','取消会议'):operation='撤回'
        if operation not in ('修改','核对','确认名称','撤回'):return '尚未核实本轮操作，未修改原记录。'
        withdrawing=operation=='撤回'
        if withdrawing and changes:return '同一提报同时包含撤回和字段修改，请明确保留哪项；本轮未修改。'
        if not changes and not action.get('确认名称') and not action.get('确认资料') and not withdrawing:continue
        clauses=[c.strip() for c in re.split(r'[，,。；;\s]+|但是|不过|而是|但',text) if c.strip()]
        proof=action.get('原文片段')
        negated_quote=False
        if proof:
            proof=proof.strip()
            # A model may quote several complete adjacent clauses. Accept the
            # whole span, while rejecting quotes that trim a clause's negation.
            delimiter=r'[，,。；;\s]+|\d+[、.)）]|但是|不过|而是|但'
            # Adjacent explicit operations are also valid without punctuation;
            # their recorded source spans define the seam, never guessed names.
            other_spans=[m.span() for a in actions if a is not action and isinstance(a.get('原文片段'),str) and a['原文片段'].strip() for m in re.finditer(re.escape(a['原文片段'].strip()),text)]
            matches=[m for m in re.finditer(re.escape(proof),text) if (not text[:m.start()].strip() or re.search('(?:'+delimiter+r')\s*$',text[:m.start()]) or any(end==m.start() for _,end in other_spans)) and (not text[m.end():].strip() or re.match(r'\s*(?:'+delimiter+')',text[m.end():]) or any(start==m.end() for start,_ in other_spans))]
            if not proof or not matches:return '本轮意见与原文分句未能核实，未扩大修改范围。\n'+prompt(db,uid,week,mid)
            material=proof
            # Whitespace separates several commands, but cannot be used to
            # trim a preceding negation ("不要  确认…") into a positive quote.
            prefix=text[:matches[0].start()]
            negative_prefix=re.search(r'(?:不要|别|不|先别|先不|暂不|不能|不必|无须|不用|如果|假如)\s*$',prefix)
            if negative_prefix:material=negative_prefix[0]+material;negated_quote=True
        else:
            named=[c for c in clauses if r['名称'] and r['名称'] in c]
            material='；'.join(named) if named else text
        if negated_quote or constrain(material,'通过')[0]!='通过' or re.search('不要修改|暂不修改|不改',material):
            if len(actions)>1:continue
            return '已保留你的意见，未将否定或未决条件当成确认或修改。'
        if withdrawing:
            compact=re.sub(r'\s+','',material)
            if not re.search('撤回|取消|删除|删掉|删去',compact) or re.search(r'(?:不要|别|不|先不|暂不|不能|不必|无须|不用)(?:再|先)?(?:撤回|取消|删)|是否|能否|如何|怎么|为什么|[？?]',compact):
                return '撤回尚未获得明确指示，本轮保留原提报。'
            selected.append((r,{},False,'撤回'));continue
        if not changes and (action.get('确认名称') or action.get('确认资料')):changes={'会议名称':r['名称']}
        try:changes=validate_changes(changes,week)
        except (ValueError,TypeError) as error:return str(error)+'；未修改原记录。'
        material_checked=bool(action.get('确认资料')) and ('资料' in material or ('名称' not in material and bool(re.search('确认|核对通过|没问题',material))))
        selected.append((r,changes,(bool(action.get('确认名称')),material_checked),'修改'))
    if not selected:return '已保留本轮意见，当前未确认或修改其他会议。\n'+prompt(db,uid,week,mid)
    replies=[]
    for r,changes,checked,operation in selected:
        if operation=='撤回':
            from meeting_cancel import withdraw
            reply=withdraw(workflow,uid,mid+':'+r['编号'],week,r['target'],admin_intake_version=r['版本'])
            ok=reply.startswith('撤回结果：已撤回会议提报')
        else:ok,reply=apply(db,uid,r['target'],r['版本'],changes,mid+':'+r['编号'],name_checked=checked[0],material_checked=checked[1])
        replies.append(str(r['名称'])+'：'+reply)
        if not ok:return '\n'.join(replies)
    if exists(db,'intake_admin_prompts'):
        with db:db.execute('DELETE FROM intake_admin_prompts WHERE userid=? AND week=?',(uid,week))
    if exists(db,'preview_flows') and db.execute("SELECT 1 FROM preview_flows WHERE week=? AND state IN ('资料待补','待管理员核对')",(week,)).fetchone():
        replies.append(await request_schedule(workflow,uid,mid+':resume','按最新资料生成会议地图',week))
    else:
        remaining=prompt(db,uid,week,mid)
        if remaining:replies.append(remaining)
    return '\n\n'.join(replies)


async def pre_route(workflow,uid,mid,text):
    if uid!=ADMIN:return None
    from meeting_route_scope import bu_display,show_bu
    if bu_display(text):
        return show_bu(workflow,uid,mid,query_week(text))
    if schedule_request(text):return await request_schedule(workflow,uid,mid,text)
    if flow_question(text):return status(workflow.db,uid,query_week(text))
    return await confirm_reply(workflow,uid,mid,text)
