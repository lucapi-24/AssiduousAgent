"""Admin commands, e.g. ``assiduous-admin create-user --org Acme --email a@b.c --name "A B"``."""

import argparse
import asyncio
import getpass

from sqlalchemy import func, select

from assiduous_api.core.security import WeakPasswordError, check_password_policy, hash_password
from assiduous_api.db.session import get_sessionmaker
from assiduous_api.models import Organisation, User, UserRole


async def create_user(org_name: str, email: str, name: str, role: UserRole, password: str) -> None:
    async with get_sessionmaker()() as session:
        org = await session.scalar(select(Organisation).where(Organisation.name == org_name))
        if org is None:
            org = Organisation(name=org_name)
            session.add(org)
            await session.flush()
        if await session.scalar(select(User.id).where(func.lower(User.email) == email.lower())):
            msg = f"User {email} already exists"
            raise SystemExit(msg)
        session.add(
            User(
                organisation_id=org.id,
                email=email.lower(),
                full_name=name,
                role=role,
                hashed_password=hash_password(password),
            )
        )
        await session.commit()
    print(f"Created {role.value} {email} in {org_name}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="assiduous-admin")
    sub = parser.add_subparsers(dest="command", required=True)
    cu = sub.add_parser("create-user", help="Create a user (and its organisation if new)")
    cu.add_argument("--org", required=True)
    cu.add_argument("--email", required=True)
    cu.add_argument("--name", required=True)
    cu.add_argument("--role", choices=[r.value for r in UserRole], default=UserRole.ADMIN.value)
    args = parser.parse_args()

    password = getpass.getpass("Password: ")
    try:
        check_password_policy(password, email=args.email)
    except WeakPasswordError as exc:
        raise SystemExit(str(exc)) from exc
    asyncio.run(create_user(args.org, args.email, args.name, UserRole(args.role), password))


if __name__ == "__main__":
    main()
