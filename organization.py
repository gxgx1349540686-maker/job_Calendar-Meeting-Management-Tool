"""Local organization configuration; no tenant identities ship in source."""
import json
from pathlib import Path

def settings():
    path = Path(__file__).resolve().parent / 'organization.local.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
