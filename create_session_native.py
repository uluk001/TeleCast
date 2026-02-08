from telethon.sync import TelegramClient
from telethon.sessions import StringSession

api_id = int(input("API_ID: "))
api_hash = input("API_HASH: ")

with TelegramClient(StringSession(), api_id, api_hash) as client:
    # первый запуск попросит телефон/код/2FA (если есть)
    print("SESSION_STRING:", client.session.save())
