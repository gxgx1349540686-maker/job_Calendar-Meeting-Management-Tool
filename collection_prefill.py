"""One versioned prefill writer shared by ordinary and agenda collection."""
import json
from datetime import datetime
from meeting_policy import TZ,classify


def compatible(old,new,topic):
    if old.get('收集主题')==topic:return True
    from meeting_field_contract import normalize
    a,b=normalize(old),normalize(new)
    return not any(a.get(k) not in (None,'','待确认') and b.get(k) not in (None,'','待确认') and a[k]!=b[k] for k in a.keys()&b.keys())


def save(db,sender,topic,fields,mid,*,explicit=(),current=None,aggregate=False):
    if not sender:return '预填资料已准备，但真实提报来源尚未定位；未新增提报。'
    from meeting_field_contract import normalize
    fields={**fields,**normalize(fields),'收集主题':topic}
    from meeting_intake import initialize as intake_schema
    from multi_meetings import initialize as draft_schema
    from meeting_records import initialize as revision_schema,revision
    intake_schema(db);draft_schema(db);revision_schema(db)
    db.executescript('''CREATE TABLE IF NOT EXISTS collection_prefill_links(
      week TEXT,topic TEXT,sender TEXT,submission INTEGER,draft INTEGER,version INTEGER,
      PRIMARY KEY(week,topic,sender));
    CREATE TABLE IF NOT EXISTS collection_prefill_inputs(
      mid TEXT,week TEXT,topic TEXT,sender TEXT,version INTEGER,payload TEXT,
      PRIMARY KEY(mid,week,topic,sender));''')
    week=fields['目标周'];name=fields['会议名称'];link=db.execute('SELECT submission,draft,version FROM collection_prefill_links WHERE week=? AND topic=? AND sender=?',(week,topic,sender)).fetchone()
    submission,draft,version=link if link else (None,None,0)
    from meeting_query_scope import record_week
    if not link:
        candidates=[]
        for number,owner,raw in db.execute("SELECT id,sender,fields FROM meeting_submissions WHERE kind='会议提报' AND status NOT IN ('已撤回','已取消','重复归档')"):
            p=json.loads(raw)
            if record_week(db,p,submission=number)==week and p.get('会议名称') in (name,topic):
                if not compatible(p,fields,topic):return '发现同名但内容不同的既有提报，须核实关联；未覆盖、合并或新增重复会议。'
                candidates.append((number,owner))
        if len(candidates)>1 or (candidates and candidates[0][1]!=sender):return '同周已有相关会议但来源关联不唯一，预填资料保留待管理员核实；未重复建会。'
        if candidates:submission=candidates[0][0]
        drafts=[]
        for number,raw in db.execute("SELECT id,payload FROM meeting_drafts_v2 WHERE owner=? AND state IN ('草稿','待核对','待安排','已提交')",(sender,)):
            p=json.loads(raw)
            if record_week(db,p)==week and p.get('会议名称') in (name,topic):
                if not compatible(p,fields,topic):return '发现同名但内容不同的既有草稿，须核实关联；未覆盖、合并或新增重复会议。'
                drafts.append(number)
        if len(drafts)>1:return '同周存在多个相关草稿，待管理员核实关联；未新增提报。'
        if drafts:draft=drafts[0]
    old={}
    if submission:
        row=db.execute('SELECT fields,status FROM meeting_submissions WHERE id=?',(submission,)).fetchone()
        if not row:return '原提报关联失效，未另建重复记录，请管理员核实。'
        old=json.loads(row[0])
        scheduled=db.execute("SELECT 1 FROM sqlite_master WHERE name='meetings'").fetchone() and db.execute("SELECT 1 FROM meetings WHERE id=? OR json_extract(payload,'$.来源收件')=?",('submission-'+str(submission),submission)).fetchone()
        rendered=False
        if scheduled and db.execute("SELECT 1 FROM sqlite_master WHERE name='schedule_runs'").fetchone():
            latest=db.execute('SELECT payload FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
            rendered=bool(latest and any(str(r.get('id'))=='submission-'+str(submission) for r in json.loads(latest[0]).get('rows',[])))
        own_pending=old.get('开展已确认') is True and old.get('收集主题')==topic
        if (scheduled and (rendered or not own_pending)) or row[1] in ('已核对','发布后调整已通知'):return '已关联原会议；本次资料须进入会议修改核对，未改写已排会议或另建提报。'
    elif draft:
        old=json.loads(db.execute('SELECT payload FROM meeting_drafts_v2 WHERE id=?',(draft,)).fetchone()[0])
    merged=dict(old)
    for key,value in fields.items():
        if key in ('默认资料来源','收集主题','目标周') or key in explicit or merged.get(key) in (None,'','待确认'):merged[key]=value
    merged.setdefault('来源核对',{'原始消息':mid,'逻辑提报人':sender,'收集主题':topic})
    missing=[key for key in ('会议名称','预期开会时间','必选参会人') if not merged.get(key)]
    status='待管理员核对' if aggregate else classify(db,merged,current or datetime.now(TZ))[1]
    if status in ('常规提报','管理员提报','待管理员核对'):status='待核对'
    merged['待补字段']=missing
    from meeting_lifecycle import prepare
    merged=prepare(merged,week)
    if '迟报' not in status:status=merged['会议阶段']
    encoded=json.dumps(merged,ensure_ascii=False,sort_keys=True)
    changed=merged!=old
    version=version+1 if changed or not version else version
    with db:
        if draft:
            db.execute('UPDATE meeting_drafts_v2 SET payload=?,state=?,name_checked=? WHERE id=?',(encoded,merged['会议阶段'],int(bool(merged.get('名称已核对'))),draft))
        else:
            draft=db.execute('INSERT INTO meeting_drafts_v2(owner,payload,name_checked,state,source) VALUES(?,?,?,?,?)',(sender,encoded,int(bool(merged.get('名称已核对'))),merged['会议阶段'],'collection:'+week+':'+topic)).lastrowid
        revision(db,draft,merged,mid)
        if submission:db.execute('UPDATE meeting_submissions SET fields=?,status=? WHERE id=?',(encoded,status,submission))
        else:submission=db.execute("INSERT INTO meeting_submissions(sender,kind,fields,status) VALUES(?,'会议提报',?,?)",(sender,encoded,status)).lastrowid
        db.execute('INSERT OR REPLACE INTO meeting_draft_submission VALUES(?,?)',(draft,submission))
        db.execute('INSERT INTO collection_prefill_links VALUES(?,?,?,?,?,?) ON CONFLICT(week,topic,sender) DO UPDATE SET submission=excluded.submission,draft=excluded.draft,version=excluded.version',(week,topic,sender,submission,draft,version))
        db.execute('INSERT OR IGNORE INTO collection_prefill_inputs VALUES(?,?,?,?,?,?)',(mid,week,topic,sender,version,encoded))
        if not missing and '迟报' not in status and merged.get('开展已确认') is True:
            from meeting_fields import from_submission
            p=from_submission(merged,sender,submission,week)
            key='submission-'+str(submission);raw=json.dumps(p,ensure_ascii=False)
            if not db.execute('UPDATE meetings SET payload=? WHERE id=? AND week=?',(raw,key,week)).rowcount:db.execute('INSERT INTO meetings(id,week,owner,payload) VALUES(?,?,?,?)',(key,week,sender,raw))
    if missing:return '预填提报已保存，'+status+'；仅缺：'+'、'.join(missing)+'，已交管理员补齐核对，尚不能纳入排期。未要求补造具体开始时刻。'
    return ('已复用原提报' if not changed and link else '预填提报已保存')+'，'+status+'；'+('会议已生成，可纳入排期地图；' if merged.get('开展已确认') and '迟报' not in status else '')+'负责人：'+str(merged.get('负责人') or '待确认')+'；时间为可调整意向，具体时刻待排期；地点待确认不阻塞。'
