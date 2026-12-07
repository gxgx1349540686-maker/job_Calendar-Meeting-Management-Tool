"""Test-only weekly preview scheduling; one shared flow for timer and requests."""
async def tick(workflow,bot,admin,current):
 from schedule_preview_flow import tick as preview_tick
 return await preview_tick(workflow,current)
