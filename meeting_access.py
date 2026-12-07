"""Submission access is checked before extraction or persistence."""
from scheduling_graph import ADMIN
from business_identity import KNOWN_NAMES

def exists(db,name):return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name=?",(name,)).fetchone())

def allowed(db,uid,kind='meeting',roles=()):
 if uid==ADMIN:return True
 if kind=='meeting':
  if set(roles).intersection({'提报人','统筹人','最高级审批员'}):return True # Explicit administrator-configured role.
  return exists(db,'meeting_reporters') and bool(db.execute('SELECT 1 FROM meeting_reporters WHERE userid=?',(uid,)).fetchone())
 if kind=='agenda':
  if uid in KNOWN_NAMES:return True
  if exists(db,'verified_contacts') and db.execute('SELECT 1 FROM verified_contacts WHERE userid=?',(uid,)).fetchone():return True
  return False
 return False
