#!/usr/bin/env python
"""Bujji management CLI. Run: python manage.py <command>"""

import asyncio
import argparse
import sys
import getpass
from loguru import logger
from rich.console import Console
from rich.table import Table
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from database.session import AsyncSessionLocal, create_tables
from database.setup_db import initialize_database
from database.models import User, Preference
from api.auth import hash_password

console = Console()

async def create_user_command():
    console.print("[bold green]Create New User[/bold green]")
    name = input("Name: ").strip()
    username = input("Username: ").strip()
    
    password = getpass.getpass("Password: ")
    confirm_password = getpass.getpass("Confirm Password: ")
    if password != confirm_password:
        console.print("[bold red]Passwords do not match![/bold red]")
        sys.exit(1)
        
    language = input("Language (default: en): ").strip()
    if not language:
        language = 'en'

    async with AsyncSessionLocal() as db:
        result = await db.execute(select(User).where(User.username == username))
        if result.scalars().first():
            console.print("[bold red]Error: Username already exists.[/bold red]")
            sys.exit(1)

        user = User(
            username=username,
            name=name,
            password_hash=hash_password(password),
            language=language
        )
        db.add(user)
        await db.flush()

        pref = Preference(user_id=user.id, language=language)
        db.add(pref)
        
        await db.commit()
        console.print(f"[bold green]User {username} created successfully with ID {user.id}[/bold green]")

async def list_users_command():
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(User))
        users = result.scalars().all()

        table = Table(title="Bujji Users")
        table.add_column("ID", style="cyan", no_wrap=True)
        table.add_column("Username", style="magenta")
        table.add_column("Name", style="green")
        table.add_column("Created At", style="yellow")

        for u in users:
            table.add_row(str(u.id), u.username, u.name, str(u.created_at))

        console.print(table)

async def delete_user_command(username: str):
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(User).where(User.username == username))
        user = result.scalars().first()
        if not user:
            console.print(f"[bold red]User '{username}' not found.[/bold red]")
            sys.exit(1)
            
        confirm = input(f"Are you sure you want to delete user '{username}'? (y/N): ")
        if confirm.lower() != 'y':
            console.print("Cancelled.")
            sys.exit(0)
            
        await db.delete(user)
        await db.commit()
        console.print(f"[bold green]User {username} deleted successfully.[/bold green]")

async def reset_password_command(username: str):
    async with AsyncSessionLocal() as db:
        result = await db.execute(select(User).where(User.username == username))
        user = result.scalars().first()
        if not user:
            console.print(f"[bold red]User '{username}' not found.[/bold red]")
            sys.exit(1)
            
        password = getpass.getpass("New Password: ")
        confirm_password = getpass.getpass("Confirm New Password: ")
        if password != confirm_password:
            console.print("[bold red]Passwords do not match![/bold red]")
            sys.exit(1)
            
        user.password_hash = hash_password(password)
        db.add(user)
        await db.commit()
        console.print(f"[bold green]Password for {username} reset successfully.[/bold green]")

async def init_db_command():
    console.print("[bold blue]Initializing Database...[/bold blue]")
    await initialize_database()
    console.print("[bold green]Database initialization complete.[/bold green]")

def main():
    parser = argparse.ArgumentParser(description="Bujji management CLI.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("create-user", help="Create a new user account")
    subparsers.add_parser("list-users", help="List all users")
    
    del_parser = subparsers.add_parser("delete-user", help="Delete a user account")
    del_parser.add_argument("username", help="Username to delete")
    
    reset_parser = subparsers.add_parser("reset-password", help="Reset a user's password")
    reset_parser.add_argument("username", help="Username to reset password for")

    subparsers.add_parser("init-db", help="Initialize the database")

    args = parser.parse_args()

    if args.command == "create-user":
        asyncio.run(create_user_command())
    elif args.command == "list-users":
        asyncio.run(list_users_command())
    elif args.command == "delete-user":
        asyncio.run(delete_user_command(args.username))
    elif args.command == "reset-password":
        asyncio.run(reset_password_command(args.username))
    elif args.command == "init-db":
        asyncio.run(init_db_command())

if __name__ == "__main__":
    main()
