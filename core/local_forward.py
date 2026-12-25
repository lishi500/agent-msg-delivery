"""One explicit local inbox forward; no host dispatch, Relay, or background work.

This is a local-operator CLI primitive, not a host identity or permissions API.
The caller must already be authorized to act for the named source and must have
confirmed the exact destination ID. This function does not grant that access.
"""
import re
import time
import uuid

from inbox_store import MSG_ID_RE, NAME_RE, Refused

_LOCAL_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}')


def _id(value, pattern, kind):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise Refused('expected an exact local %s ID' % kind)
    return value


def _receipt(source, destination, original, forwarded, *, duplicate):
    return {'sourceId': source, 'destinationId': destination, 'originalId': original,
            'forwardedId': forwarded, 'duplicate': duplicate}


def forward_local(store, source_id, destination_id, message_id, *, now=None):
    """Queue one manual-only local copy and complete its original in a single write.

    Source and destination are exact registered thread IDs, not names, aliases,
    or remote addresses. The original must be pending and expressly addressed
    to the source. Replaying a committed request returns the same receipt;
    changing its destination is refused. No host handoff is implied by success.
    """
    source_id = _id(source_id, _LOCAL_ID, 'source session')
    destination_id = _id(destination_id, _LOCAL_ID, 'destination session')
    message_id = _id(message_id, MSG_ID_RE, 'message')
    if source_id == destination_id:
        raise Refused('the destination must be a different local session')
    now = time.time() if now is None else now

    with store._locked():
        messages, state = store._load()
        by_id = {row.get('id'): row for row in messages}
        source = state['sessions'].get(source_id)
        destination = state['sessions'].get(destination_id)
        if source is None or destination is None:
            raise Refused('both exact session IDs must be registered in the local inbox')
        original = by_id.get(message_id)
        if original is None or original.get('to') != source_id:
            raise Refused('message is not explicitly addressed to the local source session')

        # The receipt lives in the same committed list as both message changes.
        # Missing or inconsistent history never authorizes reconstructing a copy.
        if 'forwardedTo' in original:
            recorded = original['forwardedTo']
            if not isinstance(recorded, dict) or recorded.get('destinationId') != destination_id:
                raise Refused('message already forwarded to a different destination or has an invalid receipt')
            child = by_id.get(recorded.get('messageId'))
            provenance = child.get('forwardedFrom') if child is not None else None
            if (original.get('status') != 'submitted' or child is None or child.get('to') != destination_id
                    or not isinstance(provenance, dict) or provenance.get('messageId') != message_id
                    or provenance.get('sourceId') != source_id):
                raise Refused('the prior forwarding receipt cannot be verified; do not resend')
            return _receipt(source_id, destination_id, message_id, child['id'], duplicate=True)

        if original.get('status') != 'pending' or original.get('attempt') or original.get('approvedBy'):
            raise Refused('only unreserved, unapproved pending messages can be forwarded')
        if store._auto_live(state, source_id, now):
            raise Refused('switch the source session to Manual before forwarding')
        if original.get('attachments'):
            raise Refused('local forwarding does not support attachments; nothing changed')
        if 'routingTeam' in original:
            raise Refused('team-routed messages cannot be forwarded outside their explicit delivery scope')
        sender = source.get('name')
        previous_sender, body = original.get('sender'), original.get('body')
        if (not isinstance(sender, str) or not NAME_RE.fullmatch(sender)
                or not isinstance(previous_sender, str) or not isinstance(body, str)):
            raise Refused('invalid registered sender or message')

        new_id = uuid.uuid4().hex
        while new_id in by_id or (store.root / 'attachments' / new_id).exists():
            new_id = uuid.uuid4().hex
        forwarded = {
            'id': new_id, 'seq': store._max_seq(messages) + 1, 'sender': sender,
            'to': destination_id, 'toName': store._session_name(state, destination_id),
            'toHost': store._host(state, destination_id), 'toLink': store._link(state, destination_id),
            'preview': (body.strip().splitlines() or [''])[0][:160], 'body': body,
            'receivedAt': now, 'status': 'pending', 'noAuto': True,
            # Do not copy Relay origin/dedup metadata or an original approval.
            'forwardedFrom': {'messageId': message_id, 'sourceId': source_id, 'sender': previous_sender},
        }
        original.update(status='submitted', updatedAt=now, outcomeReason='Forwarded to a local inbox (queued only).',
                        forwardedTo={'destinationId': destination_id, 'messageId': new_id})
        messages.append(forwarded)
        store._write(store.inbox, messages)
        return _receipt(source_id, destination_id, message_id, new_id, duplicate=False)
