"""Expose shared telemetry when generated support modules run in the source tree."""

from ..observability import inject_messaging, instrument, messaging_carrier

__all__ = ['inject_messaging', 'instrument', 'messaging_carrier']
