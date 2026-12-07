"""Preview distinct conflict directions; selection gates every external question."""
import json
from scheduling_graph import ADMIN
from action_review import initialize,offer
from conflict_policy import policy

def offer_directions(db,uid,source,week,revision,plans):
    if uid!=ADMIN:return '参会冲突方向由最高管理员选择。'
    initialize(db);lines=[]
    for plan in plans[:3]:
        requests=plan.get('核对请求',[])
        if not requests:continue
        originals={}
        for x in requests:
            row=db.execute('SELECT payload FROM meetings WHERE id=? AND week=?',(x.get('会议编号'),week)).fetchone()
            if not row:break
            originals[x['会议编号']]=row[0]
        else:
            payload={'周一日期':week,'排布版本':revision,'核对组':source,'处理方向':plan['方向'],'核对请求':requests,'会议原文':originals}
            n=offer(db,uid,'发起专项核对',payload,revision)
            lines.append(f'方向{len(lines)+1}（核对项{n}）：{plan["方向"]}\n前提：{plan.get("前提","需相关方确认")}\n选定后核对：'+'；'.join(x['接收人姓名']+'—'+x['问题'] for x in requests))
    return '\n\n'.join(lines)+'\n\n请先选择处理方向，可直接说方向名称或确认对应核对项。未选择前，不联系相关人员、不修改会议。'

async def prepare(workflow,uid,mid,week,text):
    if uid!=ADMIN:return '参会冲突方向由最高管理员选择。'
    db=workflow.db
    row=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
    if not row:return '暂无可关联排布，请先明确会议与目标周。'
    from special_inquiries import contacts
    plans=await workflow.extract(policy()+'\n拟定最多三个不重复的处理方向，只生成预览，不发送。返回 {"方案":[{"方向":"","前提":"","核对请求":[{"会议编号":"","接收人姓名":"","核对事项":"","问题":"","需确认参数":[]}]}],"待澄清":""}。分段参会需确认参数列可参会开始和可参会结束。上下文未给出完整可用时段时，不能假定能改期；提报人与负责人分开。不要把仅分段参会与调整相关议题重复列为两个方案。联系人身份不明时指出待核实，不能猜账号。',text,{'目标周':week,'会议':[{'会议编号':k,'提报人ID':owner,**json.loads(raw)} for k,owner,raw in db.execute('SELECT id,owner,payload FROM meetings WHERE week=?',(week,))],'已验证联系人':list(contacts(db))})
    return offer_directions(db,uid,mid,week,row[0],plans.get('方案',[]))+('\n待澄清：'+str(plans['待澄清']) if plans.get('待澄清') else '')
