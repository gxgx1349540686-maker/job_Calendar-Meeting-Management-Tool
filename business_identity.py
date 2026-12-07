"""Keep business submitter, responsible person and authenticated origin separate."""
from organization import settings
KNOWN_NAMES=settings().get('contact_names', {})

def defaults(payload,submitter,owner_field='负责人'):
    result=dict(payload)
    if not result.get('提报人来源'):result.setdefault('提报人ID',submitter)
    result.setdefault('提报人',KNOWN_NAMES.get(result.get('提报人ID',submitter),result.get('提报人ID',submitter)))
    if result.get('负责人来源')=='默认提报人':
        result.pop(owner_field,None)
        result['负责人来源']='待用户指定'
    elif not result.get(owner_field):result['负责人来源']='待用户指定'
    from attendance_policy import apply
    return apply(result)
