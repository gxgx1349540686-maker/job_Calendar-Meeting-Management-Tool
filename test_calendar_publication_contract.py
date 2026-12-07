"""Explicit bookings remain available; automatic publication sync is policy gated."""
import json,sqlite3,tempfile,unittest,shutil
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import patch
from scheduling_graph import ADMIN
import native_calendar

WEEK='2026-12-07'
class CalendarPublicationContract(unittest.TestCase):
 def fixture(self,linked=False):
  folder=Path(self.enterContext(tempfile.TemporaryDirectory()));db=sqlite3.connect(':memory:');self.addCleanup(db.close)
  p={'名称':'验证会议','负责人':'审批人乙','必须参会人':'核验人员甲','拟用地点':'103'}
  row={'id':'m','title':'验证会议','date':WEEK,'start':'14:00','end':'15:00','room':'103','attendees':'核验人员甲'}
  state={'week':WEEK,'rows':[row],'meetings':[['m',p]],'blocks':[],'issues':[],'rules':{}}
  db.executescript('CREATE TABLE meetings(id TEXT,week TEXT,owner TEXT,payload TEXT);CREATE TABLE schedule_runs(week TEXT,revision TEXT,payload TEXT,status TEXT);CREATE TABLE schedule_admin_confirmations(week TEXT,revision TEXT);CREATE TABLE schedule_review_queue(week TEXT,revision TEXT,role TEXT,state TEXT);')
  db.execute('INSERT INTO meetings VALUES(?,?,?,?)',('m',WEEK,ADMIN,json.dumps(p)));db.execute('INSERT INTO schedule_runs VALUES(?,?,?,?)',(WEEK,'new',json.dumps(state),'待确认'));db.execute('INSERT INTO schedule_admin_confirmations VALUES(?,?)',(WEEK,'new'))
  for role in ('部门领导','组织负责人'):db.execute("INSERT INTO schedule_review_queue VALUES(?,?,?,'已通过')",(WEEK,'new',role))
  native_calendar.initialize(db)
  remote={'schedule_id':'existing-calendar','subject':'旧会议','begin_time':WEEK+' 13:00:00','end_time':WEEK+' 14:00:00','location':'102','description':'旧说明','attendees':[{'userid':'demo-a'},{'userid':'demo-b'}]}
  if linked:db.execute('INSERT INTO native_calendar_links VALUES(?,?,?,?,?)',('m','existing-calendar',json.dumps({k:v for k,v in remote.items() if k!='schedule_id'}),'已核验','old'))
  db.commit();calls=[]
  def cli(args):
   calls.append(args[:3])
   if args[:2]==['media','upload']:return {'media_id':'local-test-image'}
   if args[:2]==['message','aibot']:return {'success':True}
   if args[2]=='update':
    changes=json.loads(args[-1]);self.assertEqual(changes['schedule_id'],'existing-calendar')
    for key in ('subject','begin_time','end_time','location','description'):
     if key in changes:remote[key]=changes[key]
    attendees={x['userid'] for x in remote['attendees']};attendees|={x['userid'] for x in changes.get('add_attendees',[])};attendees-={x['userid'] for x in changes.get('remove_attendees',[])};remote['attendees']=[{'userid':u} for u in sorted(attendees)];return {'success':True}
   if args[2]=='get':return {'schedule_list':[dict(remote)]}
   raise AssertionError('Unexpected calendar creation or operation')
  (folder/'templates').mkdir();shutil.copy2(Path(__file__).parent/'templates/group-message-format.json',folder/'templates/group-message-format.json')
  return N(db=db,scheduling=N(path=folder/'workflow.db'),ledgers={'运营':N(cli=cli)}),calls,remote
 def test_group_publication_without_auto_sync_policy_does_not_create_calendar(self):
  from publication_bundle import release
  w,calls,_=self.fixture();result=release(w,ADMIN,WEEK)
  self.assertIn('均已发送会议群',result);self.assertFalse(any(c[0]=='calendar' for c in calls));self.assertEqual(w.db.execute('SELECT count(*) FROM native_calendar_links').fetchone()[0],0)
 def test_sync_without_existing_link_does_not_create_one(self):
  w,calls,_=self.fixture();self.assertEqual(native_calendar.sync_existing(w,WEEK,'new','m'),'');self.assertEqual(calls,[]);self.assertEqual(w.db.execute('SELECT count(*) FROM native_calendar_links').fetchone()[0],0)
 def test_existing_link_updates_same_calendar_and_verifies_readback(self):
  w,calls,remote=self.fixture(True)
  with patch('native_calendar.resolve',return_value=(['demo-a'],[])):
   result=native_calendar.sync_existing(w,WEEK,'new','m');self.assertIn('回读核验',result)
   before=len(calls);again=native_calendar.sync_existing(w,WEEK,'new','m');self.assertIn('未重复邀请',again);self.assertEqual(len(calls),before)
  self.assertEqual([c[2] for c in calls],['update','get']);self.assertEqual(remote['begin_time'],WEEK+' 14:00:00');self.assertEqual(remote['location'],'103');self.assertEqual(remote['attendees'],[{'userid':'demo-a'}])
 def test_unknown_calendar_sync_blocks_group_announcement_without_retry(self):
  from post_publication import complete_publication
  w,_,_=self.fixture(True)
  w.db.executescript('CREATE TABLE action_reviews(id INTEGER,payload TEXT);CREATE TABLE post_change_commits(action INTEGER,week TEXT,revision TEXT,stage TEXT);CREATE TABLE published_versions(week TEXT,revision TEXT);');w.db.execute('INSERT INTO action_reviews VALUES(1,?)',(json.dumps({'会议编号':'m'}),));w.db.execute('INSERT INTO published_versions VALUES(?,?)',(WEEK,'old'));w.db.commit()
  with patch('native_calendar.sync_existing',side_effect=TimeoutError('isolated unknown calendar result')) as calendar,patch('publication_bundle.send') as group:
   with self.assertRaises(TimeoutError):complete_publication(w,1,WEEK,'new')
   with self.assertRaises(ValueError):complete_publication(w,1,WEEK,'new')
   calendar.assert_called_once();group.assert_not_called()
  self.assertEqual(w.db.execute('SELECT revision FROM published_versions').fetchone()[0],'old')
