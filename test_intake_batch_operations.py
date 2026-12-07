import asyncio,json,unittest
from types import SimpleNamespace as N
from unittest.mock import AsyncMock
from scheduling_graph import ADMIN
import meeting_intake_control as control
import test_meeting_cancel as cancellation_fixtures

WEEK='2026-11-30'

class BatchIntakeOperations(unittest.TestCase):
 def fixture(self,standalone=False):
  helper=cancellation_fixtures.Cancellation();self.addCleanup(helper.doCleanups);w,_=helper.fixture()
  for n,name in ((1,'收缴会'),(2,'业务决策会')):
   p=json.loads(w.db.execute('SELECT fields FROM meeting_submissions WHERE id=?',(n,)).fetchone()[0]);p.update(会议名称=name,名称已核对=False)
   raw=json.dumps(p,ensure_ascii=False);w.db.execute('UPDATE meeting_drafts_v2 SET payload=? WHERE id=?',(raw,n));w.db.execute('UPDATE meeting_submissions SET fields=? WHERE id=?',(raw,n))
  p={'会议名称':'中台运营会','目标周':WEEK,'预期开会时间':'2026-12-03 16:00','必选参会人':'审批人乙','名称已核对':False}
  raw=json.dumps(p,ensure_ascii=False);w.db.execute("INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(3,'staff','会议提报',?,'待管理员核对')",(raw,))
  if not standalone:
   w.db.execute("INSERT INTO meeting_drafts_v2 VALUES(3,'staff',?,0,'待核对','seed3')",(raw,));w.db.execute('INSERT INTO meeting_draft_submission VALUES(3,3)')
  w.db.commit();return w
 def actions(self,w,legacy=False):
  items=control.catalog(w.db,WEEK)
  return [{**r,'确认名称':i<2,'原文片段':r['名称']+('名称确认' if i<2 else '删除草稿'),'操作':'核对' if i<2 else '撤回','变更':({'删除草稿':True} if legacy and i==2 else {})} for i,r in enumerate(items)]
 def run_actions(self,w,text,actions,uid=ADMIN,mid='batch'):
  return asyncio.run(control.apply_candidates(w,uid,mid,text,WEEK,actions))
 def flags(self,w):return [bool(json.loads(r[0]).get('名称已核对')) for r in w.db.execute('SELECT fields FROM meeting_submissions ORDER BY id')]
 def test_space_and_punctuation_separated_mixed_operations(self):
  for separator in ('  ',' ','\t','\n','，','；','; ',''):
   with self.subTest(separator=repr(separator)):
    w=self.fixture();actions=self.actions(w,legacy=True);text=separator.join(a['原文片段'] for a in actions)
    # Exercise compatibility for actual recorded model output, without an
    # explicit per-action operation. This is deterministic execution testing.
    for a in actions:a.pop('操作')
    answer=self.run_actions(w,text,actions)
    self.assertEqual(self.flags(w),[True,True,False]);self.assertIn('已撤回会议提报',answer)
    self.assertEqual(w.db.execute('SELECT status FROM meeting_submissions WHERE id=3').fetchone()[0],'已撤回')
    self.assertEqual(w.db.execute('SELECT state FROM meeting_drafts_v2 WHERE id=3').fetchone()[0],'已取消')
    self.assertEqual(w.db.execute('SELECT count(*) FROM meeting_submissions').fetchone()[0],3)
    self.assertEqual([r['名称'] for r in control.catalog(w.db,WEEK)],['收缴会','业务决策会'])
 def test_numbered_list_does_not_require_reformatting(self):
  w=self.fixture();actions=self.actions(w);answer=self.run_actions(w,'  '.join(str(i+1)+'、'+a['原文片段'] for i,a in enumerate(actions)),actions)
  self.assertEqual(self.flags(w),[True,True,False]);self.assertIn('已撤回会议提报',answer)
 def test_standalone_submission_uses_same_soft_withdrawal(self):
  w=self.fixture(True);answer=self.run_actions(w,'收缴会名称确认  业务决策会名称确认  中台运营会删除草稿',self.actions(w))
  self.assertIn('已撤回会议提报',answer);self.assertEqual(w.db.execute('SELECT status FROM meeting_submissions WHERE id=3').fetchone()[0],'已撤回')
 def test_stale_third_object_prevents_partial_commit(self):
  w=self.fixture();actions=self.actions(w);actions[-1]['版本']='old'
  self.run_actions(w,'收缴会名称确认  业务决策会名称确认  中台运营会删除草稿',actions)
  self.assertEqual(self.flags(w),[False,False,False]);self.assertEqual(w.db.execute('SELECT status FROM meeting_submissions WHERE id=3').fetchone()[0],'待管理员核对')
 def test_nonadmin_cannot_use_admin_deadline_override(self):
  w=self.fixture();self.run_actions(w,'收缴会名称确认  业务决策会名称确认  中台运营会删除草稿',self.actions(w),uid='staff')
  self.assertEqual(self.flags(w),[False,False,False]);self.assertEqual(w.db.execute('SELECT status FROM meeting_submissions WHERE id=3').fetchone()[0],'待管理员核对')
 def test_negation_cannot_be_trimmed_across_whitespace(self):
  for separator in (' ','  ','\t'):
   w=self.fixture();item=control.catalog(w.db,WEEK)[0]
   self.run_actions(w,'不要'+separator+'收缴会名称确认',[{**item,'确认名称':True,'原文片段':'收缴会名称确认'}])
   self.assertFalse(self.flags(w)[0])
 def test_negative_cancel_cannot_become_withdrawal(self):
  w=self.fixture();action=self.actions(w)[-1];action['原文片段']='不要删除中台运营会草稿'
  self.run_actions(w,action['原文片段'],[action]);self.assertEqual(w.db.execute('SELECT status FROM meeting_submissions WHERE id=3').fetchone()[0],'待管理员核对')
 def test_admitted_meeting_cannot_use_intake_withdrawal(self):
  w=self.fixture();action=self.actions(w)[-1]
  w.db.execute("INSERT INTO meetings VALUES('submission-3',?,'staff','{}')",(WEEK,));w.db.commit()
  self.run_actions(w,'中台运营会删除草稿',[action]);self.assertEqual(w.db.execute('SELECT status FROM meeting_submissions WHERE id=3').fetchone()[0],'待管理员核对')
 def test_duplicate_inbound_returns_receipt_without_new_revision(self):
  from meeting_pending_router import handle
  w=self.fixture();text='收缴会名称确认  业务决策会名称确认  中台运营会删除草稿';actions=self.actions(w)
  w.extract=AsyncMock(return_value={'意图':'提报调整','目标周':WEEK,'提报操作':actions})
  first=asyncio.run(handle(w,None,ADMIN,'same-message',text));before=w.db.execute('SELECT count(*) FROM meeting_draft_revisions').fetchone()[0]
  second=asyncio.run(handle(w,None,ADMIN,'same-message',text))
  self.assertEqual(first,second);self.assertEqual(w.db.execute('SELECT count(*) FROM meeting_draft_revisions').fetchone()[0],before);w.extract.assert_awaited_once()
