"""
Sample 2: Null / None handling bug.
User lookup can return None, but caller accesses user.name without checking.
"""
from typing import Optional


class User:
    def __init__(self, name: str, email: str):
        self.name = name
        self.email = email


def find_user_by_id(user_id: int) -> Optional[User]:
    if user_id <= 0:
        return None
    return User("Alice", "alice@example.com")


def get_formatted_user_greeting(user_id: int) -> str:
    user = find_user_by_id(user_id)
    if user is None:
        return "Welcome, Guest!"
    return f"Welcome, {user.name.upper()}!"

