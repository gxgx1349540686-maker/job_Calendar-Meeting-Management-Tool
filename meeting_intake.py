"""Receive member submissions using the published form."""
import json
import re
from business_identity import defaults
from datetime import date, timedelta

MEETING = ('会议名称', '负责人', '提报人', '必选参会人', '预期开会时间', '预计时长', '会议地点', '组织人', '备注')
MEETING_REQUIRED = ('会议名称','必选参会人','预期开会时间')
DECISION = ('业务决策会议事项提报', '需新增参会人')
LABEL = re.compile(r'(?m)^\s*(' + '|'.join(MEETING + DECISION) + r')[ \t]*[:：][ \t]*')
EMPTY = re.compile(r'(?i)x+(?:_x+)*|2026_xx_xx|xx 分钟')


ADMIN_COMMAND = re.compile(r'(查看会议提报名单|设置会议提报名单|查看待管理员核对|核对会议提报)(?:\s+(.+))?')


def initialize(db):
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS meeting_submissions (
            id INTEGER PRIMARY KEY, sender TEXT NOT NULL, kind TEXT NOT NULL,
            fields TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
        db.execute("""CREATE TABLE IF NOT EXISTS meeting_submission_receipts (
            message_id TEXT PRIMARY KEY, reply TEXT NOT NULL)""")
        db.execute("CREATE TABLE IF NOT EXISTS meeting_reporters (userid TEXT PRIMARY KEY)")
        db.execute("""CREATE TABLE IF NOT EXISTS meeting_reporter_reviews (
            reference TEXT PRIMARY KEY, reviewer TEXT NOT NULL,
            reviewed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        db.execute("""CREATE TABLE IF NOT EXISTS meeting_submission_senders (
            message_id TEXT PRIMARY KEY, userid TEXT NOT NULL,
            received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        db.execute("""UPDATE meeting_submissions SET status='待管理员核对'
            WHERE kind='会议提报' AND status='待核对'
            AND NOT (COALESCE(json_extract(fields,'$.开展已确认'),0)=1
              AND json_extract(fields,'$.收集主题') IN ('业务决策会','收缴会','人事会','中台运营会'))
            AND sender NOT IN (SELECT userid FROM meeting_reporters)
            AND CAST(id AS TEXT) NOT IN (SELECT reference FROM meeting_reporter_reviews)""")


def manage(db, reviewer, action, argument):
    if action == '设置会议提报名单' and argument:
        ids = argument.split()
        if argument == '清空':
            ids = []
        elif any(not re.fullmatch(r'[A-Za-z0-9_.@-]{1,128}', uid) for uid in ids):
            return '请填写企业微信 userid，多个 ID 用空格分隔。'
        with db:
            db.execute('DELETE FROM meeting_reporters')
            db.executemany('INSERT INTO meeting_reporters VALUES (?)', [(uid,) for uid in sorted(set(ids))])
    if action in {'设置会议提报名单', '查看会议提报名单'}:
        return '会议提报名单：' + ('、'.join(row[0] for row in db.execute('SELECT userid FROM meeting_reporters ORDER BY userid')) or '空')
    if action == '查看待管理员核对':
        rows = db.execute("SELECT id,sender,fields FROM meeting_submissions WHERE status='待管理员核对' ORDER BY id")
        return '\n'.join(f"#{key} | {uid} | {json.loads(raw).get('会议名称','')}" for key,uid,raw in rows) or '没有待管理员核对的会议。'
    reference = (argument or '').removeprefix('#')
    with db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute("""SELECT sender,fields,status FROM meeting_submissions
            WHERE id=? AND kind='会议提报'""",(reference,)).fetchone()
        if not row or row[2] not in {'待核对','待管理员核对','已核对','迟报待最高管理员核对'}:
            return '找不到完整且待核对的会议提报。'
        sender,raw,status = row
        if status == '已核对':
            return f'会议提报 #{reference} 已核对登记。'
        fields = json.loads(raw)
        if fields.get('名称已核对') is False:return '该提报的会议名称尚未核对，不能按已确认会议纳入排期。'
        from meeting_fields import default_duration,normalize
        from datetime import datetime,timezone
        from meeting_policy import target_week
        current=datetime.now(timezone(timedelta(hours=8)))
        normalized=normalize(fields,fields.get('目标周') or target_week(fields,current))
        fields['预计时长']=str(normalized['时长分钟'])+'分钟'
        fields['预期开会时间']=normalized.get('固定时间') or fields['预期开会时间']
        when = fields['预期开会时间']
        day_match = re.search(r'(\d{4})[-_/年](\d{1,2})[-_/月](\d{1,2})',when)
        clock_match = re.search(r'(\d{1,2})[:：](\d{2})',when)
        duration = re.fullmatch(r'\s*(\d+)\s*分钟\s*',fields['预计时长'])
        try:
            day = date(*map(int,day_match.groups()))
            hour,minute = map(int,clock_match.groups())
            length=int(duration[1])
            if '下午' in when and hour < 12:
                hour += 12
            if hour > 23 or minute > 59 or not 1 <= length <= 480:
                raise ValueError()
        except (AttributeError,TypeError,ValueError):
            return '会议信息还未写入排期。请补充明确的日期、24 小时制开始时刻和分钟数。'
        week=(day-timedelta(days=day.weekday())).isoformat()
        payload={'名称':fields['会议名称'],'负责人':fields.get('组织人') or fields.get('负责人',''),
                 '必须参会人':fields['必选参会人'],'时长分钟':length,'拟用地点':fields.get('会议地点') or '待确认',
                 '固定时间':f'{day} {hour:02d}:{minute:02d}','原提报时间':when,
                 '备注':fields.get('备注',''),'来源收件':int(reference),'状态':'已审批，待排会'}
        if fields.get('议题'):
            payload['议题']=fields['议题'];payload['议题来源']=fields.get('议题来源',[])
        db.execute('INSERT INTO meetings(id,week,owner,payload) VALUES(?,?,?,?)',
                   (f'submission-{reference}',week,sender,json.dumps(payload,ensure_ascii=False)))
        if fields.get('议题来源'):
            db.execute('CREATE TABLE IF NOT EXISTS meeting_agenda_links(meeting TEXT,submission INTEGER,PRIMARY KEY(meeting,submission))')
            for agenda in fields['议题来源']:db.execute('INSERT OR IGNORE INTO meeting_agenda_links VALUES(?,?)',(f'submission-{reference}',agenda['来源提报']))
        db.execute("UPDATE meeting_submissions SET status='已核对' WHERE id=?",(reference,))
        db.execute('INSERT OR REPLACE INTO meeting_reporter_reviews(reference,reviewer) VALUES(?,?)',(reference,reviewer))
    return f'会议提报 #{reference} 已核对并登记到 {week} 当周排期输入。'


def receive(db, uid, message_id, text):
    matches = list(LABEL.finditer(text))
    if not matches or text[:matches[0].start()].strip():
        return None
    fields = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        value = text[match.end():end].splitlines()
        fields[match[1]] = value[0].strip() if value else ''
    initialize(db)
    with db:
        seen = db.execute('SELECT reply FROM meeting_submission_receipts WHERE message_id=?', (message_id,)).fetchone()
        if seen:
            return seen[0]
        replies = []
        for kind, required in [('会议提报', MEETING_REQUIRED), ('业务决策会议事项提报', ('业务决策会议事项提报',))]:
            if not fields.keys() & set(required):
                continue
            from meeting_access import allowed
            if not allowed(db,uid,'agenda' if kind=='业务决策会议事项提报' else 'meeting'):
                replies.append('当前账号尚未开通该类提报权限，请联系管理员；未登记或修改。');continue
            draft = db.execute(
                "SELECT id,fields FROM meeting_submissions WHERE sender=? AND kind=? AND status='待补充' ORDER BY id DESC LIMIT 1",
                (uid, kind),
            ).fetchone()
            data = json.loads(draft[1]) if draft else {}
            data.update({key: fields[key] for key in (MEETING if kind=='会议提报' else DECISION) if key in fields})
            if kind=='会议提报':
                data=defaults(data,uid)
            missing = [key for key in required if not data.get(key) or EMPTY.fullmatch(data[key])]
            status = '待补充' if missing else '待核对'
            if not missing and kind == '会议提报' and not db.execute(
                'SELECT 1 FROM meeting_reporters WHERE userid=?', (uid,)
            ).fetchone():
                status = '待管理员核对'
            if kind=='会议提报':
                from meeting_policy import classify,TZ
                from datetime import datetime
                week,admission=classify(db,data,datetime.now(TZ),'延迟核对' in text)
                data['目标周']=week;data['接收规则']=admission
                from scheduling_graph import ADMIN
                if uid==ADMIN:admission='管理员提报';data['接收规则']=admission
                if not missing and admission=='迟报待最高管理员核对':status=admission
            if kind=='业务决策会议事项提报':
                from meeting_policy import target_week,TZ
                from datetime import datetime
                data['目标周']=target_week({},datetime.now(TZ))
                data.setdefault('需新增参会人','默认参会人')
                from meeting_policy import classify
                from scheduling_graph import ADMIN
                _,admission=classify(db,{},datetime.now(TZ))
                if uid!=ADMIN and admission=='迟报待最高管理员核对':status=admission
                data['接收规则']='管理员提报' if uid==ADMIN else admission
            payload = json.dumps(data, ensure_ascii=False)
            if draft:
                key = draft[0]
                db.execute('UPDATE meeting_submissions SET fields=?, status=? WHERE id=?', (payload, status, key))
            else:
                key = db.execute(
                    'INSERT INTO meeting_submissions(sender,kind,fields,status) VALUES (?,?,?,?)',
                    (uid, kind, payload, status),
                ).lastrowid
            if missing:
                replies.append(f'{kind} #{key} 已暂存，请按“字段：内容”的格式补充：' + '、'.join(missing))
            else:
                replies.append(f'{kind} #{key} 已收录，{status}。')
        reply = '\n'.join(replies)
        db.execute('INSERT INTO meeting_submission_senders(message_id,userid) VALUES (?,?)', (message_id,uid))
        db.execute('INSERT INTO meeting_submission_receipts VALUES (?,?)', (message_id, reply))
        return reply
