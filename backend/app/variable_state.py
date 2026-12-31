"""Variable values are owned by a task, a job, or an application environment."""
from copy import deepcopy
from decimal import Decimal
from math import isfinite
from threading import RLock

JSON_TYPES = {str: 'string', int: 'integer', float: 'number', bool: 'boolean',
              dict: 'object', list: 'array', type(None): 'null'}


def matches_task_variable_type(value, data_type):
    if data_type == 'any':
        return True
    if type(value) is Decimal:
        # Exact decimals (json_exact) are JSON numbers, never integers.
        return data_type == 'number' and value.is_finite()
    actual = JSON_TYPES.get(type(value))
    if actual == 'number' and not isfinite(value):
        return False
    return actual == data_type or (data_type == 'number' and actual == 'integer')


def validate_variable_binding(name, value, binding, assets, *, kind='Task'):
    if binding and binding[0]:
        from .task_variable_schema import validate_task_variable_schema
        validate_task_variable_schema(name, value, *binding, assets, kind=kind)


def validate_shared_variable_value(declaration, value, assets):
    if not matches_task_variable_type(value, declaration.data_type):
        actual = JSON_TYPES.get(type(value), type(value).__name__)
        if type(value) is float and not isfinite(value):
            actual = 'non-finite number'
        raise ValueError(f'Shared variable "{declaration.name}" expects {declaration.data_type} but received {actual}')
    if declaration.schema_id:
        catalogue = assets if isinstance(assets, dict) else {item.id: item for item in assets}
        validate_variable_binding(declaration.name, value, (declaration.schema_id, declaration.schema_root), catalogue, kind='Shared')


def initial_task_variables(task, schemas=()):
    values = {}
    assets = {item.id: item for item in schemas} if any(item.schema_id for item in task.task_variables) else {}
    for variable in task.task_variables:
        if variable.name in values:
            raise ValueError('Task variable names must be unique within a task')
        validate_variable_binding(variable.name, variable.value, (variable.schema_id, variable.schema_root), assets)
        values[variable.name] = deepcopy(variable.value)
    return values


def declared_task_variables(task):
    return {variable.name for variable in getattr(task, 'task_variables', ())}


def access_task_variable(operation, config, variables, payload, declared_types, bindings=None, assets=None):
    name = str(config.get('variable') or '').strip()
    if not name:
        raise ValueError('A task variable name is required')
    assigning = operation == 'assign'
    value = config.get('value', payload) if assigning else variables.get(name, config.get('default'))
    data_type = declared_types.get(name, 'any')
    if not matches_task_variable_type(value, data_type):
        actual = JSON_TYPES.get(type(value), type(value).__name__)
        if type(value) is float and not isfinite(value):
            actual = 'non-finite number'
        raise ValueError(f'Task variable "{name}" expects {data_type} but received {actual}')
    if assigning:
        validate_variable_binding(name, value, (bindings or {}).get(name), assets or {})
        variables[name] = deepcopy(value)
    return {'name': name, 'value': deepcopy(value)}


def shadowed_task_variables(context):
    names = set(context.get('_shadowedTaskVariables', ()))
    for group in context.get('groupStack', ()):
        names.update(group.get('previousVariables', {}))
        if group.get('accumulatorVariable'):
            names.add(group['accumulatorVariable'])
    return names


class SharedVariables:
    def __init__(self):
        self.lock = RLock()
        self.applications = {}
        self.declarations = {}

    def bind_application(self, project_id, declarations=None):
        # Existing jobs keep this generation after Stop. New jobs get fresh state.
        with self.lock:
            state = self.applications.setdefault(project_id, {})
            if declarations is None:
                return state
            current = {item.name: item for item in declarations if item.scope == 'application'}
            previous = self.declarations.get(project_id, {})
            if current != previous:
                changed = {name for name in current.keys() | previous.keys() if current.get(name) != previous.get(name)}
                # Values in the state are immutable to callers. Copy the buckets so
                # an in-flight job on the old declaration cannot rewrite the new state.
                state = {
                    key: (dict(values) if key[1] else {name: value for name, value in values.items() if name not in changed})
                    for key, values in state.items()
                }
                self.applications[project_id] = state
                self.declarations[project_id] = deepcopy(current)
            return state

    def copy_application(self, state, environment):
        with self.lock:
            return {key: deepcopy(values) for key, values in state.items() if key[0] == environment}

    def snapshot(self, state, environment, alias, job, declarations=()):
        application_values = {item.name: item.value for item in declarations if item.scope == 'application'}
        job_values = {item.name: item.value for item in declarations if item.scope == 'job'} if job is not None else {}
        with self.lock:
            application_values.update(state.get((environment, alias), {}))
            job_values.update(job or {})
            return {'application': deepcopy(application_values), 'job': deepcopy(job_values)}

    def access(self, operation, config, payload, *, application, job, application_state=None, declarations=(), assets=()):
        resource_id = config.get('sharedVariableId')
        if resource_id:
            declaration = next((item for item in declarations if item.id == resource_id), None)
            if declaration is None:
                raise ValueError(f'Shared Variable resource "{resource_id}" was not found')
            name, scope = declaration.name, declaration.scope
        else:
            name = str(config.get('name') or '').strip()
            scope = str(config.get('scope') or 'application').lower()
            if not name:
                raise ValueError('Choose a Shared Variable from Resources')
            if scope not in ('application', 'job'):
                raise ValueError('Shared Variable scope must be Application or Job')
            declaration = next((item for item in declarations if item.scope == scope and item.name == name), None)
        assigning = operation == 'set_shared_variable'
        fallback = declaration.value if declaration else config.get('default')
        if assigning:
            value = deepcopy(config.get('value', payload))
            if declaration:
                validate_shared_variable_value(declaration, value, assets)
        with self.lock:
            if scope == 'job':
                values = job
            else:
                project_id, environment, alias = application
                state = application_state if application_state is not None else self.bind_application(project_id)
                key = (environment, alias)
                values = state.setdefault(key, {}) if assigning else state.get(key, {})
            if assigning:
                values[name] = value
            result = deepcopy(values.get(name, fallback))
        if declaration and not assigning:
            validate_shared_variable_value(declaration, result, assets)
        return {'name': name, 'value': result}

    def clear_application(self, project_id):
        with self.lock:
            # A job that is still ending keeps the values it started with; new jobs get fresh ones.
            self.declarations.pop(project_id, None)
            self.applications.pop(project_id, None)
