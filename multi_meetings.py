"""Independent meeting drafts and reusable templates, with per-draft confirmation."""
import json,re
from datetime import datetime
from scheduling_graph import ADMIN
from meeting_policy import TZ,classify
from business_identity import defaults
from meeting_fields import default_duration
FIELDS=('会议名称','预期开会时间','必选参会人','组织人','负责人','提报人','备注','预计时长','会议地点','排会约束')

def has_time_detail(text):
    # A target week alone is a collection scope, not a supplied meeting time.
    return bool(re.search(r'周[一二三四五六日天末]|星期[一二三四五六日天]|礼拜[一二三四五六日天]|今天|明天|后天|上午|下午|中午|晚上|早上|凌晨|全天|月底|月初|月中|\d{4}-\d{1,2}-\d{1,2}|\d{1,2}月\d{1,2}[日号]?|\d{1,2}号|[0-9零一二三四五六七八九十两]{1,3}[点时]|\d{1,2}[:：]\d{2}',text))

def initialize(db):
    db.executescript('''CREATE TABLE IF NOT EXISTS meeting_drafts_v2(
      id INTEGER PRIMARY KEY,owner TEXT,payload TEXT,name_checked INTEGER DEFAULT 0,
      state TEXT DEFAULT '草稿',source TEXT,UNIQUE(owner,source));
    CREATE TABLE IF NOT EXISTS meeting_templates(
      id INTEGER PRIMARY KEY,owner TEXT,name TEXT,payload TEXT,version INTEGER DEFAULT 1,source TEXT,
      UNIQUE(owner,name));
    CREATE TABLE IF NOT EXISTS meeting_dialogue_receipts(message_id TEXT PRIMARY KEY,reply TEXT NOT NULL);''')
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='meeting_dialogue_drafts'").fetchone():
        with db:
            for uid,raw,checked in db.execute('SELECT userid,payload,name_checked FROM meeting_dialogue_drafts').fetchall():
                imported=db.execute('SELECT 1 FROM meeting_drafts_v2 WHERE source=?',('legacy-'+uid,)).fetchone()
                if not imported:db.execute('INSERT OR IGNORE INTO meeting_drafts_v2(owner,payload,name_checked,state,source) VALUES(?,?,?,?,?)',(uid,raw,checked,'草稿','legacy-'+uid))

def template_save(db,uid,key):
    initialize(db)
    row=db.execute('SELECT owner,payload,week FROM meetings WHERE id=?',(key,)).fetchone()
    if not row or (uid!=ADMIN and row[0]!=uid):return '未定位有权保存的会议来源。'
    p=json.loads(row[1]);fields={'会议名称':p.get('名称'),'必选参会人':p.get('必须参会人'),'预计时长':str(p.get('时长分钟') or default_duration(p.get('名称','')))+'分钟','会议地点':p.get('拟用地点') or '待确认'}
    if p.get('召集人'):fields['组织人']=p['召集人']
    from attendance_policy import apply
    fields=apply(fields,regular=True)
    # Actual dates, one-week exceptions and approval flags are intentionally absent.
    with db:
        old=db.execute('SELECT version FROM meeting_templates WHERE owner=? AND name=?',(row[0],p.get('名称'))).fetchone()
        db.execute('INSERT INTO meeting_templates(owner,name,payload,version,source) VALUES(?,?,?,?,?) ON CONFLICT(owner,name) DO UPDATE SET payload=excluded.payload,version=excluded.version,source=excluded.source',(row[0],p.get('名称'),json.dumps(fields,ensure_ascii=False),(old[0]+1 if old else 1),key+'@'+row[2]))
    return '会议模板已保存：'+str(p.get('名称'))+'。可继承名称、参会人、时长、地点；新周日期和单周授权不自动继承，使用时预览核对。'

async def handle(workflow,uid,mid,text,*,extracted_fields=None,resolved_edit=None,actor_uid=None):
    from meeting_access import allowed
    from meeting_field_contract import normalize as fields
    from meeting_records import collapse_duplicates,key,revision
    db=workflow.db;initialize(db)
    actor=actor_uid or uid
    if actor!=uid and actor!=ADMIN:return '无权修改其他人的会议提报，本轮未修改。'
    if actor!=ADMIN and not allowed(db,uid,roles=getattr(workflow,'roles',{}).get(uid,())):return '当前账号尚未开通普通会议提报权限，请联系管理员；未修改已有草稿。'
    old=db.execute('SELECT reply FROM meeting_dialogue_receipts WHERE message_id=?',(mid,)).fetchone()
    if old:return old[0]
    collapse_duplicates(db)
    drafts=[{'草稿编号':n,'字段':json.loads(raw),'名称已核对':bool(checked),'阶段':state} for n,raw,checked,state in db.execute("SELECT id,payload,name_checked,state FROM meeting_drafts_v2 WHERE owner=? AND state IN ('草稿','待核对','待安排','已提交') ORDER BY id",(uid,))]
    templates=[{'模板编号':n,'名称':name,'字段':json.loads(raw),'版本':v} for n,name,raw,v in db.execute('SELECT id,name,payload,version FROM meeting_templates WHERE owner=? OR ?',(uid,uid==ADMIN))]
    from agent_gateway import active_week
    week=active_week(db)
    from meeting_followup import evidence,prepare,bind,remember,version as draft_version
    followup=evidence(db,getattr(workflow,'context_audit',None),uid,mid)
    reply_target,reply_error=prepare(followup,text)
    if reply_error:return reply_error
    if resolved_edit is not None:
        result={'意图':'会议提报','会议':[dict(resolved_edit)]}
    else:
        result=await workflow.extract('理解本轮会议提报与补充，输出 {"意图":"会议提报|无关","会议":[{"草稿编号":null,"字段":{},"名称确认":false,"取消":false}],"对象不明确":false,"待澄清":""}。字段为会议名称、预期开会时间、必选参会人、负责人、提报人、组织人、预计时长、会议地点、备注、排会约束。保留已给人员和时间。确认名称不等于改名；对象不明确设置对象不明确true并填待澄清。资料缺项、名称尚待核对不是对象不明，应输出已知字段保存草稿，并分别说明待补信息；不要因为待核名或可选组织人缺失而拒绝保存。完全重复的新增不创建第二条。多场分别定位，不能把一个名称确认扩展到不同会议。已有齐全资料不反复索取。结合追问关联证据与程序定位对象；短回答补充原草稿，不能把旧字段重复生成新会议。返回草稿版本用于程序核验。',text,{'目标周':week,'草稿与提报':drafts,'追问关联证据':followup,'程序定位对象':reply_target,'首轮候选字段':fields(extracted_fields),'可用模板':templates},max_tokens=4096)
    if result.get('意图')=='无关':return None
    seed=fields(extracted_fields)
    items=result.get('会议',[])
    if not isinstance(items,list) or len(items)>12:return '本轮会议计划格式或数量不符合要求，未写入。'
    reply_error=bind(items,reply_target,text,seed)
    if reply_error:return reply_error
    # Missing date/name verification is not object ambiguity. Preserve concrete first-pass facts.
    concrete=bool(seed.get('会议名称') and (seed.get('必选参会人') or seed.get('预期开会时间')))
    same_name=[d for d in drafts if d['字段'].get('会议名称')==seed.get('会议名称')]
    if not items and concrete and len(same_name)<=1 and result.get('对象不明确') is not True:
        items=[{'草稿编号':same_name[0]['草稿编号'] if same_name else None,'字段':seed}]
        result['待澄清']=''
    if result.get('对象不明确') is True:return str(result.get('待澄清') or '请明确要处理哪场会议')+'；本轮未修改会议资料。'
    if result.get('待澄清'):
        safe_new=bool(items) and all(i.get('草稿编号') is None and (fields(i.get('字段',{})).get('会议名称') or seed.get('会议名称')) and not i.get('名称确认') and not i.get('取消') for i in items)
        def specific_existing(item):
            source=next((d for d in drafts if d['草稿编号']==item.get('草稿编号')),None)
            if not source:return False
            name=source['字段'].get('会议名称')
            return bool(name and (name in text or (reply_target and reply_target['草稿编号']==source['草稿编号'])) and fields(item.get('字段',{})).get('会议名称',name)==name and not item.get('取消'))
        safe_existing=bool(items) and all(specific_existing(i) for i in items)
        if not (safe_new or safe_existing):return str(result['待澄清'])+'；本轮未修改会议资料。'

    if not isinstance(items,list) or len(items)>12:return '本轮会议计划格式或数量不符合要求，未写入。'
    if not items:return '请说明需要处理哪场会议，本次未修改。'
    replies=[];processed=set()
    for index,item in enumerate(items):
        if not isinstance(item,dict):continue
        n=item.get('草稿编号');match=next((d for d in drafts if d['草稿编号']==n),None) if n is not None else None
        if n is not None and match is None:
            alias=db.execute("SELECT canonical FROM meeting_duplicate_aliases WHERE kind='draft' AND duplicate=?",(n,)).fetchone()
            if alias:n=alias[0];match=next((d for d in drafts if d['草稿编号']==n),None)
            if match is None:replies.append('未找到属于你的该会议，未改写其他人的草稿。');continue
        if match and item.get('草稿版本') not in (None,draft_version(db,n)):
            replies.append('会议草稿版本已变化，请核对新版后再答复；本项未修改。');continue
        change=fields(item.get('字段',{}));seed=fields(extracted_fields)
        if item.get('沿用模板') is not None:
            template=next((t for t in templates if t['模板编号']==item['沿用模板']),None)
            if not template:replies.append('未定位可继承的会议模板，本项未修改。');continue
            from attendance_policy import apply
            change={**fields(apply(template['字段'],regular=True)),**change}
        if seed and ((len(items)==1 and not change.get('会议名称')) or change.get('会议名称')==seed.get('会议名称')):change.update(seed)
        if match and any(value!=fields(match['字段']).get(field) for field,value in change.items()):
            import meeting_policy
            target=match['字段'].get('目标周') or week
            cutoff=meeting_policy.submission_deadline(target)
            if meeting_policy.datetime.now(TZ)>=cutoff:
                replies.append('该目标周已过提报截止，不能直接修改这份提报；原内容保留，本轮未修改。');continue
        if item.get('名称确认') and match and change.get('会议名称') and change['会议名称']!=match['字段'].get('会议名称'):
            replies.append('确认名称与当前对象不一致，本次未改名；请说明对应会议。');continue
        data=dict(match['字段']) if match else {};checked=bool(match and match['名称已核对'])
        if '排会约束' in change and not any(word in text for word in ('之后','之前','避开','不能','不得','不允许','并行','重叠','最晚','最早','先后','自动调整','自动安排','可调整')):change.pop('排会约束')
        if match is None and '负责人' in change and not any(word in text for word in ('负责','主持','召集')):change.pop('负责人')
        if '提报人' in change and resolved_edit is None and not any(word in text for word in ('提报人','提报者','由','代提报')):change.pop('提报人')
        if '备注' in change and '备注' not in text and change.get('备注') not in text:change.pop('备注')
        raw_time=change.get('预期开会时间','')
        time_sources=[d['字段'].get('预期开会时间') for d in drafts if d['草稿编号']==n or (n is None and d['字段'].get('会议名称')==change.get('会议名称'))]
        if raw_time and not has_time_detail(text) and not (len(time_sources)==1 and raw_time==time_sources[0]):
            change.pop('预期开会时间');raw_time=''
        if raw_time and ('当周' in raw_time or re.fullmatch(r'(?:下周|本周|下星期|本星期)',raw_time)) and not re.search(r'周[一二三四五六日天]|\d{1,2}[:：]\d{2}',raw_time):
            change.pop('预期开会时间')
        if any(k in change and not change[k] and data.get(k) for k in ('会议名称','预期开会时间','必选参会人')):
            replies.append('核心必填信息不能清空，本项未修改。');continue
        if change.get('会议名称') and change['会议名称']!=data.get('会议名称'):checked=False
        if change.get('负责人') and ('负责' in text or resolved_edit is not None):data['负责人来源']='用户明确指定'
        from meeting_identity_updates import apply as apply_identity
        data=apply_identity(db,data,change,uid)
        from meeting_policy import target_week
        data=defaults(data,uid);data['目标周']=target_week(data,datetime.now(TZ))
        if item.get('取消'):
            if n is not None:
                with db:db.execute("UPDATE meeting_drafts_v2 SET state='已取消' WHERE id=? AND owner=?",(n,uid))
            replies.append('已撤回指定草稿，保留历史。');continue
        duplicate=next((d for d in drafts if key(uid,d['字段'])==key(uid,data) and d['草稿编号']!=n),None)
        if duplicate:
            n=duplicate['草稿编号'];match=duplicate;data=dict(duplicate['字段']);checked=duplicate['名称已核对']
        if n in processed:continue
        if item.get('名称确认') is True:
            if match is None:replies.append('没有唯一的已有会议可确认，本次未新建或改名。');continue
            checked=True
        if not data.get('会议名称'):replies.append('请说明会议名称，未建立空白会议。');continue
        missing=[k for k in ('会议名称','预期开会时间','必选参会人') if not data.get(k)]
        if match and match['阶段'] in ('待核对','已提交') and missing:
            replies.append('本项修改导致核心信息不完整，未保存；原待核对版本保留。');continue
        data['名称已核对']=bool(checked)
        from meeting_lifecycle import prepare,stage as material_stage
        if not match or data!=match['字段'] or item.get('名称确认') is True:
            data=prepare(data,data['目标周'],actor=actor,source=mid,confirmed=actor==ADMIN and item.get('资料确认') is True and bool(re.search('资料确认|确认.*资料|按此安排',text)))
        stage=material_stage(data,data['目标周'],match['阶段'] if match else None)
        with db:
            if n is None:n=db.execute('INSERT INTO meeting_drafts_v2(owner,payload,name_checked,state,source) VALUES(?,?,?,?,?)',(uid,json.dumps(data,ensure_ascii=False),int(checked),stage,mid+'-'+str(index))).lastrowid
            else:db.execute('UPDATE meeting_drafts_v2 SET payload=?,name_checked=?,state=? WHERE id=? AND owner=?',(json.dumps(data,ensure_ascii=False),int(checked),stage,n,uid))
            version=revision(db,n,data,mid)
            db.execute('INSERT OR IGNORE INTO meeting_draft_inputs VALUES(?,?,?)',(mid,n,text))
            remember(db,n,version,mid,data,checked)
        processed.add(n)
        if not missing:
            import meeting_intake
            meeting_intake.initialize(db)
            target,admission=classify(db,data,datetime.now(TZ))
            if actor==ADMIN:admission='管理员提报'
            data.update({'目标周':target,'接收规则':admission})
            linked=db.execute('SELECT submission FROM meeting_draft_submission WHERE draft=?',(n,)).fetchone()
            if not linked:
                found=next((k for k,raw in db.execute("SELECT id,fields FROM meeting_submissions WHERE sender=? AND kind='会议提报' AND status NOT IN ('重复归档','已撤回','已取消')",(uid,)) if key(uid,json.loads(raw))==key(uid,data)),None)
                if found:linked=(found,)
            status='迟报待最高管理员核对' if admission=='迟报待最高管理员核对' else stage
            with db:
                if linked:submission=linked[0];db.execute('UPDATE meeting_submissions SET fields=?,status=? WHERE id=?',(json.dumps(data,ensure_ascii=False),status,submission))
                else:submission=db.execute('INSERT INTO meeting_submissions(sender,kind,fields,status) VALUES(?,?,?,?)',(uid,'会议提报',json.dumps(data,ensure_ascii=False),status)).lastrowid
                db.execute('INSERT OR REPLACE INTO meeting_draft_submission VALUES(?,?)',(n,submission))
            state_message=('资料已确认，进入待安排，可纳入会议地图。' if stage=='待安排' else '核心信息齐全，已进入待核对阶段；'+('会议名称尚待你确认；' if not checked else '名称已确认；')+'请管理员确认资料后进入待安排。')
        else:state_message='草稿已保存；请补充：'+'、'.join(missing)+'。'
        title=data['会议名称'];summary='\n'.join(k+'：'+str(data[k]) for k in FIELDS if data.get(k))
        replies.append(title+'：'+state_message+'\n'+summary+('\n预计时长未指定，采用默认'+str(default_duration(title))+'分钟。' if not data.get('预计时长') else '')+('\n地点待确认，不阻塞。' if not data.get('会议地点') else ''))
    answer='\n\n'.join(replies) or '没有可执行的明确会议操作，本次未修改。'
    from meeting_duplicates import ensure
    duplicate_note=await ensure(workflow,week)
    if duplicate_note:answer+='\n\n'+duplicate_note
    with db:db.execute('INSERT OR IGNORE INTO meeting_dialogue_receipts VALUES(?,?)',(mid,answer))
    return answer

def submissions(db,uid,week):
    from meeting_records import key
    tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")};result=[];seen=set()
    def add(owner,p,extra):
        if p.get('目标周')!=week:return
        fingerprint=key(owner,p)
        if fingerprint in seen:return
        seen.add(fingerprint)
        record={'名称':p.get('会议名称'),'时间':p.get('预期开会时间'),'参会人':p.get('必选参会人'),'负责人':p.get('负责人'),'目标周':week,**extra}
        result.append(record)
    def name_check(owner,p):
        if '名称已核对' in p:return p['名称已核对']
        if 'meeting_drafts_v2' in tables:
            for raw,checked in db.execute("SELECT payload,name_checked FROM meeting_drafts_v2 WHERE owner=? AND state IN ('草稿','待核对','待安排','已提交')",(owner,)):
                if key(owner,json.loads(raw))==key(owner,p):return bool(checked)
        return None
    if 'meeting_submissions' in tables:
        from meeting_query_scope import record_week
        created='created_at' if 'created_at' in {r[1] for r in db.execute('PRAGMA table_info(meeting_submissions)')} else 'NULL'
        for n,owner,raw,status,stamp in db.execute("SELECT id,sender,fields,status,"+created+" FROM meeting_submissions WHERE kind='会议提报' AND status NOT IN ('重复归档','已撤回','已取消') ORDER BY id"):
            p=json.loads(raw);published=False
            actual_week=record_week(db,p,submission=n,created_at=stamp)
            if actual_week!=week:continue
            p={**p,'目标周':actual_week}
            if {'published_versions','schedule_runs'}<=tables:
                run=db.execute('SELECT s.payload FROM schedule_runs s JOIN published_versions v ON v.week=s.week AND v.revision=s.revision WHERE v.week=?',(week,)).fetchone()
                published=bool(run and any(r.get('id')=='submission-'+str(n) for r in json.loads(run[0]).get('rows',[])))
            add(owner,p,{'提报编号':n,'阶段':status if uid==ADMIN else ('正式已公布' if published else '草稿，尚未公布'),'已正式公布':published,'名称已确认':name_check(owner,p)})
    if 'meeting_drafts_v2' in tables:
        for n,owner,raw,checked,state in db.execute("SELECT id,owner,payload,name_checked,state FROM meeting_drafts_v2 WHERE state IN ('草稿','待核对','待安排','已提交') ORDER BY id"):
            from meeting_query_scope import record_week
            p=json.loads(raw);actual_week=record_week(db,p)
            if actual_week==week:add(owner,{**p,'目标周':actual_week},{'草稿编号':n,'阶段':'资料待补齐' if state=='草稿' else '草稿，尚未公布','名称已确认':bool(checked)})
    return result
