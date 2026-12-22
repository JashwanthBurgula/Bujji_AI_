"""
backend/contacts/cli.py -- Management CLI for Bujji Contacts Store.

Usage:
  python backend/contacts/cli.py list [--show-full]
  python backend/contacts/cli.py add --name NAME --phone PHONE [--relationship REL] [--aliases A1,A2]
  python backend/contacts/cli.py edit --name NAME [--phone PHONE] [--relationship REL] [--aliases A1,A2]
  python backend/contacts/cli.py delete --name NAME
  python backend/contacts/cli.py add-alias --name NAME --alias ALIAS
  python backend/contacts/cli.py export [--output PATH]
  python backend/contacts/cli.py import --input PATH [--execute]
"""
from __future__ import annotations

import argparse
import json
import logging
import pathlib
import sys
from typing import List, Optional

logger = logging.getLogger("bujji.contacts.cli")

_BACKEND = pathlib.Path(__file__).resolve().parent.parent
_ROOT = _BACKEND.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from contacts.models import Contact, mask_phone_number, validate_e164_phone
from contacts.contact_resolver import ContactResolver, contact_resolver


def cmd_list(args: argparse.Namespace, resolver: ContactResolver) -> int:
    contacts = resolver.list_contacts()
    if not contacts:
        print("No contacts found.")
        return 0

    print(f"{'Name':<20} | {'Phone':<18} | {'Relationship':<15} | {'Aliases'}")
    print("-" * 75)
    for c in contacts:
        phone_display = c.phone if args.show_full else mask_phone_number(c.phone)
        rel_display = c.relationship or "-"
        alias_display = ", ".join(c.aliases) if c.aliases else "-"
        print(f"{c.canonical_name:<20} | {phone_display:<18} | {rel_display:<15} | {alias_display}")
    print(f"\nTotal contacts: {len(contacts)}")
    return 0


def cmd_add(args: argparse.Namespace, resolver: ContactResolver) -> int:
    try:
        norm_phone = validate_e164_phone(args.phone)
    except ValueError as e:
        print(f"Error validating phone number: {e}", file=sys.stderr)
        return 1

    aliases = [a.strip() for a in args.aliases.split(",") if a.strip()] if args.aliases else []
    contact = Contact(
        canonical_name=args.name.strip(),
        phone=norm_phone,
        aliases=aliases,
        relationship=args.relationship.strip() if args.relationship else None,
    )
    resolver.add_contact(contact)
    masked = mask_phone_number(norm_phone)
    print(f"Added contact '{args.name}' with phone {masked}.")
    return 0


def cmd_edit(args: argparse.Namespace, resolver: ContactResolver) -> int:
    name = args.name.strip()
    norm_phone = None
    if args.phone:
        try:
            norm_phone = validate_e164_phone(args.phone)
        except ValueError as e:
            print(f"Error validating phone number: {e}", file=sys.stderr)
            return 1

    aliases = [a.strip() for a in args.aliases.split(",") if a.strip()] if args.aliases is not None else None
    rel = args.relationship.strip() if args.relationship is not None else None

    success = resolver.edit_contact(
        canonical_name=name,
        phone=norm_phone,
        relationship=rel,
        aliases=aliases,
    )
    if success:
        print(f"Updated contact '{name}'.")
        return 0
    else:
        print(f"Contact '{name}' not found.", file=sys.stderr)
        return 1


def cmd_delete(args: argparse.Namespace, resolver: ContactResolver) -> int:
    name = args.name.strip()
    success = resolver.delete_contact(name)
    if success:
        print(f"Deleted contact '{name}'.")
        return 0
    else:
        print(f"Contact '{name}' not found.", file=sys.stderr)
        return 1


def cmd_add_alias(args: argparse.Namespace, resolver: ContactResolver) -> int:
    name = args.name.strip()
    alias = args.alias.strip()
    success = resolver.add_alias(name, alias)
    if success:
        print(f"Added alias '{alias}' to '{name}'.")
        return 0
    else:
        print(f"Contact '{name}' not found.", file=sys.stderr)
        return 1


def cmd_export(args: argparse.Namespace, resolver: ContactResolver) -> int:
    contacts = resolver.list_contacts()
    data = [c.to_dict() for c in contacts]
    output_text = json.dumps(data, indent=2)

    if args.output:
        out_path = pathlib.Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(output_text, encoding="utf-8")
        print(f"Exported {len(contacts)} contacts to {args.output}")
    else:
        print(output_text)
    return 0


def cmd_import(args: argparse.Namespace, resolver: ContactResolver) -> int:
    in_path = pathlib.Path(args.input)
    if not in_path.exists():
        print(f"File not found: {args.input}", file=sys.stderr)
        return 1

    try:
        with open(in_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        print(f"Error reading JSON from {args.input}: {e}", file=sys.stderr)
        return 1

    if not isinstance(data, list):
        print("Import file must contain a JSON array of contacts.", file=sys.stderr)
        return 1

    existing_names = {c.canonical_name.lower() for c in resolver.list_contacts()}
    new_count = 0
    existing_count = 0

    valid_contacts: List[Contact] = []
    for item in data:
        try:
            c = Contact.from_dict(item)
            valid_contacts.append(c)
            if c.canonical_name.lower() in existing_names:
                existing_count += 1
            else:
                new_count += 1
        except Exception as e:
            logger.warning("Skipping invalid entry during import: %s", e)

    # DRY-RUN BY DEFAULT
    if not args.execute:
        print(
            f"Dry-run import: {len(valid_contacts)} contacts found ({new_count} new, {existing_count} existing). No changes made."
        )
        return 0

    # Actually execute
    applied_count = 0
    for c in valid_contacts:
        resolver.add_contact(c)
        applied_count += 1

    print(f"Successfully imported {applied_count} contacts ({new_count} new, {existing_count} updated).")
    return 0


def main(argv: Optional[List[str]] = None, resolver: Optional[ContactResolver] = None) -> int:
    parser = argparse.ArgumentParser(description="Bujji Contacts Management CLI")
    parser.add_argument("--storage", help="Optional contacts storage file path")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # list
    p_list = subparsers.add_parser("list", help="List all contacts")
    p_list.add_argument("--show-full", action="store_true", help="Display full phone numbers without masking")

    # add
    p_add = subparsers.add_parser("add", help="Add a new contact")
    p_add.add_argument("--name", required=True, help="Canonical contact name")
    p_add.add_argument("--phone", required=True, help="Phone number in E.164 or 10-digit format")
    p_add.add_argument("--relationship", help="Kinship or social relationship (e.g. brother, friend)")
    p_add.add_argument("--aliases", help="Comma-separated aliases")

    # edit
    p_edit = subparsers.add_parser("edit", help="Edit an existing contact")
    p_edit.add_argument("--name", required=True, help="Canonical name of contact to edit")
    p_edit.add_argument("--phone", help="New phone number")
    p_edit.add_argument("--relationship", help="New relationship")
    p_edit.add_argument("--aliases", help="New comma-separated aliases")

    # delete
    p_del = subparsers.add_parser("delete", help="Delete a contact")
    p_del.add_argument("--name", required=True, help="Canonical name of contact to delete")

    # add-alias
    p_alias = subparsers.add_parser("add-alias", help="Add alias to existing contact")
    p_alias.add_argument("--name", required=True, help="Canonical name of contact")
    p_alias.add_argument("--alias", required=True, help="Alias to add")

    # export
    p_exp = subparsers.add_parser("export", help="Export contacts to JSON")
    p_exp.add_argument("--output", help="Output file path (prints to stdout if omitted)")

    # import (dry-run by default)
    p_imp = subparsers.add_parser("import", help="Import contacts from JSON")
    p_imp.add_argument("--input", required=True, help="Input JSON file path")
    p_imp.add_argument(
        "--execute",
        action="store_true",
        help="Apply changes to database (default: dry-run mode printing counts only)",
    )

    args = parser.parse_args(argv)

    active_resolver = resolver
    if active_resolver is None:
        if args.storage:
            active_resolver = ContactResolver(storage_path=args.storage)
        else:
            active_resolver = contact_resolver

    if args.command == "list":
        return cmd_list(args, active_resolver)
    elif args.command == "add":
        return cmd_add(args, active_resolver)
    elif args.command == "edit":
        return cmd_edit(args, active_resolver)
    elif args.command == "delete":
        return cmd_delete(args, active_resolver)
    elif args.command == "add-alias":
        return cmd_add_alias(args, active_resolver)
    elif args.command == "export":
        return cmd_export(args, active_resolver)
    elif args.command == "import":
        return cmd_import(args, active_resolver)

    return 0


if __name__ == "__main__":
    sys.exit(main())
