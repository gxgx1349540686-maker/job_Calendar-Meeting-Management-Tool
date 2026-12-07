"""Explicit artifact scope wins; generic review words never select BU material."""
import json,re

def bu_display(text):
    object_pattern=r'BU(?:的)?(?:会议)?(?:排期|安排|日程(?:地图|图)?|地图|图片|图)'
    remainder=re.sub(object_pattern,'',text,flags=re.I)
    return bool(re.search(object_pattern,text,re.I) and re.search('生成|展示|查看|看看|给我|发我|列出|告诉|显示',text) and not re.search('示例城市|中台|一起|合并|包含|含BU|调整|修改|更正|替换|删除|取消|不要|不含|不展示',text) and not re.search('会议(?:日程)?地图',remainder))

def explicit_bu(text):return bool(re.search(r'BU',text,re.I))

def material_confirmation(text):
    if explicit_bu(text) or re.search('仅隐藏|只隐藏|只改图片|图上文字|展示标签',text):return False
    compact=re.sub(r'\s+','',text)
    return bool(re.search(r'资料(?:已)?确认|确认(?:会议)?资料|(?:状态)?待核对(?:状态)?(?:删除|去掉|移除)|(?:删除|去掉|移除)(?:状态)?待核对',compact))

def material_authorized(text):
    clauses=[c for c in re.split('[，,。；;\n]',text) if material_confirmation(c)]
    negative=r'不要|先不|暂不|不用|不需要|别|未确认|没确认|是否|能否|如果|假如|[？?]'
    return any(not re.search(negative,c) for c in clauses) if clauses else not bool(re.search(negative,text))

def ordinary_business(db,uid,mid,text):
    if explicit_bu(text):return False
    from meeting_pending_router import business_handoff
    if business_handoff(db,uid,mid):return True
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='meetings'").fetchone():
        for raw, in db.execute('SELECT payload FROM meetings'):
            name=re.sub(r'【[^】]*】','',str(json.loads(raw).get('名称') or ''))
            if len(name)>2 and name in text:return True
    return False

def local_handoff(db,uid,mid):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='meeting_interaction_trace'").fetchone():return False
    row=db.execute("SELECT detail FROM meeting_interaction_trace WHERE mid=? AND userid=? AND phase='意图候选' ORDER BY rowid DESC LIMIT 1",(mid,uid)).fetchone()
    if not row:return False
    intent=json.loads(row[0])
    if intent.get('意图')!='业务请求':return False
    if intent.get('业务领域')=='示例城市会议':return True
    if intent.get('业务领域') in ('BU','运营事项','其他'):return False
    names=intent.get('会议名称') or []
    current=[json.loads(raw).get('名称') for raw, in db.execute('SELECT payload FROM meetings')]
    clean=lambda v:re.sub(r'【[^】]*】|\s','',str(v or ''))
    return any(clean(a)==clean(b) for a in names for b in current if a and b)

def show_bu(workflow,uid,mid,week):
    from scheduling_graph import ADMIN
    if uid!=ADMIN:return 'BU排期图由管理员核对；本次未发送。'
    from pathlib import Path
    import hashlib
    db=workflow.db
    exists=db.execute("SELECT 1 FROM sqlite_master WHERE name='bu_schedule_import'").fetchone()
    blocks=list(db.execute('SELECT meeting_date,title,starts,ends FROM bu_schedule_import WHERE week_start=? ORDER BY meeting_date,starts,title',(week,))) if exists else []
    if not blocks:return week+'当周尚无有效BU排期材料；未用示例城市会议或其他周材料替代。'
    db.execute('CREATE TABLE IF NOT EXISTS bu_display_receipts(mid TEXT PRIMARY KEY,state TEXT,result TEXT)');db.commit()
    old=db.execute('SELECT result FROM bu_display_receipts WHERE mid=?',(mid,)).fetchone()
    if old:return old[0]
    revision=hashlib.sha256(json.dumps(blocks,ensure_ascii=False).encode()).hexdigest()[:12]
    state={'week':week,'blocks':blocks,'rows':[],'meetings':[],'issues':[],'地图类型':'BU'}
    path=Path(workflow.scheduling.path).parent/'outputs'/('BU会议排期-'+week+'-'+revision+'.png');path.parent.mkdir(exist_ok=True)
    from lead_review import render
    render(state,revision,path)
    cli=workflow.ledgers['运营'].cli;media=cli(['media','upload','--type','image','--file-path',str(path)])
    media_id=media.get('media_id') or (media.get('data') or {}).get('media_id')
    if not media_id:return 'BU排期图已生成，但上传未取得成功回执；未发送其他地图替代。'
    with db:db.execute('INSERT INTO bu_display_receipts VALUES(?,?,?)',(mid,'结果待核对','BU图片发送结果待核对，未重复发送。'))
    result=cli(['message','aibot','send','--json',json.dumps({'chat_id':uid,'msg_type':'image','image':{'media_id':media_id}})])
    if result.get('success') is not True:return 'BU排期图片发送结果待核对，未重复发送。'
    answer=week+'当周BU排期图已发送，仅展示BU；未修改示例城市会议、审批或企业日程。'
    with db:db.execute("UPDATE bu_display_receipts SET state='已发送',result=? WHERE mid=?",(answer,mid))
    return answer
