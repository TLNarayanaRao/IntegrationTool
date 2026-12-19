"""Durable cursor for strictly ordered AI Build publications."""
import asyncio
import hashlib
import json
import time
import uuid
from decimal import Decimal

from .message_state import _connection, MessageStateException


_LEASE = 300


class DeliveryLeaseLost(MessageStateException):
    """The delivery lease could not be renewed while a send was in flight."""


def _digest(value):
    def encode(obj):
        if isinstance(obj, Decimal) and obj.is_finite():
            return str(obj)
        if isinstance(obj, bytes):
            return {'bytesSha256': hashlib.sha256(obj).hexdigest()}
        raise MessageStateException('Delivery recovery requires a serializable document.')

    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     default=encode, allow_nan=False).encode()).hexdigest()


def _identity(ctx, policy):
    data = ctx['input']
    key = data.get('request')
    for part in policy['requestKey'].split('.'):
        key = key.get(part) if isinstance(key, dict) else None
    if type(key) not in (str, int, float, Decimal) or not str(key).strip():
        raise MessageStateException('Missing or invalid duplicate prevention key: ' + policy['requestKey'])
    task = ctx['_process']
    environment = ctx['context'].get('environment') or 'local'
    scope = [ctx['project'].id, environment, task.id, policy['requestKey'], key]
    # Keep batch boundaries and target order in the fingerprint. Reusing an
    # identifier with a different plan must never suppress a new destination.
    protected = [a for a in task.activities if a.config.get('deliveryRecovery')]
    if (len(protected) != policy['count'] or
            any(a.config['deliveryRecovery'] != {**policy, 'ordinal': i} for i, a in enumerate(protected))):
        raise MessageStateException('The protected delivery order changed. Regenerate the Publication task.')
    destinations = [[a.id, a.type, a.config] for a in protected]
    groups = [g.config for g in task.groups if g.id == 'Deliver-Items']
    return _digest(scope), _digest([data['value'], destinations, groups])


def _transition(action, backend, identity, position, owner, retention):
    key, fingerprint = identity
    db, shared = _connection({'stateBackend': backend})
    try:
        if shared:
            db.execute('SELECT pg_advisory_xact_lock(1296649793, 1)')
            db.execute('CREATE SCHEMA IF NOT EXISTS mina_message_state')
            now = db.execute('SELECT EXTRACT(EPOCH FROM clock_timestamp())::double precision').fetchone()[0]
        else:
            db.execute('BEGIN IMMEDIATE')
            now = time.time()
        db.execute('CREATE TABLE IF NOT EXISTS delivery_progress (id TEXT PRIMARY KEY, fingerprint TEXT, '
                   'cursor_pos INTEGER, owner TEXT, lease DOUBLE PRECISION, expires DOUBLE PRECISION)')
        db.execute('CREATE INDEX IF NOT EXISTS delivery_expiry ON delivery_progress(expires)')
        if action == 'claim':
            if position == 0:
                db.execute('DELETE FROM delivery_progress WHERE id IN (SELECT id FROM delivery_progress '
                           'WHERE expires<=? AND lease<=? LIMIT 128)', (now, now))
            row = db.execute('SELECT fingerprint,cursor_pos,owner,lease,expires FROM delivery_progress WHERE id=?',
                             (key,)).fetchone()
            if not row or max(row[3], row[4]) <= now:
                if position:
                    raise MessageStateException('Delivery progress expired. Restart from the first destination.')
                db.execute('INSERT INTO delivery_progress VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET '
                           'fingerprint=excluded.fingerprint,cursor_pos=0,owner=excluded.owner,'
                           'lease=excluded.lease,expires=excluded.expires',
                           (key, fingerprint, 0, owner, now + _LEASE, now + retention))
            elif row[0] != fingerprint:
                raise MessageStateException('Duplicate key conflicts with the saved document or delivery plan.')
            elif position < row[1]:
                db.commit()
                return False
            elif position != row[1] or row[3] > now:
                raise MessageStateException('Delivery is in progress or an earlier send is unfinished.')
            else:
                db.execute('UPDATE delivery_progress SET owner=?,lease=?,expires=? WHERE id=?',
                           (owner, now + _LEASE, now + retention, key))
        else:
            renew = action == 'renew'
            changed = db.execute('UPDATE delivery_progress SET cursor_pos=?,owner=?,lease=?,expires=? '
                                 'WHERE id=? AND owner=? AND cursor_pos=? AND lease>?',
                                 (position + int(action == 'complete'), owner if renew else '',
                                  now + _LEASE if renew else 0, now + retention, key, owner, position, now))
            if changed.rowcount != 1:
                raise MessageStateException('Delivery lease lost. Check the broker before replaying.')
        db.commit()
        return True
    finally:
        db.close()


async def deliver(activity, ctx, send):
    policy = activity.config['deliveryRecovery']
    retention = policy['retentionSeconds']
    if type(retention) is not int or not 86400 <= retention <= 31536000:
        raise MessageStateException('Invalid delivery retention.')
    if '_deliveryIdentity' not in ctx:
        ctx['_deliveryIdentity'] = await asyncio.to_thread(_identity, ctx, policy)
    batch = ctx['vars']['currentIndex'] if policy['batched'] else 1
    position = (batch - 1) * policy['count'] + policy['ordinal']
    if (activity.config.get('errorPolicy') or {}).get('action') in ('ignore', 'continue'):
        raise MessageStateException('A protected delivery cannot ignore a failed send.')
    owner = uuid.uuid4().hex

    async def transition(action):
        return await asyncio.to_thread(_transition, action, policy['stateBackend'],
                                       ctx['_deliveryIdentity'], position, owner, retention)

    if not await transition('claim'):
        ctx['runtime'].log(ctx['logs'], 'INFO', f'{activity.name} already delivered, skipping batch {batch}',
                           activity.id, kind='deliveryRecovery')
        return {'alreadyDelivered': True, 'batch': batch}

    async def renew():
        while True:
            await asyncio.sleep(_LEASE / 3)
            await transition('renew')

    heartbeat = asyncio.create_task(renew())
    sending = asyncio.ensure_future(send(activity, ctx))
    try:
        try:
            await asyncio.wait({sending, heartbeat}, return_when=asyncio.FIRST_COMPLETED)
            if not sending.done():
                # The lease renewal failed (heartbeat only ends on error): another
                # replica may now claim this position, so stop sending instead of
                # racing it into a duplicate delivery.
                sending.cancel()
                await asyncio.gather(sending, return_exceptions=True)
                lease_error = heartbeat.exception() if heartbeat.done() and not heartbeat.cancelled() else None
                raise DeliveryLeaseLost('Delivery lease lost while sending; the send was cancelled. '
                                        'Check the broker before replaying.') from lease_error
            result = sending.result()
        finally:
            if not sending.done():
                sending.cancel()
                await asyncio.gather(sending, return_exceptions=True)
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
    except DeliveryLeaseLost:
        raise  # The lease is gone; releasing it would only mask this error.
    except Exception:
        await transition('release')
        raise
    await transition('complete')
    return result
