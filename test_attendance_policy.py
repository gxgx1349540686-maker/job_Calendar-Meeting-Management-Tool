import sqlite3,unittest,json
from types import SimpleNamespace as N
from attendance_policy import apply,remove_names,calendar_attendees
from business_identity import defaults
from native_calendar import additional_members,initialize,execute
from scheduling_graph import ADMIN

class AttendancePolicy(unittest.TestCase):
 def test_operations_snapshot_contains_only_fourteen_confirmed_humans(self):
  scope=calendar_attendees('全体店长和大区门店运营部全体','示例城市示例业务月度经营会')
  self.assertEqual(len(scope['names']),14)
  self.assertEqual(len(set(scope['names'])),14)
  self.assertIn('示例成员007',scope['names']);self.assertIn('示例成员019',scope['names'])
  self.assertNotIn('示例成员003',scope['names']);self.assertNotIn('机器人',scope['names'])
  self.assertEqual(scope['display_only'],['全体店长'])
 def test_collection_group_expansion_does_not_change_display(self):
  original='示例成员006、各财务BP、收缴率低于98.5%且企业待收缴大于10万的门店店长、五大高风险收缴进展责任人'
  result=calendar_attendees(original,'示例城市城市收缴会')
  self.assertEqual(result['names'],['示例成员006','示例成员011','示例成员022','示例成员009','示例成员018'])
  self.assertEqual(len(result['display_only']),2)
  self.assertIn('各财务BP',original)
  self.assertEqual(calendar_attendees('各财务BP','其他会议')['names'],['各财务BP'])
 def test_business_and_collection_exclude_ye(self):
  for title in ('示例城市大区业务决策会','示例城市城市收缴会'):
   p=defaults({'名称':title,'必须参会人':'示例成员003、示例成员015、负责人丙','负责人':'示例成员003'},'submitter')
   self.assertEqual(p['必须参会人'],'示例成员015、负责人丙');self.assertEqual(p['负责人'],'示例成员003')
 def test_pan_is_not_permanently_excluded(self):
  self.assertEqual(apply({'会议名称':'下周收缴会','必选参会人':['示例成员003','示例成员015']})['必选参会人'],['示例成员015'])
 def test_regular_template_and_other_meetings_have_distinct_scope(self):
  p={'会议名称':'其他专项会','必选参会人':['示例成员003','负责人丙']}
  self.assertEqual(apply(p)['必选参会人'],['示例成员003','负责人丙'])
  self.assertEqual(apply(p,regular=True)['必选参会人'],['负责人丙'])
 def test_exact_name_and_confirmed_calendar_admin(self):
  self.assertEqual(remove_names('示例成员003（运营）、示例成员003甲、负责人丙',{'示例成员003'}),'示例成员003甲、负责人丙')
  db=sqlite3.connect(':memory:')
  self.assertEqual(additional_members(db,'business',['member']),['member'])
  db.execute('INSERT INTO native_calendar_additions VALUES(?,?,?,?)',('business','admin','管理员','明确同意'))
  self.assertEqual(additional_members(db,'business',['member']),['admin','member'])
  self.assertEqual(additional_members(db,'collection',['member']),['member']);db.close()
 def test_direct_execution_preserves_confirmed_admin(self):
  db=sqlite3.connect(':memory:');initialize(db)
  db.executescript("CREATE TABLE schedule_runs(week TEXT,revision TEXT);INSERT INTO schedule_runs VALUES('2026-11-23','r');")
  db.execute('INSERT INTO native_calendar_additions VALUES(?,?,?,?)',('m',ADMIN,'管理员','明确同意'))
  desired={'subject':'业务决策会','attendees':[{'userid':uid} for uid in sorted(['member',ADMIN])]}
  db.execute('INSERT INTO native_calendar_links VALUES(?,?,?,?,?)',('m','existing',json.dumps(desired,ensure_ascii=False,sort_keys=True),'已核验','r'))
  requested={'subject':'业务决策会','attendees':[{'userid':'member'}]}
  self.assertIn('未重复',execute(N(db=db),ADMIN,{'周一日期':'2026-11-23','排布版本':'r','会议编号':'m','日程':requested}));db.close()

if __name__=='__main__':unittest.main()
