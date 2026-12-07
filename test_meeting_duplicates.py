import asyncio,json,sqlite3,unittest
from types import SimpleNamespace as N
from unittest.mock import AsyncMock
from scheduling_graph import ADMIN
import meeting_duplicates as dup
from meeting_identity import catalog,backfill_links,inferred_links
from meeting_edit import resolve

WEEK='2026-11-30'
class DuplicateChecks(unittest.TestCase):
 def fixture(self):
  from meeting_intake import initialize as intake
  from multi_meetings import initialize as drafts
  from meeting_records import initialize as records,revision
  db=sqlite3.connect(':memory:');self.addCleanup(db.close);intake(db);drafts(db);records(db)
  db.execute('CREATE TABLE meetings(id TEXT PRIMARY KEY,week TEXT,owner TEXT,payload TEXT)')
  db.execute('CREATE TABLE verified_contacts(name TEXT,userid TEXT)');db.execute("INSERT INTO verified_contacts VALUES('示例成员016','responsible')")
  for n,time in [(1,'10:30'),(2,'14:30')]:
   p={'会议名称':'同名经营会','预期开会时间':WEEK+' '+time,'负责人':'示例成员016','提报人':'示例成员011','必选参会人':'审批人乙','会议地点':'测试室','预计时长':'30分钟','目标周':WEEK}
   raw=json.dumps(p,ensure_ascii=False);db.execute('INSERT INTO meeting_drafts_v2 VALUES(?,?,?,?,?,?)',(n,'submitter',raw,1,'待核对','seed-'+str(n)));revision(db,n,p,'seed')
  db.commit();calls=[]
  def cli(args):
   p=json.loads(args[-1]);self.assertEqual(p['chat_id'],'responsible');calls.append(p);return {'success':True}
  return N(db=db,ledgers={'运营':N(cli=cli)},extract=AsyncMock()),calls
 def ensure(self,w):return asyncio.run(dup.ensure(w,WEEK))
 def answer(self,w,decision,text,uid='responsible',mid='answer'):
  n=w.db.execute('SELECT inquiry FROM meeting_duplicate_check_inquiries').fetchone()[0]
  w.extract=AsyncMock(return_value={'回复':[{'核对编号':n,'判断':decision,'说明':text}],'剩余请求':''})
  bot=N(send_message=AsyncMock());r=asyncio.run(dup.handle(w,bot,uid,mid,text));return r,bot
 def test_exact_legacy_draft_submission_and_meeting_resolve_as_one(self):
  w,_=self.fixture();w.db.execute('DELETE FROM meeting_drafts_v2 WHERE id=2')
  owner,raw=w.db.execute('SELECT owner,payload FROM meeting_drafts_v2').fetchone()
  w.db.execute("INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(1,?,'会议提报',?,'待管理员核对')",(owner,raw))
  p=json.loads(raw);w.db.execute('INSERT INTO meetings VALUES(?,?,?,?)',('submission-1',WEEK,owner,json.dumps({'名称':p['会议名称'],'固定时间':p['预期开会时间'],'负责人':'示例成员016'})));w.db.commit()
  before=w.db.total_changes;c=catalog(w.db,WEEK);self.assertEqual(len(c),1);self.assertEqual(w.db.total_changes,before)
  target,error=resolve(w.db,ADMIN,WEEK,{'会议名称':'同名经营会'});self.assertIsNone(error);self.assertEqual(target['id'],'submission-1')
  self.assertEqual(backfill_links(w.db,'test'),{1:1});self.assertEqual(backfill_links(w.db,'again'),{})
  self.assertEqual(w.db.execute('SELECT payload FROM meeting_drafts_v2').fetchone()[0],raw)
 def test_name_only_or_multiple_equal_sources_never_infer_identity(self):
  w,_=self.fixture();owner,raw=w.db.execute('SELECT owner,payload FROM meeting_drafts_v2 WHERE id=1').fetchone()
  for n in (1,2):w.db.execute("INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(?,?,'会议提报',?,'待核对')",(n,owner,raw))
  w.db.commit();self.assertEqual(inferred_links(w.db),{});self.assertGreater(len(catalog(w.db,WEEK)),1)
 def test_checks_send_to_responsible_not_submitter_and_are_idempotent(self):
  w,calls=self.fixture();self.ensure(w);self.ensure(w)
  self.assertEqual(len(calls),1);self.assertIn('示例成员016',calls[0]['markdown']['content'])
  self.assertEqual(w.db.execute('SELECT recipient FROM special_inquiries').fetchone()[0],'responsible');self.assertTrue(dup.blocked(w.db,WEEK))
 def test_independent_answer_preserves_both_and_enables_time_locator(self):
  w,calls=self.fixture();self.ensure(w);result,bot=self.answer(w,'独立','两场都要开，上午讨论经营，下午讨论复盘')
  self.assertIn('已确认独立',result['reply']);self.assertFalse(dup.blocked(w.db,WEEK));self.assertEqual(w.db.execute('SELECT COUNT(*) FROM meeting_drafts_v2').fetchone()[0],2)
  target,error=resolve(w.db,ADMIN,WEEK,{'会议名称':'同名经营会','请求':'同名经营会（2026-11-30 10:30）负责人改为审批人乙','变更':{'负责人':'审批人乙'}})
  self.assertIsNone(error);self.assertEqual(target['id'],1)
  target,error=resolve(w.db,ADMIN,WEEK,{'会议名称':'同名经营会','请求':'同名经营会改到2026-11-30 10:30','变更':{'固定时间':WEEK+' 10:30'}});self.assertIsNone(target);self.assertIn('独立同名记录',error)
 def test_duplicate_answer_never_deletes_or_auto_merges(self):
  w,_=self.fixture();self.ensure(w);result,_=self.answer(w,'重复','这两条是重复提报的同一场会')
  self.assertIn('疑似重复待管理员处理',result['reply']);self.assertTrue(dup.blocked(w.db,WEEK));self.assertEqual(w.db.execute('SELECT COUNT(*) FROM meeting_drafts_v2').fetchone()[0],2)
 def test_stale_check_cannot_classify_new_version(self):
  w,_=self.fixture();self.ensure(w)
  p=json.loads(w.db.execute('SELECT payload FROM meeting_drafts_v2 WHERE id=1').fetchone()[0]);p['会议地点']='新版测试室';w.db.execute('UPDATE meeting_drafts_v2 SET payload=? WHERE id=1',(json.dumps(p),));w.db.commit()
  result,_=self.answer(w,'重复','两条重复');self.assertIn('资料已变化',result['reply']);self.assertEqual(w.db.execute('SELECT COUNT(*) FROM special_inquiry_answers').fetchone()[0],0)
 def test_other_person_cannot_answer(self):
  w,_=self.fixture();self.ensure(w);w.extract.reset_mock();result,_=self.answer(w,'重复','两条重复',uid='stranger');self.assertIsNone(result);w.extract.assert_not_awaited()
 def test_confirmation_and_conditional_are_not_duplicate_decisions(self):
  for text in ('确认','如果是重复的就删掉','还不知道是不是重复'):
   with self.subTest(text=text):
    w,_=self.fixture();self.ensure(w);result,_=self.answer(w,'重复',text);self.assertIn('待负责人核对',result['reply']);self.assertEqual(w.db.execute('SELECT COUNT(*) FROM special_inquiry_answers').fetchone()[0],0)
 def test_repeat_answer_is_idempotent(self):
  w,_=self.fixture();self.ensure(w);first,bot=self.answer(w,'独立','两场是不同的独立会议');again=asyncio.run(dup.handle(w,bot,'responsible','answer','两场是不同的独立会议'));self.assertEqual(first,again);self.assertEqual(bot.send_message.await_count,1)
 def test_version_change_stops_old_reminders_and_starts_one_new_check(self):
  w,calls=self.fixture();self.ensure(w);old=w.db.execute('SELECT id FROM special_inquiries').fetchone()[0]
  p=json.loads(w.db.execute('SELECT payload FROM meeting_drafts_v2 WHERE id=1').fetchone()[0]);p['会议地点']='新测试室';w.db.execute('UPDATE meeting_drafts_v2 SET payload=? WHERE id=1',(json.dumps(p),));w.db.commit();self.ensure(w);self.ensure(w)
  self.assertEqual(len(calls),2);self.assertEqual(w.db.execute('SELECT state FROM special_inquiries WHERE id=?',(old,)).fetchone()[0],'排布已变化，待重新核对')
  self.assertEqual(w.db.execute('SELECT state FROM approval_jobs WHERE source=?',('special-'+str(old),)).fetchone()[0],'资料已变化，停止旧核对')
 def test_explicit_id_cannot_bypass_pending_duplicate_check(self):
  w,_=self.fixture();target,error=resolve(w.db,ADMIN,WEEK,{'草稿编号':1});self.assertIsNone(error)
  answer=asyncio.run(dup.guard(w,WEEK,target));self.assertIn('尚未核对',answer);self.assertEqual(w.db.execute('SELECT COUNT(*) FROM special_inquiries').fetchone()[0],1)
 def test_program_vetoes_positive_candidate_for_negative_duplicate_reply(self):
  w,_=self.fixture();self.ensure(w);result,_=self.answer(w,'重复','两场不是重复的')
  self.assertIn('待负责人核对',result['reply']);self.assertTrue(dup.blocked(w.db,WEEK))

