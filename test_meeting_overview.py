import json,sqlite3,unittest
from types import SimpleNamespace as N
from unittest.mock import patch
from scheduling_graph import ADMIN
from meeting_overview import normalize_plan,compose,render,agendas
from durable_plan import display_plan_results

class Overview(unittest.TestCase):
 def fixture(self,parent=True):
  from meeting_intake import initialize
  db=sqlite3.connect(':memory:');self.addCleanup(db.close);initialize(db)
  db.executescript('CREATE TABLE meetings(id TEXT PRIMARY KEY,week TEXT,owner TEXT,payload TEXT);CREATE TABLE verified_contacts(name TEXT,userid TEXT);')
  db.execute("INSERT INTO verified_contacts VALUES('示例成员013','reporter')");db.execute("INSERT INTO verified_contacts VALUES('示例成员016','viewer')")
  for n,title,status in [(1,'测试收缴会','待管理员核对'),(2,'测试经营会','待管理员核对'),(3,'测试迟报会','迟报待最高管理员核对')]:
   f={'会议名称':title,'预期开会时间':'2026-11-30 10:00','必选参会人':'审批人乙','负责人':'示例成员016','目标周':'2026-11-30'}
   db.execute('INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(?,?,?,?,?)',(n,'reporter','会议提报',json.dumps(f),status))
  topic={'目标周':'2026-11-30','业务决策会议事项提报':'测试门店整改方案','需新增参会人':'默认参会人'}
  db.execute('INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(10,?,?,?,?)',('reporter','业务决策会议事项提报',json.dumps(topic),'待核对'))
  if parent:
   f={'会议名称':'示例城市大区业务决策会','负责人':'负责人乙','目标周':'2026-11-30','预期开会时间':'2026-11-30 15:00','必选参会人':'常驻名单','议题':['测试门店整改方案'],'议题来源':[{'来源提报':10,'提报人':'reporter','议题':'测试门店整改方案'}]}
   db.execute('INSERT INTO meeting_submissions(id,sender,kind,fields,status) VALUES(4,?,?,?,?)',('reporter','会议提报',json.dumps(f),'待管理员核对'))
  db.commit();return db
 def rows(self):return [(str(i),'已完成','旧清单',json.dumps({'工具':t,'目标周':'2026-11-30'})) for i,t in enumerate(('提报查询','业务决策事项查询'))]
 def test_combined_groups_and_topics_are_nested_exactly_once_read_only(self):
  db=self.fixture();before=list(db.iterdump());out=display_plan_results(self.rows(),workflow=N(db=db),uid=ADMIN)
  for text in ('会议数量：4场','会议分类：普通会议（3场）','会议分类：业务决策会议','议题1：测试门店整改方案','议题1提报人：示例成员013','会议状态：迟报，尚未纳入排期'):self.assertIn(text,out)
  self.assertEqual(out.count('目标周：'),1);self.assertEqual(out.count('会议名称：示例城市大区业务决策会'),1);self.assertEqual(out.count('测试门店整改方案'),1)
  self.assertGreater(out.index('议题1：'),out.index('会议名称：示例城市大区业务决策会'))
  for word in ('任务','动作','事项类型','旧清单','{','reporter'):self.assertNotIn(word,out)
  self.assertEqual(before,list(db.iterdump()))
 def test_business_pending_status_does_not_invoke_execution_history(self):
  actions=normalize_plan([{'工具':'状态查询','动作编号':'3','依赖':['1']},{'工具':'业务决策事项查询'}],'查询本轮收到的会议和业务决策事项，说明哪些待核对。')
  self.assertEqual(actions[0]['工具'],'提报查询');self.assertEqual(actions[0]['依赖'],['1'])
 def test_explicit_execution_failure_query_is_preserved(self):
  a=[{'工具':'状态查询'}]
  self.assertEqual(normalize_plan(a,'查询会议，并说明上次发送为什么执行失败'),a)
 def test_virtual_parent_does_not_count_as_created_meeting(self):
  db=self.fixture(False);out=display_plan_results(self.rows(),workflow=N(db=db),uid=ADMIN)
  self.assertIn('会议数量：3场',out);self.assertIn('尚未生成整场会议，当前仅收集议题',out);self.assertIn('议题1：测试门店整改方案',out)
 def test_agenda_only_does_not_include_ordinary_meetings(self):
  db=self.fixture();out=display_plan_results(self.rows()[1:],workflow=N(db=db),uid='viewer')
  self.assertNotIn('测试收缴会',out);self.assertIn('会议名称：示例城市大区业务决策会',out);self.assertIn('议题1：测试门店整改方案',out);self.assertNotIn('管理员',out)
 def test_pure_ordinary_query_does_not_add_live_agenda(self):
  db=self.fixture();rows=[('1','已完成','old',json.dumps({'工具':'提报查询','目标周':'2026-11-30','会议名称':'测试经营会'}))]
  out=display_plan_results(rows,workflow=N(db=db),uid=ADMIN);self.assertNotIn('测试门店整改方案',out);self.assertNotIn('测试收缴会',out);self.assertIn('测试经营会',out)
 def test_unverified_agenda_identity_cannot_leak_topics(self):
  db=self.fixture();rows=[('1','已完成','身份尚未核验',self.rows()[1][3])]
  out=display_plan_results(rows,workflow=N(db=db),uid='unknown');self.assertEqual(out,'身份尚未核验')
 def test_formal_topics_and_pending_new_items_remain_distinct(self):
  db=self.fixture();db.executescript('CREATE TABLE schedule_runs(week TEXT,revision TEXT,payload TEXT);CREATE TABLE published_versions(week TEXT,revision TEXT);')
  payload={'meetings':[['m',{'议题':['已发布旧议题']}]],'rows':[]}
  db.execute('INSERT INTO schedule_runs VALUES(?,?,?)',('2026-11-30','A',json.dumps(payload)));db.execute("INSERT INTO published_versions VALUES('2026-11-30','A')");db.commit()
  parent={'会议编号':'m','名称':'业务决策会','时间':'2026-11-30 15:00','参会人':['甲','乙'],'_formal':True}
  out=render(db,ADMIN,'2026-11-30',[parent],agendas(db,ADMIN,'2026-11-30'),include_agenda=True)
  self.assertIn('已发布议题：1项',out);self.assertIn('议题1：已发布旧议题',out);self.assertIn('待核对议题1：测试门店整改方案',out);self.assertIn('参会人：甲、乙',out)
 def test_multiple_decision_meetings_do_not_assign_unknown_topics_arbitrarily(self):
  db=self.fixture();parents=[{'名称':'业务决策会A','时间':'2026-11-30 10:00'},{'名称':'业务决策会B','时间':'2026-12-01 10:00'}]
  out=render(db,ADMIN,'2026-11-30',parents,agendas(db,ADMIN,'2026-11-30'),include_agenda=True)
  self.assertIn('议题归属待核对',out);self.assertEqual(out.count('测试门店整改方案'),1)
 def test_mixed_write_plan_keeps_original_receipts_and_query_snapshot(self):
  db=self.fixture();rows=self.rows()+[('3','待核验','原修改回执',json.dumps({'工具':'修改会议'}))]
  out=display_plan_results(rows,workflow=N(db=db),uid=ADMIN);self.assertIn('原修改回执',out);self.assertNotIn('会议分类：',out)
 def test_rendering_failure_falls_back_without_hiding_receipts(self):
  db=self.fixture();rows=self.rows()
  with patch('meeting_overview.compose',side_effect=RuntimeError('failure')):out=display_plan_results(rows,workflow=N(db=db),uid=ADMIN)
  self.assertIn('旧清单',out)
