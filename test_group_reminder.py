import asyncio,sqlite3,unittest
from datetime import datetime
from types import SimpleNamespace as N
from unittest.mock import AsyncMock
import meeting_group_timer as timer
from meeting_policy import TZ

class GroupReminder(unittest.TestCase):
 def fixture(self):
  d=sqlite3.connect(':memory:');self.addCleanup(d.close);timer.initialize(d);return d,N(send_message=AsyncMock(return_value={'errcode':0,'headers':{'req_id':'fake-confirmed'}}))
 def t(self,day,time):return datetime.fromisoformat(day+'T'+time).replace(tzinfo=TZ)
 def run_at(self,d,b,day,time):asyncio.run(timer.dispatch(d,b,self.t(day,time)))
 def test_thursday_nine_not_early(self):
  d,b=self.fixture();self.run_at(d,b,'2026-11-26','08:59');b.send_message.assert_not_awaited();self.run_at(d,b,'2026-11-26','09:00');self.assertEqual(b.send_message.await_count,1)
 def test_thursday_repeated_scan_is_once(self):
  d,b=self.fixture();self.run_at(d,b,'2026-11-26','09:00');self.run_at(d,b,'2026-11-26','20:00');self.assertEqual(b.send_message.await_count,1)
 def test_friday_has_its_own_slot(self):
  d,b=self.fixture();self.run_at(d,b,'2026-11-26','09:00');self.run_at(d,b,'2026-11-27','09:00');self.assertEqual(b.send_message.await_count,2);self.assertEqual(d.execute("SELECT kind FROM meeting_registration_details WHERE day='2026-11-27'").fetchone()[0],'截止提醒')
 def test_start_friday_coalesces_missed_slots_and_does_not_repeat(self):
  d,b=self.fixture();self.run_at(d,b,'2026-11-27','15:00');self.assertEqual(b.send_message.await_count,1);self.run_at(d,b,'2026-11-27','15:10');self.assertEqual(b.send_message.await_count,1)
  self.assertEqual(d.execute("SELECT COUNT(*) FROM meeting_registration_dispatch WHERE state='已发送'").fetchone()[0],1)
  self.assertEqual(d.execute("SELECT state FROM meeting_registration_dispatch WHERE day='2026-11-26'").fetchone()[0],'已合并至最新提醒')
 def test_start_friday_before_nine_only_catches_thursday(self):
  d,b=self.fixture();self.run_at(d,b,'2026-11-27','08:50');self.assertEqual(b.send_message.await_count,1);self.run_at(d,b,'2026-11-27','09:00');self.assertEqual(b.send_message.await_count,2)
 def test_closed_cycle_is_not_sent(self):
  for day,time in [('2026-11-27','21:00'),('2026-11-28','10:00'),('2026-11-29','10:00')]:
   d,b=self.fixture();self.run_at(d,b,day,time);b.send_message.assert_not_awaited()
 def test_next_week_does_not_replay_history(self):
  d,b=self.fixture();self.run_at(d,b,'2026-11-30','10:00');b.send_message.assert_not_awaited();self.run_at(d,b,'2026-12-03','09:00');self.assertEqual(b.send_message.await_count,1)
 def test_pause_is_respected(self):
  d,b=self.fixture();timer.configure(d,'暂停');self.run_at(d,b,'2026-11-27','10:00');b.send_message.assert_not_awaited()
 def test_unknown_send_is_preserved_not_blindly_retried(self):
  d,b=self.fixture();b.send_message.side_effect=TimeoutError('injected');self.run_at(d,b,'2026-11-26','09:00');self.run_at(d,b,'2026-11-26','10:00');self.assertEqual(b.send_message.await_count,1);self.assertEqual(d.execute('SELECT state FROM meeting_registration_dispatch').fetchone()[0],'发送结果待核对')
 def test_legacy_sent_slot_is_not_replayed(self):
  d,b=self.fixture();d.execute("INSERT INTO meeting_registration_dispatch VALUES('2026-11-26','已发送')");d.commit();self.run_at(d,b,'2026-11-27','10:00');self.assertEqual(b.send_message.await_count,1)
 def test_failed_reply_is_not_claimed_success(self):
  d,b=self.fixture();b.send_message.return_value={'errcode':1};self.run_at(d,b,'2026-11-26','09:00');self.assertEqual(d.execute('SELECT state FROM meeting_registration_dispatch').fetchone()[0],'发送结果待核对')
 def test_content_matches_confirmed_fixed_template(self):
  from notice_template import render
  d,b=self.fixture();self.run_at(d,b,'2026-11-27','10:00');text=b.send_message.call_args.args[1]['markdown']['content'];self.assertEqual(text,render('2026-11-30',self.t('2026-11-27','10:00')).text);self.assertNotIn('补发说明',text)
 def test_timezone_conversion_and_independent_slots(self):
  d,b=self.fixture();asyncio.run(timer.dispatch(d,b,datetime.fromisoformat('2026-11-27T01:00:00+00:00')));self.assertEqual(b.send_message.await_count,1)
