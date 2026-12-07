"""Bounded LangGraph tasks with durable SQLite interrupts and per-task identity."""
import json,sqlite3,uuid
from pathlib import Path
from typing import TypedDict
from langgraph.graph import StateGraph,START,END
from langgraph.types import interrupt,Command
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
RUNNING=set()

class TaskState(TypedDict,total=False):
    owner:str
    kind:str
    payload:dict
    requires_confirmation:bool
    decision:dict
    result:str

def initialize(db):
    db.executescript('''CREATE TABLE IF NOT EXISTS agent_jobs(
      id TEXT PRIMARY KEY,owner TEXT,kind TEXT,payload TEXT,version INTEGER,
      state TEXT,result TEXT,source TEXT,UNIQUE(owner,kind,source));
    CREATE TABLE IF NOT EXISTS agent_job_events(id INTEGER PRIMARY KEY,job TEXT,event TEXT,payload TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP);''')

class TaskRunner:
    def __init__(self,db,root,executors):
        self.db=db;self.root=Path(root);self.executors=executors;initialize(db)
    def create(self,owner,kind,payload,source):
        old=self.db.execute('SELECT id FROM agent_jobs WHERE owner=? AND kind=? AND source=?',(owner,kind,source)).fetchone()
        if old:return old[0]
        if kind not in self.executors:raise ValueError('未登记任务执行器')
        key=uuid.uuid4().hex
        with self.db:self.db.execute('INSERT INTO agent_jobs VALUES(?,?,?,?,?,?,?,?)',(key,owner,kind,json.dumps(payload,ensure_ascii=False),1,'待确认','',source))
        return key
    def revise(self,owner,key,payload,expected):
        with self.db:
            changed=self.db.execute("UPDATE agent_jobs SET payload=?,version=version+1,state='待确认',result='' WHERE id=? AND owner=? AND version=? AND state NOT IN ('执行中','已完成','取消')",(json.dumps(payload,ensure_ascii=False),key,owner,expected)).rowcount
        if not changed:raise ValueError('任务版本或状态已变化，未修改')
    def manage(self,owner,key,action):
        row=self.db.execute('SELECT state FROM agent_jobs WHERE id=? AND owner=?',(key,owner)).fetchone()
        if not row:raise ValueError('无权操作该任务')
        if row[0]=='执行中':raise ValueError('该任务已进入工具执行，不能假称已经撤回')
        if row[0]=='已完成':return '该任务已完成，不重复执行。'
        if row[0]=='结果待核对':return '上次工具结果尚未核实，不能恢复并重复执行，请先核查回执。'
        state={'暂停':'暂停','取消':'取消','恢复':'待确认'}.get(action)
        if not state:raise ValueError('不支持的任务操作')
        with self.db:self.db.execute('UPDATE agent_jobs SET state=?,version=version+? WHERE id=?',(state,1 if action=='恢复' else 0,key))
        return '任务已'+action+'；其他任务不受影响。'
    async def run(self,owner,key,decision=None):
        row=self.db.execute('SELECT owner,kind,payload,version,state,result FROM agent_jobs WHERE id=?',(key,)).fetchone()
        if not row or row[0]!=owner:raise ValueError('无权执行该任务')
        owner,kind,raw,version,state,result=row
        if state=='已完成':return result
        if state in ('暂停','取消','结果待核对'):return '任务当前状态：'+state+'；未重复执行工具。'
        if state=='执行中':
            if key in RUNNING:return '该任务正在执行，未重复调用。'
            payload=json.loads(raw)
            receipt=self.db.execute('SELECT state,result FROM action_reviews WHERE id=?',(payload.get('编号'),)).fetchone() if kind=='核对动作' else None
            if receipt and receipt[0]=='已执行':
                with self.db:self.db.execute("UPDATE agent_jobs SET state='已完成',result=? WHERE id=?",(receipt[1],key))
                return receipt[1]
            with self.db:self.db.execute("UPDATE agent_jobs SET state='结果待核对' WHERE id=?",(key,))
            return '上次执行中断，尚无确定回执，已转管理员核对；未重复调用工具。'
        async def approve(s):return {'decision':interrupt({'任务':key,'类型':s['kind'],'参数':s['payload'],'说明':'等待明确确认，可暂停，不阻塞其他任务'})}
        async def execute(s):
            choice=s.get('decision',{})
            if not isinstance(choice,dict) or choice.get('approved') is not True:return {'result':'本任务未获确认，未执行工具。'}
            with self.db:
                changed=self.db.execute("UPDATE agent_jobs SET state='执行中' WHERE id=? AND version=? AND state='待确认'",(key,version)).rowcount
            if not changed:return {'result':'任务状态已变化，未执行工具。'}
            RUNNING.add(key)
            try:return {'result':await self.executors[kind](s['payload'])}
            except Exception as error:
                with self.db:self.db.execute("UPDATE agent_jobs SET state='结果待核对',result=? WHERE id=?",(str(error),key))
                raise
            finally:RUNNING.discard(key)
        graph=StateGraph(TaskState);graph.add_node('confirm',approve);graph.add_node('execute',execute);graph.add_edge(START,'confirm');graph.add_edge('confirm','execute');graph.add_edge('execute',END)
        self.root.mkdir(parents=True,exist_ok=True)
        async with AsyncSqliteSaver.from_conn_string(str(self.root/'agent_checkpoints.db')) as saver:
            compiled=graph.compile(checkpointer=saver);config={'configurable':{'thread_id':key+':'+str(version)},'recursion_limit':6}
            checkpoint=await compiled.aget_state(config)
            if not checkpoint.values:
                output=await compiled.ainvoke({'owner':owner,'kind':kind,'payload':json.loads(raw)},config)
            else:output=checkpoint.values
            if decision is None:return '任务已持久保存，等待确认；其他任务可以继续执行。'
            checkpoint=await compiled.aget_state(config)
            if not checkpoint.next:
                if output.get('result'):
                    from execution_receipt import completed as receipt_completed,display
                    verified=receipt_completed(self.db,kind,json.loads(raw),output['result'])
                    message=display(output['result'])
                    with self.db:self.db.execute("UPDATE agent_jobs SET state=?,result=? WHERE id=?",('已完成' if verified else '结果待核对',message,key))
                    return message
                return '未发现可以恢复的待确认节点，未重复执行。'
            output=await compiled.ainvoke(Command(resume=decision),config)
            from execution_receipt import completed as receipt_completed,display
            result=display(output.get('result'))
            completed=decision.get('approved') is True and receipt_completed(self.db,kind,json.loads(raw),output.get('result'))
            with self.db:
                self.db.execute("UPDATE agent_jobs SET state=?,version=version+?,result=? WHERE id=?",('已完成' if completed else ('结果待核对' if decision.get('approved') else '取消'),0 if completed else 1,result,key))
                self.db.execute('INSERT INTO agent_job_events(job,event,payload) VALUES(?,?,?)',(key,'工具回执',json.dumps({'result':result},ensure_ascii=False)))
            return result

async def run_action(workflow,owner,number,approved):
    from action_review import execute
    path=workflow.db.execute('PRAGMA database_list').fetchone()[2]
    if not path:return await execute(workflow,owner,number,approved)
    if not approved:return await execute(workflow,owner,number,False)
    async def action(payload):return await execute(workflow,owner,payload['编号'],True)
    runner=TaskRunner(workflow.db,Path(path).parent,{'核对动作':action})
    key=runner.create(owner,'核对动作',{'编号':number},'action-'+str(number))
    return await runner.run(owner,key,{'approved':approved})

def task_list(db,owner):
    initialize(db)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='action_reviews'").fetchone():
        path=db.execute('PRAGMA database_list').fetchone()[2]
        if path:
            runner=TaskRunner(db,Path(path).parent,{'核对动作':None})
            for number, in db.execute("SELECT id FROM action_reviews WHERE userid=? AND state='待确认'",(owner,)).fetchall():
                runner.create(owner,'核对动作',{'编号':number},'action-'+str(number))
    rows=[{'任务编号':k,'类型':kind,'状态':state,'版本':v,'内容':json.loads(raw)} for k,kind,state,v,raw in db.execute('SELECT id,kind,state,version,payload FROM agent_jobs WHERE owner=? ORDER BY rowid DESC LIMIT 30',(owner,))]
    from scheduling_graph import ADMIN
    if owner==ADMIN and db.execute("SELECT 1 FROM sqlite_master WHERE name='approval_jobs'").fetchone():
        rows.extend({'任务编号':'审批-'+str(n),'类型':'委托核对','对象':name,'状态':state,'内容':question,'已发送次数':attempts} for n,name,state,question,attempts in db.execute('SELECT id,name,state,question,attempts FROM approval_jobs ORDER BY id DESC LIMIT 30'))
    return rows
