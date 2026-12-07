import asyncio,copy,json,sqlite3,unittest
from types import SimpleNamespace as N
from agent_gateway import execute_action
from durable_plan import display_plan_results
from meeting_query_reply import meeting_reply

class QueryReplies(unittest.TestCase):
 def test_user_example_reads_as_plain_language_and_hides_internal_state(self):
  facts={'目标周':'2026-11-30','展示状态':'草稿，尚未公布','会议':[],'其他未发布会议':[{'名称':'测试经营会','时间':'2026-11-30 10:30','参会人':'负责人乙','负责人':'示例成员011','提报编号':1,'阶段':'待管理员核对','名称已确认':True},{'名称':'测试收缴会','参会人':'示例成员006、审批人乙','负责人':'示例成员011','草稿编号':2,'名称已确认':False}]}
  before=copy.deepcopy(facts);answer=meeting_reply(facts)
  for value in ('2场','会议时间：11月30日（周一） 10:30','参会人：负责人乙','参会人：示例成员006、审批人乙','会议时间：待补充','名称确认：待与提报人确认'):self.assertIn(value,answer)
  self.assertTrue(all('：' in line for line in answer.splitlines() if line))
  for value in ('{','null','提报编号','草稿编号','待管理员'):self.assertNotIn(value,answer)
  self.assertEqual(facts,before)
 def test_official_and_pending_changes_stay_distinct(self):
  answer=meeting_reply({'目标周':'2026-11-30','展示状态':'正式已公布；资料已修改，本排布待更新','资料待同步':True,'会议':[{'名称':'正式会议','日期':'2026-11-30','开始':'10:00','结束':'11:00','参会人':'甲','已登记待同步修改':{'固定时间':'2026-12-01 14:00'}}],'其他未发布会议':[{'名称':'另一草稿','时间':None}]})
  self.assertIn('会议状态：正式已公布',answer);self.assertIn('尚未正式公布',answer);self.assertIn('时间修改尚未同步',answer);self.assertIn('10:00—11:00',answer)
 def test_both_query_tools_use_same_text_without_mutating_business(self):
  db=sqlite3.connect(':memory:');self.addCleanup(db.close)
  db.executescript('CREATE TABLE meetings(id TEXT,week TEXT,owner TEXT,payload TEXT);CREATE TABLE meeting_drafts_v2(id INTEGER,owner TEXT,payload TEXT,name_checked INTEGER,state TEXT);')
  db.execute('INSERT INTO meeting_drafts_v2 VALUES(1,?,?,0,?)',('u',json.dumps({'会议名称':'测试收缴会','必选参会人':'示例成员006、审批人乙','目标周':'2026-11-30'}),'草稿'));db.commit()
  from meeting_intake import initialize
  initialize(db);before=list(db.iterdump());w=N(db=db);context={'目标周':'2026-11-30'};answers=[]
  for tool in ('会议查询','提报查询'):answers.append(asyncio.run(execute_action(w,'u','m','查所有会议',{'工具':tool},context,None))[0])
  self.assertEqual(answers[0],answers[1]);self.assertEqual(before,list(db.iterdump()))
  rows=[(str(i),'已完成',a,json.dumps({'工具':tool})) for i,(a,tool) in enumerate(zip(answers,('会议查询','提报查询')))]
  self.assertEqual(display_plan_results(rows).count('测试收缴会'),1)
 def test_deduplication_does_not_hide_write_receipts(self):
  rows=[('1','待核验','写入待核验',json.dumps({'工具':'修改会议'})),('2','待核验','写入待核验',json.dumps({'工具':'修改会议'}))]
  self.assertEqual(display_plan_results(rows).count('写入待核验'),2)
