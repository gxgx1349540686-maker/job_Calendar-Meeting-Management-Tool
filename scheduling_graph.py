from runtime_settings import topic
"""Persisted scheduling workflow. Only the designated approver receives CLI notices."""
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from typing import TypedDict

from ledger import LedgerError

from organization import settings
ADMIN = settings().get('admin_user_id', '')
RULE_COMMAND = re.compile(r'排期规则\s+(\d{4}-\d{2}-\d{2})\s+(.+)',re.S)
COMMAND = re.compile(r'(生成排期|查看排期|确认排期)\s+(\d{4}-\d{2}-\d{2})(?:\s+([0-9a-f]{12}))?')


class State(TypedDict, total=False):
    week: str
    meetings: list
    blocks: list
    issues: list
    rows: list
    revision: str
    answer: str
    rules: dict
    conflicts: list
    alternatives: list
    unplaced: list
    planning_notes: list


def minute(value):
    if not isinstance(value, str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',value):
        raise ValueError('时间需要使用 HH:MM')
    hour, minute_value = map(int,value.split(':'))
    return hour * 60 + minute_value


def clock(value):
    return '%02d:%02d' % divmod(value,60)


class Scheduling:
    def __init__(self, root, cli):
        self.path = Path(root)/'workflow.db'
        self.cli = cli

    def run(self, action, week, revision=None, *, notify=True):
        try:
            if date.fromisoformat(week).weekday()!=0:
                raise ValueError()
        except ValueError:
            return '目标周请填写有效的周一日期。'
        with closing(sqlite3.connect(self.path,timeout=10,check_same_thread=False)) as db:
            with db:
                db.execute('CREATE TABLE IF NOT EXISTS schedule_runs(week TEXT, revision TEXT, payload TEXT, status TEXT, notice TEXT, PRIMARY KEY(week,revision))')
            if action!='生成排期':
                return self.review(db, action, week, revision)
            from langgraph.graph import StateGraph, START, END
            graph=StateGraph(State)
            graph.add_node('load_week',lambda state:self.load(db,state))
            graph.add_node('plan',self.plan)
            graph.add_node('persist',lambda state:self.persist(db,state))
            graph.add_node('ask_admin',lambda state:self.ask(db,state))
            graph.add_edge(START,'load_week')
            graph.add_edge('load_week','plan')
            graph.add_edge('plan','persist')
            graph.add_conditional_edges('persist',lambda state:'ask_admin' if state['issues'] and notify else END,
                                        {'ask_admin':'ask_admin',END:END})
            graph.add_edge('ask_admin',END)
            return graph.compile().invoke({'week':week})['answer']

    def reschedule(self, text):
        change = re.fullmatch(
            r'(?P<title>.+?)(?:调整到|调整至|改到|改至|移到|调到)\s*'
            r'(?P<day>\d{4}-\d{2}-\d{2}|\d{1,2}月\d{1,2}[日号])'
            r'(?:[\s，,]*(?P<time>\d{1,2}:\d{2}))?'
            r'(?P<parallel>[\s，,]*(?:与|和)\s*BU\s*(?:会议)?(?:同时开展|同时进行|并行))?[。！!]?',
            text.strip(), flags=re.IGNORECASE)
        if not change:
            return '请告诉我已有会议名称和新的日期、时间，例如「收缴会改到11月17日 13:40」。'
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            latest = db.execute('SELECT week,payload,status FROM schedule_runs ORDER BY week DESC,rowid DESC LIMIT 1').fetchone()
            if not latest:
                return '没有可调整的周排期草案。'
            week, raw, status = latest
            if status not in {'待补充', '待确认'}:
                return '当前排期已确认，需走正式日程变更审批。'
            state = json.loads(raw)
            title = change['title'].strip().removeprefix('请把').removeprefix('把')
            if title in {topic('collection'), '收缴专项会'}:
                title = '城市收缴专项会'
            matches = [row for row in state['rows'] if title in row['title']]
            if len(matches) != 1:
                return '请提供要调整的唯一会议名称。'
            row = matches[0]
            try:
                target = change['day']
                if '月' in target:
                    month, day = map(int, re.findall(r'\d+', target))
                    target = date.fromisoformat(week).replace(month=month, day=day).isoformat()
                target_date = date.fromisoformat(target)
                offset = (target_date - date.fromisoformat(week)).days
                start = minute(change['time'] or row['start'])
                end = start + minute(row['end']) - minute(row['start'])
                if not 0 <= offset < 7 or end >= 1440:
                    raise ValueError()
            except ValueError:
                return f'请提供 {week} 当周的有效日期和时间。'
            inputs = self.load(db, {'week': week})
            local_conflicts = [other['title'] for other in state['rows']
                               if other['id'] != row['id'] and other['date'] == target
                               and start < minute(other['end']) and minute(other['start']) < end]
            if local_conflicts:
                return '该时段与示例城市会议重叠：' + '、'.join(local_conflicts) + '。请提供其他时段。'
            bu_conflicts = [label for day, label, begin, finish in inputs['blocks']
                            if day == target and start < minute(finish) and minute(begin) < end]
            if bu_conflicts and not change['parallel']:
                return '该时段与 BU 会议重叠：' + '、'.join(bu_conflicts) + '。如已确认并行，请在改期指令末尾加「与BU会议并行」。'
            meeting = db.execute('SELECT payload FROM meetings WHERE id=? AND week=?',(row['id'],week)).fetchone()
            if not meeting:
                return '没找到对应的会议登记，请联系管理员核对来源。'
            payload = json.loads(meeting[0])
            payload['固定时间'] = f'{target} {clock(start)}'
            payload['允许与BU并行'] = bool(change['parallel'])
            db.execute('UPDATE meetings SET payload=? WHERE id=?',
                       (json.dumps(payload,ensure_ascii=False),row['id']))
            row.update(date=target,start=clock(start),end=clock(end))
            state.update({key:value for key,value in self.load(db,{'week':week}).items() if key!='issues'})
            issues = [issue for issue in state['issues'] if '改期为草案' not in issue and not issue.startswith('BU 并行：')]
            if row['room']=='待定':
                issues.append(row['title']+'地点待确认')
            if bu_conflicts:
                issues.append('BU 并行：'+ '、'.join(bu_conflicts)+'，请核对共同必选参会人的安排')
            state['issues'] = list(dict.fromkeys(issues))
            result = self.persist(db,state)
        return '已更新会议登记和排期草案。\n'+result['answer']

    def set_rules(self,week,raw):
        try:
            if date.fromisoformat(week).weekday()!=0:raise ValueError()
            rules=json.loads(raw)
            if not isinstance(rules,dict) or set(rules)-{'上午结束','BU已核对','BU不占用'}:
                raise ValueError()
            if '上午结束' in rules and not 580<minute(rules['上午结束'])<=780:
                raise ValueError()
            if 'BU已核对' in rules and type(rules['BU已核对']) is not bool:
                raise ValueError()
            exemptions=rules.get('BU不占用',[])
            if not isinstance(exemptions,list) or any(not isinstance(x,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2} .+',x) for x in exemptions):
                raise ValueError()
        except (ValueError,TypeError):
            return '格式：排期规则 周一日期 JSON。字段支持上午结束、BU已核对、BU不占用（日期和会议名列表）。'
        with closing(sqlite3.connect(self.path,timeout=10)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS schedule_week_rules(week TEXT PRIMARY KEY,payload TEXT NOT NULL)')
            db.execute('INSERT OR REPLACE INTO schedule_week_rules VALUES(?,?)',(week,json.dumps(rules,ensure_ascii=False)))
        return '本周排期规则已保存，请重新生成排期。'

    def load(self, db, state):
        from bu_latest_policy import adopt
        from types import SimpleNamespace
        adopt(SimpleNamespace(db=db),state['week'])
        week=state['week']
        meetings=[(key,json.loads(raw)) for key,raw in db.execute(
            'SELECT id,payload FROM meetings WHERE week=? ORDER BY id',(week,))]
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='meeting_agenda_links'").fetchone():
            for key,payload in meetings:
                topics=[]
                for raw, in db.execute('SELECT s.fields FROM meeting_agenda_links l JOIN meeting_submissions s ON s.id=l.submission WHERE l.meeting=? ORDER BY s.id',(key,)):
                    data=json.loads(raw);topics.append(data.get('业务决策会议事项提报',''))
                if topics:payload['议题']=topics
        from business_identity import defaults
        owned=[]
        for key,payload in meetings:
            source=db.execute('SELECT owner FROM meetings WHERE id=?',(key,)).fetchone()
            owned.append((key,defaults(payload,payload.get('提报人ID') or (source[0] if source else ''))))
        meetings=owned
        from meeting_fields import normalize
        meetings=[(key,normalize(payload,week)) for key,payload in meetings]
        bu_exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bu_schedule_import'").fetchone()
        blocks=list(db.execute(
            'SELECT meeting_date,title,starts,ends FROM bu_schedule_import WHERE week_start=? ORDER BY meeting_date,starts,title',(week,))) if bu_exists else []
        rules_exist=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schedule_week_rules'").fetchone()
        rule_row=db.execute('SELECT payload FROM schedule_week_rules WHERE week=?',(week,)).fetchone() if rules_exist else None
        rules=json.loads(rule_row[0]) if rule_row else {}
        if rules.get('忽略BU'):blocks=[]
        exceptions=set(rules.get('BU不占用',[]))
        unknown_exceptions=exceptions-{f'{day} {title}' for day,title,_,_ in blocks}
        blocks=[b for b in blocks if f'{b[0]} {b[1]}' not in exceptions]
        issues=['未找到对应 BU 会：'+item for item in sorted(unknown_exceptions)]
        if not rules.get('BU已核对'):
            issues.append('BU 排期完整性尚未确认。请核对待定安排与领导参会要求。')
        if not meetings:issues.append('当周没有已登记的会议。请先提报并确认登记。')
        if not blocks and not exceptions and not rules.get('BU已核对'):issues.append('当周 BU 排期未入库。')
        for day,title,start,end in blocks:
            try:
                if minute(start)>=minute(end):raise ValueError()
            except ValueError:issues.append(f'{day} BU「{title}」缺少有效时段，请核实。')
        return {'meetings':meetings,'blocks':blocks,'issues':issues,'rules':rules}

    def plan(self,state):
        from planning_engine import plan
        return plan(state)

    @staticmethod
    def summary(state,status):
        lines=[f"{state['week']} 当周排期｜{status}｜版本 {state['revision']}"]
        entries = [(r['date'], r['start'], r['end'], r['title'], f" · {r['room']}（拟用）")
                   for r in state['rows']]
        entries.extend((day, start, end, title, ' · BU')
                       for day, title, start, end in state.get('blocks', []))
        lines.extend(f'{day} {start}—{end} {title}{label}'
                     for day, start, end, title, label in sorted(entries))
        lines.extend('待核对：'+issue for issue in state['issues'])
        return '\n'.join(lines)

    def persist(self,db,state):
        payload={k:state[k] for k in ('week','meetings','blocks','rows','issues','rules')}
        payload.update({k:state.get(k,[]) for k in ('conflicts','alternatives','unplaced','planning_notes')})
        raw=json.dumps(payload,ensure_ascii=False,sort_keys=True)
        latest=db.execute('SELECT revision,payload FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(state['week'],)).fetchone()
        if latest and latest[1]==raw:
            revision=latest[0]
        else:
            revision=hashlib.sha256(raw.encode()).hexdigest()[:12]
            # Reverting A -> B -> A is a new current generation. An old A
            # approval must not become authorization for this new generation.
            counter=0
            while db.execute('SELECT 1 FROM schedule_runs WHERE week=? AND revision=?',(state['week'],revision)).fetchone():
                counter+=1
                revision=hashlib.sha256((raw+'after:'+str(latest[0] if latest else '')+':'+str(counter)).encode()).hexdigest()[:12]
        state={**state,'revision':revision}
        status='待补充' if state['issues'] else '待确认'
        with db:
            db.execute('INSERT OR IGNORE INTO schedule_runs VALUES(?,?,?,?,?)',(state['week'],revision,raw,status,'未发送'))
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_dirty'").fetchone():
            with db:db.execute('DELETE FROM schedule_dirty WHERE week=?',(state['week'],))
        status=db.execute('SELECT status FROM schedule_runs WHERE week=? AND revision=?',(state['week'],revision)).fetchone()[0]
        answer=self.summary(state,status)
        if status=='待确认':
            answer+=f"\n核对后发送：确认排期 {state['week']} {revision}"
        return {'revision':revision,'answer':answer}

    def ask(self,db,state):
        key=(state['week'],state['revision'])
        with db:
            claimed=db.execute("UPDATE schedule_runs SET notice='发送结果待核对' WHERE week=? AND revision=? AND notice='未发送'",key).rowcount
        if claimed:
            try:
                result=self.cli(['message','aibot','send','--json',json.dumps({
                    'chat_id':ADMIN,'msg_type':'markdown','markdown':{'content':state['answer']+
                    '\n请先补齐来源会议或 BU 时段，再重新生成排期。'}},ensure_ascii=False)])
                if result.get('success') is True:
                    with db:
                        db.execute("UPDATE schedule_runs SET notice='已发送' WHERE week=? AND revision=?",key)
            except (LedgerError,RuntimeError,ValueError,OSError):
                pass
        notice=db.execute('SELECT notice FROM schedule_runs WHERE week=? AND revision=?',key).fetchone()[0]
        return {'answer':state['answer']+'\n管理员私聊通知：'+notice}

    def review(self,db,action,week,revision):
        record=db.execute('SELECT revision,payload,status FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
        if not record:
            has_archive=db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_proposals'").fetchone()
            archive=db.execute('SELECT payload FROM schedule_proposals WHERE week=?',(week,)).fetchone() if has_archive else None
            if action=='查看排期' and archive:
                historical=json.loads(archive[0])
                lines=[week+' 当周排期｜人工归档']
                for title,item in historical.items():
                    if isinstance(item,dict) and item.get('date'):
                        lines.append(f"{item['date']} {item.get('start') or '待定'}—{item.get('end') or '待定'} {title} · {item.get('room') or '待定'}")
                return '\n'.join(lines)
            return '该周暂无 Agent 排期。请先发送“生成排期 '+week+'”。'
        current,raw,status=record
        state={**json.loads(raw),'revision':current}
        if action=='确认排期':
            if revision!=current or status!='待确认':
                return '只能确认最新且没有待核对项的排期版本。'
            inputs=self.load(db,{'week':week})
            if (json.dumps(inputs['meetings'],sort_keys=True)!=json.dumps(state['meetings'],sort_keys=True)
                or json.dumps(inputs['blocks'])!=json.dumps(state['blocks'])
                or inputs['rules']!=state.get('rules',{})):
                return '排期来源已变更，请重新生成后确认。'
            with db:
                db.execute("UPDATE schedule_runs SET status='已确认' WHERE week=? AND revision=?",(week,current))
            status='已确认'
        return self.summary(state,status)
