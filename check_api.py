import asyncio

import httpx


async def test():
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            r = await client.post(
                "http://127.0.0.1:8000/process",
                json={
                    "question": "Какой адрес электронной почты у отдела продаж?",
                    "context": "Отдел продаж: sales@example.com\nОтдел поддержки: support@example.com",
                },
            )
            print(f"Status: {r.status_code}")
            print(f"Body: {r.json()}")
        except Exception as e:
            print(f"Error: {e}")


asyncio.run(test())
