import asyncio

# Serialize potentially conflicting operations.
PIPELINE_LOCK = asyncio.Lock()
TELETHON_LOCK = asyncio.Lock()

