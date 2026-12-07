import asyncio,json,sqlite3,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import AsyncMock
from business_identity import defaults,KNOWN_NAMES
from scheduling_graph import ADMIN,Scheduling
from meeting_identity_updates import apply,sync

class IdentityUpdates(unittest.TestCase):
 def fixture(self):
  from multi_meetings import initialize
  from meeting_intake import initialize as intake
  from meeting_records import initialize as records,revision
  root=Path(self.enterContext(tempfile.TemporaryDirectory()));d=sqlite3.connect(root/'workflow.db');self.addCleanup(d.close)
  initialize(d);intake(d);records(d);d.execute('CREATE TABLE meetings(id TEXT PRIMARY KEY,week TEXT,owner TEXT,payload TEXT)')
  uid=next(k for k,v in KNOWN_NAMES.items() if v=='负责人丙')
  p={'会议名称':'测试经营会','名称':'测试经营会','负责人':'负责人丙','负责人来源':'默认提报人','提报人':'负责人丙','提报人ID':uid,'必选参会人':'审批人乙','必须参会人':'审批人乙','预期开会时间':'2026-11-30 10:30','固定时间':'2026-11-30 10:30','预计时长':'30分钟','会议地点':'测试室','目标周':'2026-11-30','名称已核对':True,'状态':'预排期输入，待管理员核对','来源收件':1}
  raw=json.dumps(p,ensure_ascii=False)
  d.execute('INSERT INTO meetings VALUES(?,?,?,?)',('submission-1','2026-11-30',uid,raw));d.execute("INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(1,?,'会议提报',?,'待管理员核对')",(uid,raw));d.execute("INSERT INTO meeting_drafts_v2 VALUES(1,?,?,1,'已提交','seed')",(uid,raw));d.execute('INSERT INTO meeting_draft_submission VALUES(1,1)');revision(d,1,p,'seed');d.commit()
  return N(db=d,scheduling=Scheduling(root,lambda a:{'success':True}),ledgers={},extract=AsyncMock()),root,uid
 def test_missing_responsible_never_defaults_to_submitter(self):
  uid=next(k for k,v in KNOWN_NAMES.items() if v=='负责人丙');p=defaults({},uid)
  self.assertEqual(p['提报人'],'负责人丙');self.assertNotIn('负责人',p)
  p=defaults({'负责人':'负责人丙','负责人来源':'默认提报人'},uid);self.assertNotIn('负责人',p)
 def test_responsible_edit_confirm_sync_and_real_schedule_keep_new_name(self):
  from action_review import initialize,offer,execute
  w,root,uid=self.fixture();before=w.db.execute('SELECT payload FROM meetings').fetchone()[0];initialize(w.db)
  n=offer(w.db,ADMIN,'修改会议',{'会议编号':'submission-1','周一日期':'2026-11-30','变更':{'负责人':'审批人乙'},'清空字段':[]},before)
  result=asyncio.run(execute(w,ADMIN,n,True));self.assertIn('会议修改已保存',result)
  for table,col in [('meetings','payload'),('meeting_submissions','fields'),('meeting_drafts_v2','payload')]:
   p=json.loads(w.db.execute('SELECT '+col+' FROM '+table+' WHERE id=?',('submission-1' if table=='meetings' else 1,)).fetchone()[0]);self.assertEqual(p['负责人'],'审批人乙');self.assertEqual(p['负责人来源'],'用户明确指定');self.assertEqual(p['提报人'],'负责人丙')
  w.scheduling.run('生成排期','2026-11-30',notify=False);rev,raw=w.db.execute('SELECT revision,payload FROM schedule_runs').fetchone();state=json.loads(raw)
  self.assertEqual(dict(state['meetings'])['submission-1']['负责人'],'审批人乙')
  from lead_review import render
  path=root/'actual-owner.png';render(state,rev,path)
  from PIL import Image
  with Image.open(path) as im:self.assertGreater(im.width,1000)
  self.assertEqual(w.db.execute('SELECT owner FROM meetings').fetchone()[0],uid)
 def test_submitter_change_is_accepted_and_does_not_change_responsible_or_auth_owner(self):
  from action_review import initialize,offer,execute
  w,_,uid=self.fixture();p=json.loads(w.db.execute('SELECT payload FROM meetings').fetchone()[0]);p=apply(w.db,p,{'负责人':'示例成员016'},uid);p=apply(w.db,p,{'提报人':'审批人乙'},uid)
  p.pop('提报人来源',None);p['提报人']='负责人丙';p['提报人ID']=uid
  with w.db:w.db.execute('UPDATE meetings SET payload=?',(json.dumps(p),))
  initialize(w.db);raw=w.db.execute('SELECT payload FROM meetings').fetchone()[0]
  n=offer(w.db,ADMIN,'修改会议',{'会议编号':'submission-1','周一日期':'2026-11-30','变更':{'提报人':'审批人乙'},'清空字段':[]},raw)
  result=asyncio.run(execute(w,ADMIN,n,True));self.assertIn('会议修改已保存',result)
  p=json.loads(w.db.execute('SELECT payload FROM meetings').fetchone()[0])
  q=defaults(p,uid);self.assertEqual(q['提报人'],'审批人乙');self.assertEqual(q['负责人'],'示例成员016');self.assertEqual(q['原始提报人'],'负责人丙');self.assertEqual(w.db.execute('SELECT owner FROM meetings').fetchone()[0],uid)
  self.assertEqual(json.loads(w.db.execute('SELECT fields FROM meeting_submissions').fetchone()[0])['提报人'],'审批人乙')
 def test_unknown_submitter_name_is_saved_without_fabricating_account(self):
  w,_,uid=self.fixture();p=apply(w.db,{'提报人ID':uid,'提报人':'负责人丙','负责人':'示例成员016'},{'提报人':'待核验测试人员'},uid);q=defaults(p,uid)
  self.assertEqual(q['提报人'],'待核验测试人员');self.assertNotIn('提报人ID',q);self.assertEqual(q['负责人'],'示例成员016');self.assertEqual(q['原始提报人ID'],uid)
 def test_preview_feedback_creates_actual_pending_change_instead_of_text_promise(self):
  from preview_revision import prepare
  w,_,_=self.fixture();w.scheduling.run('生成排期','2026-11-30',notify=False);rev=w.db.execute('SELECT revision FROM schedule_runs').fetchone()[0]
  w.extract=AsyncMock(return_value={'会议修改':[{'会议名称':'测试经营会','变更':{'负责人':'审批人乙'}}]})
  answer=asyncio.run(prepare(w,ADMIN,'feedback','测试经营会负责人改为审批人乙',{'week':'2026-11-30','revision':rev}))
  self.assertIn('待核对项',answer);p,state=w.db.execute('SELECT payload,state FROM action_reviews').fetchone();self.assertEqual(state,'待确认');self.assertEqual(json.loads(p)['变更'],{'负责人':'审批人乙'})
  self.assertEqual(json.loads(w.db.execute('SELECT payload FROM meetings').fetchone()[0])['负责人'],'负责人丙')
  again=asyncio.run(prepare(w,ADMIN,'feedback','重复消息',{'week':'2026-11-30','revision':rev}));self.assertEqual(answer,again);self.assertEqual(w.db.execute('SELECT COUNT(*) FROM action_reviews').fetchone()[0],1)
 def test_vague_preview_feedback_is_waiting_not_execution(self):
  from preview_revision import prepare
  w,_,_=self.fixture();w.scheduling.run('生成排期','2026-11-30',notify=False);rev=w.db.execute('SELECT revision FROM schedule_runs').fetchone()[0];w.extract=AsyncMock(return_value={'会议修改':[],'待补充':'请说明哪场会议及新地点'})
  result=asyncio.run(prepare(w,ADMIN,'vague','地点还需调整',{'week':'2026-11-30','revision':rev}));self.assertIn('尚未形成可执行变更',result);self.assertNotIn('将按新',result)

