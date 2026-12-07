"""Deployment parameters. Local settings override documented example defaults."""
import json
from pathlib import Path
ROOT=Path(__file__).resolve().parent

def settings():
    defaults=json.loads((ROOT/'runtime.example.json').read_text(encoding='utf-8'))
    path=ROOT/'runtime.local.json'
    if path.exists():
        def merge(a,b):
            for k,v in b.items():
                if isinstance(v,dict) and isinstance(a.get(k),dict):merge(a[k],v)
                else:a[k]=v
        merge(defaults,json.loads(path.read_text(encoding='utf-8')))
    return defaults

def section(name):return settings()[name]
def enabled(name):return section('timers').get(name) is True

def topic(key):return section('meetings')[key]['name']
def role(key):
    value=section('roles').get(key)
    if not value:raise ValueError('Missing configured role: '+key)
    return value


def meeting_key(title):
    for key,value in section('meetings').items():
        if any(name and name in str(title) for name in [value['name'],*value.get('aliases',[])]):return key
    return None

def validate(config):
    errors=[]
    for key in ('step_minutes','max_duration_minutes','default_duration_minutes'):
        if type(config['planning'].get(key)) is not int or config['planning'][key]<=0:errors.append('planning.'+key+' must be positive')
    if any(type(day) is not int or not 0<=day<=6 for day in config['planning']['workdays']):errors.append('invalid planning.workdays')
    stages=config['approval']['stages']
    if [s.get('key') for s in stages]!=['部门领导','组织负责人']:errors.append('approval supports exactly two ordered stages; configure labels and recipients, not internal keys')
    return errors
