"""Variable values are owned by a task, a job, or an application environment."""
from copy import deepcopy
from threading import RLock


class SharedVariables:
    def __init__(self):
        self.lock = RLock()
        self.applications = {}

    def access(self, operation, config, payload, *, application, job):
        name = str(config.get('name') or '').strip()
        scope = str(config.get('scope') or 'application').lower()
        if not name:
            raise ValueError('Shared Variable requires a name')
        if scope not in ('application', 'job'):
            raise ValueError('Shared Variable scope must be Application or Job')
        with self.lock:
            if scope == 'job':
                values = job
            elif operation == 'set_shared_variable':
                values = self.applications.setdefault(application, {})
            else:
                values = self.applications.get(application, {})
            if operation == 'set_shared_variable':
                values[name] = deepcopy(config.get('value', payload))
            return {'name': name, 'value': deepcopy(values.get(name, config.get('default')))}

    def clear_application(self, project_id):
        with self.lock:
            for scope in tuple(self.applications):
                if scope[0] == project_id:
                    del self.applications[scope]
