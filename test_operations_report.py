import json,sqlite3,unittest
from datetime import date
from operations_report import summarize,deadline_date,digest
from scheduling_graph import ADMIN

class SummaryTests(unittest.TestCase):
 def fixture(self):
  rows={};baseline={}
  for key,state,port,deadline,progress in [('A','否','运营','2026-10-01','已完成试点'),('B','延期','运营','2026-11-01','未填报'),('C','需持续跟进','财务','2026-11-15','未填报'),('D','需持续跟进','财务','2026-12-20','本周已回收'),('E','暂不推进','采购','4月24日（模板）','未填报'),('F',None,None,'持续','未填报'),('G','是','安全','2020-01-01','已完成'),('H','已完成','安全','2020-01-02','已完成')]:
   rows[key]={'事项内容':'事项'+key,'责任人':'甲','状态':state,'端口':port,'截止日期':deadline,'_weeks':{'2026-11-30':progress}}
   baseline[key]={**rows[key],'_weeks':{'2026-11-30':'未填报'}}
  return rows,baseline
 def metrics(self,rows=None,baseline=None):
  a,b=self.fixture();return summarize(a if rows is None else rows,b if baseline is None else baseline,date(2026,12,4),'2026-11-30',deadline_year=2026)
 def db(self,rows,baseline=None):
  db=sqlite3.connect(':memory:');self.addCleanup(db.close);db.executescript('CREATE TABLE operations_items(id TEXT,payload TEXT);CREATE TABLE operations_observations(day TEXT,payload TEXT);')
  for key,row in rows.items():db.execute('INSERT INTO operations_items VALUES(?,?)',(key,json.dumps(row)))
  if baseline is not None:db.execute('INSERT INTO operations_observations VALUES(?,?)',('2026-11-30',json.dumps(baseline)))
  db.commit();return db
 def test_counts_have_distinct_scopes(self):
  x=self.metrics();self.assertEqual((x['unfinished'],x['updated'],x['overdue'],x['followup_no_progress']),(6,2,4,1));self.assertEqual(x['ports'],[('运营',2)])
 def test_rank_is_earliest_three_unfinished_only(self):
  self.assertEqual([r['id'] for r in self.metrics()['top_overdue']],['E','A','B'])
 def test_ports_top_three_only_no_double_count(self):
  rows={str(n):{'状态':'否','端口':port,'截止日期':'持续'} for n,port in enumerate(['运营']*5+['安全']*4+['品质']*3+['财务']*2+['运营、物业'])}
  self.assertEqual(self.metrics(rows,{})['ports'],[('运营',5),('安全',4),('品质',3)])
 def test_unchanged_filled_week_is_not_new_progress(self):
  rows,baseline=self.fixture();baseline['A']['_weeks']=dict(rows['A']['_weeks']);self.assertEqual(self.metrics(rows,baseline)['updated'],1)
 def test_progress_does_not_include_finished_items(self):
  x=self.metrics();self.assertEqual(x['updated'],2)
 def test_followup_metric_is_not_all_unupdated_items(self):
  self.assertEqual(self.metrics()['followup_no_progress'],1)
 def test_overdue_uses_date_not_state(self):
  rows={'x':{'状态':'延期','端口':'运营','截止日期':'2026-12-31'},'y':{'状态':'否','端口':'安全','截止日期':'2026-01-01'}};x=self.metrics(rows,{});self.assertEqual(x['overdue'],1);self.assertEqual(x['top_overdue'][0]['id'],'y');self.assertEqual(sum(c for p,c in x['ports']),2)
 def test_deadline_today_is_not_overdue(self):
  self.assertEqual(self.metrics({'x':{'状态':'否','截止日期':'2026-12-04'}},{})['overdue'],0)
 def test_missing_year_does_not_roll_forward(self):
  self.assertEqual(deadline_date('5月30日',2026),date(2026,5,30));self.assertEqual(deadline_date('2027/5/30',2026),date(2027,5,30))
 def test_invalid_or_long_term_deadline_not_in_rank(self):
  for value in [None,'持续','暂不推进','2026-02-30','2026-13-01','']:
   self.assertIsNone(deadline_date(value,2026))
 def test_no_or_fewer_than_three_no_fabricated_entries(self):
  db=self.db({});out=digest(db,date(2026,12,4));self.assertIn('共 0 条未完成',out);self.assertNotIn('1、',out)
  rows={'x':{'事项内容':'唯一事项','状态':'否','截止日期':'2026-01-01'}};out=digest(self.db(rows),date(2026,12,4));self.assertIn('1、唯一事项',out);self.assertNotIn('2、',out)
 def test_monday_previous_week_does_not_read_new_week_progress(self):
  row={'状态':'否','事项内容':'周次测试','截止日期':'2026-12-31','_weeks':{'2026-11-30':'未填报','2026-12-07':'新周推进'}};out=digest(self.db({'x':row},{}),date(2026,12,7),report_week=date(2026,11,30));self.assertIn('其中有进展 0 条',out);self.assertIn('2026-11-30至2026-12-06',out);self.assertIn('事项上周无进展',out)
 def test_missing_data_is_explicit(self):
  rows,baseline=self.fixture();out=digest(self.db(rows,baseline),date(2026,12,4));self.assertIn('无可计算的具体截止日期',out);self.assertIn('含1条暂不推进、1条状态待核实',out);self.assertIn('台账年度2026',out)
 def test_missing_baseline_has_visible_fallback(self):
  rows,_=self.fixture();out=digest(self.db(rows),date(2026,12,4));self.assertIn('历史对比基线不足',out)
 def test_future_report_week_rejected(self):
  with self.assertRaises(ValueError):digest(self.db({}),date(2026,12,4),report_week=date(2026,12,7))
 def test_ranking_stable_after_source_sort_changes(self):
  rows,base=self.fixture();a=self.metrics(rows,base);b=self.metrics(dict(reversed(list(rows.items()))),base);self.assertEqual([r['id'] for r in a['top_overdue']],[r['id'] for r in b['top_overdue']])

class IntentSummaryTests(unittest.TestCase):
 def fixture(self,topics):
  db=sqlite3.connect(':memory:');self.addCleanup(db.close);db.execute('CREATE TABLE meeting_collection(week TEXT,topic TEXT,result TEXT)');db.executemany('INSERT INTO meeting_collection VALUES(?,?,?)',[('2026-11-30',t,'待明确') for t in topics]);db.commit();return db
 def test_four_and_partial_headings_are_truthful(self):
  from meeting_query_scope import collection_summary
  out=collection_summary(self.fixture(['业务决策会','中台运营会','人事会','收缴会']),ADMIN,'2026-11-30',[]);self.assertIn('已收到四个专项核对会议的开展意向：',out)
  out=collection_summary(self.fixture(['业务决策会']),ADMIN,'2026-11-30',[]);self.assertIn('中1个会议的开展意向',out)
 def test_only_four_topics_and_admin_visible(self):
  from meeting_query_scope import collection_summary
  db=self.fixture(['其他专题','业务决策会']);out=collection_summary(db,ADMIN,'2026-11-30',[]);self.assertNotIn('其他专题',out);self.assertEqual(collection_summary(db,'ordinary','2026-11-30',[]),'')

if __name__=='__main__':unittest.main()
