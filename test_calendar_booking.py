import json,sqlite3,unittest
from types import SimpleNamespace as N
from native_calendar import prepare,execute,initialize
from scheduling_graph import ADMIN
from agent_capabilities import context_for

class CalendarBooking(unittest.TestCase):
 def setUp(self):
  self.db=sqlite3.connect(':memory:')
  self.db.executescript('CREATE TABLE meetings(id TEXT,week TEXT,owner TEXT,payload TEXT);CREATE TABLE schedule_runs(week TEXT,revision TEXT);CREATE TABLE verified_contacts(userid TEXT PRIMARY KEY,name TEXT,evidence TEXT);')
  self.db.execute("INSERT INTO schedule_runs VALUES('2026-11-23','new')")
  p={'名称':'示例城市城市收缴会','固定时间':'2026-11-25 13:40','时长分钟':120,'必须参会人':'示例成员006、各财务BP、收缴率低于98.5%的店长、五大高风险责任人','拟用地点':'103'}
  self.db.execute('INSERT INTO meetings VALUES(?,?,?,?)',('collection','2026-11-23',ADMIN,json.dumps(p)))
  self.db.execute('INSERT INTO meetings VALUES(?,?,?,?)',('monthly','2026-11-23',ADMIN,json.dumps({'名称':'示例城市示例业务月度经营会','固定时间':'2026-11-26 15:00','时长分钟':180,'必须参会人':'全体尚未定义部门成员','拟用地点':'平山村校友会馆2楼'})))
  for i,name in enumerate(('示例成员006','示例成员011','示例成员022','示例成员009','示例成员018')):self.db.execute('INSERT INTO verified_contacts VALUES(?,?,?)',('demo-'+str(i),name,'synthetic'))
  self.db.commit();self.calls=[]
  def cli(args):
   self.calls.append(args)
   if args[2]=='create':return {'schedule_id':'demo-schedule'}
   desired=json.loads(self.db.execute('SELECT payload FROM action_reviews ORDER BY id DESC LIMIT 1').fetchone()[0])['日程']
   return {'schedule_list':[{'schedule_id':'demo-schedule',**desired}]}
  self.w=N(db=self.db,ledgers={'运营':N(cli=cli)})
 def tearDown(self):self.db.close()
 def action(self):return json.loads(self.db.execute("SELECT payload FROM action_reviews WHERE kind='创建企业日程' ORDER BY id DESC LIMIT 1").fetchone()[0])
 def test_current_business_source_does_not_require_group_publication(self):
  reply=prepare(self.w,ADMIN,'2026-11-23','collection');p=self.action()
  self.assertIn('核对项',reply);self.assertEqual(p['排布版本'],'new');self.assertEqual(p['日程']['begin_time'],'2026-11-25 13:40:00')
  self.assertEqual(len(p['日程']['attendees']),5);self.assertIn('仅展示',reply);self.assertEqual(self.calls,[])
 def test_unresolved_group_is_blocked_without_partial_creation(self):
  reply=prepare(self.w,ADMIN,'2026-11-23','monthly')
  self.assertIn('未创建',reply);self.assertEqual(self.calls,[])
  self.assertEqual(self.db.execute('SELECT state FROM calendar_booking_blocks').fetchone()[0],'待补充完整名单')
 def test_source_change_invalidates_preview_before_writing(self):
  prepare(self.w,ADMIN,'2026-11-23','collection');p=self.action()
  self.db.execute("UPDATE meetings SET payload='{}' WHERE id='collection'")
  with self.assertRaisesRegex(ValueError,'会议资料已变化'):execute(self.w,ADMIN,p)
  self.assertEqual(self.calls,[])
 def test_create_readback_and_repeated_execution_are_idempotent(self):
  prepare(self.w,ADMIN,'2026-11-23','collection');p=self.action()
  self.assertIn('回读核验',execute(self.w,ADMIN,p));self.assertIn('未重复',execute(self.w,ADMIN,p));self.assertEqual(len(self.calls),2)
 def test_booking_skill_is_loaded_at_live_planner(self):
  loaded=context_for('agent_gateway.handle')['已加载处理流程']
  self.assertIn('calendar-booking',[x['name'] for x in loaded])

if __name__=='__main__':unittest.main()
