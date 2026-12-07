"""One source-preserving authority path for BU captions and later week corrections."""
import copy,hashlib,json,re
from datetime import date,timedelta
from scheduling_graph import ADMIN

POLICY='''理解管理员对已经保存的BU图片的操作。返回 {"相关":false,"操作":"更正周次|查询|澄清|无关","目标周":"YYYY-MM-DD","材料编号":"","明确授权":false,"说明":""}。
“把这张图按11月30日那周登记”“将图片视为2026-11-30当周”“标题写错了，用本周”“将该图更改为2026年11月30当周”都可以明确指定图片所属周，不要求重新提报会议内容。
更正只按图中星期平移已识别会议，保留名称、时间和来源。单纯说“这是本周BU”而未说明日期错误或要求按指定周使用，不能偷偷改旧日期。
询问、否定、假设不是修改授权；其他会议改期、事项、新增会议与BU图片纠正无关。查询不修改。以最近一张/这张定位最近真实材料，明确第一张/上一张则选择对应真实材料；确有歧义才澄清。不要生成会议列表或要求用户重新上传已有图片。'''

def initialize(db):
    db.execute('CREATE TABLE IF NOT EXISTS bu_week_authority(material TEXT,target_week TEXT,source_week TEXT,revision TEXT,effective TEXT,instruction TEXT,mid TEXT,PRIMARY KEY(material,target_week))')
    db.execute('CREATE TABLE IF NOT EXISTS bu_week_reply_receipts(mid TEXT PRIMARY KEY,reply TEXT)');db.commit()

def target_from_text(text,expected):
    days=[]
    for m in re.finditer(r'(?:(20\d{2})\s*[-/.年]\s*)?(\d{1,2})\s*[-/.月]\s*(\d{1,2})(?:日|号)?',text):
        try:d=date(int(m[1] or expected[:4]),int(m[2]),int(m[3]));days.append((d-timedelta(days=d.weekday())).isoformat())
        except ValueError:continue
    unique=list(dict.fromkeys(days))
    if len(unique)==1:return unique[0]
    if not unique and re.search('本周|这周',text):return expected
    return None

def veto(text):
    return bool(re.search(r'[？?]|如果|假如|要是|是否|能否|能不能|是不是|不要|不更正|不修改|不改|不视为|不登记|不是让|不是要',text))

def explicit(text):
    return bool(re.search(r'视为|更改为|更正|改成|改为|写错|有误|识别错|登记错误|日期.{0,5}错误|(?:按|以).{0,35}(?:登记|录入|为准|使用|处理)',text))

def related(text):return bool(re.search(r'BU|图片|该图|这张|这份|此图|这图|材料|图中文字|标题',text,re.I))

def effective_parsed(db,key,raw,week):
    exists=db.execute("SELECT 1 FROM sqlite_master WHERE name='bu_week_authority'").fetchone()
    row=db.execute('SELECT effective FROM bu_week_authority WHERE material=? AND target_week=?',(key,week)).fetchone() if exists else None
    if row:return json.loads(row[0])
    source=json.loads(raw) if isinstance(raw,str) else copy.deepcopy(raw)
    material=db.execute('SELECT ocr FROM bu_materials WHERE id=?',(key,)).fetchone()
    from bu_image_layout import normalize
    return normalize(source,json.loads(material[0])) if material else source

def weekday(value):
    if type(value) is int and 0<=value<=6:return value
    if isinstance(value,str):
        m=re.search(r'(?:周|星期)([一二三四五六日天])',value)
        if m:return '一二三四五六日'.index(m[1].replace('天','日'))
    return None

def entries(parsed):
    """Canonical rows, conservative placeholders and remaining genuine uncertainties."""
    week=parsed.get('周一日期');monday=date.fromisoformat(week)
    if monday.weekday():raise ValueError('来源周必须为周一')
    rows=[];issues=[v if isinstance(v,str) else json.dumps(v,ensure_ascii=False) for v in parsed.get('待核对',[])]
    for item in parsed.get('会议',[]):
        try:
            day,title,start,end=(item[k] for k in ('日期','名称','开始','结束'))
            if not isinstance(title,str) or not title.strip() or not monday<=date.fromisoformat(day)<monday+timedelta(days=7):raise ValueError()
            if not all(isinstance(v,str) and re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',v) for v in (start,end)) or start>=end:raise ValueError()
            rows.append((day,title.strip(),start,end))
        except (ValueError,KeyError,TypeError):issues.append('有会议日期、名称或时段不完整')
    for item in (parsed.get('待定占用') or []):
        try:
            day=item['日期']
            if not monday<=date.fromisoformat(day)<monday+timedelta(days=7):continue
        except (ValueError,KeyError,TypeError):continue
        start,end={'上午':('00:00','12:00'),'下午':('12:00','23:59')}.get(item.get('范围'),('00:00','23:59'))
        name=str(item.get('名称') or 'BU待定安排')
        if name in ('待定','暂定','BU待定安排'):name='BU待定安排'
        rows.append((day,name+'（暂定保守占用）',start,end))
    remaining=[]
    for issue in issues:
        day_index=weekday(issue);clock=re.search(r'(?<!\d)([01]?\d|2[0-3])[:：]([0-5]\d)',issue)
        if re.search('待定|暂定|占位',issue) and day_index is not None and (clock or re.search('上午|下午|全天',issue)):
            part='全天' if '全天' in issue else ('下午' if '下午' in issue or (clock and int(clock[1])>=12) else '上午')
            start,end={'上午':('00:00','12:00'),'下午':('12:00','23:59'),'全天':('00:00','23:59')}[part]
            day=(monday+timedelta(days=day_index)).isoformat()
            if not any(r[0]==day and r[2]==start and r[3]==end and '暂定保守占用' in r[1] for r in rows):
                rows.append((day,'BU待定安排（暂定保守占用）',start,end))
        else:remaining.append(issue)
    return sorted(set(rows)),list(dict.fromkeys(remaining))

def shift(parsed,target):
    result=copy.deepcopy(parsed);monday=date.fromisoformat(target)
    if monday.weekday():raise ValueError('目标周必须为周一')
    source=result.get('周一日期')
    try:origin=date.fromisoformat(source)
    except (ValueError,TypeError):origin=None
    if origin and origin.weekday():raise ValueError('原图来源周无效')
    for group in ('会议','待定占用'):
        for item in (result.get(group) or []):
            try:
                day=date.fromisoformat(item.get('日期'));index=day.weekday()
            except (TypeError,ValueError):
                index=weekday(item.get('星期'))
                if index is None:raise ValueError('已有图片中某场会议尚缺星期，需补这一项日期')
            if origin and item.get('日期'):
                try:original_day=date.fromisoformat(item['日期'])
                except (ValueError,TypeError):original_day=None
                if original_day and not origin<=original_day<origin+timedelta(days=7):raise ValueError('原图会议跨来源周，需核对具体日期')
            item['日期']=(monday+timedelta(days=index)).isoformat()
    result['原图周一日期']=source;result['周一日期']=target
    # An explicit correction resolves source-week mismatch, not unrelated
    # questions about a meeting's content, date or time.
    unresolved=[]
    for issue in result.get('待核对',[]):
        week_only=isinstance(issue,str) and re.search('原图|来源周|日期标题|周次|所属周',issue) and re.search('不一致|不符|冲突|错误|纠错|更正|核对|确认',issue) and not re.search('跨周|跨来源|某场|时间|时段|参会|地点',issue)
        if not week_only:unresolved.append(issue)
    result['待核对']=unresolved
    return result

def apply(workflow,uid,mid,key,target,instruction):
    if uid!=ADMIN:return 'BU周次更正需要管理员权限。'
    db=workflow.db;initialize(db)
    row=db.execute('SELECT parsed,ocr FROM bu_materials WHERE id=?',(key,)).fetchone()
    if not row:return '未找到对应已保存图片，请明确要更正哪份材料。'
    raw=json.loads(row[0])
    from bu_image_layout import normalize
    corrected=shift(normalize(raw,json.loads(row[1])),target);rows,issues=entries(corrected)
    if not rows:return '该图片已保存，但尚未识别出可用会议。需要补充未能识别的具体时段，未要求重报已识别内容。'
    encoded=json.dumps(corrected,ensure_ascii=False,sort_keys=True)
    previous=db.execute('SELECT revision,effective FROM bu_week_authority WHERE material=? AND target_week=?',(key,target)).fetchone()
    if previous and entries(json.loads(previous[1]))==(rows,issues):return summary(db,target,rows,issues,repeated=True)
    from bu_materials import stage
    relation=stage(db,target,rows,issues)
    from bu_image import save_preview,confirm
    revision=save_preview(db,target,rows,issues)
    db.execute('CREATE TABLE IF NOT EXISTS bu_manual_previews(revision TEXT PRIMARY KEY,instruction TEXT)')
    db.execute('CREATE TABLE IF NOT EXISTS bu_manual_preview_material(revision TEXT PRIMARY KEY,material TEXT)')
    with db:
        db.execute('INSERT OR REPLACE INTO bu_week_authority VALUES(?,?,?,?,?,?,?)',(key,target,raw.get('周一日期'),revision,encoded,instruction,mid))
        db.execute('UPDATE bu_materials SET week=? WHERE id=?',(target,key))
        db.execute('INSERT OR REPLACE INTO bu_manual_previews VALUES(?,?)',(revision,instruction))
        db.execute('INSERT OR REPLACE INTO bu_manual_preview_material VALUES(?,?)',(revision,key))
    if not relation and not issues:confirm(db,target,revision,expected_week=target)
    from schedule_preview_flow import material_state
    material_state(db,target,'可排期' if not relation and not issues else 'BU材料待核对','管理员已明确指定BU图片所属周，原图日期及识别内容保留')
    return summary(db,target,rows,issues)+(('\n'+relation) if relation else '')

def summary(db,week,rows,issues,repeated=False,query=False):
    exists=db.execute("SELECT 1 FROM sqlite_master WHERE name='bu_schedule_import'").fetchone()
    saved=set(db.execute('SELECT meeting_date,title,starts,ends FROM bu_schedule_import WHERE week_start=?',(week,))) if exists else set()
    imported=set(rows)<=saved
    count=sum('暂定保守占用' not in r[1] for r in rows);pending=len(rows)-count
    lines=[('当前已保存的BU安排如下。' if query else ('本次周次更正已处理，未重复登记。' if repeated else '已按管理员明确指示更正这份图片的所属周，原图和原识别日期保留。')),f'{week}当周BU安排：{count}场明确会议'+(f'、{pending}项暂定保守占用。' if pending else '。')]
    lines.extend(f'{day} {start}—{end} {title}' for day,title,start,end in rows)
    lines.extend('待核对：'+issue for issue in issues)
    lines.append('已登记为该周BU排期输入，生成会议地图时会使用；尚未审批、发布或预约。' if imported else '周次更正及修订预览已保存；仅剩上述内容或新旧材料关系需要核对，不需重传已保存图片。')
    return '\n'.join(lines)

async def understand(workflow,text,records,expected):
    materials=[]
    for i,row in enumerate(records):
        parsed=json.loads(row[1])
        materials.append({'接收顺序':len(records)-i,'编号':row[0],'来源周':parsed.get('周一日期'),'会议名称':[m.get('名称') for m in parsed.get('会议',[])],'接收目标周':row[2]})
    return await workflow.extract(POLICY,text,{'当前目标周':expected,'材料':materials},max_tokens=8192,reasoning_effort='low')

async def handle(workflow,uid,mid,text,*,material=None,expected_week=None):
    if uid!=ADMIN:return None
    db=workflow.db;initialize(db)
    prior=db.execute('SELECT reply FROM bu_week_reply_receipts WHERE mid=?',(mid,)).fetchone() if mid else None
    if prior:return prior[0]
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='bu_materials'").fetchone():return None
    records=db.execute('SELECT id,parsed,week FROM bu_materials ORDER BY rowid DESC LIMIT 4').fetchall()
    if not records:return None
    from schedule_preview_flow import active_week,now
    from meeting_policy import target_week
    expected=expected_week or active_week(db) or target_week({},now())
    if not related(text):return None
    target=target_from_text(text,expected)
    if explicit(text) and target and not veto(text):
        selected=material or records[0][0]
        # Multiple explicit dates or a numbered reference goes through semantics.
        if not re.search('第一张|上一张|前一张|第二张|第[一二三四]份',text):meaning={'相关':True,'操作':'更正周次','目标周':target,'材料编号':selected,'明确授权':True}
        else:meaning=await understand(workflow,text,records,expected)
    elif re.search('更正|改|视为|标题|日期|哪周|哪一周|查询|查看|看看|安排|日程',text):
        meaning=await understand(workflow,text,records,expected)
    else:return None
    if meaning.get('相关') is not True:return None
    operation=meaning.get('操作');selected=material or meaning.get('材料编号') or records[0][0]
    if selected not in {r[0] for r in records}:return '未能唯一定位已保存的BU图片，请说明最近一张还是前一张。'
    if operation=='更正周次' and meaning.get('明确授权') is True:
        if veto(text):return '这条消息包含询问、否定或未决条件，未更正周次；原图片和已识别会议内容保留。'
        week=target or meaning.get('目标周')
        try:
            monday=date.fromisoformat(week)
            if monday.weekday():raise ValueError()
        except (ValueError,TypeError):return '请补充该图所属目标周；已有会议内容保留，不需要重新提报。'
        answer=apply(workflow,uid,mid,selected,week,text)
    elif operation=='查询':
        week=target or meaning.get('目标周') or expected
        row=next(r for r in records if r[0]==selected);p=effective_parsed(db,selected,row[1],week)
        if p.get('周一日期')!=week:return '该目标周尚无已确认BU安排；最近图片的原始周次是'+str(p.get('周一日期'))+'。'
        rows,issues=entries(p);answer=summary(db,week,rows,issues,query=True)
    elif operation=='澄清':return meaning.get('说明') or '请明确需要更正的目标周，已有图片与会议内容均已保留。'
    else:return None
    if mid:
        with db:db.execute('INSERT OR IGNORE INTO bu_week_reply_receipts VALUES(?,?)',(mid,answer))
    return answer
