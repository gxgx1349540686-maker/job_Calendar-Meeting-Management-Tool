import asyncio,copy,json,os,sqlite3,unittest
from types import SimpleNamespace as N
from unittest.mock import patch
from decision_agenda_query import query,normalize_action,normalize_plan
from agent_gateway import execute_action,context_for_action

class AgendaQueries(unittest.TestCase):
 def fixture(self):
  db=sqlite3.connect(':memory:');self.addCleanup(db.close)
  db.executescript('CREATE TABLE verified_contacts(name TEXT,userid TEXT);CREATE TABLE meeting_submissions(id INTEGER PRIMARY KEY,sender TEXT,kind TEXT,fields TEXT,status TEXT);CREATE TABLE meetings(id TEXT,week TEXT,owner TEXT,payload TEXT);')
  db.executemany('INSERT INTO verified_contacts VALUES(?,?)',[('负责人乙','viewer'),('示例成员013','reporter'),('负责人丙','second')])
  self.add(db,1,'业务决策会议事项提报',{'目标周':'2026-11-30','业务决策会议事项提报':'测试门店整改方案','需新增参会人':'默认参会人'})
  self.add(db,2,'会议提报',{'目标周':'2026-11-30','会议名称':'测试经营会','必选参会人':'负责人乙'})
  self.add(db,3,'业务决策会议事项提报',{'目标周':'2026-11-23','业务决策会议事项提报':'上周事项'})
  self.add(db,4,'业务决策会议事项提报',{'目标周':'2026-11-30','业务决策会议事项提报':'已撤回事项'},status='已撤回')
  return db
 def add(self,db,n,kind,fields,status='待核对',sender='reporter'):
  db.execute('INSERT INTO meeting_submissions VALUES(?,?,?,?,?)',(n,sender,kind,json.dumps(fields,ensure_ascii=False),status));db.commit()
 def test_screenshot_only_returns_target_week_agenda_and_submitter(self):
  db=self.fixture();answer=query(db,'viewer','2026-11-30')
  for word in ('事项数量：1项','事项内容：测试门店整改方案','提报人：示例成员013','新增参会人：无，沿用会议常驻名单'):self.assertIn(word,answer)
  for word in ('测试经营会','上周事项','已撤回事项','reporter','{'):self.assertNotIn(word,answer)
 def test_query_is_read_only(self):
  db=self.fixture();before=list(db.iterdump());query(db,'viewer','2026-11-30');self.assertEqual(list(db.iterdump()),before)
 def test_no_agenda_does_not_fall_back_to_ordinary_meetings(self):
  db=self.fixture();db.execute("DELETE FROM meeting_submissions WHERE kind='业务决策会议事项提报'");db.commit();answer=query(db,'viewer','2026-11-30')
  self.assertIn('暂无已提报的业务决策会议事项',answer);self.assertNotIn('测试经营会',answer)
 def test_unverified_identity_cannot_read_topics(self):
  answer=query(self.fixture(),'unknown','2026-11-30');self.assertNotIn('测试门店整改方案',answer);self.assertIn('身份尚未核验',answer)
 def test_explicit_extra_attendees_are_preserved(self):
  db=self.fixture();self.add(db,5,'业务决策会议事项提报',{'目标周':'2026-11-30','业务决策会议事项提报':'资产方案','需新增参会人':'示例成员006、负责人丙'});answer=query(db,'viewer','2026-11-30')
  self.assertIn('新增参会人：示例成员006、负责人丙',answer);self.assertIn('事项数量：2项',answer)
 def test_same_topic_different_submitters_keep_their_sources(self):
  db=self.fixture();self.add(db,5,'业务决策会议事项提报',{'目标周':'2026-11-30','业务决策会议事项提报':'测试门店整改方案','需新增参会人':'默认参会人'},sender='second')
  answer=query(db,'viewer','2026-11-30');self.assertIn('事项数量：2项',answer);self.assertIn('提报人：负责人丙',answer);self.assertIn('提报人：示例成员013',answer)
 def test_identical_physical_records_are_not_displayed_twice(self):
  db=self.fixture();self.add(db,5,'业务决策会议事项提报',{'目标周':'2026-11-30','业务决策会议事项提报':'测试门店整改方案','需新增参会人':'默认参会人'})
  self.assertEqual(query(db,'viewer','2026-11-30').count('事项内容：测试门店整改方案'),1)
 def test_member_does_not_see_internal_admin_review_state(self):
  db=self.fixture();db.execute("UPDATE meeting_submissions SET status='迟报待最高管理员核对' WHERE id=1");db.commit()
  self.assertNotIn('管理员',query(db,'viewer','2026-11-30'))
 def test_dedicated_tool_is_read_only_mode_compatible(self):
  db=self.fixture();w=N(db=db)
  with patch.dict(os.environ,{'MEETING_ACCEPTANCE_MODE':'read_only'}):
   answer=asyncio.run(execute_action(w,'viewer','m','查看业务决策会议事项',{'工具':'业务决策事项查询'},{'目标周':'2026-11-30'},None))[0]
  self.assertIn('测试门店整改方案',answer)
 def test_observed_legacy_tool_selection_is_repaired_without_schedule_dependency(self):
  db=self.fixture();w=N(db=db);action={'工具':'提报查询','请求':'查看下周所有业务决策会议事项'}
  context=context_for_action(db,'viewer',action,'2026-11-30');answer=asyncio.run(execute_action(w,'viewer','m',action['请求'],action,context,None))[0]
  self.assertIn('测试门店整改方案',answer);self.assertNotIn('测试经营会',answer)
 def test_multi_query_subtasks_do_not_steal_each_others_scope(self):
  db=self.fixture();raw='查看业务决策事项，同时查看普通会议';actions=normalize_plan([{'动作编号':'1','工具':'提报查询','请求':'查看下周业务决策事项'},{'动作编号':'2','工具':'提报查询','请求':'查看下周普通会议'}],raw)
  self.assertEqual([a['工具'] for a in actions],['业务决策事项查询','提报查询'])
  answers=[asyncio.run(execute_action(N(db=db),'viewer',str(i),raw,a,{'目标周':'2026-11-30'},None))[0] for i,a in enumerate(actions)]
  self.assertIn('测试门店整改方案',answers[0]);self.assertNotIn('测试经营会',answers[0]);self.assertIn('测试经营会',answers[1]);self.assertNotIn('测试门店整改方案',answers[1])
 def test_ambiguous_combined_query_does_not_return_wrong_scope(self):
  value=normalize_action({'工具':'提报查询','请求':'查看业务决策事项和普通会议'})
  self.assertIn('_query_scope_error',value)
 def test_explicit_negative_does_not_force_agenda_scope(self):
  action=normalize_action({'工具':'提报查询'},'不要查业务决策议题，只查普通会议')
  self.assertEqual(action['工具'],'提报查询');self.assertNotIn('_query_scope_error',action)
