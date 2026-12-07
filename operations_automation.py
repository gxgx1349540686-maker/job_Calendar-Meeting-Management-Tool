from runtime_settings import section
from runtime_settings import role,section
"""Persistent source synchronization and authorized operations notifications."""
from message_templates import render as _message
import asyncio, csv, io, json, re, uuid, hashlib
from datetime import timedelta
from operations_progress import weekly_progress,recent_progress,match_candidates,similarity
from operations_digest import read,DONE
from business_identity import KNOWN_NAMES
from meeting_group_timer import receipt_summary
from scheduling_graph import ADMIN

REMINDER=_message('operations_automation.reminder_01')

def initialize(db):
    db.executescript('''CREATE TABLE IF NOT EXISTS operations_items(id TEXT PRIMARY KEY,payload TEXT,observed TEXT);
    CREATE TABLE IF NOT EXISTS operations_observations(day TEXT PRIMARY KEY,payload TEXT);
    CREATE TABLE IF NOT EXISTS operations_jobs(slot TEXT PRIMARY KEY,state TEXT,detail TEXT);
    CREATE TABLE IF NOT EXISTS operations_identity_checks(id TEXT PRIMARY KEY,payload TEXT,candidates TEXT);
    CREATE TABLE IF NOT EXISTS operations_requests(id TEXT PRIMARY KEY,requester TEXT,recipient TEXT,item TEXT,question TEXT,state TEXT,answer TEXT);''')
    db.execute('CREATE TABLE IF NOT EXISTS operations_request_timers(id TEXT PRIMARY KEY,started TEXT,attempts INTEGER)')
    db.execute('CREATE TABLE IF NOT EXISTS operations_report_messages(slot TEXT PRIMARY KEY,content TEXT,legacy_recipients TEXT)')
    db.commit()
    from operations_followup import initialize as followup_schema
    followup_schema(db)
    from operations_query import initialize as query_schema
    query_schema(db)

def source_rows(ledger):
    config=json.loads((ledger.root/'operations-source.json').read_text('utf-8'))
    meta=ledger.command(['sheet','get'],{'docid':config['docid']})
    sheets=[s for s in meta['sheets'] if s['title']=='专项工作清单']
    if len(sheets)!=1:raise ValueError('源表专项工作清单不唯一')
    sheet=sheets[0];last=re.search(r':([A-Z]+)\d+',sheet['data_range'])[1];rows=[]
    for start in range(1,int(sheet['row_count'])+1,100):
        response=ledger.command(['sheet','ranges','get'],{'docid':config['docid'],'sheet_id':sheet['sheet_id'],'range':f'A{start}:{last}{min(start+99,int(sheet["row_count"]))}','mode':'csv'})
        if response.get('truncated_tip'):raise ValueError('源数据被截断，停止同步')
        content=response.get('content')
        if content is None:raise ValueError('源表未返回完整CSV内容')
        rows.extend(csv.reader(io.StringIO(content)))
    return rows

async def synchronize(workflow,today):
    ledger=workflow.ledgers['运营'];db=workflow.db;initialize(db)
    matrix=await asyncio.to_thread(source_rows,ledger);header,*data=matrix
    required=['端口','事项','工作内容','责任人','闭环时间','是否闭环']
    if not all(f in header for f in required):raise ValueError('源表核心列发生变化，未猜测映射')
    existing={k:json.loads(raw) for k,raw in db.execute('SELECT id,payload FROM operations_items')}
    # Bootstrap stable identities from the existing target, never from source row numbers.
    target=await asyncio.to_thread(read,ledger)
    if not existing:
        for row in target.values():
            if row.get('事项编号'):
                old=dict(row);old['_weeks']=weekly_progress([tuple(line.split('：',1)) for line in str(row.get('最新进展','')).splitlines() if '：' in line],today)
                existing[row['事项编号']]=old
    target_by_id={r.get('事项编号'):r for r in target.values()};used=set();accepted={};checks=[]
    for values in data:
        values=(values+['']*len(header))[:len(header)];row=dict(zip(header,values))
        if not row['工作内容'].strip():continue
        payload=dict(zip(['端口','事项类型','事项内容','责任人','截止日期','状态'],[row[f] for f in required]))
        payload['_weeks']=weekly_progress(list(zip(header,values)),today)
        candidates=match_candidates(payload,existing)
        if not candidates or len(candidates)>1:
            options={k:v for k,v in existing.items() if v.get('端口','')==payload.get('端口','') and v.get('事项类型','')==payload.get('事项类型','') and similarity(payload['事项内容'],v.get('事项内容'))>=.3}
            eligible={}
            for k,v in options.items():
                common=payload['_weeks'].keys() & v.get('_weeks',{}).keys()
                comparable=[w for w in common if payload['_weeks'][w]!='未填报' and v['_weeks'][w]!='未填报']
                if comparable and all(similarity(payload['_weeks'][w],v['_weeks'][w])>=.8 for w in comparable):eligible[k]=v
            if eligible:
                answer=await workflow.extract('按事项、工作内容自然语言含义确认是否同一事项。负责人及截止日期可变化；端口类型和历史进展已经校验。禁止按行号判断。仅当唯一对应才返回 {"事项编号":"真实候选编号"}，不同或不确定返回空编号。',json.dumps(payload,ensure_ascii=False),{'候选事项':eligible})
                selected=answer.get('事项编号')
                candidates=[selected] if selected in eligible else candidates
        related=[k for k,v in existing.items() if similarity(payload['事项内容'],v.get('事项内容'))>=.8]
        if len(candidates)>1 or (candidates and candidates[0] in used) or (not candidates and related):
            raw=json.dumps(payload,ensure_ascii=False,sort_keys=True)
            checks.append((hashlib.sha256(raw.encode()).hexdigest(),raw,json.dumps(candidates)));continue
        key=candidates[0] if candidates else 'T'+uuid.uuid4().hex[:16]
        used.add(key);payload['事项编号']=key;payload['来源会议编号']='';payload['最新进展']=recent_progress(payload['_weeks'],today);accepted[key]=payload
    if checks:
        with db:db.executemany('INSERT OR IGNORE INTO operations_identity_checks VALUES(?,?,?)',checks)
        # Quarantine uncertain identities while allowing unrelated verified rows to sync.
    prior={k:json.loads(raw) for k,raw in db.execute('SELECT id,payload FROM operations_items')}
    with db:
        db.execute('INSERT OR IGNORE INTO operations_observations VALUES(?,?)',(today.isoformat(),json.dumps(prior or existing,ensure_ascii=False)))
        for key,payload in existing.items():db.execute('INSERT OR IGNORE INTO operations_items VALUES(?,?,?)',(key,json.dumps(payload,ensure_ascii=False),today.isoformat()))
        for key,payload in accepted.items():db.execute('INSERT OR REPLACE INTO operations_items VALUES(?,?,?)',(key,json.dumps(payload,ensure_ascii=False),today.isoformat()))
    state=ledger.ensure()
    updates=[];adds=[]
    for key,payload in accepted.items():
        fields={f:payload.get(f,'') for f in ledger.fields};old=target_by_id.get(key)
        if old and all(str(old.get(f) or '')==str(v) for f,v in fields.items()):continue
        record={'values':fields}
        if old:record['record_id']=old['RECORD_ID']
        (updates if old else adds).append(record)
    for operation,records in [('update',updates),('add',adds)]:
        for start in range(0,len(records),20):
            batch=records[start:start+20];version=hashlib.sha256(json.dumps(batch,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            slot='write:'+operation+':'+version
            previous=db.execute('SELECT state FROM operations_jobs WHERE slot=?',(slot,)).fetchone()
            if previous and previous[0]!='已完成':raise ValueError('上次表格写入结果待核对，未盲目重试')
            if not previous:
                with db:db.execute('INSERT INTO operations_jobs VALUES(?,?,?)',(slot,'结果待核对',''))
                await asyncio.to_thread(ledger.command,['smartsheet','records',operation],{'docid':state['docid'],'sheet_title':state['sheet_title'],'key_type':'field_title','records':batch})
                with db:db.execute('UPDATE operations_jobs SET state=? WHERE slot=?',('已完成',slot))
    checked=await asyncio.to_thread(read,ledger);verified={}
    for row in checked.values():
        key=row.get('事项编号')
        if key in verified:raise ValueError('目标存在重复事项编号，未确认同步完成')
        verified[key]=row
    for key,payload in accepted.items():
        if key not in verified or any(str(verified[key].get(f) or '')!=str(payload.get(f) or '') for f in ledger.fields):raise ValueError('事项写入未通过回读核对')
    return len(accepted)

def digest(db,today,*,report_week=None):
    from operations_report import digest as report
    return report(db,today,report_week=report_week)


def chunks(message,limit=2500):
    result=[];part=''
    for char in message:
        if len((part+char).encode('utf-8'))>limit:result.append(part);part=''
        part+=char
    if part:result.append(part)
    return result

async def deliver(db,bot,slot,recipient,message):
    for n,part in enumerate(chunks(message)):
        key=f'{slot}:{n}'
        previous=db.execute('SELECT state FROM operations_jobs WHERE slot=?',(key,)).fetchone()
        if previous:
            if previous[0]!='已发送':raise ValueError('上次发送结果待核对，未重复发送')
            continue
        with db:db.execute('INSERT INTO operations_jobs VALUES(?,?,?)',(key,'结果待核对',''))
        reply=await bot.send_message(recipient,{'msgtype':'markdown','markdown':{'content':part}})
        receipt=receipt_summary(reply)
        with db:db.execute('UPDATE operations_jobs SET state=?,detail=? WHERE slot=?',('已发送',receipt,key))

async def tick(workflow,bot,current):
    db=workflow.db;initialize(db);today=current.date();day=today.isoformat();slot='sync:'+day
    from operations_followup import execute_ready
    await execute_ready(workflow,bot,deliver)
    from datetime import datetime
    for key,recipient,question,started,attempts in db.execute("SELECT r.id,r.recipient,r.question,t.started,t.attempts FROM operations_requests r JOIN operations_request_timers t ON r.id=t.id WHERE r.state='待回复'").fetchall():
        elapsed=(current-datetime.fromisoformat(started)).total_seconds()/60
        if elapsed>=section('inquiries')['timeout_minutes']:
            with db:db.execute('UPDATE operations_requests SET state=? WHERE id=?',('超时停止待负责人指示',key))
            continue
        if attempts<3 and elapsed>=15*attempts:
            await deliver(db,bot,f'followup:{key}:{attempts}',recipient,question)
            with db:db.execute('UPDATE operations_request_timers SET attempts=attempts+1 WHERE id=?',(key,))
    if current.hour>=9 and not db.execute('SELECT 1 FROM operations_jobs WHERE slot=?',(slot,)).fetchone():
        with db:db.execute('INSERT INTO operations_jobs VALUES(?,?,?)',(slot,'执行中',''))
        try:
            count=await synchronize(workflow,today)
            with db:db.execute('UPDATE operations_jobs SET state=?,detail=? WHERE slot=?',('已完成',str(count),slot))
        except Exception as error:
            with db:db.execute('UPDATE operations_jobs SET state=?,detail=? WHERE slot=?',('失败待核对',str(error),slot))
            print('事项同步失败待核对',type(error).__name__,flush=True)
    from operations_rebuild import tick as rebuild_tick
    await rebuild_tick(workflow,bot,current)
    if current.weekday()==4 and current.hour>=10 and current.hour<21:
        config=json.loads((workflow.ledgers['运营'].root/'config.local.json').read_text('utf-8-sig'))
        group=config.get('operations_group_id')
        if config.get('operations_group_reminder_enabled',False) and group:
            from meeting_group_timer import MEETING_GROUP
            if group==MEETING_GROUP:raise ValueError('事项提醒禁止发到会议群')
            await deliver(db,bot,'reminder:'+day,group,_message('operations_automation.reminder_01'))
    scheduled=report_slot(current)
    if scheduled is None:return
    report_key,report_week=scheduled
    refresh='report-sync:'+report_key
    previous=db.execute('SELECT state FROM operations_jobs WHERE slot=?',(refresh,)).fetchone()
    if not previous:
        with db:db.execute('INSERT INTO operations_jobs VALUES(?,?,?)',(refresh,'执行中',''))
        try:
            await synchronize(workflow,today)
            with db:db.execute('UPDATE operations_jobs SET state=? WHERE slot=?',('已完成',refresh))
        except Exception as error:
            with db:db.execute('UPDATE operations_jobs SET state=?,detail=? WHERE slot=?',('失败待核对',str(error),refresh))
            return
    if db.execute('SELECT state FROM operations_jobs WHERE slot=?',(refresh,)).fetchone()[0]!='已完成':return
    leader=role('report_leader')
    snapshot=db.execute('SELECT content,legacy_recipients FROM operations_report_messages WHERE slot=?',(report_key,)).fetchone()
    if not snapshot:
        # Freeze before any external send. Reconnects and the second recipient
        # must use the same text even if source data or wording later changes.
        legacy=[]
        for recipient,key in [(leader,'digest:'+report_key),(ADMIN,'digest-admin:'+report_key)]:
            if db.execute('SELECT 1 FROM operations_jobs WHERE substr(slot,1,?)=?',(len(key)+1,key+':')).fetchone():legacy.append(recipient)
        with db:db.execute('INSERT OR IGNORE INTO operations_report_messages VALUES(?,?,?)',(report_key,digest(db,today,report_week=report_week),json.dumps(legacy)))
        snapshot=db.execute('SELECT content,legacy_recipients FROM operations_report_messages WHERE slot=?',(report_key,)).fetchone()
    message=snapshot[0];legacy=set(json.loads(snapshot[1]))
    failures=[];seen=set()
    # Keep the leader's existing delivery key, so an upgrade never repeats
    # a report already sent. Each recipient has independent part receipts.
    for role,recipient,key in [('部门领导',leader,'digest:'+report_key),('管理员',ADMIN,'digest-admin:'+report_key)]:
        if recipient in seen:continue
        seen.add(recipient)
        # Old receipts without their original text cannot establish an exact
        # delivered-message context or safely resume missing text segments.
        if recipient in legacy:continue
        try:
            await deliver(db,bot,key,recipient,message)
            from operations_followup import remember
            remember(db,recipient,'operations-report:'+report_key,'机器人',message)
        except Exception as error:failures.append(role+'：'+type(error).__name__)
    if failures:raise ValueError('事项周报部分发送结果待核对；'+'；'.join(failures))

def report_slot(current):
    monday=current.date()-timedelta(days=current.weekday())
    if current.weekday()==section('reports')['current_week']['weekday'] and (current.hour,current.minute)>=(section('reports')['current_week']['hour'],section('reports')['current_week']['minute']):return current.date().isoformat()+':thu14',monday
    if current.weekday()==section('reports')['previous_week']['weekday'] and (current.hour,current.minute)>=(section('reports')['previous_week']['hour'],section('reports')['previous_week']['minute']):return current.date().isoformat()+':mon10',monday-timedelta(days=7)
    return None


async def handle(workflow,bot,sender,mid,text):
    initialize(workflow.db)
    from operations_followup import handle as followup
    from operations_query import generate
    leader=role('report_leader')
    async def report_query(period):return await generate(workflow,sender,mid,text,period,admin=ADMIN)
    return await followup(workflow,bot,sender,mid,text,admin=ADMIN,leader=leader,deliver=deliver,report_query=report_query)
