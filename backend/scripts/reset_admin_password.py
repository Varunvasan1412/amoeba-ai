"""Set a new password for an existing Amoeba admin user (Docker / any database the backend is configured for).

Run it yourself in a terminal (it asks for the password, which is not shown while typing):

    docker exec -it amoeba-ai-backend-1 python scripts/reset_admin_password.py

Only the chosen user's password changes. Nothing else is touched.
"""
import asyncio
import getpass
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlmodel import select  # noqa: E402

from app.core.database import async_session, engine  # noqa: E402
from app.core.security import get_password_hash, verify_password  # noqa: E402
from app.models.user import User  # noqa: E402


async def main():
    username = input("Username to reset (e.g. admin): ").strip()
    async with async_session() as s:
        user = (await s.execute(select(User).where((User.username == username) | (User.email == username)))).scalars().first()
        if not user:
            print(f"No user called '{username}'. Nothing changed.")
            return
        pw = getpass.getpass("New password: ")
        if not pw or pw != getpass.getpass("Repeat new password: "):
            print("Empty password or the two didn't match. Nothing changed.")
            return
        user.hashed_password = get_password_hash(pw)
        s.add(user)
        await s.commit()
        ok = verify_password(pw, user.hashed_password)
        print(f"Password for '{user.username}' updated." if ok else "Something went wrong, please try again.")
    await engine.dispose()


asyncio.run(main())
