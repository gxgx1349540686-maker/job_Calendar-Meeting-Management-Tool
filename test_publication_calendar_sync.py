"""Real publication/calendar execution with in-memory SQLite and isolated CLI only."""
import json,unittest
from datetime import datetime,timedelta
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import patch,AsyncMock
from datetime import timezone
CHINA_TZ=timezone(timedelta(hours=8))
import test_calendar_publication_contract as contract
import publication_calendar as pc
import native_calendar as nc
from publication_bundle import release,send,initialize
from scheduling_graph import ADMIN
WEEK=contract.WEEK

class PublicationCalendars(unittest.IsolatedAsyncioTestCase):
 fixture=contract.CalendarPublicationContract.fixture
 def setup_case(self,linked=False):
  w,_,remote=self.fixture(linked);root=Path(w.scheduling.path).parent
  (root/'agent_rules.json').write_text(json.dumps({'approval':{'calendar_after_publication':{'enabled':True}}}),'utf-8')
  self.enterContext(patch('native_calendar.resolve',return_value=(['demo-a'],[])))
  self.enterContext(patch('publication_calendar.now',return_value=datetime(2026,11,30,17,tzinfo=CHINA_TZ)))
  self.calls=[];self.remote=remote;self.fail_create=False;self.fail_read=False;self.no_id=False;self.image_fail=False;self.text_fail=False
  def cli(args):
   self.calls.append((args[:3],json.loads(args[-1]) if args[0] in ('calendar','message') else {}))
   if args[:2]==['media','upload']:return {} if self.image_fail else {'media_id':'isolated-image'}
   if args[0]=='message':
    if self.text_fail:raise TimeoutError('isolated message timeout')
    return {'success':True}
   verb=args[2];p=json.loads(args[-1])
   if verb=='create':
    if self.fail_create:raise TimeoutError('isolated create unknown')
    self.remote.clear();self.remote.update(p,schedule_id='created-id')
    return {} if self.no_id else {'schedule_id':'created-id'}
   if verb=='get':
    if self.fail_read:raise TimeoutError('isolated read timeout')
    return {'schedule_list':[dict(self.remote)] if self.remote else []}
   if verb=='update':
    self.assertEqual(p['schedule_id'],self.remote['schedule_id'])
    for key in ('subject','begin_time','end_time','location','description'):
     if key in p:self.remote[key]=p[key]
    ids={x['userid'] for x in self.remote['attendees']};ids|={x['userid'] for x in p['add_attendees']};ids-={x['userid'] for x in p['remove_attendees']};self.remote['attendees']=[{'userid':u} for u in sorted(ids)]
    return {'success':True}
   if verb=='cancel':self.remote.clear();return {'success':True}
   raise AssertionError('Unexpected CLI operation')
  w.ledgers['运营'].cli=cli;return w
 def verbs(self):return [c[0][2] for c in self.calls if c[0][0]=='calendar']
 def publish_pointer(self,w,rev='new'):
  w.db.execute('CREATE TABLE IF NOT EXISTS published_versions(week TEXT PRIMARY KEY,revision TEXT)');w.db.execute('INSERT OR REPLACE INTO published_versions VALUES(?,?)',(WEEK,rev));w.db.commit()
 def modify_snapshot(self,w,change):
  s=json.loads(w.db.execute('SELECT payload FROM schedule_runs WHERE revision=?',('new',)).fetchone()[0]);change(s);w.db.execute('UPDATE schedule_runs SET payload=? WHERE revision=?',(json.dumps(s),'new'));w.db.commit()

 async def test_release_creates_after_both_group_parts_then_readback(self):
  w=self.setup_case();result=release(w,ADMIN,WEEK)
  self.assertIn('已同步并核验1场',result);self.assertEqual(self.verbs(),['create','get'])
  first=next(i for i,c in enumerate(self.calls) if c[0][0]=='calendar');self.assertEqual(sum(c[0][0]=='message' for c in self.calls[:first]),2)
  self.assertEqual(w.db.execute('SELECT state FROM native_calendar_links').fetchone()[0],'已核验')
  await pc.tick(w,AsyncMock());self.assertEqual(self.verbs(),['create','get'])

 async def test_text_unknown_does_not_book_or_repeat_group(self):
  w=self.setup_case();self.text_fail=True
  with self.assertRaises(TimeoutError):release(w,ADMIN,WEEK)
  self.assertEqual(self.verbs(),[])
  self.text_fail=False
  with self.assertRaises(RuntimeError):release(w,ADMIN,WEEK)
  await pc.tick(w,AsyncMock());self.assertEqual(self.verbs(),[])

 async def test_image_upload_failure_only_absent_part_resumes(self):
  w=self.setup_case();self.image_fail=True
  with self.assertRaises(RuntimeError):release(w,ADMIN,WEEK)
  self.assertEqual(self.verbs(),[]);self.image_fail=False;release(w,ADMIN,WEEK)
  self.assertEqual(self.verbs(),['create','get']);self.assertEqual(sum(c[0][0]=='message' for c in self.calls),2)

 async def test_unchanged_existing_is_read_but_not_updated(self):
  w=self.setup_case(True);self.publish_pointer(w)
  nc.sync_existing(w,WEEK,'new','m');self.calls.clear()
  result=pc.sync(w,WEEK,'new');self.assertIn('核验1场',result);self.assertEqual(self.verbs(),['get'])
  self.assertEqual(w.db.execute('SELECT revision FROM native_calendar_links').fetchone()[0],'new')

 async def test_existing_changes_same_id_and_current_attendee_diff(self):
  w=self.setup_case(True);self.publish_pointer(w);self.remote['attendees'].append({'userid':'remote-extra'})
  result=pc.sync(w,WEEK,'new');self.assertIn('核验1场',result);self.assertEqual(self.verbs(),['get','update','get'])
  update=next(c[1] for c in self.calls if c[0][2]=='update');self.assertEqual({x['userid'] for x in update['remove_attendees']},{'demo-b','remote-extra'})
  self.assertEqual(self.remote['schedule_id'],'existing-calendar');self.assertEqual(self.remote['location'],'103')

 async def test_external_drift_is_not_hidden_by_matching_local_cache(self):
  w=self.setup_case(True);self.publish_pointer(w);nc.sync_existing(w,WEEK,'new','m');self.calls.clear();self.remote['location']='外部错误地点'
  pc.sync(w,WEEK,'new');self.assertEqual(self.verbs(),['get','update','get']);self.assertEqual(self.remote['location'],'103')

 async def test_no_publication_authority_cannot_book(self):
  w=self.setup_case();self.assertIn('尚未全部确认',pc.sync(w,WEEK,'new'))
  with self.assertRaises(ValueError):nc.sync_meeting(w,WEEK,'new','m',published=True)
  self.assertEqual(self.verbs(),[])

 async def test_newer_draft_does_not_replace_published_snapshot(self):
  w=self.setup_case();self.publish_pointer(w);s=json.loads(w.db.execute('SELECT payload FROM schedule_runs').fetchone()[0]);s['rows'][0]['start']='16:00'
  w.db.execute('INSERT INTO schedule_runs VALUES(?,?,?,?)',(WEEK,'draft',json.dumps(s),'待核对'));w.db.commit()
  pc.sync(w,WEEK,'new');self.assertEqual(self.remote['begin_time'],WEEK+' 14:00:00')

 async def test_unknown_read_recovers_same_id_without_second_create(self):
  w=self.setup_case();self.fail_read=True;result=release(w,ADMIN,WEEK);self.assertIn('尚待处理',result)
  self.assertEqual(w.db.execute('SELECT state FROM native_calendar_links').fetchone()[0],'写入结果待核查')
  self.fail_read=False;pc.sync(w,WEEK,'new');self.assertEqual(self.verbs().count('create'),1);self.assertEqual(w.db.execute('SELECT state FROM native_calendar_links').fetchone()[0],'已核验')

 async def test_missing_created_id_never_blindly_creates_again(self):
  w=self.setup_case();self.no_id=True;release(w,ADMIN,WEEK);pc.sync(w,WEEK,'new');pc.sync(w,WEEK,'new')
  self.assertEqual(self.verbs(),['create']);self.assertEqual(w.db.execute('SELECT state FROM publication_calendar_jobs').fetchone()[0],'结果待核对')

 async def test_uncertain_write_mismatch_only_reads_no_rewrite(self):
  w=self.setup_case();self.fail_read=True;release(w,ADMIN,WEEK);self.fail_read=False;self.remote['location']='其他地点';self.calls.clear()
  pc.sync(w,WEEK,'new');self.assertEqual(self.verbs(),['get']);self.assertEqual(w.db.execute('SELECT state FROM publication_calendar_jobs').fetchone()[0],'结果待核对')

 async def test_one_incomplete_meeting_does_not_block_other_meeting(self):
  w=self.setup_case();self.publish_pointer(w)
  def add(s):
   p=dict(s['meetings'][0][1],名称='第二场');r=dict(s['rows'][0],id='m2',title='第二场');s['meetings'].append(['m2',p]);s['rows'].append(r)
  self.modify_snapshot(w,add)
  with patch('native_calendar.resolve',side_effect=lambda *a,**k:([],['名单待补']) if k.get('meeting_title')=='验证会议' else (['demo-a'],[])):
   result=pc.sync(w,WEEK,'new')
  self.assertIn('核验1场',result);self.assertIn('名单待补',result);self.assertEqual(self.verbs(),['create','get'])
  self.assertEqual(w.db.execute('SELECT meeting FROM native_calendar_links').fetchone()[0],'m2')

 async def test_invalid_time_is_blocked_before_invitation(self):
  w=self.setup_case();self.publish_pointer(w);self.modify_snapshot(w,lambda s:s['rows'][0].update(end='13:00'))
  self.assertIn('起止时间',pc.sync(w,WEEK,'new'));self.assertEqual(self.verbs(),[])

 async def test_finished_meeting_without_link_is_not_back_invited(self):
  w=self.setup_case();self.publish_pointer(w)
  with patch('publication_calendar.now',return_value=datetime(2026,12,8,tzinfo=CHINA_TZ)):result=pc.sync(w,WEEK,'new')
  self.assertIn('未追补历史邀请',result);self.assertEqual(self.verbs(),[])

 async def test_bu_blocks_never_create_invites(self):
  w=self.setup_case();self.publish_pointer(w);self.modify_snapshot(w,lambda s:s.update(blocks=[{'title':'BU会议','date':WEEK,'start':'09:00','end':'12:00'}]))
  pc.sync(w,WEEK,'new');self.assertEqual(self.verbs().count('create'),1);self.assertEqual(self.remote['subject'],'验证会议')

 async def test_cancelled_unlinked_meeting_not_created(self):
  w=self.setup_case();self.publish_pointer(w);self.modify_snapshot(w,lambda s:s['meetings'][0][1].update(已取消=True))
  pc.sync(w,WEEK,'new');self.assertEqual(self.verbs(),[])

 async def test_cancel_existing_verified_and_repeat_is_safe(self):
  w=self.setup_case(True);self.publish_pointer(w);self.modify_snapshot(w,lambda s:s['meetings'][0][1].update(已取消=True))
  pc.sync(w,WEEK,'new');pc.sync(w,WEEK,'new');self.assertEqual(self.verbs(),['cancel','get']);self.assertEqual(w.db.execute('SELECT state FROM native_calendar_links').fetchone()[0],'已取消并核验')

 async def test_reconnect_recovers_group_receipts_before_pointer_commit(self):
  w=self.setup_case();initialize(w.db)
  from meeting_group_timer import MEETING_GROUP
  for part in ('文字','图片'):w.db.execute('INSERT INTO publication_parts VALUES(?,?,?,?,?,?)',('release-crash',WEEK,'new',MEETING_GROUP,part,'已发送'))
  w.db.commit();await pc.tick(w,AsyncMock());await pc.tick(w,AsyncMock());self.assertEqual(self.verbs(),['create','get'])

 async def test_pending_issue_notifies_administrator_once(self):
  w=self.setup_case();self.publish_pointer(w);bot=AsyncMock()
  with patch('native_calendar.resolve',return_value=([],['待核实名单'])):
   await pc.tick(w,bot);await pc.tick(w,bot)
  bot.send_message.assert_awaited_once();self.assertEqual(bot.send_message.call_args.args[0],ADMIN);self.assertEqual(self.verbs(),[])

 async def test_disabled_policy_preserves_separate_booking_contract(self):
  w=self.setup_case();(Path(w.scheduling.path).parent/'agent_rules.json').write_text('{}','utf-8')
  result=release(w,ADMIN,WEEK);self.assertNotIn('日程已同步',result);self.assertEqual(self.verbs(),[])

 async def test_platform_missing_existing_id_does_not_recreate(self):
  w=self.setup_case(True);self.publish_pointer(w);self.remote.clear();result=pc.sync(w,WEEK,'new')
  self.assertIn('未重新创建',result);self.assertEqual(self.verbs(),['get'])

 async def test_unknown_cancel_reconciles_by_read_without_second_cancel(self):
  w=self.setup_case(True);self.publish_pointer(w);self.modify_snapshot(w,lambda s:s['meetings'][0][1].update(已取消=True));self.fail_read=True
  pc.sync(w,WEEK,'new');self.fail_read=False;pc.sync(w,WEEK,'new')
  self.assertEqual(self.verbs(),['cancel','get','get']);self.assertEqual(w.db.execute('SELECT state FROM native_calendar_links').fetchone()[0],'已取消并核验')

 async def test_approved_post_publication_change_creates_missing_link_after_group(self):
  w=self.setup_case();self.publish_pointer(w,'old')
  w.db.executescript('CREATE TABLE action_reviews(id INTEGER,payload TEXT);CREATE TABLE post_change_commits(action INTEGER,week TEXT,revision TEXT,stage TEXT);CREATE TABLE post_change_requests(action INTEGER,state TEXT);CREATE TABLE post_change_audit(action INTEGER,stage TEXT,payload TEXT);')
  w.db.execute('INSERT INTO action_reviews VALUES(1,?)',(json.dumps({'会议编号':'m'}),));w.db.execute("INSERT INTO post_change_commits VALUES(1,?,?,'待发布')",(WEEK,'new'));w.db.commit()
  from post_publication import complete_publication
  with patch('sync_journal.copy_reviewers',return_value=[]):result=complete_publication(w,1,WEEK,'new')
  self.assertIn('核验1场',result);self.assertEqual(self.verbs(),['create','get']);self.assertEqual(w.db.execute('SELECT revision FROM published_versions').fetchone()[0],'new')

 async def test_approved_change_checks_existing_link_after_successful_group_publication(self):
  w=self.setup_case(True);self.publish_pointer(w,'old')
  w.db.executescript('CREATE TABLE action_reviews(id INTEGER,payload TEXT);CREATE TABLE post_change_commits(action INTEGER,week TEXT,revision TEXT,stage TEXT);CREATE TABLE post_change_requests(action INTEGER,state TEXT);CREATE TABLE post_change_audit(action INTEGER,stage TEXT,payload TEXT);')
  w.db.execute('INSERT INTO action_reviews VALUES(1,?)',(json.dumps({'会议编号':'m'}),));w.db.execute("INSERT INTO post_change_commits VALUES(1,?,?,'待发布')",(WEEK,'new'));w.db.commit()
  from post_publication import complete_publication
  with patch('sync_journal.copy_reviewers',return_value=[]):result=complete_publication(w,1,WEEK,'new')
  self.assertIn('核验1场',result);self.assertEqual(self.verbs(),['get','update','get'])
  first=next(i for i,c in enumerate(self.calls) if c[0][0]=='calendar');self.assertEqual(sum(c[0][0]=='message' for c in self.calls[:first]),2)

 async def test_new_published_revision_checks_changes_without_duplicate_creation(self):
  w=self.setup_case();release(w,ADMIN,WEEK);self.calls.clear()
  s=json.loads(w.db.execute('SELECT payload FROM schedule_runs').fetchone()[0]);s['rows'][0].update(start='15:00',end='16:00')
  w.db.execute('INSERT INTO schedule_runs VALUES(?,?,?,?)',(WEEK,'changed',json.dumps(s),'已发布'));w.db.commit();self.publish_pointer(w,'changed')
  pc.sync(w,WEEK,'changed');self.assertEqual(self.verbs(),['get','update','get']);self.assertEqual(self.remote['schedule_id'],'created-id');self.assertEqual(self.remote['begin_time'],WEEK+' 15:00:00')

if __name__=='__main__':unittest.main()
