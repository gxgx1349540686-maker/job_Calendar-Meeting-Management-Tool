"""Weekly entry point for native new-table migration without a copy API dependency."""
from datetime import date,timedelta

def due(current):
    friday=current.replace(hour=9,minute=20,second=0,microsecond=0)-timedelta(days=(current.weekday()-4)%7)
    return friday-timedelta(days=7) if friday>current else friday

def execute(workflow,slot):
    from operations_migration import prepare
    return prepare(workflow,slot,date.fromisoformat(slot))

async def tick(workflow,bot,current):
    from operations_migration import tick as migrate
    return await migrate(workflow,bot,current)
