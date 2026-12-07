"""Source-preserving BU amendments; every change remains a reviewable preview."""
import json,hashlib
from datetime import date,timedelta
from scheduling_graph import ADMIN

def initialize(db):
 db.execute('CREATE TABLE IF NOT EXISTS bu_materials(id TEXT PRIMARY KEY,image BLOB,ocr TEXT,parsed TEXT,week TEXT,state TEXT)')
 db.commit()

def baseline(db,week):
 from bu_image import create_drafts
 create_drafts(db);rows=[]
 old=db.execute('SELECT payload FROM bu_image_drafts WHERE week=?',(week,)).fetchone()
 if old:
  value=json.loads(old[0]);rows+=value.get('rows',[]) if isinstance(value,dict) else value
 if db.execute("SELECT 1 FROM sqlite_master WHERE name='bu_schedule_import'").fetchone():rows+=db.execute('SELECT meeting_date,title,starts,ends FROM bu_schedule_import WHERE week_start=?',(week,)).fetchall()
 return sorted({tuple(r) for r in rows})

def stage(db,week,rows,issues):
 db.execute('CREATE TABLE IF NOT EXISTS bu_relation_checks(week TEXT PRIMARY KEY,rows TEXT,issues TEXT,baseline TEXT,state TEXT)');db.commit()
 old=baseline(db,week)
 if old and set(map(tuple,rows))!=set(old):
  with db:db.execute('INSERT OR REPLACE INTO bu_relation_checks VALUES(?,?,?,?,?)',(week,json.dumps(rows,ensure_ascii=False),json.dumps(issues,ensure_ascii=False),json.dumps(old,ensure_ascii=False),'待关系核对'))
  from schedule_preview_flow import material_state
  material_state(db,week,'BU材料待核对','新旧BU材料关系尚未明确，暂停默认排期。')
  return f'专项核对：{week}当周已有BU安排，新图尚未合并或录入。请明确：①补充新增，保留原安排；②整周替换，以新图为准；③局部修改，请说明替换哪几天或哪场会议。新图没出现的会议不会自动取消。'
 return None

def archive(db,data,ocr,parsed,week):
 initialize(db);key=hashlib.sha256(data).hexdigest()
 # Image identity is content-based. Retrying the same image must not erase
 # successful recognition (especially when the next model request fails).
 with db:db.execute('INSERT INTO bu_materials VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET parsed=CASE WHEN bu_materials.parsed IN (\'{}\',\'null\',\'\') THEN excluded.parsed ELSE bu_materials.parsed END',(key,data,json.dumps(ocr,ensure_ascii=False),json.dumps(parsed,ensure_ascii=False),week,'已接收待核验'))
 from schedule_preview_flow import now
 db.execute('CREATE TABLE IF NOT EXISTS bu_material_deadlines(week TEXT PRIMARY KEY,deadline TEXT)')
 with db:db.execute('INSERT OR REPLACE INTO bu_material_deadlines VALUES(?,?)',(week,(now()+timedelta(minutes=45)).isoformat()))
 return key

def merge(db,week,rows,issues):
 from bu_image import create_drafts
 create_drafts(db);existing=[]
 old=db.execute('SELECT payload FROM bu_image_drafts WHERE week=?',(week,)).fetchone()
 if old:
  value=json.loads(old[0]);existing=value.get('rows',[]) if isinstance(value,dict) else value
 if db.execute("SELECT 1 FROM sqlite_master WHERE name='bu_schedule_import'").fetchone():
  existing+=db.execute('SELECT meeting_date,title,starts,ends FROM bu_schedule_import WHERE week_start=?',(week,)).fetchall()
 combined={tuple(r) for r in existing}
 for row in rows:
  if any(r[1]==row[1] and tuple(r)!=tuple(row) for r in combined):issues.append('同名BU会议出现不同日期或时段，请管理员明确是改期还是新增：'+row[1])
  combined.add(tuple(row))
 return sorted(combined),list(dict.fromkeys(issues))

async def handle(workflow,uid,mid,text):
 if uid!=ADMIN:return None
 from meeting_route_scope import ordinary_business
 if ordinary_business(workflow.db,uid,mid,text):return None
 db=workflow.db;initialize(db)
 original_text=text
 from bu_week_resolution import handle as resolve_week
 resolved=await resolve_week(workflow,uid,mid,text)
 if resolved is not None:return resolved
 from bu_image import create_drafts
 create_drafts(db)
 pending_drafts=db.execute('SELECT week,revision,payload FROM bu_image_drafts').fetchall()
 relation_pending=db.execute("SELECT 1 FROM sqlite_master WHERE name='bu_relation_checks'").fetchone()
 relations=db.execute("SELECT week,rows,issues FROM bu_relation_checks WHERE state='待关系核对'").fetchall() if relation_pending else []
 contexts=[{'目标周':w,'版本':v,'预览':json.loads(p)} for w,v,p in pending_drafts]
 if contexts or relations:
  meaning=await workflow.extract('关联当前BU待核对任务理解管理员回复，不要求出现BU或图片关键词。返回 {"相关":false,"目标周":"","决定":"无|查询|补充|整周替换|局部替换|处理疑点|澄清","全部同名冲突按新图改期":false,"暂定按保守占用":false,"说明":""}。只有明确要求执行才设置决定；否定、假设、询问不能算确认。查询BU安排返回查询，禁止转成示例城市会议查询；普通会议、事项等无关请求相关=false。两个疑点分别处理，不从一项同意推断另一项。“这几个重名的全部按新图时间调整”“所有冲突按新图改”等，均指当前列出的全部同名疑点，返回处理疑点且全部同名冲突按新图改期=true，不能误作整周替换。部分确认返回澄清；不能猜测整周替换。多个周必须明确目标。',text,{'BU待核对预览':contexts,'新旧材料关系':[{'目标周':r[0]} for r in relations]})
  if meaning.get('相关') is False:return None
  if meaning.get('相关') is not True:return '尚不能确定这条回复对应哪个BU核对项，请明确需要修改的会议或材料。'
  weeks={r[0] for r in relations}|{r['目标周'] for r in contexts}
  selected=meaning.get('目标周') or (next(iter(weeks)) if len(weeks)==1 else '')
  if selected not in weeks or len(weeks)>1:return '存在多个BU核对任务，请明确目标周及要处理的核对项。'
  decision=meaning.get('决定')
  if decision=='查询':
   draft=next((r for r in pending_drafts if r[0]==selected),None)
   rows=json.loads(draft[2]).get('rows',[]) if draft else baseline(db,selected)
   return '\n'.join([selected+'当周BU安排（待核对预览，不代表正式发布）',*[' '.join(r) for r in rows]])
  if decision in ('无','澄清') or not decision:return meaning.get('说明') or '请明确这项BU核对是同意、否定还是需要修改；当前未改动。'
  if decision=='处理疑点':
   if not any(r['预览'].get('issues') for r in contexts):
    return '当前BU预览已无待处理疑点，未重复修改；重新生成日程时会按最新有效BU材料更新地图。'
   commands=[]
   if meaning.get('全部同名冲突按新图改期') is True:commands.append('全部视为改期')
   if meaning.get('暂定按保守占用') is True:commands.append('暂定视为占用')
   if not commands:return '请明确需要处理哪项疑点；尚未变更。'
   text='；'.join(commands)
  elif decision=='补充':text='补充新增，保留原安排'
  elif decision=='整周替换':
   text='整周替换'
   latest=db.execute('SELECT id,parsed FROM bu_materials WHERE week=? ORDER BY rowid DESC LIMIT 1',(selected,)).fetchone()
   if not latest:return '未找到对应周最新原始材料，不能用已混合的旧预览替换。'
   from bu_week_resolution import effective_parsed
   parsed=effective_parsed(db,latest[0],latest[1],selected)
   from bu_week_resolution import entries
   fresh,issues=entries(parsed)
   if not fresh:return '最新材料尚无完整会议，未替换。'
   stage(db,selected,fresh,issues)
   with db:db.execute('INSERT OR REPLACE INTO bu_relation_checks VALUES(?,?,?,?,?)',(selected,json.dumps(fresh,ensure_ascii=False),json.dumps(issues,ensure_ascii=False),json.dumps(baseline(db,selected),ensure_ascii=False),'待关系核对'))
  db.execute('CREATE TABLE IF NOT EXISTS bu_reply_understanding(mid TEXT PRIMARY KEY,original TEXT,parsed TEXT)')
  with db:db.execute('INSERT OR IGNORE INTO bu_reply_understanding VALUES(?,?,?)',(mid,original_text,json.dumps(meaning,ensure_ascii=False)))
  for week,revision,payload in pending_drafts:
   current=db.execute('SELECT revision FROM bu_image_drafts WHERE week=?',(week,)).fetchone()
   if not current or current[0]!=revision:return '理解回复期间BU预览已变化，请核对最新版本；未执行旧版意见。'
 if '全部视为改期' in text or '暂定视为占用' in text:
  from bu_image import create_drafts,save_preview
  create_drafts(db)
  drafts=db.execute('SELECT week,payload FROM bu_image_drafts').fetchall()
  if len(drafts)!=1:return '请明确需要处理哪个目标周的BU待核对项。'
  week,raw=drafts[0];draft=json.loads(raw);rows=draft['rows'];issues=draft.get('issues',[])
  if '全部视为改期' in text:
   latest=db.execute('SELECT id,parsed FROM bu_materials WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
   if not latest:return '没有找到作为改期依据的新图片，请提供对应材料。'
   from bu_week_resolution import effective_parsed
   parsed=effective_parsed(db,latest[0],latest[1],week)
   from bu_week_resolution import entries
   updated,_=entries(parsed)
   if not updated:return '新图片会议内容不完整，无法确定改期后的时间。'
   names={r[1] for r in updated};rows=[r for r in rows if r[1] not in names]+updated
   issues=[v for v in issues if '同名BU会议出现不同日期或时段' not in str(v)]
  if '暂定视为占用' in text:
   issues=[v for v in issues if not ('暂定' in str(v) and any('暂定保守占用' in r[1] for r in rows))]
  revision=save_preview(db,week,sorted(set(map(tuple,rows))),issues)
  db.execute('CREATE TABLE IF NOT EXISTS bu_manual_previews(revision TEXT PRIMARY KEY,instruction TEXT)')
  with db:db.execute('INSERT OR REPLACE INTO bu_manual_previews VALUES(?,?)',(revision,original_text))
  db.execute('CREATE TABLE IF NOT EXISTS bu_manual_preview_material(revision TEXT PRIMARY KEY,material TEXT)')
  latest_material=db.execute('SELECT id FROM bu_materials WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
  if latest_material:
   with db:db.execute('INSERT OR REPLACE INTO bu_manual_preview_material VALUES(?,?)',(revision,latest_material[0]))
  db.execute('CREATE TABLE IF NOT EXISTS bu_issue_decisions(mid TEXT PRIMARY KEY,instruction TEXT,revision TEXT)')
  with db:db.execute('INSERT OR IGNORE INTO bu_issue_decisions VALUES(?,?,?)',(mid,original_text,revision))
  return '\n'.join(['已处理你明确说明的待核对项；改期采用最新材料中对应会议的时间，暂定保留保守占用。',*[' '.join(r) for r in sorted(set(map(tuple,rows)))],*issues,f'请确认更新后的BU预览：确认BU排期 {week} {revision}'])
 pending=db.execute("SELECT 1 FROM sqlite_master WHERE name='bu_relation_checks'").fetchone()
 checks=db.execute("SELECT week,rows,issues,baseline FROM bu_relation_checks WHERE state='待关系核对'").fetchall() if pending else []
 if checks:
  choice=None
  if any(w in text for w in ('补充新增','保留原安排','新增，不替换')):choice='补充'
  if any(w in text for w in ('整周替换','全部替换','整周以新图为准','替换掉旧的会议日程','替换旧版BU日程')):choice='替换'
  if '局部' in text and '替换' in text and any('周'+d in text for d in '一二三四五六日'):choice='局部'
  if choice:
   if len(checks)!=1:return '有多个目标周待核对，请明确目标周。'
   week,raw,rawissues,old=checks[0];rows=json.loads(raw);issues=json.loads(rawissues)
   if baseline(db,week)!=[tuple(r) for r in json.loads(old)]:return '核对期间原BU版本已变化，请重新提供材料以核对最新差异。'
   if choice=='补充':rows,issues=merge(db,week,rows,issues)
   if choice=='局部':
    days={(date.fromisoformat(week)+timedelta(days=i)).isoformat() for i,d in enumerate('一二三四五六日') if '周'+d in text}
    if not days:return '请明确局部替换的日期。'
    rows=[r for r in rows if r[0] in days]+[r for r in json.loads(old) if r[0] not in days]
   from bu_image import save_preview
   revision=save_preview(db,week,rows,issues)
   db.execute('CREATE TABLE IF NOT EXISTS bu_manual_previews(revision TEXT PRIMARY KEY,instruction TEXT)')
   with db:db.execute('INSERT OR REPLACE INTO bu_manual_previews VALUES(?,?)',(revision,original_text))
   db.execute('CREATE TABLE IF NOT EXISTS bu_manual_preview_material(revision TEXT PRIMARY KEY,material TEXT)')
   latest_material=db.execute('SELECT id FROM bu_materials WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
   if latest_material:
    with db:db.execute('INSERT OR REPLACE INTO bu_manual_preview_material VALUES(?,?)',(revision,latest_material[0]))
   with db:db.execute("UPDATE bu_relation_checks SET state='已明确关系待确认预览' WHERE week=?",(week,))
   return '\n'.join([f'已按{choice}生成{week}当周BU预览；尚未录入。',*[' '.join(r) for r in rows],*issues,f'确认BU排期 {week} {revision}'])
  if any(w in text for w in ('替换','局部','新增','补充','确认','录入')):return '请先明确新旧材料关系：补充新增、整周替换，或局部修改的具体日期/会议；未合并或录入。'
 if not any(w in text for w in ('BU','图片','这张','这份','新图','旧图','替换掉旧的会议日程')):return None
 db=workflow.db;initialize(db)
 materials=db.execute('SELECT id,parsed,week FROM bu_materials ORDER BY rowid DESC LIMIT 4').fetchall()
 if not materials:return None
 result=await workflow.extract('判断是否针对BU材料进行补充、更正、替换或人工裁定，普通查询返回空操作。输出 {"操作":"更正周次|补充|局部修改|整周替换|人工核对|","材料编号":"","目标周":"YYYY-MM-DD","会议":[["YYYY-MM-DD","名称","HH:MM","HH:MM"]],"说明":"","待核对":[]}。必须关联真实材料。只提出用户明确授权的修改；图片来源日期与目标周冲突时说明是识别纠正还是旧资料迁移，不能隐瞒。局部修改返回修改后的受影响会议，不遗漏用户要求；无法唯一定位则人工核对。整周替换必须用户明确整周替换。不得按最新收到就推断替换。',text,{'材料':[{'编号':k,'目标周':w,'识别结果':json.loads(p)} for k,p,w in materials]})
 operation=result.get('操作')
 if not operation:return None
 if operation=='人工核对':return result.get('说明') or '请明确这份材料是补充、局部修改还是整周替换，以及对应目标周。'
 key=result.get('材料编号');material=next((r for r in materials if r[0]==key),None)
 if not material:return '无法唯一定位原BU材料，请说明是哪一张图片；未改动现有排期。'
 week=result.get('目标周') or material[2]
 try:
  monday=date.fromisoformat(week)
  if monday.weekday():raise ValueError()
 except (ValueError,TypeError):return '请明确目标周的周一日期。'
 rows=result.get('会议',[]);issues=result.get('待核对',[])
 if not rows:return '已找到原BU材料，但修改后的会议信息尚不完整，请明确需要更正的日期或会议。'
 import re
 for row in rows:
  if not isinstance(row,list) or len(row)!=4:return '修改后的会议结构不完整，未写入。'
  try:valid=monday<=date.fromisoformat(row[0])<monday+timedelta(days=7)
  except ValueError:valid=False
  if not valid or not row[1] or not all(re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',v) for v in row[2:]) or row[2]>=row[3]:return '修改后日期或时间无效，未写入。'
 if operation=='局部修改':
  issues.append('局部修改需明确旧会议与新会议对应关系；确认前不删除旧安排。')
 if operation!='整周替换':rows,issues=merge(db,week,rows,issues)
 else:pass # Explicit replacement is reviewed through the resulting full preview.
 from bu_image import save_preview
 revision=save_preview(db,week,rows,issues)
 db.execute('CREATE TABLE IF NOT EXISTS bu_manual_previews(revision TEXT PRIMARY KEY,instruction TEXT)')
 with db:db.execute('INSERT OR REPLACE INTO bu_manual_previews VALUES(?,?)',(revision,original_text))
 db.execute('CREATE TABLE IF NOT EXISTS bu_manual_preview_material(revision TEXT PRIMARY KEY,material TEXT)')
 latest_material=db.execute('SELECT id FROM bu_materials WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
 if latest_material:
  with db:db.execute('INSERT OR REPLACE INTO bu_manual_preview_material VALUES(?,?)',(revision,latest_material[0]))
 from schedule_preview_flow import material_state
 material_state(db,week,'BU材料待核对','BU材料已更正或补充，原排期不自动覆盖。')
 return '\n'.join([f'已生成{week}当周BU修订预览，原安排未直接覆盖。',*[' '.join(r) for r in rows],*issues,f'确认BU排期 {week} {revision}'])
