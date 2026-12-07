"""Only repair preparing/reopening review text; all external effects are intercepted."""
import asyncio,json,unittest
from types import SimpleNamespace as N
from unittest.mock import patch
from scheduling_graph import ADMIN
import review_message_draft as draft
import test_review_delivery as fixtures
from action_review import initialize,offer
WEEK=fixtures.WEEK

class ReviewRestart(unittest.TestCase):
 def fixture(self,confirmed=True):
  h=fixtures.FormalDelivery();self.addCleanup(h.doCleanups);w,state=h.fixture();initialize(w.db);draft.initialize(w.db)
  if not confirmed:w.db.execute('DELETE FROM schedule_admin_confirmations');w.db.commit()
  return w,h
 def prepare(self,w,mid='prepare',text='重新准备本周送审正文',week=WEEK):return asyncio.run(draft.handle(w,ADMIN,mid,text,parsed={'操作':'预览','目标周':week}))
 def send(self,w,mid='send'):return asyncio.run(draft.handle(w,ADMIN,mid,'确认发送',parsed={'操作':'发送','目标周':WEEK}))
 def cancelled(self,w):
  self.prepare(w);asyncio.run(draft.handle(w,ADMIN,'cancel','不同意，撤回',parsed={'操作':'取消','目标周':WEEK}))

 def test_explicit_prepare_displays_actual_text_and_never_sends(self):
  w,h=self.fixture();answer=self.prepare(w);self.assertIn('拟发送正文',answer);self.assertIn('会议日程地图',answer);self.assertEqual(h.messages,[])
 def test_cancel_then_reopen_then_send_delivers_once(self):
  w,h=self.fixture();self.cancelled(w);old=w.db.execute('SELECT action FROM review_message_drafts').fetchone()[0]
  self.assertEqual(w.db.execute('SELECT state FROM action_reviews WHERE id=?',(old,)).fetchone()[0],'已取消')
  answer=self.prepare(w,'restart');self.assertIn('拟发送正文',answer);state,new=w.db.execute('SELECT state,action FROM review_message_drafts').fetchone();self.assertEqual(state,'等待管理员确认正文');self.assertNotEqual(old,new)
  result=self.send(w);self.assertIn('已发送给',result);self.assertEqual([x['msg_type'] for x in h.messages],['markdown','image'])
  self.prepare(w,'again');self.assertEqual(len(h.messages),2)
 def test_cancelled_draft_cannot_be_revived_by_confirm_send(self):
  w,h=self.fixture();self.cancelled(w);answer=self.send(w);self.assertIn('已撤回',answer);self.assertNotIn('拟发送正文',answer);self.assertEqual(h.messages,[])
 def test_legacy_cancelled_draft_with_pending_action_reopens_safely(self):
  w,h=self.fixture();self.prepare(w);action=w.db.execute('SELECT action FROM review_message_drafts').fetchone()[0]
  w.db.execute("UPDATE review_message_drafts SET state='管理员取消'");w.db.commit()
  self.assertIn('已撤回',self.send(w));self.prepare(w,'restart-legacy');self.send(w);self.assertEqual(len(h.messages),2);self.assertEqual(w.db.execute('SELECT state FROM action_reviews WHERE id=?',(action,)).fetchone()[0],'已取消')
 def test_edited_text_is_kept_when_same_version_reopens(self):
  w,h=self.fixture();self.prepare(w);w.db.execute("UPDATE review_message_drafts SET content='管理员修改过的正文'");w.db.commit();self.cancelled(w);answer=self.prepare(w,'edited-restart');self.assertIn('管理员修改过的正文',answer);self.assertEqual(h.messages,[])
 def test_unknown_delivery_receipt_does_not_reopen_or_resend(self):
  w,h=self.fixture();self.prepare(w);h.unknown=True;self.send(w);before=len(h.messages);answer=self.prepare(w,'try-restart');self.assertNotIn('拟发送正文',answer);self.assertEqual(len(h.messages),before)
 def test_stale_version_does_not_reopen_old_text(self):
  w,h=self.fixture();self.cancelled(w);row=w.db.execute('SELECT * FROM schedule_runs').fetchone();w.db.execute('INSERT INTO schedule_runs VALUES(?,?,?,?,?)',(WEEK,'revision-new',row[2],row[3],row[4]));w.db.commit()
  answer=self.prepare(w,'new-version');self.assertIn('未获得最高管理员确认',answer);self.assertEqual(w.db.execute('SELECT state FROM review_message_drafts').fetchone()[0],'管理员取消');self.assertEqual(h.messages,[])
 def test_compound_map_confirmation_and_start_prepares_in_same_turn(self):
  w,h=self.fixture(False)
  import approval_jobs
  approval_jobs.initialize(w.db);job=approval_jobs.track(w.db,'preview',ADMIN,'管理员','请核对地图',None,{'purpose':'preview_admin_review','week':WEEK,'revision':'revision-a'},sent=True)
  from meeting_pending_router import dispatch_intent
  answer=asyncio.run(dispatch_intent(w,None,ADMIN,'compound','管理员核对无误，进入送审阶段',{'意图':'送审编辑','操作':'发送','目标周':WEEK}))
  self.assertIn('本版会议地图核对已确认',answer);self.assertIn('拟发送正文',answer);self.assertEqual(h.messages,[])
  self.assertTrue(w.db.execute('SELECT 1 FROM schedule_admin_confirmations WHERE week=? AND revision=?',(WEEK,'revision-a')).fetchone());self.assertEqual(w.db.execute('SELECT state FROM approval_jobs WHERE id=?',(job,)).fetchone()[0],'已回复')
 def test_preparing_without_map_confirmation_cannot_approve_it_implicitly(self):
  w,h=self.fixture(False);answer=self.prepare(w);self.assertIn('未获得最高管理员确认',answer);self.assertEqual(w.db.execute('SELECT count(*) FROM schedule_admin_confirmations').fetchone()[0],0);self.assertEqual(h.messages,[])
 def test_negative_start_does_not_prepare_or_send(self):
  w,h=self.fixture();self.assertFalse(draft.start_requested('先不要进入送审阶段'));answer=asyncio.run(draft.handle(w,ADMIN,'negative','先不要进入送审阶段',parsed={'操作':'无关','目标周':WEEK}));self.assertIsNone(answer);self.assertEqual(h.messages,[])
 def test_repeated_prepare_reuses_one_pending_action(self):
  w,h=self.fixture();self.prepare(w);self.prepare(w,'prepare-again');self.assertEqual(w.db.execute("SELECT count(*) FROM action_reviews WHERE kind='发送送审' AND state='待确认'").fetchone()[0],1);self.assertEqual(h.messages,[])
 def test_non_admin_cannot_reopen_or_send(self):
  w,h=self.fixture();self.cancelled(w);self.assertIsNone(asyncio.run(draft.handle(w,'member','no','重新准备送审',parsed={'操作':'预览','目标周':WEEK})));self.assertEqual(w.db.execute('SELECT state FROM review_message_drafts').fetchone()[0],'管理员取消')
 def test_direct_queue_send_respects_cancelled_draft(self):
  w,h=self.fixture();self.cancelled(w)
  from review_queue import send
  self.assertIn('已撤回',send(w,ADMIN,WEEK,'revision-a'));self.assertEqual(h.messages,[])

if __name__=='__main__':unittest.main()
