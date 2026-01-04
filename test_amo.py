import asyncio
import os
from dotenv import load_dotenv
from amo import create_contact, AMOError

load_dotenv()

async def main():
    try:
        res = await create_contact(name="Test User", phone="+71234567890")
        print("Success:", res)
    except AMOError as e:
        print("AMOError:", e)
    except Exception as e:
        print("Other error:", e)

if __name__ == '__main__':
    asyncio.run(main())
