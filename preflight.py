"""Offline deployment validation. Never connects or sends messages."""
import json
from pathlib import Path
ROOT=Path(__file__).resolve().parent

def check(root=ROOT):
    errors=[]
    values={}
    for name in ('config.local.json','organization.local.json','agent_rules.json'):
        try:
            values[name]=json.loads((root/name).read_text(encoding='utf-8-sig'))
        except (OSError,ValueError):
            errors.append(name+': missing or invalid JSON')
    cfg=values.get('config.local.json',{})
    if cfg.get('deployment_authorized') is not True:
        errors.append('deployment: explicit local authorization required')
    for key in ('bot_id','bot_secret','api_key','base_url','model'):
        if not cfg.get(key) or '你的' in str(cfg.get(key)):
            errors.append('config: '+key+' required')
    org=values.get('organization.local.json',{})
    for key in ('admin_user_id','meeting_group_id'):
        if not org.get(key) or str(org[key]).startswith('example_'):
            errors.append('organization: '+key+' required')
    if 'UNCONFIGURED' in json.dumps(values.get('agent_rules.json',{})):
        errors.append('rules: unresolved organization identifiers')
    from runtime_settings import settings,validate
    try: errors.extend(validate(settings()))
    except (ValueError,KeyError,TypeError,OSError): errors.append('runtime: invalid parameters')
    return errors

if __name__=='__main__':
    errors=check()
    print('\n'.join(errors) if errors else 'Offline configuration check passed; external permissions not verified.')
    raise SystemExit(bool(errors))
