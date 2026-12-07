import unittest,asyncio,json,sqlite3
from types import SimpleNamespace as N
from unittest.mock import AsyncMock,patch
import operations_automation as ops
import operations_followup as followup

class FollowupTests(unittest.TestCase):
 def fixture(self):
  db=sqlite3.connect(':memory:');self.addCleanup(db.close);ops.initialize(db)
  for key,name,person in [('A','服务优化','甲'),('B','巡检整改','乙'),('C','投诉复盘','甲')]:db.execute('INSERT INTO operations_items VALUES(?,?,?)',(key,json.dumps({'事项内容':name,'责任人':person,'截止日期':'2026-12-10'}),'2026-12-01'))
  db.commit();w=N(db=db,extract=AsyncMock());bot=N(send_message=AsyncMock(return_value={'errcode':0}));return w,bot
 def run_handle(self,w,b,actor,text='催办事项',mid='m'):
  with patch.object(ops,'ADMIN','admin'),patch.object(ops,'KNOWN_NAMES',{'leader':'审批人乙'}),patch('special_inquiries.contacts',return_value={'甲':'a','乙':'b'}):return asyncio.run(ops.handle(w,b,actor,mid,text))
 def action(self,kind='催办',item='A',**more):return {'类型':kind,'事项编号':item,'转述':'补齐进展或登记截止2026-12-11',**more}
 def plan(self,w,actions):w.extract.return_value={'动作':actions}
 def replies(self,w,keys,kind='已更新'):w.extract.return_value={'回复':[{'核对编号':key,'类型':kind,'转述':'本人明确反馈'} for key in keys]}
 def test_item_identity_in_every_actual_message(self):
  w,b=self.fixture();self.plan(w,[self.action(),self.action('调整','B')]);self.run_handle(w,b,'admin')
  self.assertIn('服务优化',b.send_message.call_args_list[0].args[1]['markdown']['content']);self.assertIn('巡检整改',b.send_message.call_args_list[1].args[1]['markdown']['content'])
 def test_same_item_two_actions_one_reply_completes_both(self):
  w,b=self.fixture();self.plan(w,[self.action(),self.action('调整')]);self.run_handle(w,b,'admin');self.replies(w,['m:0','m:1']);self.run_handle(w,b,'a','两项都完成','r')
  self.assertEqual(w.db.execute("SELECT count(*) FROM operations_requests WHERE state='已回复'").fetchone()[0],2);self.assertEqual([x.args[0] for x in b.send_message.call_args_list],['a','a','admin','admin'])
 def test_multi_items_same_owner_one_reply(self):
  w,b=self.fixture();self.plan(w,[self.action(),self.action(item='C')]);self.run_handle(w,b,'admin');self.replies(w,['m:0','m:1']);self.run_handle(w,b,'a','两项已更新','r');self.assertEqual(w.db.execute("SELECT count(*) FROM operations_requests WHERE state='已回复'").fetchone()[0],2)
 def test_partial_reply_does_not_confirm_other_task(self):
  w,b=self.fixture();self.plan(w,[self.action(),self.action(item='C')]);self.run_handle(w,b,'admin');self.replies(w,['m:0']);self.run_handle(w,b,'a','仅服务优化完成','r');self.assertEqual(dict(w.db.execute('SELECT id,state FROM operations_requests')),{'m:0':'已回复','m:1':'待回复'})
 def test_cross_person_reply_id_rejected(self):
  w,b=self.fixture();self.plan(w,[self.action(),self.action(item='B')]);self.run_handle(w,b,'admin');self.replies(w,['m:1']);self.run_handle(w,b,'a','确认','r');self.assertEqual(w.db.execute("SELECT count(*) FROM operations_requests WHERE state='已回复'").fetchone()[0],0)
 def test_history_sent_to_model_and_background_has_no_effect(self):
  w,b=self.fixture();w.extract.return_value={'相关':True,'动作':[]};self.run_handle(w,b,'admin','它指巡检整改，事项背景不要执行','background');b.send_message.assert_not_awaited();self.plan(w,[self.action('调整','B')]);self.run_handle(w,b,'admin','把它的截止调整到2026-12-11','next');ctx=w.extract.call_args.args[2];self.assertIn('巡检整改',str(ctx['最近事项对话']));self.assertEqual(b.send_message.call_args.args[0],'b')
 def conditional(self,w):self.plan(w,[self.action('核对',动作编号='ask',转述='是否可行'),self.action('调整',动作编号='change',依赖动作=['ask'],触发条件='同意')])
 def test_dependency_not_sent_before_explicit_agreement(self):
  w,b=self.fixture();self.conditional(w);self.run_handle(w,b,'admin','先核对，回复可行后再调整');self.assertEqual(b.send_message.await_count,1);self.replies(w,['m:0'],'同意');self.run_handle(w,b,'a','可行，同意调整','r');self.assertEqual(b.send_message.await_count,3);self.assertIn('调整事项',b.send_message.call_args.args[1]['markdown']['content'])
 def test_acknowledgement_cannot_unlock_condition(self):
  w,b=self.fixture();self.conditional(w);self.run_handle(w,b,'admin');self.replies(w,['m:0'],'同意');self.run_handle(w,b,'a','收到','r');self.assertEqual(b.send_message.await_count,1)
 def test_conditional_positive_does_not_unlock(self):
  w,b=self.fixture();self.conditional(w);self.run_handle(w,b,'admin');self.replies(w,['m:0'],'同意');self.run_handle(w,b,'a','如果资源到位再同意','r');self.assertEqual(b.send_message.await_count,1)
 def test_rejection_stops_child(self):
  w,b=self.fixture();self.conditional(w);self.run_handle(w,b,'admin');self.replies(w,['m:0'],'拒绝');self.run_handle(w,b,'a','不可行','r');self.assertEqual(w.db.execute("SELECT state FROM operations_requests WHERE id='m:1'").fetchone()[0],'条件未满足')
 def test_timeout_stops_child(self):
  w,b=self.fixture();self.conditional(w);self.run_handle(w,b,'admin');w.db.execute("UPDATE operations_requests SET state='超时停止待负责人指示' WHERE id='m:0'");w.db.commit();asyncio.run(followup.execute_ready(w,b,ops.deliver));self.assertEqual(w.db.execute("SELECT state FROM operations_requests WHERE id='m:1'").fetchone()[0],'条件未满足')
 def test_bad_dependency_cannot_execute(self):
  w,b=self.fixture();self.plan(w,[self.action('调整',依赖动作=['unknown'],触发条件='同意')]);answer=self.run_handle(w,b,'admin');b.send_message.assert_not_awaited();self.assertIn('前置条件',answer)
 def test_missing_encoded_condition_is_not_immediate_adjustment(self):
  w,b=self.fixture();self.plan(w,[self.action('核对'),self.action('调整')]);self.run_handle(w,b,'admin','只有回复可行后再调整');self.assertEqual(b.send_message.await_count,1)
 def test_unknown_middle_item_does_not_block_independent_third(self):
  w,b=self.fixture();self.plan(w,[self.action(),self.action('调整','B'),self.action(item='C')]);calls=[]
  async def send(recipient,body):
   calls.append(recipient)
   if len(calls)==2:raise TimeoutError('injected unknown')
   return {'errcode':0}
  b.send_message.side_effect=send;answer=self.run_handle(w,b,'admin');self.assertEqual(calls,['a','b','a']);self.assertIn('发送结果待核对',answer);self.run_handle(w,b,'admin');self.assertEqual(calls,['a','b','a']);self.assertEqual(w.extract.await_count,1)
 def test_clarification_survives_partial_execution(self):
  w,b=self.fixture();w.extract.return_value={'动作':[self.action()], '待澄清':'请说明另外哪一项'};answer=self.run_handle(w,b,'admin');self.assertIn('已发送',answer);self.assertIn('另外哪一项',answer)
 def test_unknown_contact_keeps_known_action(self):
  w,b=self.fixture();self.plan(w,[self.action(),self.action('新增','',责任人='丙',事项名称='新事项')]);answer=self.run_handle(w,b,'admin');self.assertEqual(b.send_message.await_count,1);self.assertIn('丙账号尚未核实',answer)
 def test_no_direct_business_item_update(self):
  w,b=self.fixture();before=w.db.execute('SELECT * FROM operations_items').fetchall();self.plan(w,[self.action('调整')]);self.run_handle(w,b,'admin');self.assertEqual(w.db.execute('SELECT * FROM operations_items').fetchall(),before)
 def test_duplicate_owner_reply_does_not_notify_again(self):
  w,b=self.fixture();self.plan(w,[self.action()]);self.run_handle(w,b,'admin');self.replies(w,['m:0']);self.run_handle(w,b,'a','已更新','r');count=b.send_message.await_count;self.run_handle(w,b,'a','已更新','r');self.assertEqual(b.send_message.await_count,count)
 def test_message_id_content_conflict_not_reexecuted(self):
  w,b=self.fixture();self.plan(w,[self.action()]);self.run_handle(w,b,'admin');answer=self.run_handle(w,b,'admin','调整另一项','m');self.assertEqual(b.send_message.await_count,1);self.assertIn('不一致',answer)
 def test_ready_child_survives_reconnect(self):
  w,b=self.fixture();self.conditional(w);self.run_handle(w,b,'admin');w.db.execute("UPDATE operations_requests SET state='已回复' WHERE id='m:0'");w.db.execute('INSERT INTO operations_reply_decisions VALUES(?,?,?,?)',('m:0','r','同意','本人同意'));w.db.commit();asyncio.run(followup.execute_ready(w,b,ops.deliver));asyncio.run(followup.execute_ready(w,b,ops.deliver));self.assertEqual(b.send_message.await_count,2)

 def test_new_owner_during_wait_does_not_receive_old_authorization(self):
  w,b=self.fixture();self.conditional(w);self.run_handle(w,b,'admin');row=json.loads(w.db.execute("SELECT payload FROM operations_items WHERE id='A'").fetchone()[0]);row['责任人']='乙';w.db.execute("UPDATE operations_items SET payload=? WHERE id='A'",(json.dumps(row),));w.db.commit();self.replies(w,['m:0'],'同意');self.run_handle(w,b,'a','可行','r');self.assertEqual(b.send_message.await_count,2);self.assertEqual(w.db.execute("SELECT state FROM operations_requests WHERE id='m:1'").fetchone()[0],'资料已变化待核对')
 def test_unrelated_reply_does_not_swallow_admin_new_instruction(self):
  w,b=self.fixture();row=json.loads(w.db.execute("SELECT payload FROM operations_items WHERE id='A'").fetchone()[0]);row['责任人']='管理员本人';w.db.execute("UPDATE operations_items SET payload=? WHERE id='A'",(json.dumps(row),));w.db.commit();followup.prepare(w.db,'admin','first','催办事项',{'动作':[self.action()]},{'A':row},{'管理员本人':'admin'},'admin')
  asyncio.run(followup.execute_ready(w,b,ops.deliver));w.extract.side_effect=[{'回复':[]},{'动作':[self.action(item='B')]}];answer=self.run_handle(w,b,'admin','催办巡检事项','next');self.assertIn('巡检整改',answer)

 def test_promise_is_not_recorded_as_completed(self):
  w,b=self.fixture();self.plan(w,[self.action()]);self.run_handle(w,b,'admin');self.replies(w,['m:0']);self.run_handle(w,b,'a','我稍后会更新','r');self.assertEqual(w.db.execute("SELECT state FROM operations_requests WHERE id='m:0'").fetchone()[0],'待回复');self.assertEqual(b.send_message.await_count,1)

 def test_feedback_displays_business_action_not_internal_message_id(self):
  w,b=self.fixture();self.plan(w,[self.action()]);self.run_handle(w,b,'admin',mid='internal-platform-message');self.replies(w,['internal-platform-message:0']);self.run_handle(w,b,'a','已更新','r');body=b.send_message.call_args.args[1]['markdown']['content'];self.assertNotIn('internal-platform-message',body);self.assertIn('催办反馈',body)

if __name__=='__main__':unittest.main()
