import asyncio,copy,json,sqlite3,unittest
from types import SimpleNamespace as N
from unittest.mock import AsyncMock
from scheduling_graph import ADMIN
import bu_week_resolution as r
from bu_materials import archive

class WeekResolution(unittest.TestCase):
 def fixture(self):
  db=sqlite3.connect(':memory:');self.addCleanup(db.close)
  p={'周一日期':'2026-11-23','会议':[{'日期':'2026-11-23','名称':'BU甲','开始':'09:20','结束':'12:00'},{'日期':'2026-11-26','名称':'BU乙','开始':'13:40','结束':'15:30'}],'待核对':['周二09:00附近有待定占位，未提供名称和起止时间']}
  key=archive(db,b'image',[],p,'2026-11-30');return N(db=db,extract=AsyncMock(side_effect=AssertionError('unambiguous correction needs no invented meeting list'))),key,p
 def test_iso_and_chinese_natural_dates_reuse_source(self):
  for text in ['将图片视为2026-11-30当周','将该图更改为2026年11月30当周的BU会议','图中文字1127为登记错误，将图片视为11月30日当周的BU会议']:
   w,key,p=self.fixture();answer=asyncio.run(r.handle(w,ADMIN,'m',text,expected_week='2026-11-30'))
   self.assertIn('已登记为该周',answer);rows=w.db.execute('SELECT meeting_date,title FROM bu_schedule_import ORDER BY meeting_date').fetchall();self.assertEqual(rows[0],('2026-11-30','BU甲'));self.assertEqual(rows[-1],('2026-12-03','BU乙'));self.assertEqual(len(rows),3)
   self.assertEqual(json.loads(w.db.execute('SELECT parsed FROM bu_materials').fetchone()[0]),p)
 def test_caption_enters_same_executor_and_reuses_ocr(self):
  from bu_image import preview
  w,key,p=self.fixture();w.extract=AsyncMock(return_value=p)
  answer=asyncio.run(preview(w,b'fresh-image','2026-11-30',caption='图片日期有误，按2026-11-30当周登记',message_id='mixed',actor=ADMIN,ocr=[]))
  self.assertIn('已登记为该周',answer);self.assertEqual(w.extract.await_count,1);self.assertNotIn('管理员图片说明',w.extract.call_args.args[2])
 def test_repeat_image_does_not_erase_or_regenerate_source(self):
  from bu_image import preview
  w,key,p=self.fixture();answer=asyncio.run(preview(w,b'image','2026-11-30',caption='将图片视为2026-11-30当周',message_id='same-image',actor=ADMIN,ocr=[]))
  self.assertIn('已登记为该周',answer);w.extract.assert_not_awaited();self.assertEqual(json.loads(w.db.execute('SELECT parsed FROM bu_materials WHERE id=?',(key,)).fetchone()[0]),p)
 def test_explicit_week_authority_clears_only_week_question(self):
  w,key,p=self.fixture();p['待核对']+=['原图日期标题与目标周不一致，建议确认来源周登记纠错','某场会议时间待确认']
  shifted=r.shift(p,'2026-11-30');self.assertEqual(shifted['待核对'],[p['待核对'][0],'某场会议时间待确认'])
 def test_structured_placeholder_and_issue_are_one_occupancy(self):
  w,key,p=self.fixture();p['待定占用']=[{'日期':'2026-11-24','名称':'待定','范围':'上午'}]
  rows,issues=r.entries(p);self.assertEqual(len(rows),3);self.assertEqual(issues,[])
 def test_repeated_messages_do_not_reimport(self):
  w,key,p=self.fixture();text='将图片视为2026-11-30当周';asyncio.run(r.handle(w,ADMIN,'a',text));before=w.db.execute('SELECT count(*) FROM bu_import_history').fetchone()[0]
  asyncio.run(r.handle(w,ADMIN,'a',text));asyncio.run(r.handle(w,ADMIN,'b',text));self.assertEqual(w.db.execute('SELECT count(*) FROM bu_import_history').fetchone()[0],before)
 def test_confirmed_projection_survives_latest_adoption(self):
  from bu_latest_policy import adopt
  w,key,p=self.fixture();asyncio.run(r.handle(w,ADMIN,'a','将图片视为2026-11-30当周'));adopt(w,'2026-11-30');self.assertEqual(w.db.execute('SELECT count(*) FROM bu_schedule_import').fetchone()[0],3);self.assertFalse(adopt(w,'2026-11-30'))
 def test_nonadmin_cannot_change_week(self):
  w,key,p=self.fixture();self.assertIsNone(asyncio.run(r.handle(w,'other','a','将图片视为2026-11-30当周')));self.assertFalse(w.db.execute("SELECT 1 FROM sqlite_master WHERE name='bu_schedule_import'").fetchone())
 def test_negative_even_bad_model_candidate_cannot_change(self):
  w,key,p=self.fixture();w.extract=AsyncMock(return_value={'相关':True,'操作':'更正周次','目标周':'2026-11-30','明确授权':True})
  answer=asyncio.run(r.handle(w,ADMIN,'a','不要把图片改为2026-11-30当周'));self.assertIn('未更正',answer);self.assertEqual(w.db.execute('SELECT count(*) FROM bu_week_authority').fetchone()[0],0)
 def test_missing_source_week_can_use_actual_weekday(self):
  p={'周一日期':None,'会议':[{'星期':2,'名称':'周三会','开始':'09:00','结束':'10:00'}],'待核对':[]};out=r.shift(p,'2026-11-30');self.assertEqual(out['会议'][0]['日期'],'2026-12-02')
 def test_cross_source_week_is_not_silently_moved(self):
  w,key,p=self.fixture();p['会议'][0]['日期']='2026-12-01'
  with self.assertRaises(ValueError):r.shift(p,'2026-11-30')
 def test_query_does_not_claim_new_correction_or_write_business(self):
  w,key,p=self.fixture();r.apply(w,ADMIN,'a',key,'2026-11-30','管理员纠正');w.extract=AsyncMock(return_value={'相关':True,'操作':'查询','目标周':'2026-11-30'})
  answer=asyncio.run(r.handle(w,ADMIN,'q','查看11月30日BU日程'));self.assertIn('当前已保存',answer);self.assertEqual(w.db.execute('SELECT count(*) FROM bu_import_history').fetchone()[0],1)
