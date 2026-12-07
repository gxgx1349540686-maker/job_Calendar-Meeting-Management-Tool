import ast,asyncio,json,sqlite3,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace as N,MethodType
from unittest.mock import patch
from agent_capabilities import TOOLS,context_for,validate,ROOT
from meeting_fields import default_duration
from publication_bundle import send,supplement_text
from workflow import Workflow
from scheduling_graph import ADMIN

class Contracts(unittest.TestCase):
 def fixture(self,folder):
  db=sqlite3.connect(':memory:');db.executescript('CREATE TABLE schedule_runs(week TEXT,revision TEXT,payload TEXT,status TEXT);CREATE TABLE schedule_admin_confirmations(week TEXT,revision TEXT);CREATE TABLE published_versions(week TEXT,revision TEXT);')
  state={'week':'2026-11-23','meetings':[],'blocks':[],'rows':[],'issues':[]}
  db.execute('INSERT INTO schedule_runs VALUES(?,?,?,?)',('2026-11-23','r1',json.dumps(state),'已发布'));db.execute("INSERT INTO schedule_admin_confirmations VALUES('2026-11-23','r1')");db.execute("INSERT INTO published_versions VALUES('2026-11-23','r1')");db.commit()
  path=Path(folder);(path/'templates').mkdir();(path/'templates/group-message-format.json').write_bytes((ROOT/'templates/group-message-format.json').read_bytes())
  return N(db=db,scheduling=N(path=path/'workflow.db'),ledgers={})
 def test_registry_matches_implemented_tools(self):
  tree=ast.parse((ROOT/'agent_gateway.py').read_text(encoding='utf-8'))
  branches={n.comparators[0].value for n in ast.walk(tree) if isinstance(n,ast.Compare) and isinstance(n.left,ast.Name) and n.left.id=='tool' and len(n.ops)==1 and isinstance(n.ops[0],ast.Eq) and isinstance(n.comparators[0],ast.Constant)}
  self.assertEqual(set(TOOLS),branches)
 def test_skills_are_loaded_with_relevant_rules(self):
  self.assertEqual(validate()['处理流程数量'],7)
  self.assertEqual(context_for('review_feedback.handle')['已加载处理流程'][0]['name'],'review-and-publish')
  self.assertEqual(context_for('admin_handoff.handle')['已加载处理流程'][0]['name'],'admin-handoff')
 def test_single_week_exceptions_do_not_leak(self):
  matching=context_for('agent_gateway.handle',{'目标周':'2026-11-23','会议':[{'名称':'示例城市城市收缴会'}]})
  other_week=context_for('agent_gateway.handle',{'目标周':'2026-11-30','会议':[{'名称':'示例城市城市收缴会'}]})
  other_meeting=context_for('agent_gateway.handle',{'目标周':'2026-11-23','会议':[{'名称':'演示例会'}]})
  self.assertEqual(len(matching['仅本目标周例外']),1)
  self.assertEqual(other_week['仅本目标周例外'],[]);self.assertEqual(other_meeting['仅本目标周例外'],[])
 def test_weekend_columns_and_out_of_week_guard(self):
  from lead_review import layout_days
  state={'week':'2026-11-23','rows':[{'date':'2026-11-29'}],'blocks':[]}
  self.assertEqual(layout_days(state)[-1],'2026-11-29');self.assertEqual(len(layout_days(state)),7)
  state['rows']=[{'date':'2026-11-30'}]
  with self.assertRaises(ValueError):layout_days(state)
 def test_bu_request_also_lists_shenzhen_submissions(self):
  from meeting_collection import initialize,dispatch_bu
  from datetime import datetime,timezone,timedelta
  db=sqlite3.connect(':memory:');initialize(db)
  db.execute('CREATE TABLE meeting_submissions(id INTEGER,fields TEXT,kind TEXT,status TEXT)')
  db.execute('INSERT INTO meeting_submissions VALUES(?,?,?,?)',(1,json.dumps({'会议名称':'演示收缴会','预期开会时间':'2026-11-24 16:30'}),'会议提报','待管理员核对'));db.commit()
  notices=[]
  async def notify(*args):notices.append(args)
  current=datetime(2026,11,22,14,tzinfo=timezone(timedelta(hours=8)))
  asyncio.run(dispatch_bu(db,N(send_message=notify),ADMIN,current))
  asyncio.run(dispatch_bu(db,N(send_message=notify),ADMIN,current))
  self.assertEqual(len(notices),1)
  self.assertIn('演示收缴会',notices[0][1]['markdown']['content']);self.assertIn('默认纳入',notices[0][1]['markdown']['content'])
 def test_live_model_method_injects_rules(self):
  seen=[]
  class Client:
   async def create(self,**kwargs):
    seen.append(kwargs);return N(choices=[N(message=N(content='{"是审核回复":false}'),finish_reason='stop')])
  c=Client();db=sqlite3.connect(':memory:');db.executescript("CREATE TABLE schedule_runs(week TEXT,revision TEXT);INSERT INTO schedule_runs VALUES('2026-11-23','r1');CREATE TABLE schedule_review_queue(week TEXT,revision TEXT,role TEXT,recipient TEXT,state TEXT);INSERT INTO schedule_review_queue VALUES('2026-11-23','r1','部门领导','demo','已送达待审核');")
  w=N(db=db,llm=N(chat=N(completions=c)),model='fake');w.extract=MethodType(Workflow.extract,w)
  from review_feedback import handle
  asyncio.run(handle(w,None,'demo','test','请问地点',ADMIN))
  loaded=json.loads(seen[0]['messages'][1]['content'])['已加载规则和能力']
  self.assertEqual(loaded['已加载处理流程'][0]['name'],'review-and-publish');self.assertIn('规则版本',loaded)
 def test_all_five_skills_reach_real_node_requests(self):
  from evaluation.run_boundary_cases import fixture
  w,audit=fixture({'phase':'handoff','fixture':'default'});loaded=set()
  class Client:
   async def create(self,**kwargs):
    payload=json.loads(kwargs['messages'][1]['content'])
    loaded.update(s['name'] for s in payload['已加载规则和能力']['已加载处理流程'])
    content=json.dumps({'层级':'业务请求','是审核回复':False,'意图':'无关','方案':[],'回复':'演示答复'})
    return N(choices=[N(message=N(content=content),finish_reason='stop')])
  w.llm=N(chat=N(completions=Client()));w.model='fake';w.extract=MethodType(Workflow.extract,w)
  async def run():
   import conversation_control,review_feedback,conflict_directions,admin_handoff,meeting_semantics
   await conversation_control.handle(w,audit,ADMIN,'control','查询会议')
   await review_feedback.handle(w,None,'demo-lead','review','问题',ADMIN)
   await conflict_directions.prepare(w,ADMIN,'conflict','2026-11-23','分析冲突')
   await admin_handoff.handle(w,audit,ADMIN,'handoff','不相关问题')
   await meeting_semantics.answer(w,ADMIN,'本周会议有哪些',True,lambda:'演示计时状态')
  asyncio.run(run())
  self.assertEqual(loaded,{'meeting-collection','conflict-resolution','admin-handoff','review-and-publish','artifact-edit'})
 def test_default_duration_has_no_unapproved_expansion(self):
  self.assertEqual(default_duration('月度经营会'),60);self.assertEqual(default_duration('店长月会'),120)
 def test_supplement_text_does_not_repeat_image(self):
  with tempfile.TemporaryDirectory() as folder:
   w=self.fixture(folder);calls=[]
   def cli(args):calls.append(json.loads(args[-1]));return {'success':True}
   w.ledgers={'运营':N(cli=cli)}
   self.assertIn('未重发图片',supplement_text(w,ADMIN,'2026-11-23'))
   self.assertIn('未重复发送',supplement_text(w,ADMIN,'2026-11-23'))
   self.assertEqual(len(calls),1);self.assertEqual(calls[0]['msg_type'],'markdown')
   self.assertIn('2026-11-23—2026-11-29',calls[0]['markdown']['content'])
 def test_partial_send_resumes_only_unsent_part(self):
  with tempfile.TemporaryDirectory() as folder:
   w=self.fixture(folder);calls=[];fail=[True]
   def cli(args):
    calls.append(args)
    if args[0]=='media':
     if fail[0]:fail[0]=False;return {}
     return {'media_id':'demo'}
    return {'success':True}
   w.ledgers={'运营':N(cli=cli)}
   with patch('schedule_delivery.render',side_effect=lambda s,r,p,**kw:p.write_bytes(b'demo')):
    with self.assertRaises(RuntimeError):send(w,ADMIN,'2026-11-23','r1','test')
    self.assertEqual(w.db.execute('SELECT part,state FROM publication_parts').fetchall(),[('文字','已发送')])
    send(w,ADMIN,'2026-11-23','r1','test')
   messages=[json.loads(x[-1]) for x in calls if x[0]=='message']
   self.assertEqual([x['msg_type'] for x in messages],['markdown','image'])
 def test_unknown_send_is_not_automatically_retried(self):
  with tempfile.TemporaryDirectory() as folder:
   w=self.fixture(folder);calls=[]
   def cli(args):calls.append(args);raise TimeoutError('demo unknown receipt')
   w.ledgers={'运营':N(cli=cli)}
   with self.assertRaises(TimeoutError):send(w,ADMIN,'2026-11-23','r1','test')
   with self.assertRaises(RuntimeError):send(w,ADMIN,'2026-11-23','r1','test')
   self.assertEqual(len(calls),1)
 def test_permissions_reject_real_send_before_cli(self):
  with tempfile.TemporaryDirectory() as folder:
   w=self.fixture(folder)
   with self.assertRaises(ValueError):send(w,'ordinary','2026-11-23','r1','test')

if __name__=='__main__':unittest.main()
