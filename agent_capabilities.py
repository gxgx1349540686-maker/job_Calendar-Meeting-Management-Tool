"""Trusted, versioned rule and skill loading for the live agent nodes."""
import json
from functools import lru_cache
from pathlib import Path
ROOT=Path(__file__).resolve().parent
TOOLS={
 '发送正式日程':('管理员随时检索已有正式版并发到会议群或指定人员；明确新请求可以重发，同一请求去重；无正式版不发送草稿','review-and-publish'),
 '发送会议提报通知':('管理员可随时单独要求发送会议收集要求，不依赖已排期或审批，不是发布正式日程；核验发送回执和幂等','meeting-collection'),
 '业务决策事项提报':('接收业务决策议题及可选新增参会人，默认常驻名单，按周期截止并汇总核对，不当作普通会议缺时间草稿','meeting-collection'),
 '业务决策事项查询':('只读取明确目标周的业务决策会议事项/议题及来源、可选新增人员，不返回普通会议或业务运营台账，不因尚未生成整场会议而漏查','meeting-collection'),
 '修改日程展示':('只调整图的显示隐藏与版式，不改业务备注；对象明确后发送新版图，可与独立业务查询并存','artifact-edit'),
 '取消会议':('按名称、目标周定位草稿或会议；截止前提报人或管理员可撤回未纳入排期的提报，保留历史；已纳入排期需审批，发布后走调整审批；缺对象保留取消任务等待补充，不新建会议','review-and-publish'),
 '登记发布后调整':('接收任何成员对已公布会议的调整或冲突反馈，登记原文与来源，主动送管理员审批；不直接修改正式版','review-and-publish'),
 '会议提报':('支持单场或多场自然语言提报及独立草稿补充，不吞掉同句查询','meeting-collection'),
 '提报查询':('查询当周普通会议提报和未提交草稿；查询业务决策事项应选业务决策事项查询；非管理员不见内部审批状态','meeting-collection'),
 '保存会议模板':('保存可继承字段及来源版本，不继承旧日期和单周例外','meeting-collection'),
 '任务管理':('按具体任务编号暂停、恢复、取消或查询；不阻塞其他任务','admin-handoff'),
 '发起审批请求':('管理员指定接收人、核对内容和超时默认，15分钟一次共3次','delegated-approval'),
 '创建企业日程':('单独预约按管理员授权执行；正式群图文发布成功后自动从同版示例城市会议快照创建或差异更新并回读，BU和草稿不预约，未知结果不重建','calendar-booking'),
 '会议查询':('读取正式版本及实际草稿/待核对/待安排阶段，不把未发布全部显示为草稿；不修改会议','meeting-collection'),
 '状态查询':('读取实际任务、发送与失败回执，不返回会议草稿代替原因','admin-handoff'),
 '生成排期预览':('管理员要求排某周会议、生成会议地图时，有新增或修改先更新排期及图，只有实际输入未变才返回现有图；没有则启动BU核实及排期。明确重排则重新执行。缺资料给具体补充提示，确认或修改保存原提报并接续，不重复登记','meeting-collection'),
 '确认整体排布':('确认当前版本；终审回改确认后可直接发布','review-and-publish'),
 '发布会议日程':('已确认且获发布指示时发送完整文字和图片到会议群','review-and-publish'),
 '补发会议文字':('对已发布版补齐未成功的文字，不重发图片','review-and-publish'),
 '修改会议':('按对象阶段核验版本并执行明确业务变更；管理员当前排期核对阶段的明确字段修订直接更新并回读、发新版图，独立于尚未回答的冲突问题。已送领导审核或发布后仍走相应审批，默认规则不冒充现有记录已写入','conflict-resolution'),
 '生成日程图':('生成或索取个人核对图，不替代群发布','artifact-edit'),
 '准备送审':('首次顺序审批；终审回改不再重送','review-and-publish'),
 '确认BU':('核对待录入BU版本及待定占用','meeting-collection'),
 '事项查询':('查询有权限的业务/运营事项台账，不受会议草稿锁定','meeting-collection'),
 '事项登记预览':('明确台账后预览事项登记，不以文字报告已写入','meeting-collection'),
 '发起专项核对':('管理员选定方向和对象后向相关人核对并转回回复','conflict-resolution'),
 '拟定冲突方案':('验证约束，给出不重复方向，等待管理员选择','conflict-resolution')}

@lru_cache(maxsize=12)
def _read(path,stamp):return Path(path).read_text(encoding='utf-8-sig')
def read(path):
    p=Path(path);return _read(str(p),p.stat().st_mtime_ns)
def rules():return json.loads(read(ROOT/'agent_rules.json'))
def skill(name):
    if name not in {v[1] for v in TOOLS.values()}:raise ValueError('未登记的Agent处理流程')
    text=read(ROOT/'agent_skills'/name/'SKILL.md')
    if not text.startswith('---\n'):raise ValueError('处理流程缺少元数据')
    header,body=text[4:].split('\n---\n',1)
    meta={k.strip():v.strip() for line in header.splitlines() if ':' in line for k,v in [line.split(':',1)]}
    if meta.get('name')!=name or not meta.get('description'):raise ValueError('处理流程元数据无效')
    return {'name':name,'description':meta['description'],'instructions':body.strip()}
def catalog():return [{'名称':name,'用途':skill(name)['description']} for name in sorted({v[1] for v in TOOLS.values()})]
def context_for(node,task_context=None):
    book=rules();module=node.split('.')[0]
    selection={
      'operations_followup':(['operations_automation'],[]),
      'operations_automation':(['operations_automation'],[]),
      'bu_image':(['weekly','bu_latest_policy','bu_week_correction'],['meeting-collection']),
      'bu_materials':(['weekly','bu_latest_policy','bu_week_correction'],['meeting-collection']),
      'bu_week_resolution':(['weekly','bu_latest_policy','bu_week_correction'],['meeting-collection']),
      'decision_collection':(['collection','weekly','decision_meeting','inquiry_followup_policy'],['meeting-collection']),
      'collection_defaults':(['collection','inquiry_followup_policy'],['meeting-collection']),
      'inquiry_followup':(['approval','inquiry_followup_policy'],['admin-handoff']),
      'meeting_pending_router':(['query','approval','meeting_interaction_policy'],['review-and-publish']),
      'meeting_semantics':(['collection','weekly','query'],['meeting-collection']),
      'meeting_dialogue':(['collection','query'],['meeting-collection']),
      'multi_meetings':(['collection','query'],['meeting-collection']),
      'delegated_approvals':(['approval'],['delegated-approval']),
      'approval_jobs':(['approval'],['delegated-approval']),
      'meeting_intake':(['collection','weekly'],['meeting-collection']),
      'conflict_directions':(['attendance'],['conflict-resolution']),
      'review_changes':(['attendance','approval'],['conflict-resolution','review-and-publish']),
      'special_inquiries':(['attendance'],['admin-handoff']),
      'admin_handoff':(['attendance','approval'],['admin-handoff']),
      'review_feedback':(['approval'],['review-and-publish']),
      'action_review':(['approval','attendance','collection'],['review-and-publish','calendar-booking']),
      'native_calendar':(['approval','attendance','collection'],['calendar-booking']),
      'conversation_control':(['artifacts'],['artifact-edit']),
      'message_understanding':(['artifacts','attendance','bu_week_correction'],['artifact-edit','admin-handoff']),
      'agent_gateway':(['query','approval','collection','attendance'],['calendar-booking']),
      'conversation_router':(['query'],[])}
    sections,names=selection.get(module,([],[]))
    result={'规则版本':book['version'],'基本契约':book['service']['rules'],'相关业务规则':{k:book[k] for k in sections},'已加载处理流程':[skill(n) for n in names]}
    result['提报权限']=book.get('permissions',{})
    if module in ('meeting_semantics','meeting_dialogue','multi_meetings','meeting_intake','agent_gateway','conversation_router','approval_jobs','meeting_collection'):
        result['业务决策会议规则']=book.get('decision_meeting',{})
    if module in ('meeting_semantics','meeting_dialogue','multi_meetings','meeting_intake','agent_gateway','special_inquiries','inquiry_followup','approval_jobs','meeting_duplicates'):
        result['会议对象一致性规则']=book.get('meeting_identity',book.get('test_meeting_identity',{}))
        result['专项核对后续规则']=book.get('inquiry_followup_policy',{})
    weeks=set();meeting_names=set()
    def find_week(value,depth=0):
        if depth>5:return
        if isinstance(value,dict):
            for key,item in value.items():
                if key in ('目标周','周次','周一日期','week') and isinstance(item,str):weeks.add(item)
                elif key in ('名称','会议名称','title') and isinstance(item,str):meeting_names.add(item)
                elif isinstance(item,(dict,list)):find_week(item,depth+1)
        elif isinstance(value,list):
            for item in value[:8]:find_week(item,depth+1)
    find_week(task_context)
    if len(weeks)==1:result['仅本目标周例外']=[item for item in book.get('week_overrides',[]) if item['week'] in weeks and item['meeting'] in meeting_names]
    if module in ('agent_gateway','conversation_router','conversation_control'):
        result['可用处理流程']=catalog()
        result['工具契约']={k:v[0] for k,v in TOOLS.items()}
    if module in ('agent_gateway','conversation_control','message_understanding'):
        result['固定发布格式']={'群公告':json.loads(read(ROOT/'templates/group-message-format.json')),'日程图':read(ROOT/'templates/会议图输出规范.md')}
    return result

def validate():
    book=rules();assert book['collection']['duration_minutes']['普通会议']==60
    for item in catalog():assert skill(item['名称'])['instructions']
    assert all((ROOT/p).is_file() for p in book['artifacts']['templates'])
    return {'规则版本':book['version'],'处理流程数量':len(catalog()),'工具数量':len(TOOLS)}
