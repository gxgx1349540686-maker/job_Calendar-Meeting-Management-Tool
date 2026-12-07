import asyncio,json,sqlite3,unittest
from datetime import datetime
from types import SimpleNamespace as N
from unittest.mock import AsyncMock
from notice_template import render
from meeting_policy import TZ,submission_deadline
from scheduling_graph import ADMIN
import meeting_group_timer as timer
from registration_notice import send

class NoticeTemplate(unittest.TestCase):
 def t(self):return datetime(2026,11,27,16,tzinfo=TZ)
 def test_exact_user_format_with_confirmed_friday(self):
  expected='【会议信息登记提醒】\n\n各位好，现收集下周需召开的会议。请按以下格式，将会议信息私发给我（中台事项管理）。\n\n会议名称：XX\n负责人：XX\n必选参会人：XX（如沿用历史会议的参会人，请注明原会议名称）\n预期开会时间：2026xxxx\n预计时长：XX 分钟\n\n【补充】\n业务决策会议事项提报请按以下格式发送\n业务决策会议事项提报：xxx\n需新增参会人：xxx\n\n请各位于本周五 21:00 前提交。\n\n中台事项管理在线时间为 9:00–21:00。'
  self.assertEqual(render('2026-11-30',self.t()).text,expected)
 def test_scheduled_and_manual_use_identical_body(self):
  d=sqlite3.connect(':memory:');self.addCleanup(d.close);timer.initialize(d);bot=N(send_message=AsyncMock(return_value={'errcode':0}));asyncio.run(timer.dispatch(d,bot,self.t()));auto=bot.send_message.call_args.args[1]['markdown']['content'];sent=[]
  def cli(args):sent.append(json.loads(args[-1]));return {'success':True}
  w=N(db=d,ledgers={'运营':N(cli=cli)});send(w,ADMIN,'one','2026-11-30',current=self.t());self.assertEqual(sent[0]['markdown']['content'],auto)
  self.assertEqual(d.execute('SELECT COUNT(DISTINCT template_hash) FROM meeting_notice_template_usage').fetchone()[0],1)
 def test_explicit_other_target_week_is_not_wrongly_called_next_week(self):
  text=render('2026-12-07',self.t()).text;self.assertIn('2026-12-07当周',text);self.assertIn('12月04日（周五）',text)
 def test_deadline_policy_remains_friday(self):
  deadline=submission_deadline('2026-11-30');self.assertEqual(deadline.weekday(),4);self.assertEqual(deadline.hour,21)
