"""Starter classification, event handoff and scheduling shared by execution modes."""

CONTINUOUS_EVENT_OPERATIONS = {
    'basic': ('sqs_receive', 's3_event', 'cdc_receive'),
    'timer': ('schedule',),
    'file': ('poll',),
    'ems': ('queue_receiver', 'topic_subscriber'),
    'jms': ('receive_message',),
    'amqp': ('receive',),
    'kafka': ('receive', 'get'),
    'pubsub': ('subscribe',),
    'sap': ('idoc_listener', 'rfc_bapi_listener'),
}
HTTP_EVENT_OPERATIONS = {'http_listener': ('listen',), 'rest': ('receiver',), 'soap': ('service',)}


def starter_mode(kind, operation):
    if kind == 'http_listener' or operation in HTTP_EVENT_OPERATIONS.get(kind, ()):
        return 'http'
    if operation in CONTINUOUS_EVENT_OPERATIONS.get(kind, ()):
        return 'schedule' if kind == 'timer' else 'listener'
    if kind in ('start', 'timer'):
        return 'once'
    return None


def graph_starters(activities, transitions, activity_id, is_start, is_external):
    incoming = set(transitions)
    roots = [item for item in activities if activity_id(item) not in incoming]
    external = [item for item in roots if not is_start(item) and is_external(item)]
    return external or [item for item in roots if is_start(item)]


def event_available(output):
    if not isinstance(output, dict):
        return output is not None
    if output.get('scheduledTime'):
        return True
    if 'received' in output:
        return bool(output['received'])
    if 'count' in output:
        return int(output.get('count') or 0) > 0
    return bool(output.get('messages') or output.get('MessageID') or output.get('messageId') or output.get('body') is not None)


def timer_enabled(value):
    return value is True or str(value).strip().lower() in ('true', '1', 'yes', 'on')


def timer_repeat(config):
    """Return whether to continue and the delay after a successful timer job."""
    if str(config.get('scheduleMode') or '').strip().lower() == 'cron':
        return True, 0.0
    if not timer_enabled(config.get('repeatEnabled')):
        return False, 0.0
    seconds = {'seconds': 1, 'minutes': 60, 'hours': 3600, 'days': 86400}
    interval = float(config.get('interval') or 1) * seconds.get(str(config.get('unit') or 'minutes').lower(), 60)
    return True, max(1.0, interval)


if __name__ == '__main__':
    import argparse
    import json
    from pathlib import Path

    parser = argparse.ArgumentParser(description='Generate the Studio starter operation registry')
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    registry = {'continuous': CONTINUOUS_EVENT_OPERATIONS, 'http': HTTP_EVENT_OPERATIONS}
    args.output.write_text(json.dumps(registry, indent=2) + '\n', encoding='utf-8')
