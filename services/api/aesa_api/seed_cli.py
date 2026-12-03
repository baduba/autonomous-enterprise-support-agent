"""Seed demo data without starting the API (used by ``make seed``)."""

from __future__ import annotations

import asyncio
import logging

from aesa_core.config import get_settings
from aesa_core.db import Database
from aesa_core.search import build_search_index

from .seed import DEMO_USERS, seed_all

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")


async def main() -> None:
    settings = get_settings()
    db = Database(settings.database_url)
    await db.create_all()
    index = build_search_index(settings.search_backend, settings.embedding_dim)
    async with db.session() as session:
        report = await seed_all(session, settings, index)
    await db.dispose()
    print("seed report:", report)
    if settings.demo_mode:
        print(f"\ndemo accounts (password: {settings.demo_password})")
        for user in DEMO_USERS:
            print(f"  {user['role']:<14} {user['email']}")


if __name__ == "__main__":
    asyncio.run(main())
