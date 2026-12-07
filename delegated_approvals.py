"""Prepare an administrator's reusable send-to-X approval request."""
import json
from scheduling_graph import ADMIN
from action_review import initialize,offer
from special_inquiries import contacts

async def request(workflow,uid,mid,week,text):
    if uid!=ADMIN:return '指定他人审批需要最高管理员授权。'
    db=workflow.db;initialize(db)
    result=await workflow.extract('整理管理员委托审批请求，返回 {"接收人":"","问题":"","超时默认":null,"通过后执行核对项":null,"待补充":[]}。'
        '接收人从已核实联系人匹配；只输出管理员明确指定的默认结果，格式{"决定":"通过|拒绝|待定|保留原安排|指定处理","说明":""}。'
        '每15分钟发送一次共3次，初次、15分、30分，45分钟无回复按默认。未指定默认可以发送，45分钟无回复停止并只转管理员一次，不能猜同意。'
        '通过后执行核对项仅当管理员明确要求对方同意后执行某个待核对动作时填其真实编号；普通核对仅返回管理员。',text,{'已核实联系人':list(contacts(db)),'待核对动作':[{'编号':n,'类型':kind,'参数':json.loads(raw)} for n,kind,raw in db.execute("SELECT id,kind,payload FROM action_reviews WHERE userid=? AND state='待确认'",(uid,))]})
    if not result.get('接收人') or not result.get('问题'):return '请明确发给谁审批以及要核对的具体内容；当前未发送。'
    params={'接收人':result['接收人'],'问题':result['问题'],'超时默认':result.get('超时默认'),'关联':{}}
    latest=db.execute('SELECT revision FROM schedule_runs WHERE week=? ORDER BY rowid DESC LIMIT 1',(week,)).fetchone()
    if latest:params['关联'].update({'week':week,'revision':latest[0]})
    target=result.get('通过后执行核对项')
    if target is not None:
        if not db.execute("SELECT 1 FROM action_reviews WHERE id=? AND userid=? AND state='待确认'",(target,ADMIN)).fetchone():return '没有定位到属于管理员的可执行核对项，未发送。'
        params['关联']['on_approve_action']=target
    n=offer(db,uid,'发起审批请求',params,json.dumps(params,ensure_ascii=False))
    default=params.get('超时默认')
    return f'核对项{n}：发给{params["接收人"]}审批：{params["问题"]}。\n'+('三次未回复默认：'+default['说明'] if isinstance(default,dict) and default.get('说明') else '本次未指定默认，超时停止并转管理员。')+'\n按15分钟一次共3次，45分钟处理默认。请核对后确认，当前尚未发送。'
