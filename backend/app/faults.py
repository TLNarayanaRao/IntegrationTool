"""Structured activity faults shared by Studio and portable Python activities."""
import json


class MinaFault(Exception):
    def __init__(self,message: str,*,fault_type='UserDefinedException',code='',details=None,cause=None):
        super().__init__(message);self.fault_type=fault_type;self.code=code;self.details=details or {};self.cause=cause


class RuntimeFault(MinaFault, RuntimeError):
    """A typed fault that callers written for RuntimeError still catch."""


def configured_fault(config):
    details = config.get('details', {})
    if isinstance(details, str) and details.strip():
        try:
            details = json.loads(details)
        except ValueError:
            details = {'text': details}
    if config.get('stackTrace'):
        details = {**(details if isinstance(details, dict) else {'value': details}), 'stackTrace': config['stackTrace']}
    return MinaFault(str(config.get('message') or '').strip() and str(config['message']) or 'Business fault',
                     fault_type=str(config.get('errorType') or config.get('type') or 'UserDefinedException'),
                     code=str(config.get('code') or ''), details=details)
