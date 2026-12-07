"""User-authorized latest-week BU adoption, without publishing schedules."""
import json,hashlib,re
from datetime import date,timedelta

def adopt(workflow,week):
 db=workflow.db
 if not db.execute("SELECT 1 FROM sqlite_master WHERE name='bu_materials'").fetchone():return False
 latest=db.execute('SELECT id,parsed FROM bu_materials WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
 if not latest:return False
 from bu_week_resolution import effective_parsed
 parsed=effective_parsed(db,latest[0],latest[1],week);monday=date.fromisoformat(week)
 from bu_week_resolution import entries
 try:rows,_=entries(parsed)
 except (ValueError,TypeError,KeyError):rows=[]
 db.execute('CREATE TABLE IF NOT EXISTS bu_latest_adoptions(week TEXT PRIMARY KEY,material TEXT,revision TEXT,source TEXT)')
 prior=db.execute('SELECT material,revision FROM bu_latest_adoptions WHERE week=?',(week,)).fetchone()
 draft=db.execute('SELECT revision,payload FROM bu_image_drafts WHERE week=?',(week,)).fetchone() if db.execute("SELECT 1 FROM sqlite_master WHERE name='bu_image_drafts'").fetchone() else None
 manual=False
 if draft:
  if db.execute("SELECT 1 FROM sqlite_master WHERE name='bu_manual_preview_material'").fetchone():
   authority=db.execute('SELECT material FROM bu_manual_preview_material WHERE revision=?',(draft[0],)).fetchone()
   manual=bool(authority and authority[0]==latest[0])
  if manual:rows=json.loads(draft[1])['rows']
 if parsed.get('周一日期')!=week and not manual:return False
 if prior and prior[0]==latest[0] and (not manual or prior[1]==draft[0]):return False
 rows=sorted(set(map(tuple,rows)))
 if not rows:return False
 for day,title,start,end in rows:
  if not monday<=date.fromisoformat(day)<monday+timedelta(days=7) or not title or not all(re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',s) for s in [start,end]) or start>=end:raise ValueError('BU资料存在无法安全默认的日期或时间，保留人工核对')
 # Duplicate exact entries collapse; distinct valid entries remain conservative occupancy.
 from bu_image import save_preview,confirm
 revision=save_preview(db,week,rows,[])
 if db.execute("SELECT 1 FROM sqlite_master WHERE name='bu_relation_checks'").fetchone():
  with db:db.execute("UPDATE bu_relation_checks SET state='按授权采用最新版' WHERE week=?",(week,))
 answer=confirm(db,week,revision,expected_week=week)
 if not answer.startswith('已登记'):raise ValueError(answer)
 with db:db.execute('INSERT OR REPLACE INTO bu_latest_adoptions VALUES(?,?,?,?)',(week,latest[0],revision,'管理员修订优先' if manual else '用户授权采用最新有效材料'))
 return True

def refresh(workflow,week):
 changed=adopt(workflow,week);db=workflow.db
 if not db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_runs'").fetchone():return
 latest=db.execute('SELECT revision,payload FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
 if not latest:return
 current=json.loads(latest[1]);blocks=db.execute('SELECT meeting_date,title,starts,ends FROM bu_schedule_import WHERE week_start=?',(week,)).fetchall() if db.execute("SELECT 1 FROM sqlite_master WHERE name='bu_schedule_import'").fetchone() else []
 if not changed and sorted(map(tuple,current.get('blocks',[])))==sorted(map(tuple,blocks)):return
 state={'week':week,**workflow.scheduling.load(db,{'week':week})};state.update(workflow.scheduling.plan(state))
 result=workflow.scheduling.persist(db,state)
 # Explicit current ordering also handles returning to an earlier identical payload.
 row=db.execute('SELECT * FROM schedule_runs WHERE week=? AND revision=?',(week,result['revision'])).fetchone()
 with db:
  db.execute('DELETE FROM schedule_runs WHERE week=? AND revision=?',(week,result['revision']))
  db.execute('INSERT INTO schedule_runs VALUES(?,?,?,?,?)',row)

def tick(workflow,current):
 db=workflow.db
 if not db.execute("SELECT 1 FROM sqlite_master WHERE name='bu_material_deadlines'").fetchone():return
 from datetime import datetime
 for week,deadline in db.execute('SELECT week,deadline FROM bu_material_deadlines').fetchall():
  if db.execute("SELECT 1 FROM sqlite_master WHERE name='bu_admin_decisions'").fetchone() and db.execute("SELECT 1 FROM bu_admin_decisions WHERE week=? AND action='暂停排布'",(week,)).fetchone():continue
  if db.execute("SELECT 1 FROM sqlite_master WHERE name='preview_flows'").fetchone() and db.execute("SELECT 1 FROM preview_flows WHERE week=? AND state='已暂停'",(week,)).fetchone():continue
  if current>=datetime.fromisoformat(deadline):refresh(workflow,week)
