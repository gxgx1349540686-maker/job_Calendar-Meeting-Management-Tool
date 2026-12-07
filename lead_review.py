from runtime_settings import topic
import json
import re
import sqlite3
from contextlib import closing
from types import SimpleNamespace
import textwrap
from pathlib import Path
from tempfile import TemporaryDirectory

from scheduling_graph import ADMIN

START = '发送本周部门领导核对图'
CHANGE = re.compile(r'调整到|调整至|改到|改至|移到|调到')

def layout_days(state):
    from datetime import date,timedelta
    monday=date.fromisoformat(state['week'])
    dates=[r['date'] for r in state.get('rows',[])]+[b[0] for b in state.get('blocks',[])]
    offsets=[(date.fromisoformat(d)-monday).days for d in dates]
    if any(x<0 or x>6 for x in offsets):raise ValueError('会议日期不属于当前目标周，未生成遗漏日期的图片')
    count=max(5,max(offsets,default=4)+1)
    return [(monday+timedelta(days=i)).isoformat() for i in range(count)]


def render(state, revision, path, *, for_group=False):
    from PIL import Image, ImageDraw, ImageFont
    from datetime import date, timedelta
    days=layout_days(state);column=620;width=100+len(days)*column
    meetings = dict(state['meetings'])
    sections = {}
    monday = date.fromisoformat(state['week'])
    for day, title, start, end in state['blocks']:
        sections.setdefault(day, []).append((start, end, ['【BU】'+title, f'{start}—{end}'], '#be0000'))
    for row in state['rows']:
        meeting = meetings[row['id']]
        place = ('参会方式：线上' if row.get('room')=='线上参会'
                 else f'地点：{row.get("room") or "待确认"}')
        details = [row['title'], f'负责人：{meeting.get("负责人") or "待确认"}',
                   *textwrap.wrap(('线上必选参会：' if meeting.get('参会形式')=='线上必选' else '必选参会：')+str(row.get('attendees') or '待确认'), 18),
                   *([f'时间：{row["start"]}—{row["end"]}',place] if state.get('展示设置',{}).get('时间地点分行') else [f'时间：{row["start"]}—{row["end"]} · {place}'])]
        if not for_group and meeting.get('状态')=='待核对':details.append('状态：待核对')
        if meeting.get('召集人'):details.extend(textwrap.wrap('召集人：'+str(meeting['召集人']),18))
        if meeting.get('线上参会人'):details.extend(textwrap.wrap('线上参会：'+str(meeting['线上参会人']),18))
        if state.get('展示设置',{}).get('显示提报人',state.get('显示提报人',False)) and (meeting.get('提报人') or meeting.get('提报人ID')):
            details.extend(textwrap.wrap('提报人：'+str(meeting.get('提报人') or meeting.get('提报人ID')),18))
        if meeting.get('本次授权') and row['id'] not in state.get('展示设置',{}).get('隐藏例外会议',[]):
            details.extend(textwrap.wrap('本次例外：'+str(meeting['本次授权']),18))
        if meeting.get('参会安排') and state.get('展示设置',{}).get('显示参会安排',False):
            details.extend(textwrap.wrap('参会安排：'+str(meeting['参会安排']),18))
        agenda=meeting.get('议题',[])
        if isinstance(agenda,str):agenda=[agenda]
        topics=[str(topic) for topic in agenda if topic]
        if '业务决策' in row['title'] and len(topics)>1:
            details.extend(textwrap.wrap('事项：'+'；'.join(f'{i}、{topic}' for i,topic in enumerate(topics,1)),18,break_on_hyphens=False))
        else:
            for topic in topics:details.extend(textwrap.wrap('议题：'+topic,18))
        sections.setdefault(row['date'], []).append((row['start'], row['end'], details, '#11151b'))
    morning, afternoon = 550, 600
    for items in sections.values():
        for before_noon in (True,False):
            height=sum(52*len(lines)+46 for start,_,lines,_ in items if (start<'12:00')==before_noon)+50
            if before_noon:
                morning=max(morning,height)
            else:
                afternoon=max(afternoon,height)
    split=170+morning
    bottom=split+afternoon
    issues=[line for issue in state['issues'] for line in textwrap.wrap(issue,82)] if not for_group else []
    if not for_group:
        issues+=['尚未排入具体时段（已完成授权范围内搜索）：'] if state.get('unplaced') else []
        for item in state.get('unplaced',[]):issues.extend(textwrap.wrap(item['title']+'｜负责人：'+str(item.get('owner') or '待确认')+'｜'+item['reason'],82))
    image=Image.new('RGB',(width,bottom+(34 if for_group else 110+44*len(issues))),'#b1c2dc')
    draw=ImageDraw.Draw(image)
    def put(x,y,text,size=34,color='#11151b'):
        font=ImageFont.truetype('C:/Windows/Fonts/msyh.ttc',size)
        draw.text((x,y),text,fill=color,font=font,anchor='mm')
    draw.rectangle((0,0,width,169),fill='#be0000')
    end=date.fromisoformat(days[-1])
    put(900,45,(f'BU会议排期｜{monday.year}' if state.get('地图类型')=='BU' else f'示例城市示例业务{monday.year}年会议日程地图'),45,'white')
    put(width-580,45,f'{monday.month}月{monday.day}日—{end.month}月{end.day}日',38,'white')
    put(50,130,'时间',33,'white')
    put(50,(170+split)//2,'上午',32)
    put(50,(split+bottom)//2,'下午',32)
    for i,day in enumerate(days):
        left=100+i*column
        center=left+column//2
        draw.line((left,90,left,bottom),fill='#54647a',width=2)
        put(center,130,'周'+'一二三四五六日'[i],38,'white')
        for low,high in ((170,split),(split,bottom)):
            items=sorted(item for item in sections.get(day,[]) if (item[0]<'12:00')==(low==170))
            height=sum(52*len(item[2])+46 for item in items)
            y=low+(high-low-height)//2
            for index,(_,_,lines,color) in enumerate(items):
                if index:
                    draw.line((left+20,y,left+column-20,y),fill='#54647a',width=2)
                y+=24
                for line in lines:
                    put(center,y,line,30 if color=='#11151b' else 35,color)
                    y+=52
                y+=22
    for y in (90,170,split,bottom):
        draw.line((0,y,width,y),fill='#54647a',width=2)
    if not for_group:
        put(width//2,bottom+45,'会议排布核对稿 · '+revision,34)
    for i,issue in enumerate(issues):
        put(width//2,bottom+93+44*i,issue,28)
    image.save(path,optimize=True)


def initialize(db):
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS schedule_lead_review(
            week TEXT PRIMARY KEY, userid TEXT NOT NULL, revision TEXT NOT NULL, status TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS schedule_lead_feedback(
            message_id TEXT PRIMARY KEY, week TEXT NOT NULL, revision TEXT NOT NULL,
            userid TEXT NOT NULL, feedback TEXT NOT NULL,
            received_at TEXT DEFAULT CURRENT_TIMESTAMP)""")


def review_text(state, revision):
    from datetime import date, timedelta
    monday = date.fromisoformat(state['week'])
    friday = monday + timedelta(days=4)
    lines = [f'管理员，您好！以下是 {monday.month} 月 {monday.day} 日至 '
             f'{friday.month} 月 {friday.day} 日的示例城市会议安排，请您核对。']
    events = [(r['date'],r['start'],r['end'],r['title']+
               ('（线上参会）' if r.get('room')=='线上参会' else '')) for r in state['rows']]
    current = None
    for day,start,end,title in sorted(events):
        if day != current:
            dt = date.fromisoformat(day)
            lines.append(f'\n{dt.month} 月 {dt.day} 日（周{"一二三四五六日"[dt.weekday()]}）')
            current = day
        lines.append(f'- {start}–{end} {title}')
    lines.append('\n请您核对以上安排是否正确、是否需要修改。如需调整，请直接回复修改意见，我会调整后重新发送日程图和文字。若安排无误，请回复「本版核对通过」。谢谢！')
    lines.append(f'核对稿版本 {revision}')
    return '\n'.join(lines)


def send_latest(workflow):
    db=workflow.db
    row=db.execute('SELECT week,revision,payload FROM schedule_runs ORDER BY week DESC,rowid DESC LIMIT 1').fetchone()
    if not row:
        return '暂无可以送核对的排期草案。'
    week,revision,raw=row
    with db:
        db.execute("""INSERT OR REPLACE INTO schedule_lead_review VALUES(?,?,?,'待发图')""",(week,ADMIN,revision))
    with TemporaryDirectory() as folder:
        path=Path(folder)/f'会议日程地图-{week}.png'
        render(json.loads(raw),revision,path)
        cli=workflow.ledgers['运营'].cli
        result=cli(['media','upload','--type','image','--file-path',str(path)])
        media=result.get('media_id') or (result.get('data') or {}).get('media_id')
        if not media:
            return '图片已生成，企微上传没有返回可发送的图片编号。'
        result=cli(['message','aibot','send','--json',json.dumps({
            'chat_id':ADMIN,'msg_type':'image','image':{'media_id':media}})])
        if result.get('success') is not True:
            return '企微未确认图片发送。'
    with db:
        db.execute("UPDATE schedule_lead_review SET status='待核对' WHERE week=? AND revision=?",(week,revision))
    return review_text(json.loads(raw), revision)


def handle_in_worker(workflow, uid, mid, content):
    with closing(sqlite3.connect(workflow.scheduling.path, timeout=10)) as db:
        return handle(SimpleNamespace(db=db, scheduling=workflow.scheduling, ledgers=workflow.ledgers),
                      uid, mid, content)


def update_online(workflow, week, revision):
    db=workflow.db
    with db:
        db.execute('BEGIN IMMEDIATE')
        raw=db.execute("""SELECT payload FROM schedule_runs WHERE week=? AND revision=?
            AND status IN ('待补充','待确认')""",(week,revision)).fetchone()
        if not raw:
            return None
        state=json.loads(raw[0])
        rows=[row for row in state['rows'] if '收缴专项会' in row['title']]
        if len(rows)!=1:
            return None
        row=rows[0]
        stored=db.execute('SELECT payload FROM meetings WHERE id=? AND week=?',(row['id'],week)).fetchone()
        if not stored:
            return None
        meeting=json.loads(stored[0])
        meeting.update({'参会形式':'线上必选','拟用地点':'线上参会'})
        db.execute('UPDATE meetings SET payload=? WHERE id=?',
                   (json.dumps(meeting,ensure_ascii=False),row['id']))
        row['room']='线上参会'
        state['meetings']=workflow.scheduling.load(db,{'week':week})['meetings']
        state['issues']=[issue for issue in state['issues']
                         if issue!=row['title']+'地点待确认']
        return workflow.scheduling.persist(db,state)['revision']


def handle(workflow, uid, mid, content):
    if uid!=ADMIN:
        return None
    if content==START:
        return send_latest(workflow)
    db=workflow.db
    review=db.execute("""SELECT week,revision FROM schedule_lead_review
        WHERE userid=? AND status IN ('待发图','待核对') ORDER BY week DESC LIMIT 1""",(uid,)).fetchone()
    if not review:
        return None
    week,revision=review
    latest=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
    if not latest or latest[0]!=revision:
        return f'草案版本已变化，请回复「{START}」获取新版。'
    with db:
        written=db.execute('INSERT OR IGNORE INTO schedule_lead_feedback(message_id,week,revision,userid,feedback) VALUES(?,?,?,?,?)',
                           (mid,week,revision,uid,content)).rowcount
    if not written:
        return '这条核对意见已收到。'
    if content=='本版核对通过':
        with db:
            db.execute("UPDATE schedule_lead_review SET status='部门领导核对通过' WHERE week=? AND revision=?",(week,revision))
        return f'已记录 {revision} 通过本轮部门领导核对。'
    if (topic('collection') in content or '收缴专项会' in content) and '改为线上必选' in content and re.search(r'地点改为[：:]?\s*线上参会',content):
        updated=update_online(workflow,week,revision)
        if updated:
            return '收缴会已更新为线上必选参会，地点为线上参会。\n'+send_latest(workflow)
        return '无法唯一定位待核对的收缴会，请明确会议名称。'
    if CHANGE.search(content):
        result=workflow.scheduling.reschedule(content)
        if result.startswith('已更新'):
            return result.splitlines()[0]+'\n'+send_latest(workflow)
        return result
    return f'已把这条意见记到核对稿 {revision}。请补充要修改的会议和具体内容。改期可直接说「收缴会改到11月17日 13:40」。'
