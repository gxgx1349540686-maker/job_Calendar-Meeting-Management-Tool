import asyncio,json,sqlite3,unittest
from unittest.mock import AsyncMock,patch
from scheduling_graph import ADMIN
import test_planning_intake_flow as fixtures
from agent_gateway import execute_action
from preview_revision import refresh

WEEK='2026-11-30'

class PreviewEdits(unittest.TestCase):
 def fixture(self):
  helper=fixtures.PlanningIntake();self.addCleanup(helper.doCleanups);w,calls,root=helper.fixture(True)
  helper.request(w,'排本周会议')
  p=json.loads(w.db.execute("SELECT payload FROM meetings WHERE id='submission-1'").fetchone()[0]);p['名称']='业务决策会';p['负责人']='待确认'
  from meeting_lifecycle import prepare
  p=prepare(p,WEEK,actor=ADMIN,source='fixture-confirmed-owner-pending',confirmed=True)
  w.db.execute("UPDATE meetings SET payload=? WHERE id='submission-1'",(json.dumps(p),))
  p2={**p,'名称':'收缴会','固定时间':WEEK+' 15:00','来源收件':2}
  p2=prepare(p2,WEEK,actor=ADMIN,source='fixture-second-confirmed',confirmed=True)
  w.db.execute("INSERT INTO meetings VALUES('submission-2',?,'owner',?)",(WEEK,json.dumps(p2)))
  fields={'会议名称':'收缴会','目标周':WEEK,'负责人':'待确认','必选参会人':'甲','预期开会时间':WEEK+' 15:00','预计时长':'60分钟'}
  w.db.execute("INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(2,'owner','会议提报',?,'待核对')",(json.dumps(fields),));w.db.commit()
  # Rebuild only the isolated fixture so it contains these two source objects.
  import schedule_preview_flow as flow
  w.db.execute("UPDATE preview_flows SET state='可排期',generation=generation+1 WHERE week=?",(WEEK,));w.db.commit();asyncio.run(flow.build(w,WEEK))
  calls.clear();return w,calls,root

 def apply(self,w,key,name,owner,mid='edit'):
  return asyncio.run(execute_action(w,ADMIN,mid,name+'负责人登记为'+owner,{'工具':'修改会议','会议编号':key,'变更':{'负责人':owner}},{'目标周':WEEK},None))

 def test_business_handoff_skips_pending_approval_in_real_shared_entry(self):
  from meeting_pending_router import pending_checks,business_handoff
  w,_,_=self.fixture();w.db.execute('CREATE TABLE IF NOT EXISTS meeting_interaction_trace(mid TEXT,userid TEXT,version TEXT,phase TEXT,detail TEXT)')
  w.db.execute('INSERT INTO meeting_interaction_trace VALUES(?,?,?,?,?)',('incoming',ADMIN,'test','意图候选',json.dumps({'意图':'业务请求'})));w.db.commit()
  self.assertTrue(business_handoff(w.db,ADMIN,'incoming'))
  with patch('approval_jobs.handle',new_callable=AsyncMock) as approval,patch('special_inquiries.handle',new_callable=AsyncMock) as special:
   self.assertIsNone(asyncio.run(pending_checks(w,None,ADMIN,'incoming','业务决策会负责人登记为负责人乙')))
   approval.assert_not_awaited();special.assert_not_awaited()

 def test_two_owner_changes_execute_and_refresh_once(self):
  w,calls,root=self.fixture();old=w.db.execute('SELECT revision FROM schedule_runs ORDER BY rowid DESC LIMIT 1').fetchone()[0]
  for key,name,owner in [('submission-1','业务决策会','负责人乙'),('submission-2','收缴会','示例成员016')]:
   answer=self.apply(w,key,name,owner,'batch-preview-change-'+key[-1]);self.assertIn('已更新负责人',''.join(answer))
  self.assertEqual([json.loads(raw)['负责人'] for raw, in w.db.execute('SELECT payload FROM meetings ORDER BY id')],['负责人乙','示例成员016'])
  self.assertEqual(w.db.execute('SELECT count(*) FROM action_reviews WHERE state=\'待确认\'').fetchone()[0],0)
  answer=asyncio.run(refresh(w,ADMIN,'batch'));self.assertIn('已生成并发送图片',answer)
  self.assertNotEqual(w.db.execute('SELECT revision FROM schedule_runs ORDER BY rowid DESC LIMIT 1').fetchone()[0],old)
  self.assertEqual(sum(c['msg_type']=='image' for c in calls),1)
  self.assertEqual(json.loads(w.db.execute('SELECT fields FROM meeting_submissions WHERE id=2').fetchone()[0])['负责人'],'示例成员016')
  before=len(calls);self.assertEqual(asyncio.run(refresh(w,ADMIN,'batch')),answer);self.assertEqual(len(calls),before)
  self.assertFalse(w.db.execute("SELECT 1 FROM sqlite_master WHERE name='native_calendar_links'").fetchone())

 def test_negative_owner_edit_does_not_execute(self):
  w,_,_=self.fixture();answer=asyncio.run(execute_action(w,ADMIN,'negative','先不要确认业务决策会负责人修改',{'工具':'修改会议','会议编号':'submission-1','变更':{'负责人':'负责人乙'}},{'目标周':WEEK},None))
  self.assertIn('未将否定',''.join(answer));self.assertEqual(json.loads(w.db.execute("SELECT payload FROM meetings WHERE id='submission-1'").fetchone()[0])['负责人'],'待确认')

 def test_admin_explicit_change_retires_old_leader_review_after_new_map(self):
  w,_,_=self.fixture();rev=w.db.execute('SELECT revision FROM schedule_runs ORDER BY rowid DESC LIMIT 1').fetchone()[0]
  w.db.execute('CREATE TABLE schedule_review_queue(week TEXT,revision TEXT,state TEXT)');w.db.execute("INSERT INTO schedule_review_queue VALUES(?,?,'已送达待审核')",(WEEK,rev));w.db.commit()
  answer=self.apply(w,'submission-1','业务决策会','负责人乙','leader-change-preview-change-1');self.assertIn('已更新负责人',''.join(answer))
  asyncio.run(refresh(w,ADMIN,'leader-change'))
  self.assertNotEqual(w.db.execute('SELECT state FROM schedule_review_queue').fetchone()[0],'已送达待审核')
  self.assertEqual(json.loads(w.db.execute("SELECT payload FROM meetings WHERE id='submission-1'").fetchone()[0])['负责人'],'负责人乙')

 def test_unknown_image_result_preserves_applied_fields_without_resending(self):
  w,calls,_=self.fixture();self.apply(w,'submission-1','业务决策会','负责人乙','unknown-preview-change-1')
  original=w.ledgers['运营'].cli
  def fail_image(args):
   if args[:2]!=['media','upload'] and json.loads(args[-1]).get('msg_type')=='image':raise TimeoutError('isolated unknown image receipt')
   return original(args)
  w.ledgers['运营'].cli=fail_image
  first=asyncio.run(refresh(w,ADMIN,'unknown'));self.assertIn('尚未完成',first)
  self.assertEqual(json.loads(w.db.execute("SELECT payload FROM meetings WHERE id='submission-1'").fetchone()[0])['负责人'],'负责人乙')
  before=len(calls);self.assertEqual(asyncio.run(refresh(w,ADMIN,'unknown')),first);self.assertEqual(len(calls),before)

 def test_same_values_in_new_message_do_not_create_another_change_or_image(self):
  w,calls,_=self.fixture();self.apply(w,'submission-1','业务决策会','负责人乙','first-preview-change-1');asyncio.run(refresh(w,ADMIN,'first'))
  count=w.db.execute('SELECT count(*) FROM action_reviews').fetchone()[0];before=len(calls)
  answer=self.apply(w,'submission-1','业务决策会','负责人乙','second-preview-change-1')
  self.assertIn('与当前记录一致',''.join(answer));self.assertEqual(asyncio.run(refresh(w,ADMIN,'second')),'')
  self.assertEqual(w.db.execute('SELECT count(*) FROM action_reviews').fetchone()[0],count);self.assertEqual(len(calls),before)
