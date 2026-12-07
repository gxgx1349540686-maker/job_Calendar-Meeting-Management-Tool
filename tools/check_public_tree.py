"""Guard against accidental runtime data in the publish tree."""
from pathlib import Path
import re
root=Path(__file__).resolve().parents[1]
errors=[]
for p in root.rglob('*'):
 if not p.is_file() or any(x in p.parts for x in ('.git','.venv','__pycache__')):continue
 if p.suffix in ('.db','.log','.csv') or p.name.endswith('.local.json'):errors.append(str(p.relative_to(root)))
 if p.suffix in ('.py','.json','.md','.txt'):
  if re.search(r'\b(?:woHi|wrHi)[A-Za-z0-9_-]{12,}',p.read_text(encoding='utf-8')):errors.append(str(p.relative_to(root))+': tenant identifier')
print('\n'.join(errors) if errors else 'Public tree automated checks passed; manual content review remains required.')
raise SystemExit(bool(errors))
