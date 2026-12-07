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
