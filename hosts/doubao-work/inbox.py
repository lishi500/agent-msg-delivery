#!/usr/bin/env python3
"""A manual local Agent Msg Delivery mailbox for Doubao Work. No app integration."""
import argparse
import re
import sys
import unicodedata
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'core'))
from inbox_store import Refused, Store, StoreError, default_runtime, delivery_text  # noqa: E402

HOST = 'doubao-work'


def mailbox_name(text):
    name = text.strip().lower()
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,31}', name):
        raise argparse.ArgumentTypeError('mailbox names use 2–32 lowercase letters, digits or dashes')
    return name


def message_id(text):
    if not re.fullmatch(r'[0-9a-f]{12,32}', text):
        raise argparse.ArgumentTypeError('provide the full message ID printed by list')
    return text


def mailbox_id(name):
    return 'pull-doubao-work-' + uuid.uuid5(uuid.NAMESPACE_URL, 'agentconnect:doubao-work:' + name).hex


def one_line(value):
    return ''.join(' ' if unicodedata.category(c)[0] in ('C', 'Z') else c for c in str(value)).strip()


def printable_text(text):
    # Preserve the source on pipes/files; do not execute message control codes in a terminal.
    if not sys.stdout.isatty():
        return text
    return ''.join(c if c in '\n\t' or unicodedata.category(c) != 'Cc' else f'\\x{ord(c):02x}' for c in text)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, help='inbox folder (defaults to the existing Agent Msg Delivery runtime)')
    parser.add_argument('--mailbox', type=mailbox_name, default=HOST, help='mailbox name (default: doubao-work)')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('register', help='register this local-only pull mailbox without touching the app')
    commands.add_parser('list', help='list explicitly addressed pending messages')
    commands.add_parser('read', help='print one pending message for manual copy and paste').add_argument('id', type=message_id)
    commands.add_parser('done', help='mark one addressed message handled after you manually transferred it').add_argument('id', type=message_id)
    args = parser.parse_args(argv)
    try:
        runtime = Path(args.runtime or default_runtime()).expanduser().resolve()
        store = Store(runtime)
        thread = mailbox_id(args.mailbox)
        if args.command == 'register':
            store.register_pull(args.mailbox, HOST, thread)
            print(f'Registered local mailbox {args.mailbox}; no Doubao Work session was bound.')
            return 0
        name, waiting = store.pull_waiting(thread, HOST)
        if args.command == 'list':
            if not waiting:
                print(f'No messages waiting for {name}.')
            for msg in waiting:
                print(f'{msg["id"]}  {one_line(msg.get("displaySender", msg["sender"]))}  {one_line(msg["preview"])[:80]}')
            return 0
        msg = next((item for item in waiting if item['id'] == args.id), None)
        if msg is None:
            raise Refused('no pending message with that ID in this mailbox')
        if args.command == 'read':
            print(printable_text(delivery_text(msg)))
        else:
            store.mark_read(msg['id'], thread)
            print(f'Marked {msg["id"]} handled in {name}; no message was sent to Doubao Work by this command.')
        return 0
    except (Refused, StoreError, OSError) as error:
        print(f'Agent Msg Delivery: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(main())
