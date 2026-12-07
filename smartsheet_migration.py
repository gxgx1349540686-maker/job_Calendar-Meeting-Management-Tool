"""Read and rebuild supported native smart-sheet resources through the real CLI."""
import copy,json

class UnsupportedLayout(ValueError):pass

def text(value):
    if value is None:return ''
    if isinstance(value,str):return value
    if isinstance(value,list):
        if all(isinstance(v,dict) and v.get('type','text')=='text' and isinstance(v.get('text'),str) for v in value):return ''.join(v['text'] for v in value)
        if not value:return ''
    raise UnsupportedLayout('发现不能无损转换的文本单元格，未降级或丢弃内容')

def remap(value,mapping):
    if isinstance(value,dict):return {mapping.get(k,k):remap(v,mapping) for k,v in value.items()}
    if isinstance(value,list):return [remap(v,mapping) for v in value]
    return mapping.get(value,value) if isinstance(value,str) else value

def properties(value):
    """Omit empty read-only defaults, which are invalid write filters."""
    p=copy.deepcopy(value or {})
    for k in list(p):
        if p[k] in ({},[],None):del p[k]
    f=p.get('filter_spec',{})
    if f and not f.get('conditions'):p.pop('filter_spec')
    return p

def semantic(snapshot):
    mapping={}
    for sheet in snapshot['sheets']:
        mapping[sheet['id']]=sheet['title']
        for f in sheet['fields']:
            if f.get('field_id'):mapping[f['field_id']]=f['field_title']
    result=[]
    for s in snapshot['sheets']:
        fields=[{k:v for k,v in f.items() if k not in ('field_id','new_field_title')} for f in s['fields']]
        views=[{'view_title':v['view_title'],'view_type':v['view_type'],'property':properties(v.get('property'))} for v in s['views']]
        charts=[{k:v for k,v in c.items() if k!='id'} for c in s['charts']]
        rows=sorted(s['rows'],key=lambda r:json.dumps(r,sort_keys=True,ensure_ascii=False))
        normalized=remap({'title':s['title'],'type':s['type'],'fields':fields,'views':views,'charts':charts},mapping)
        normalized['rows']=rows  # User values are data, never identifier references.
        result.append(normalized)
    return sorted(result,key=lambda s:s['title'])

class CLIBackend:
    def __init__(self,ledger):self.ledger=ledger
    def call(self,parts,payload):return self.ledger.command(parts,payload)
    def list_all(self,resource,docid,title):
        result=[];cursor=None;seen=set();offset=0
        while True:
            payload={'docid':docid,'sheet_title':title,'limit':100}
            if resource=='records':payload['key_type']='field_title'
            if cursor:payload['cursor']=cursor
            elif offset:payload['start']=offset
            data=self.call(['smartsheet',resource,'list'],payload)
            if data.get('warning') or data.get('truncated_tip'):raise ValueError('迁移读取有截断或告警，未当作完整数据')
            batch=data.get(resource)
            if batch is None and data.get('errcode')==0 and not data.get('has_more') and data.get('total',0)==0:batch=[]
            if not isinstance(batch,list):raise ValueError('迁移读取缺少'+resource+'列表')
            result.extend(batch)
            if not data.get('has_more'):return result
            nxt=data.get('next_cursor');next_offset=data.get('next')
            token=('cursor',nxt) if nxt else ('offset',next_offset)
            if token in seen or (not nxt and (not isinstance(next_offset,int) or next_offset<=offset)) or not batch:raise ValueError('分页未前进，未确认读取完整')
            seen.add(token);cursor=nxt;offset=next_offset if not nxt else offset

    def snapshot(self,docid):
        meta=self.call(['smartsheet','get'],{'docid':docid});sheets=[]
        if not isinstance(meta.get('sheets'),list):raise ValueError('未取得完整子表结构')
        for s in meta['sheets']:
            title=s['title'];kind=s['type'];fields=[];views=[];charts=[];rows=[];identities=set();record_ids={}
            if kind=='smartsheet':
                fields=self.list_all('fields',docid,title)
                if not fields or len({f['field_title'] for f in fields})!=len(fields):raise ValueError('字段缺失或重名')
                if any(f.get('field_type') not in ('text','FIELD_TYPE_TEXT') for f in fields):raise UnsupportedLayout('当前迁移器仅对纯文本字段完成无损验证；复杂字段保留原表待适配')
                views=self.list_all('views',docid,title)
                if any(v.get('view_type')!='grid' for v in views):raise UnsupportedLayout('存在未验证的视图类型，原表保留')
                for r in self.list_all('records',docid,title):
                    rid=r.get('record_id')
                    if not rid or rid in identities:raise ValueError('记录分页缺少唯一标识或重复')
                    identities.add(rid);values=r.get('values')
                    if not isinstance(values,dict):raise ValueError('记录值格式无效')
                    row={f['field_title']:text(values.get(f['field_title'])) for f in fields};rows.append(row)
                    if row.get('事项编号'):record_ids[row['事项编号']]=rid
            elif kind=='dashboard':charts=self.list_all('charts',docid,title)
            else:raise UnsupportedLayout('存在未支持的子表类型，原表保留')
            sheets.append({'id':s['sheet_id'],'title':title,'type':kind,'fields':fields,'views':views,'charts':charts,'rows':rows,'record_ids':record_ids})
        return {'name':meta['name'],'sheets':sheets}

    def create(self,title,primary):
        return self.call(['smartsheet','create'],{'name':title,'sheet_title':primary['title'],'fields':[{k:v for k,v in f.items() if k not in ('field_id','new_field_title')} for f in primary['fields']]})

    def populate(self,docid,expected,effect):
        data=[s for s in expected['sheets'] if s['type']=='smartsheet'];primary=next((s for s in data if s['title']==expected.get('primary')),data[0])
        for s in expected['sheets']:
            if s is primary:continue
            payload={'docid':docid,'sheet_title':s['title'],'sheet_type':s['type']}
            if s['fields']:payload['fields']=[{k:v for k,v in f.items() if k not in ('field_id','new_field_title')} for f in s['fields']]
            effect('sheet:'+s['title'],lambda p=payload:self.call(['smartsheet','sheets','add'],p))
        new=self.snapshot(docid);bytitle={s['title']:s for s in new['sheets']};mapping={}
        for s in expected['sheets']:
            n=bytitle[s['title']];mapping[s['id']]=n['id'];nf={f['field_title']:f.get('field_id') for f in n['fields']}
            for f in s['fields']:
                if f.get('field_id') and nf.get(f['field_title']):mapping[f['field_id']]=nf[f['field_title']]
        for s in expected['sheets']:
            for start in range(0,len(s['rows']),20):
                payload={'docid':docid,'sheet_title':s['title'],'key_type':'field_title','records':[{'values':r} for r in s['rows'][start:start+20]]}
                effect('rows:'+s['title']+':'+str(start),lambda p=payload:self.call(['smartsheet','records','add'],p))
            if s['type']=='smartsheet':
                defaults=bytitle[s['title']]['views']
                for index,v in enumerate(s['views']):
                    body={'view_title':v['view_title'],'view_type':v['view_type'],'property':remap(properties(v.get('property')),mapping)}
                    if index==0 and len(defaults)==1:
                        body['view_id']=defaults[0]['view_id'];body.pop('view_type');operation='update'
                    else:operation='add'
                    payload={'docid':docid,'sheet_title':s['title'],'views':[body]}
                    import hashlib
                    version=hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:12]
                    effect('view:'+s['title']+':'+str(index)+':'+version,lambda p=payload,op=operation:self.call(['smartsheet','views',op],p))
            for start in range(0,len(s['charts']),20):
                charts=remap([{k:v for k,v in c.items() if k!='id'} for c in s['charts'][start:start+20]],mapping)
                payload={'docid':docid,'sheet_title':s['title'],'charts':charts}
                effect('charts:'+s['title']+':'+str(start),lambda p=payload:self.call(['smartsheet','charts','add'],p))

    def refresh(self,docid,expected,effect):
        current=self.snapshot(docid);before=semantic(current);after=semantic(expected)
        for s in before+after:s.pop('rows')
        if before!=after:raise UnsupportedLayout('原表结构或可读取版式变化，先核对新结构；没有重复建表')
        bytitle={s['title']:s for s in current['sheets']}
        for s in expected['sheets']:
            if s['type']!='smartsheet':continue
            old=bytitle[s['title']];old_rows={r.get('事项编号'):r for r in old['rows']};new_rows={r.get('事项编号'):r for r in s['rows']}
            if None in old_rows or None in new_rows or len(old_rows)!=len(old['rows']) or len(new_rows)!=len(s['rows']):raise ValueError('刷新需要完整唯一的事项编号')
            adds=[{'values':r} for key,r in new_rows.items() if key not in old_rows]
            updates=[{'record_id':old['record_ids'][key],'values':r} for key,r in new_rows.items() if key in old_rows and r!=old_rows[key]]
            deletes=[{'record_id':old['record_ids'][key]} for key in old_rows.keys()-new_rows.keys()]
            for op,records in [('add',adds),('update',updates),('delete',deletes)]:
                for start in range(0,len(records),20):
                    payload={'docid':docid,'sheet_title':s['title'],'key_type':'field_title','records':records[start:start+20]}
                    effect('refresh:'+s['title']+':'+op+':'+str(start),lambda p=payload,o=op:self.call(['smartsheet','records',o],p))

    def grant_administrator(self,docid):
        from scheduling_graph import ADMIN
        return self.call(['doc','members','update'],{'docid':docid,'add_member_list':{'items':[{'userid':ADMIN,'user_type':'user','user_auth':'edit'}]}})
    def rename(self,docid,title):return self.call(['doc','names','update'],{'docid':docid,'new_name':title})
