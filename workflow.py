import asyncio
import json
import re
import sqlite3
import uuid
from business_identity import defaults
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from ledger import Ledger
from scheduling_graph import Scheduling, COMMAND as SCHEDULE_COMMAND, RULE_COMMAND

TITLES = {'业务': '业务决策事项跟进', '运营': '中台运营事项跟进'}
REQUIRED = ('名称', '部门', '负责人', '召集人', '必须参会人', '时长分钟', '周一日期')
MEETING_FIELDS = REQUIRED + ('可选参会人', '偏好时间', '固定时间', '不可用时段', '最晚结束', '拟用地点', '议题', '附件')
TZ = timezone(timedelta(hours=8))


class Workflow:
    def __init__(self, root, config, llm):
        self.db = sqlite3.connect(Path(root) / 'workflow.db')
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS meetings(id TEXT PRIMARY KEY, week TEXT, owner TEXT, payload TEXT);
          CREATE TABLE IF NOT EXISTS minutes(id TEXT PRIMARY KEY, meeting TEXT, author TEXT, body TEXT);
          CREATE TABLE IF NOT EXISTS meeting_drafts(owner TEXT PRIMARY KEY, payload TEXT);
          CREATE TABLE IF NOT EXISTS item_intake(owner TEXT PRIMARY KEY, payload TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS seen(id TEXT PRIMARY KEY, answer TEXT);
        """)
        self.ledgers = {k: Ledger(root, title=v, suffix='-'+k, extra=True) for k,v in TITLES.items()}
        self.roles = dict(config.get('workflow_roles', {}))
        local_roles = Path(root) / 'workflow-roles.local.json'
        if local_roles.exists():
            self.roles.update(json.loads(local_roles.read_text(encoding='utf-8-sig')))
        self.scheduling = Scheduling(root,self.ledgers['运营'].cli)
        self.llm = llm
        self.model = config['model']

    async def extract(self, instruction, text, context=None, *, max_tokens=1800, reasoning_effort=None):
        import inspect
        from task_failures import request,AgentNodeError,initialize
        initialize(self.db)
        caller=inspect.currentframe().f_back
        node=Path(caller.f_code.co_filename).stem+'.'+caller.f_code.co_name
        from agent_capabilities import context_for
        from context_values import json_value
        context=json_value(context)
        capability_context=json_value(context_for(node,context))
        mid=request.get().get('mid','')
        last_error=''
        budget=max_tokens
        for attempt in range(2):
            messages=[{'role':'system','content':instruction+'。只输出一个完整JSON对象，不执行操作，不补造未知值。'+('上次输出无法解析，请重新输出完整JSON，不要解释。' if attempt else '')},
                            {'role':'user','content':json.dumps({'北京时间':datetime.now(TZ).isoformat(),'已加载规则和能力':capability_context,'任务上下文':context,'本轮消息':text},ensure_ascii=False)}]
            from context_bridge import prepare
            messages,context_metrics=await asyncio.to_thread(prepare,messages)
            options={}
            if reasoning_effort is not None and self.model.startswith('deepseek-'):
                options['reasoning_effort']=reasoning_effort
            response=await self.llm.chat.completions.create(
                model=self.model,response_format={'type':'json_object'},max_tokens=budget,messages=messages,**options)
            try:
                self.db.execute('CREATE TABLE IF NOT EXISTS context_governance_metrics(id INTEGER PRIMARY KEY,mid TEXT,node TEXT,metrics TEXT,usage TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP)')
                usage=getattr(response,'usage',None)
                usage=usage.model_dump() if hasattr(usage,'model_dump') else None
                with self.db:self.db.execute('INSERT INTO context_governance_metrics(mid,node,metrics,usage) VALUES(?,?,?,?)',(mid,node,json.dumps(context_metrics),json.dumps(usage)))
            except Exception:
                pass  # Telemetry must never block an existing business flow.
            choice=response.choices[0] if response.choices else None
            content=getattr(getattr(choice,'message',None),'content',None)
            finish=getattr(choice,'finish_reason',None)
            try:
                if not isinstance(content,str) or not content.strip():raise ValueError('模型返回空内容')
                if finish=='length':raise ValueError('模型输出被截断')
                result=json.loads(content)
                if not isinstance(result,dict):raise ValueError('模型未返回对象')
                state='成功'
            except (ValueError,TypeError) as error:
                last_error=type(error).__name__+': '+str(error);state=last_error
            with self.db:self.db.execute('INSERT INTO agent_model_diagnostics(mid,node,attempt,finish_reason,chars,state) VALUES(?,?,?,?,?,?)',(mid,node,attempt,str(finish),len(content) if isinstance(content,str) else 0,state))
            if state=='成功':return result
            # A length-limited reasoning response needs more room, not the
            # identical budget that just produced an empty final answer.
            budget=min(32768,max(8192,budget*2)) if finish=='length' else max(8192,budget)
        raise AgentNodeError(node,last_error)

    async def handle(self, uid, text, mid):
        text = text.strip()
        roles = self.roles.get(uid, ['事项参与人'])
        if rule := RULE_COMMAND.fullmatch(text):
            if '最高级审批员' not in roles:
                return '只有最高级审批员可以确认当周排期规则。'
            return await asyncio.to_thread(self.scheduling.set_rules,*rule.groups())
        if command := SCHEDULE_COMMAND.fullmatch(text):
            if '最高级审批员' not in roles:
                return '该排期操作需要最高级审批员权限。'
            return await asyncio.to_thread(self.scheduling.run,*command.groups())
        if text in {'我的权限', '核对我的身份', '我就是有权限的管理员啊，请核对我的身份',
                    '请你查看管理员中是否有我这个userid'}:
            return '本机角色：' + ('、'.join(roles) if roles else '未配置')
        seen = self.db.execute('SELECT answer FROM seen WHERE id=?',(mid,)).fetchone()
        if seen:
            return seen[0]
        archive = re.fullmatch(r'导入存档\s+(业务|运营)\s+(T[0-9]+)', text)
        if archive:
            if '最高级审批员' not in roles:
                return '仅最高级审批员可以导入存档。'
            return await asyncio.to_thread(self.archive_draft, self.ledgers[archive[1]], uid, archive[2], archive[1])
        view = re.fullmatch(r'(?:请|帮我|请帮我)?(?:查看|打开|展示)\s*(.*?)\s*[。！!？?]?', text)
        if view and ('台账' in view[1] or view[1] in TITLES.values()):
            if not set(roles) & {'统筹人','最高级审批员','部门领导'}:
                return '当前账号没有查看事项台账的权限。'
            target = view[1].strip()
            aliases = {alias: kind for kind, title in TITLES.items()
                       for alias in (kind+'台账', title, title+'台账')}
            kind = aliases.get(target)
            if not kind:
                return '请选择“查看业务台账”或“查看运营台账”。'
            return await asyncio.to_thread(self.view_ledger, self.ledgers[kind])
        if re.match(r'^(确认|取消)(业务|运营)登记',text):
            match=re.match(r'^(确认|取消)(业务|运营)登记(.*)$',text,re.S)
            operation,kind,reference=match.groups()
            if not set(roles).intersection({'统筹人','最高级审批员','部门领导'}):return '当前账号没有事项登记权限。'
            ledger=self.ledgers[kind]
            previews=ledger.previews(uid)
            if previews:
                selected=previews[0] if len(previews)==1 and not reference.strip() else None
                if selected is None:
                    choice=await self.extract('定位本轮明确要确认或取消的事项预览，返回草稿编号；不确定返回null。不能猜测或批量确认。',text,{'预览':previews})
                    selected=next((p for p in previews if p['草稿编号']==choice.get('草稿编号')),None)
                if selected is None:return '请说明要处理哪条事项：'+'；'.join(p['内容'].get('事项内容','') for p in previews)
                answer=await asyncio.to_thread(ledger.handle,uid,operation+'登记',draft_id=selected['草稿编号'])
                if answer.startswith(('已新增一行','已取消')):
                    from item_drafts import finish
                    finish(self.db,uid,selected['草稿编号'],'已登记' if operation=='确认' else '已取消')
                return answer
        write_request = text.rstrip('。！! ') in {'写入台账','确认写入台账','请写入台账','确认写入','确认登记','确认这是同一条事项'}
        if write_request:
            if not set(roles) & {'统筹人','最高级审批员','部门领导'}:
                return '当前账号没有事项登记权限。'
            pending = [kind for kind, ledger in self.ledgers.items() if
                       ledger.db.execute('SELECT 1 FROM drafts WHERE uid=?',(uid,)).fetchone()]
            if pending:
                return '请核对预览，再发送：'+' 或 '.join('确认'+kind+'登记' for kind in pending)+'。'
            if self.db.execute('SELECT 1 FROM item_intake WHERE owner=?',(uid,)).fetchone():
                return '当前事项仍缺少登记信息，请按提示发送“补充事项”。'
            return '没有可写入的事项预览。请发送“新增事项”及内容，或粘贴完整事项字段。'
        structured = text.startswith(('业务登记','运营登记')) and '事项内容' in text and bool(re.search(r'事项内容\s*[:：]',text))
        natural = (
            text.startswith(('补充事项','登记事项','新增事项','我要新增事项','我要登记事项','业务登记','运营登记'))
            or (bool(re.search(r'(?m)^事项(?:名称|内容)\s*[:：]', text))
                and bool(re.search(r'(?m)^(?:负责人|责任人|截止时间|截止日期)\s*[:：]', text)))
            or bool(re.search(r'^(?:请|帮我|请帮我|我要)?(?:把|将|往).{0,180}(?:加入|添加|录入|登记|写入|记到|新增|加到)', text, re.S))
        )
        if (natural and not structured) or text == '取消事项草稿':
            if not set(roles) & {'统筹人', '最高级审批员', '部门领导', '事项/会议责任人', '事项参与人'}:
                return '当前账号没有事项登记权限。发送“我的权限”可查看本机角色。'
            answer = await self.intake(uid, text, mid, roles)
            with self.db:
                self.db.execute('INSERT OR IGNORE INTO seen VALUES(?,?)',(mid,answer))
            return answer
        if not text.startswith(('提报会议','补充会议','确认提报','审批会议','查询会议','登记纪要','从事项提报','业务登记','运营登记','确认业务登记','确认运营登记','取消业务登记','取消运营登记','查事项','反馈事项')):
            return None
        if not set(roles).intersection({'提报人','纪要员','责任人','统筹人','最高级审批员','组织负责人','部门领导','事项/会议责任人','事项参与人'}):
            return '当前账号尚未获测试权限，请管理员在 workflow_roles 中登记。'
        if set(roles) == {'事项参与人'} and not text.startswith(
                ('业务登记','运营登记','确认业务登记','确认运营登记','取消业务登记','取消运营登记')):
            return '事项参与人可提报事项。该指令需要其他角色权限。'
        answer = await self.execute(uid,text,mid,roles)
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO seen VALUES(?,?)',(mid,answer))
        return answer

    async def intake(self, uid, text, mid, roles):
        from item_drafts import listing,save,finish
        candidates=listing(self.db,uid)
        supplement=text.startswith('补充事项')
        cancel=text.startswith('取消事项草稿')
        selected=None
        if supplement or cancel:
            if not candidates:return '没有待补充的事项草稿。'
            if len(candidates)==1:selected=candidates[0]
            else:
                choice=await self.extract('仅定位本轮明确指向的事项草稿，返回草稿编号；不确定返回null，不因最近创建就猜测。',text,{'候选草稿':candidates})
                selected=next((c for c in candidates if c['草稿编号']==choice.get('草稿编号')),None)
            if selected is None:return '请说明要处理哪条事项：'+'；'.join(str(c['内容'].get('事项内容') or '信息待补充') for c in candidates)
        if cancel:
            finish(self.db,uid,selected['草稿编号'],'已取消')
            return '已取消指定事项草稿，其他草稿保留。'
        draft=dict(selected['内容']) if selected else {}
        fields = ('端口','事项类型','责任人','事项内容','截止日期','来源会议编号')
        result = await self.extract(
            (Path(__file__).resolve().parent/'templates/item-intake.txt').read_text('utf-8'),
            text,draft)
        if text.startswith(('业务登记','运营登记')):
            draft['台账'] = text[:2]
        elif result.get('台账') in ('业务','运营'):
            draft['台账'] = result['台账']
        for field in fields:
            value = result.get(field)
            if isinstance(value,str) and value.strip():
                draft[field] = value.strip()
        draft=defaults(draft,uid,'责任人')
        draft_key=save(self.db,uid,selected['草稿编号'] if selected else None,draft,selected['版本'] if selected else None,mid)
        missing = [field for field in ('台账',*fields[:5]) if not draft.get(field)]
        if draft.get('截止日期'):
            try:
                if date.fromisoformat(draft['截止日期']).isoformat() != draft['截止日期']:
                    raise ValueError()
            except ValueError:
                missing.append('有效的截止日期（YYYY-MM-DD）')
        if missing:
            return '请发送“补充事项”并提供：'+'、'.join(missing)+'。台账可选业务或运营。'
        if any(re.search(r'[\r\n；;]',draft.get(field,'')) for field in fields):
            return '事项字段含有换行或分号，请发送“补充事项”并将相关字段改为单行。'
        command = draft['台账']+'登记\n'+'\n'.join(
            field+'：'+draft[field] for field in fields if draft.get(field))
        if not set(roles).intersection({'统筹人','最高级审批员','部门领导'}):
            return '草稿已保存；当前账号无直接写入台账权限，请交有权限人员核对。'
        ledger=self.ledgers[draft['台账']]
        answer=await asyncio.to_thread(ledger.handle,uid,'登记事项：'+command[4:],draft_id=draft_key)
        if answer.startswith('待写入'):
            finish(self.db,uid,draft_key,'待确认')
        return answer.replace('确认登记','确认'+draft['台账']+'登记 '+draft.get('事项内容','')).replace('取消登记','取消'+draft['台账']+'登记 '+draft.get('事项内容',''))

    async def execute(self, uid, text, mid, roles):
        coordinator = bool(set(roles) & {'统筹人','最高级审批员','部门领导'})
        organization = '组织负责人' in roles
        approver = bool(set(roles) & {'最高级审批员','部门领导'})
        if text.startswith('审批会议'):
            if not approver:
                return '仅最高级审批员和部门领导可以审批会议提报。'
            parts = text.split()
            if len(parts) != 2:
                return '格式：审批会议 会议编号'
            row = self.db.execute('SELECT payload FROM meetings WHERE id=?',(parts[1],)).fetchone()
            if not row:
                return '未找到该会议。'
            payload = json.loads(row[0])
            if self.db.execute("SELECT 1 FROM sqlite_master WHERE name='meeting_reporters'").fetchone():
                verified = self.db.execute(
                    'SELECT 1 FROM meeting_reporters WHERE userid=(SELECT owner FROM meetings WHERE id=?)',
                    (parts[1],),
                ).fetchone()
                if not verified and '最高级审批员' not in roles:
                    return '请由管理员核对名单外提报人的身份后审批。'
            if payload.get('状态') != '待审批':
                return '该会议当前不在待审批状态。'
            payload.update({'状态':'已审批，待排会','审批人':uid,'审批时间':datetime.now(TZ).isoformat()})
            answer = f'会议 {parts[1]} 已审批，待排会。'
            with self.db:
                self.db.execute('UPDATE meetings SET payload=? WHERE id=?',(json.dumps(payload,ensure_ascii=False),parts[1]))
                self.db.execute('INSERT INTO seen VALUES(?,?)',(mid,answer))
            return answer
        if text.startswith(('提报会议','补充会议','从事项提报')):
            from meeting_access import allowed
            if not allowed(self.db,uid,roles=roles):return '当前账号尚未开通普通会议提报权限，请联系管理员。'
            draft = self.db.execute('SELECT payload FROM meeting_drafts WHERE owner=?',(uid,)).fetchone()
            payload = json.loads(draft[0]) if draft and text.startswith('补充会议') else {}
            if text.startswith('从事项提报'):
                if not coordinator:
                    return '仅统筹人可以发起事项升级。'
                match = re.fullmatch(r'从事项提报\s+(业务|运营)\s+(T[0-9a-f]{16})\s+(.+)',text,re.S)
                if not match:
                    return '格式：从事项提报 业务或运营 事项编号 会议需求'
                kind,key,text = match.groups()
                ledger = self.ledgers[kind]
                rows = await asyncio.to_thread(lambda: ledger.query(ledger.ensure(),key))
                if len(rows)!=1:
                    return '未查到唯一来源事项。'
                payload = {'来源事项编号':key,'来源台账':TITLES[kind]}
                text = '来源事项：'+str(rows[0].get('事项内容',''))+'\n会议需求：'+text
            result = await self.extract('提取以下会议字段，缺失填null，目标周转换为该周周一YYYY-MM-DD，时长分钟为整数。字段：'+ '、'.join(MEETING_FIELDS),text,payload)
            for key in MEETING_FIELDS:
                value = result.get(key)
                if isinstance(value,(str,int,list)) and value:
                    payload[key] = value
            payload=defaults(payload,uid)
            payload.setdefault('拟用地点','大学城32栋大会议室')
            payload['原始消息标识'] = mid
            with self.db:
                self.db.execute('INSERT OR REPLACE INTO meeting_drafts VALUES(?,?)',(uid,json.dumps(payload,ensure_ascii=False)))
            return self.preview(payload)

        if text == '确认提报':
            draft = self.db.execute('SELECT payload FROM meeting_drafts WHERE owner=?',(uid,)).fetchone()
            if not draft:
                return '没有待确认的会议。'
            payload = json.loads(draft[0])
            if self.missing(payload):
                return self.preview(payload)
            key = 'M'+uuid.uuid4().hex[:12]
            status = '已提报，待排会' if approver or '统筹人' in roles else '待审批'
            if self.db.execute("SELECT 1 FROM sqlite_master WHERE name='meeting_reporters'").fetchone():
                if not self.db.execute('SELECT 1 FROM meeting_reporters WHERE userid=?',(uid,)).fetchone():
                    status = '待审批'
            payload.update({'状态':status,'预约状态':'未预约','提报人':uid,'更新时间':datetime.now(TZ).isoformat()})
            answer = f'会议 {key} 已登记到 {payload["周一日期"]} 当周台账，状态：{status}。'
            with self.db:
                self.db.execute('INSERT INTO meetings VALUES(?,?,?,?)',(key,payload['周一日期'],uid,json.dumps(payload,ensure_ascii=False)))
                self.db.execute('DELETE FROM meeting_drafts WHERE owner=?',(uid,))
                self.db.execute('INSERT INTO seen VALUES(?,?)',(mid,answer))
            return answer

        if text.startswith('查询会议'):
            week = text.removeprefix('查询会议').strip() or (datetime.now(TZ).date()-timedelta(days=datetime.now(TZ).weekday())).isoformat()
            rows = self.db.execute('SELECT id,payload FROM meetings WHERE week=? AND (? OR owner=?) ORDER BY id',(week,coordinator or organization,uid))
            lines=[]
            for key,raw in rows:
                p=json.loads(raw)
                source=p.get('来源事项编号','')
                lines.append(f'{key}｜{p["名称"]}｜{p["状态"]}'+(f'｜来源 {source}' if source else ''))
            return '\n'.join(lines) or '该周暂无可查看的会议。'

        if text.startswith('登记纪要'):
            if not (coordinator or organization or '纪要员' in roles):
                return '仅纪要员和统筹人可以登记纪要。'
            parts=text.split(maxsplit=2)
            if len(parts)!=3 or not self.db.execute('SELECT 1 FROM meetings WHERE id=?',(parts[1],)).fetchone():
                return '格式：登记纪要 会议编号 已整理的纪要正文。请核对会议编号。'
            _,meeting,body=parts
            with self.db:
                self.db.execute('INSERT OR IGNORE INTO minutes VALUES(?,?,?,?)',(mid,meeting,uid,body))
            data=await self.extract('从整理好的纪要提取事项候选，返回 {"事项":[{"事项内容":"","责任人":"","截止日期":"","建议台账":""}]}。台账仅可选业务或运营，日期YYYY-MM-DD',body)
            lines=[]
            for item in data.get('事项',[])[:10]:
                if isinstance(item,dict):
                    lines.append('｜'.join(str(item.get(k) or '待确认') for k in ('事项内容','责任人','截止日期','建议台账')))
            return '纪要已登记。待办候选：\n'+('\n'.join(lines) or '未识别出明确待办。')+f'\n统筹人可发送“业务登记”或“运营登记”，并填写来源会议编号：{meeting}。'

        if text.startswith(('业务登记','运营登记','确认业务登记','确认运营登记','取消业务登记','取消运营登记')):
            kind='业务' if '业务' in text[:4] else '运营'
            ledger=self.ledgers[kind]
            if not coordinator and not set(roles) & {'事项参与人','事项/会议责任人'}:
                return '当前账号没有事项提报权限。'
            if text == '确认'+kind+'登记':
                if not coordinator:
                    return '事项提报须经审核。当前账号不能确认写入智能表格。'
                return await asyncio.to_thread(ledger.handle,uid,'确认登记')
            if text == '取消'+kind+'登记':
                return await asyncio.to_thread(ledger.handle,uid,'取消登记')
            if not text.startswith(kind+'登记'):
                return '请使用完整确认或取消指令。'
            if not re.search(r'责任人\s*[:：]\s*\S+',text):
                text+='\n责任人：'+defaults({},uid,'责任人')['责任人']
            source=re.search(r'来源会议编号\s*[:：]\s*(\S+)',text)
            if source and (not coordinator or not self.db.execute('SELECT 1 FROM meetings WHERE id=?',(source[1],)).fetchone()):
                return '请由统筹人登记纪要事项，并核对来源会议编号。'
            answer = await asyncio.to_thread(ledger.handle,uid,'登记事项：'+text[4:].lstrip('：: '))
            if not coordinator and answer.startswith('待写入'):
                preview = answer.split('\n回复“确认登记”',1)[0]
                return ('事项提报已保存，待审核。\n'+preview.split('\n',1)[-1]+
                        '\n请将本摘要交给事项责任人审核。可回复“取消'+kind+'登记”撤销。')
            return answer.replace('确认登记','确认'+kind+'登记').replace('取消登记','取消'+kind+'登记')

        parts=text.split(maxsplit=3)
        if len(parts)<3 or parts[1] not in self.ledgers or not re.fullmatch(r'T[0-9a-f]{16}',parts[2]):
            return '格式：查事项 业务或运营 事项编号；反馈事项 业务或运营 事项编号 进展'
        if not coordinator:
            return '本轮测试仅统筹人可查询及代录事项反馈。'
        if text.startswith('反馈事项') and len(parts)!=4:
            return '请补充反馈进展。'
        _,kind,key=parts[:3]
        ledger=self.ledgers[kind]
        return await asyncio.to_thread(self.item,ledger,key,parts[3] if text.startswith('反馈事项') and len(parts)==4 else None)

    @staticmethod
    def archive_draft(ledger, uid, archive_id, kind):
        from hashlib import sha256
        path = ledger.root / 'tasks.db'
        if not path.is_file():
            return '本机未找到旧版事项存档。'
        with sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True) as archive:
            row = archive.execute(
                'SELECT port,kind,owner,content,due,status,progress FROM tasks WHERE id=?',(archive_id,)).fetchone()
        if not row:
            return '未找到该存档编号。'
        if not all(row[:5]):
            return '存档缺少必填字段，请先补全后登记。'
        if ledger.db.execute('SELECT 1 FROM drafts WHERE uid=?',(uid,)).fetchone():
            return '该台账已有待处理草稿，请先确认或取消。'
        fields = ('端口','事项类型','责任人','事项内容','截止日期','状态','最新进展')
        values = dict(zip(fields, (value or '' for value in row)))
        values.update({'事项编号':'T'+sha256(('archive:'+archive_id).encode()).hexdigest()[:16],
                       '来源会议编号':''})
        with ledger.db:
            ledger.db.execute('INSERT INTO drafts VALUES(?,?,?)',
                              (uid,json.dumps(values,ensure_ascii=False),'draft'))
        return ('待写入'+ledger.title+'（存档 '+archive_id+'）\n'
                +'\n'.join(f'{key}：{value}' for key,value in values.items() if value)
                +'\n请回复“确认'+kind+'登记”。')

    @staticmethod
    def view_ledger(ledger):
        state_file = ledger.root / f'ledger-state{ledger.suffix}.json'
        state = json.loads(state_file.read_text(encoding='utf-8')) if state_file.exists() else {}
        if not state.get('docid') and state_file.exists():
            return '上次建表结果待核对，请勿重复创建。'
        if not state.get('docid'):
            return '台账尚未初始化。请先登记事项并确认写入，或使用“导入存档 运营 T001”。'
        docid = state['docid']
        meta = ledger.command(['smartsheet','sheets','list'],{'docid':docid})
        url = meta.get('url') or state.get('url') or ''
        parsed = urlsplit(url)
        if parsed.scheme != 'https' or parsed.netloc.lower() != 'doc.weixin.qq.com' or re.search(r'[\s<>]',url):
            url = 'https://doc.weixin.qq.com/smartsheet/'+docid if re.fullmatch(r's3_[A-Za-z0-9_-]+',docid) else ''
        link = f'[{ledger.title}](<{url}>)' if url else ledger.title
        if not any(sheet.get('title') == '事项列表' for sheet in meta.get('sheets',[])):
            return link+'\n未找到“事项列表”子表。'
        from ledger import LedgerError
        try:
            result = ledger.call(['smartsheet','records','query','--docid',docid,'--sql',
                'SELECT `事项编号`, `事项内容`, `责任人`, `截止日期`, `状态` FROM `事项列表` WHERE `事项编号` IS NOT NULL LIMIT 5'])
            rows = json.loads(result['values'][0])['rows']
        except (LedgerError, ValueError, KeyError, IndexError, TypeError):
            return link+'\n事项摘要暂未读取成功，可打开表格查看。'
        def cell(value):
            return re.sub(r'[\r\n]+',' ',str(value or ''))[:100].replace('[','［').replace(']','］')
        lines = [' · '.join(cell(row.get(field)) for field in ('事项编号','事项内容','责任人','截止日期','状态'))
                 for row in rows if row.get('事项编号')]
        return link+'\n'+('事项预览（最多 5 条）\n'+'\n'.join(lines) if lines else '暂无事项。')

    @staticmethod
    def item(ledger,key,progress):
        state=ledger.ensure()
        rows=ledger.query(state,key)
        if len(rows)!=1:
            return '未查到唯一事项。'
        row=rows[0]
        if progress is not None:
            record=row.get('RECORD_ID')
            if not record:
                return '未取得表格记录标识，未写入。'
            ledger.command(['smartsheet','records','update'],{'docid':state['docid'],'sheet_title':'事项列表',
                'records':[{'record_id':record,'values':{'最新进展':progress}}]})
            checked=ledger.query(state,key)
            if len(checked)!=1 or checked[0].get('RECORD_ID')!=record or checked[0].get('最新进展')!=progress:
                return '进展写入结果尚未核对，请查询台账。'
            return '进展已更新并读回核对。'
        return '\n'.join(f'{k}：{row[k]}' for k in ledger.fields if row.get(k))

    @staticmethod
    def missing(payload):
        missing=[k for k in REQUIRED if not payload.get(k)]
        duration=payload.get('时长分钟')
        if duration and (type(duration) is not int or not 0<duration<=480):
            missing.append('时长分钟（1–480的整数）')
        week=payload.get('周一日期')
        if week:
            try:
                if date.fromisoformat(week).weekday()!=0:
                    raise ValueError()
            except (ValueError,TypeError):
                missing.append('周一日期（YYYY-MM-DD，必须是周一）')
        return missing

    def preview(self,payload):
        lines='\n'.join(f'{k}：{payload[k]}' for k in MEETING_FIELDS if k in payload)
        missing=self.missing(payload)
        return lines+'\n'+('请发送“补充会议”并补充：'+'、'.join(missing) if missing else '请回复“确认提报”登记到当周台账。')
