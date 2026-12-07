"""Normalize trusted DB values without losing named fields or stringifying records."""
import sqlite3
from datetime import date,datetime

def json_value(value):
 if isinstance(value,sqlite3.Row):return {key:json_value(value[key]) for key in value.keys()}
 if isinstance(value,dict):return {key:json_value(item) for key,item in value.items()}
 if isinstance(value,(list,tuple)):return [json_value(item) for item in value]
 if isinstance(value,(datetime,date)):return value.isoformat()
 if value is None or isinstance(value,(str,int,float,bool)):return value
 raise TypeError('Unsupported context type: '+type(value).__name__)
