from __future__ import annotations
import json
from unicodedata import category, normalize
from typing import Annotated, Any, Literal
from pydantic import BaseModel, Field, JsonValue, PrivateAttr, field_validator, model_validator
from .transform_compat import normalize_transform_activity
from .project_files import check_files
from .variable_state import matches_task_variable_type
from .flow_intake import CONTINUOUS_EVENT_OPERATIONS as CONTINUOUS_EVENT_OPERATIONS, graph_starters, starter_mode

ActivityKind = Literal[
    'start', 'http', 'http_listener', 'http_response', 'rest', 'soap',
    'file', 'ftp', 'sftp', 'jdbc', 'snowflake', 'amqp', 'excel', 'xml', 'json', 'avro', 'flat',
    'mapper', 'script_transform', 'transform', 'ai_transform', 'log', 'confirm', 'catch', 'throw', 'rethrow', 'timer', 'call_task', 'ems', 'jms', 'kafka', 'pubsub', 'sap', 'java', 'python', 'basic', 'end'
]
PackagePath = Annotated[str, Field(max_length=1024, pattern=r'^[\p{L}\p{N}_-]+(?:/[\p{L}\p{N}_-]+){0,15}$')]
PackageCategory = Literal['tasks', 'resources', 'schemas']

class SharedResource(BaseModel):
    _memory_owner: tuple[str, str] | None = PrivateAttr(default=None)
    id: str
    type: Literal['jdbc', 'snowflake', 'amqp', 'ftp', 'sftp', 'http', 'ems', 'jms', 'kafka', 'pubsub', 'sap', 'sap_tid', 'trading_partner', 'smtp', 'imap', 'ldap'] = 'jdbc'
    name: str
    package_path: PackagePath = 'Default'
    config: dict[str, Any] = Field(default_factory=dict)
    library_origin: dict[str, Any] | None = None

class Activity(BaseModel):
    id: str
    type: ActivityKind
    name: str
    position: dict[str, float] = Field(default_factory=lambda: {'x': 100, 'y': 100})
    config: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode='before')
    @classmethod
    def normalize_transform_identifiers(cls, activity):
        return normalize_transform_activity(activity)

class GroupDefinition(BaseModel):
    id: str
    type: Literal['if', 'while', 'for_each', 'iterate', 'repeat', 'repeat_on_error', 'scope', 'none',
                  'critical_section', 'transaction_jdbc', 'pick_first', 'parallel_for_each', 'scatter_gather',
                  'first_successful', 'async']
    name: str
    member_activity_ids: list[str] = Field(default_factory=list)
    config: dict[str, Any] = Field(default_factory=dict)
    position: dict[str, float] = Field(default_factory=lambda: {'x': 100, 'y': 100})
    size: dict[str, float] = Field(default_factory=lambda: {'width': 420, 'height': 220})
    parent_group_id: str | None = None

class Transition(BaseModel):
    id: str
    source: str
    target: str
    label: str = ''
    type: Literal['success', 'success_condition', 'success_no_match', 'error'] = 'success'
    condition: str = ''
    bw_xpath: dict[str, Any] | None = None
    color: str = Field(default='', pattern=r'^(#[0-9a-fA-F]{6})?$')

class EnvironmentProperty(BaseModel):
    key: str
    value: Any = ''
    data_type: Literal['string', 'integer', 'long', 'number', 'boolean', 'dateTime', 'password', 'json'] = 'string'

    @model_validator(mode='after')
    def coerce_typed_value(self):
        if self.data_type in ('integer','long') and isinstance(self.value, str) and self.value.strip(): self.value = int(self.value)
        elif self.data_type == 'number' and isinstance(self.value, str) and self.value.strip():
            self.value = float(self.value)
            if self.value != self.value or abs(self.value) == float('inf'): raise ValueError('must be a finite number')
        elif self.data_type == 'boolean' and isinstance(self.value, str): self.value = self.value.lower() in ('true','1','yes','on')
        elif self.data_type == 'json' and isinstance(self.value, str) and self.value.strip():
            import json
            # A JSON string value ("text") is stored unquoted after the first save, so
            # text that is not JSON stays text instead of failing every later save.
            try: self.value = json.loads(self.value)
            except ValueError: pass
        return self

def default_environment_properties() -> list[EnvironmentProperty]:
    """Project-global defaults available to every task and shared resource."""
    values = [
        ('runtime.logDirectory', '', 'string'),
        ('advanced.logPayload', False, 'boolean'),
        ('advanced.retryEnabled', False, 'boolean'),
        ('advanced.retryCount', 3, 'integer'),
        ('advanced.retryIntervalSeconds', 60, 'integer'),
        ('advanced.groupMaxIterations', 10000, 'integer'),
    ]
    return [EnvironmentProperty(key=key, value=value, data_type=data_type) for key, value, data_type in values]

class SchemaAsset(BaseModel):
    id: str
    name: str
    content: str
    source_path: str = ''
    sample: bool = False
    package_path: PackagePath = 'Default'
    library_origin: dict[str, Any] | None = None

class ProjectFile(BaseModel):
    """A file of any type under Resources; settings name it as project:/<folder>/<name>."""
    folder: str
    name: str
    content: str = Field(default='', repr=False)  # Base64
    # Alias of the Integration Library that brings the file; never stored with the project.
    library_origin: str | None = Field(default=None, exclude_if=lambda value: value is None)

def find_schema(schemas, reference: str) -> SchemaAsset | None:
    """Stable IDs win even when an earlier file has that display name."""
    if not reference:
        return None
    legacy = None
    for schema in schemas:
        if schema.id == reference:
            return schema
        if legacy is None and schema.name == reference:
            legacy = schema
    return legacy


def transport_placeholder_message(config: dict) -> str | None:
    placeholder = config.get('aiTransportPlaceholder')
    if not isinstance(placeholder, dict) or placeholder.get('role') not in ('source', 'target'):
        return None
    role = 'starter' if placeholder['role'] == 'source' else 'publication'
    return f'Replace the {role} transport placeholder for {placeholder.get("protocol", "the requested protocol")} in Studio.'


def is_event_activity(activity: Activity) -> bool:
    return starter_mode(activity.type, activity.config.get('operation', '')) is not None

def effective_event_activities(activities: list[Activity], transitions: list[Transition] | None = None) -> list[Activity]:
    """Return event activities that are actual task entry points.

    Receiver/get activities may also be used deliberately in the middle of a
    task. Those remain ordinary blocking/polling activities and must not replace
    an explicit root Start activity as the deployed event source.
    """
    return graph_starters(activities, (edge.target for edge in transitions or ()),
                          lambda activity: activity.id, lambda activity: activity.type == 'start', is_event_activity)

class TaskVariable(BaseModel):
    name: str = Field(pattern=r'^[A-Za-z_][A-Za-z0-9_]*$')
    value: JsonValue = None
    data_type: Literal['any', 'string', 'integer', 'number', 'boolean', 'object', 'array'] = Field(
        default='any', exclude_if=lambda value: value == 'any')
    schema_id: str = Field(default='', exclude_if=lambda value: not value)
    schema_root: str = Field(default='', exclude_if=lambda value: not value)

    @model_validator(mode='after')
    def check_initial_type(self):
        if not matches_task_variable_type(self.value, self.data_type):
            raise ValueError(f'Task variable "{self.name}" requires a {self.data_type} initial value')
        return self


class SharedVariable(TaskVariable):
    id: str = ''
    scope: Literal['application', 'job'] = 'application'

    @model_validator(mode='after')
    def check_initial_type(self):
        if not matches_task_variable_type(self.value, self.data_type):
            raise ValueError(f'Shared variable "{self.name}" requires a {self.data_type} initial value')
        if not self.id:
            self.id = f'{self.scope}:{self.name}'
        return self


class TrackedField(BaseModel):
    """A business key recorded for every job of a Task (see ``tracked_fields``)."""
    name: str = Field(pattern=r'^[A-Za-z_][A-Za-z0-9_.-]{0,63}$')
    expression: str = Field(min_length=1, max_length=500)
    mask: bool = Field(default=False, exclude_if=lambda value: not value)


class ProcessDefinition(BaseModel):
    id: str = 'main'
    name: str = 'Main Process'
    activities: list[Activity] = Field(default_factory=list)
    transitions: list[Transition] = Field(default_factory=list)
    groups: list[GroupDefinition] = Field(default_factory=list)
    task_variables: list[TaskVariable] = Field(default_factory=list, exclude_if=lambda value: not value)
    # Optional business keys (orderNumber, customerId ...) evaluated when a job ends.
    tracked_fields: list[TrackedField] = Field(default_factory=list, max_length=20, exclude_if=lambda value: not value)

    @field_validator('tracked_fields')
    @classmethod
    def unique_tracked_fields(cls, value):
        if len({field.name.casefold() for field in value}) != len(value):
            raise ValueError('Tracked field names must be unique within a task')
        return value

    @model_validator(mode='after')
    def enforce_single_event_activity(self):
        if len({variable.name for variable in self.task_variables}) != len(self.task_variables):
            raise ValueError('Task variable names must be unique within a task')
        events = effective_event_activities(self.activities, self.transitions)
        if len(events) > 1:
            raise ValueError(f'A Task can contain only one event activity; found: {", ".join(activity.name for activity in events)}')
        catch_ids = {activity.id for activity in self.activities if activity.type == 'catch'}
        if any(transition.target in catch_ids for transition in self.transitions):
            raise ValueError('Transitions cannot target a Catch activity; Catch is entered only by an unhandled exception')
        by_id = {activity.id: activity for activity in self.activities}
        activity_ids = by_id.keys()
        if len(activity_ids) != len(self.activities):
            raise ValueError('Activity identifiers must be unique within a Task')
        transition_ids = {transition.id for transition in self.transitions}
        if len(transition_ids) != len(self.transitions):
            raise ValueError('Transition identifiers must be unique within a Task')
        for transition in self.transitions:
            if transition.source not in activity_ids or transition.target not in activity_ids:
                raise ValueError(f'Transition {transition.id} references a missing activity')
        group_ids = {group.id for group in self.groups}
        if len(group_ids) != len(self.groups):
            raise ValueError('Loop identifiers must be unique within a Task')
        owners: dict[str, str] = {}
        for group in self.groups:
            missing = {key for key in group.member_activity_ids if key not in by_id}
            if missing:
                raise ValueError(f'Loop {group.name} references missing activities: {", ".join(sorted(missing))}')
            if group.parent_group_id and group.parent_group_id not in group_ids:
                raise ValueError(f'Loop {group.name} references a missing parent loop')
            if group.parent_group_id == group.id:
                raise ValueError(f'Loop {group.name} cannot contain itself')
            for activity_id in group.member_activity_ids:
                if activity_id in owners:
                    raise ValueError(f'Activity {activity_id} belongs directly to more than one loop')
                owners[activity_id] = group.id
                member = by_id[activity_id]
                if member.type in ('start', 'end', 'catch') or is_event_activity(member):
                    raise ValueError(f'Loop {group.name} cannot directly contain starter, End, or Catch activity {member.name}')
        parents = {group.id: group.parent_group_id for group in self.groups}
        # A verified ancestor chain is shared by all of its descendants.
        verified = set()
        for group_id in group_ids:
            if group_id in verified:
                continue
            visited: set[str] = set()
            current: str | None = group_id
            while current and current not in verified:
                if current in visited:
                    raise ValueError('Nested loops contain a parent cycle')
                visited.add(current)
                current = parents.get(current)
            verified.update(visited)
        return self

class TaskNote(BaseModel):
    """A note on the Studio canvas. It documents the design; no engine reads it."""
    id: str = Field(min_length=1, max_length=200)
    text: str = Field(default='', max_length=4000)
    x: float = Field(default=80, ge=0, allow_inf_nan=False)
    y: float = Field(default=80, ge=0, allow_inf_nan=False)
    width: float = Field(default=200, gt=0, le=2000, allow_inf_nan=False)
    height: float = Field(default=110, gt=0, le=2000, allow_inf_nan=False)
    color: Literal['yellow', 'blue', 'green', 'pink', 'grey'] = 'yellow'
    fontSize: float | None = Field(default=None, ge=6, le=96, allow_inf_nan=False, exclude_if=lambda value: value is None)


class TaskDefinition(ProcessDefinition):
    kind: Literal['starter', 'subtask'] = 'starter'
    notes: list[TaskNote] = Field(default_factory=list, max_length=200, exclude_if=lambda value: not value)
    description: str = ''
    package_path: PackagePath = 'Default'
    input_schema: dict[str, Any] = Field(default_factory=dict)
    output_schema: dict[str, Any] = Field(default_factory=dict)
    library_origin: dict[str, Any] | None = None

def mcp_tool_lines(value) -> list[tuple[str, str, str]]:
    """(Sub Task reference, tool name, description) of each line of an MCP Server activity."""
    lines = value if isinstance(value, list) else str(value or '').splitlines()
    parts = [[part.strip() for part in str(line).split('|', 2)] + ['', ''] for line in lines]
    return [(row[0], row[1], row[2]) for row in parts if row[0]]


def mcp_tool_tasks(activity: Activity) -> list[str]:
    """Sub Tasks an activity offers as MCP tools: dependencies, like the target of a Call Sub Task."""
    if activity.type != 'basic' or activity.config.get('operation') != 'mcp_server':
        return []
    return [row[0] for row in mcp_tool_lines(activity.config.get('mcpTools'))]


def map_mcp_tools(value, replace) -> str:
    """The tool list with every Sub Task reference passed through ``replace``."""
    return '\n'.join(' | '.join([replace(task), name, description]).rstrip(' |') for task, name, description in mcp_tool_lines(value))


def find_subtask(tasks: list[TaskDefinition], reference: str, *, caller_id: str | None = None,
                 by_id: dict[str, TaskDefinition] | None = None) -> TaskDefinition | None:
    def lookup(identity):
        if by_id is not None:
            return by_id.get(identity)
        return next((task for task in tasks if task.id == identity), None)

    caller = lookup(caller_id) if caller_id is not None else None
    origin = caller.library_origin if caller else None

    def accessible(task):
        return task.kind == 'subtask' and (
            caller_id is None or not task.library_origin or task.library_origin.get('public')
            or (origin and task.library_origin['alias'] == origin['alias'])
        )

    exact = lookup(reference)
    if exact and accessible(exact):
        return exact
    subtasks = (task for task in tasks if accessible(task))
    key = lambda value: '/'.join(normalize('NFKC', '-'.join(part.split())).lower() for part in value.split('/'))
    qualified = '/' in reference
    matches = [task for task in subtasks if key(f'{task.package_path}/{task.name}' if qualified else task.name) == key(reference)]
    return matches[0] if len(matches) == 1 else None

class CustomFunction(BaseModel):
    id: str
    name: str
    parameters: list[str] = Field(default_factory=list)
    expression: str
    description: str = ''
    library_origin: str | None = Field(default=None, exclude_if=lambda value: value is None)

class LibraryPin(BaseModel):
    alias: str = Field(pattern=r'^[a-z][a-z0-9-]{0,47}$')
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    library: dict[str, Any]

# Table -> profile ("*" is the common layer) -> typed entries.
LookupResources = dict[str, dict[str, dict[str, JsonValue]]]


def validate_lookup_resources(tables):
    import re
    for name, layers in tables.items():
        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]{0,119}', name) or '*' not in layers:
            raise ValueError(f'Invalid lookup table name or missing common entries: {name}')
        for entries in layers.values():
            if len(entries) > 5000 or any(not key.strip() for key in entries):
                raise ValueError(f'{name} needs nonempty keys and at most 5,000 entries per layer')
    if len(json.dumps(tables, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8', 'backslashreplace')) > 8 * 1024 * 1024:
        raise ValueError('Lookup tables exceed 8 MiB')
    return tables


class Project(BaseModel):
    lookup_tables: LookupResources = Field(default_factory=dict, exclude_if=lambda value: not value)
    _check_tables = field_validator('lookup_tables')(validate_lookup_resources)

    @model_validator(mode='before')
    @classmethod
    def migrate_saved_tables(cls, data):
        # Only migrate the old saved project snapshot. Never seed from an
        # imported library or restore a project table after the user deletes it.
        if not isinstance(data, dict) or not data.get('library_lookup_tables'):
            return data
        from .integration_libraries import migrate_saved_tables
        return migrate_saved_tables(data)

    id: str
    name: str
    description: str = ''
    resources: list[SharedResource] = Field(default_factory=list)
    packaging: dict[str, Any] = Field(default_factory=lambda: {
        'artifact_name': '', 'version': '1.0.0', 'format': 'mpkg',
        'target': 'on-prem', 'environment': 'production'
    })
    schemas: list[SchemaAsset] = Field(default_factory=list)
    shared_variables: list[SharedVariable] = Field(default_factory=list, exclude_if=lambda value: not value)
    object_packages: dict[PackageCategory, list[PackagePath]] = Field(default_factory=dict)
    custom_functions: list[CustomFunction] = Field(default_factory=list)
    libraries: list[LibraryPin] = Field(default_factory=list, max_length=32)
    properties: dict[str, list[EnvironmentProperty]] = Field(default_factory=lambda: {
        name: default_environment_properties() for name in ('local', 'dev', 'qa', 'pre', 'production')
    })
    active_environment: str = 'local'
    tasks: list[TaskDefinition] = Field(default_factory=list)
    active_task_id: str = ''
    test_suites: dict[str, dict[str, JsonValue]] = Field(
        default_factory=dict, max_length=32, exclude_if=lambda value: not value)
    files: list[ProjectFile] = Field(default_factory=list, exclude_if=lambda value: not value)
    # Folders the user made, so that an empty one is kept. "Files" itself always exists.
    file_folders: list[str] = Field(default_factory=list, max_length=1000, exclude_if=lambda value: not value)
    # Retained in exported JSON for compatibility with projects created before Tasks.
    process: ProcessDefinition | None = None

    @field_validator('test_suites')
    @classmethod
    def validate_test_suites(cls, suites):
        names = {name.lower() for name in suites}
        if len(names) != len(suites) or any(not name or name != name.strip() or len(name) > 120
                                            or any(category(char) in ('Cc', 'Cs') for char in name) for name in suites):
            raise ValueError('MYPYUnit suite names must be unique and contain 1–120 printable characters')
        total = 0
        for suite in suites.values():
            cases = suite.get('cases')
            if not isinstance(cases, list) or not 1 <= len(cases) <= 100 or any(not isinstance(case, dict) for case in cases):
                raise ValueError('Each saved MYPYUnit suite needs 1–100 case objects')
            size = len(json.dumps(suite, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8', 'backslashreplace'))
            if size > 1024 * 1024:
                raise ValueError('A saved MYPYUnit suite exceeds 1 MiB')
            total += size
        if total > 4 * 1024 * 1024:
            raise ValueError('Saved MYPYUnit suites exceed 4 MiB per project')
        return suites

    @model_validator(mode='after')
    def validate_files(self):
        if self.files or self.file_folders:
            check_files([item for item in self.files if not item.library_origin], self.file_folders)
        return self

    def bind_memory_connections(self):
        # Direct callers can pass a prepared resource without the project.
        # Keep this hint off disk and avoid mutating shared model instances.
        owner = (self.id, self.active_environment)
        for index, resource in enumerate(self.resources):
            # A profile override may select memory mode after validation.
            if resource.type in ('ems', 'jms', 'kafka', 'pubsub', 'amqp') and resource._memory_owner != owner:
                bound = resource.model_copy()
                bound._memory_owner = owner
                self.resources[index] = bound

    @model_validator(mode='after')
    def migrate_process_to_tasks(self):
        if len({(variable.scope, variable.name) for variable in self.shared_variables}) != len(self.shared_variables):
            raise ValueError('Shared variable names must be unique within each scope')
        if len({variable.id for variable in self.shared_variables}) != len(self.shared_variables):
            raise ValueError('Shared variable resource IDs must be unique within a project')
        defaults = default_environment_properties()
        for environment in ('local', 'dev', 'qa', 'pre', 'production'):
            current = self.properties.setdefault(environment, [])
            existing = {item.key for item in current}
            current.extend(item.model_copy(deep=True) for item in defaults if item.key not in existing)
        if not self.tasks and self.process:
            self.tasks = [TaskDefinition(**self.process.model_dump(), kind='starter')]
        if self.libraries:
            from .integration_libraries import materialize
            materialize(self)
        self.bind_memory_connections()
        if not self.tasks:
            self.tasks = [TaskDefinition(
                id='main', name='Main Subtask', kind='subtask',
                activities=[
                    Activity(id='Start', name='Start', type='start', position={'x': 70, 'y': 150}),
                    Activity(id='End', name='End', type='end', position={'x': 350, 'y': 150}),
                ],
                transitions=[Transition(id='main-edge', source='Start', target='End')],
            )]
        if not self.active_task_id or not any(task.id == self.active_task_id for task in self.tasks):
            self.active_task_id = self.tasks[0].id
        active = next(task for task in self.tasks if task.id == self.active_task_id)
        self.process = ProcessDefinition(**active.model_dump(include={'id','name','activities','transitions','groups'}))
        return self

class RunRequest(BaseModel):
    input: dict[str, Any] = Field(default_factory=dict)
    environment: str = 'local'
    task_id: str | None = None
    retain_history_input: bool = False
    test_subtask: Literal[False] = False
    task_properties: dict[str, Any] = Field(default_factory=dict)  # what a Call Sub Task would send beside the input

class SubtaskRunRequest(RunRequest):
    input: JsonValue = Field(default_factory=dict)
    input_format: Literal['json', 'xml'] = 'json'
    test_subtask: Literal[True]

class SubtaskInputRequest(BaseModel):
    input: JsonValue = None
    input_format: Literal['json', 'xml'] = 'json'

class AIBuildAsset(BaseModel):
    name: str = Field(min_length=1, max_length=512)
    content: str = Field(max_length=2_796_204)

class AIBuildFileRoles(BaseModel):
    infer_workbook_contracts: bool = False
    source_schema: str | None = Field(default=None, min_length=1, max_length=512)
    target_schema: str | None = Field(default=None, min_length=1, max_length=512)
    mapping_workbooks: list[Annotated[str, Field(min_length=1, max_length=512)]] | None = Field(default=None, max_length=12)
    source_root: str | None = Field(default=None, min_length=1, max_length=4096)
    target_root: str | None = Field(default=None, min_length=1, max_length=4096)
    mapping_worksheets: dict[Annotated[str, Field(min_length=1, max_length=512)],
                             Annotated[str, Field(min_length=1, max_length=128)]] = Field(default_factory=dict, max_length=12)

class AIBuildAssetInspection(BaseModel):
    project_id: str | None = Field(default=None, max_length=128)
    design_assets: list[AIBuildAsset] = Field(max_length=12)

class AIBuildExpectedOutput(BaseModel):
    format: Literal['json', 'xml']
    content: str = Field(min_length=1, max_length=262144)

class AIBuildSample(BaseModel):
    name: str = Field(min_length=1, max_length=512)
    content: str = Field(min_length=1, max_length=262144)
    expected: AIBuildExpectedOutput | None = None
    expected_outcome: Literal['accepted', 'filtered', 'validation-failed'] | None = None

class AIBuildInputs(BaseModel):
    design_assets: list[AIBuildAsset] = Field(default_factory=list, max_length=12)
    design_file_roles: AIBuildFileRoles | None = None
    sample_input: str | None = Field(default=None, min_length=1, max_length=262144)
    samples: list[AIBuildSample] = Field(default_factory=list, max_length=5)
    # Rule field names written in the requirement -> the source schema field chosen for them in the dialog.
    rule_fields: dict[Annotated[str, Field(min_length=1, max_length=200)],
                      Annotated[str, Field(min_length=1, max_length=512)]] = Field(default_factory=dict, max_length=50)


class AIBuildRequest(AIBuildInputs):
    database_tables: dict[str, list[str]] | None = Field(default=None, max_length=2000)
    router_framework: bool = False
    requirement: str = Field(min_length=10, max_length=20000)
    scope: Literal['task', 'project'] = 'task'
    current_task: dict[str, Any] | None = None
    project_id: str | None = Field(default=None, max_length=128)
    # Transport palette groups left out when Studio was installed: the model is not offered them.
    excluded_groups: list[Annotated[str, Field(max_length=80)]] = Field(default_factory=list, max_length=64)

class DebugBreakpointRule(BaseModel):
    task_id: str = Field(min_length=1, max_length=256)
    activity_id: str = Field(min_length=1, max_length=256)
    phase: Literal['before', 'after'] = 'before'
    mode: Literal['pause', 'log'] = 'pause'
    condition: str = Field(default='', max_length=4096)
    every: int = Field(default=1, ge=1, le=1000000)
    log_expression: str = Field(default='', max_length=4096)


class DebugRequest(RunRequest):
    test_mode: bool = False
    pause_at_entry: bool = False
    capture_trace: bool = True
    breakpoints: list[str] = Field(default_factory=list)
    breakpoint_conditions: dict[str, str] = Field(default_factory=dict)
    breakpoint_rules: list[DebugBreakpointRule] = Field(default_factory=list, max_length=500)
    watches: list[str] = Field(default_factory=list)
    pause_on_error: bool = True
    # Also stop on an error nothing catches before the job fails (Studio turns this on with Pause on error).
    pause_on_unhandled: bool = False
    # Pause on error only for these fault types or codes (empty: every error).
    pause_error_types: list[str] = Field(default_factory=list, max_length=50)
    # Debug with mocks: use the mocks of a MYPYUnit suite (optionally one case) instead of calling those activities.
    mock_suite: str | None = Field(default=None, max_length=200)
    mock_case: int | None = Field(default=None, ge=1, le=100)
    mock_only: bool = False

class DebugAction(BaseModel):
    action: Literal['continue', 'continue_without_breakpoints', 'pause', 'step_in', 'step_over', 'step_out', 'jump_in', 'jump_out', 'run_to', 'break_next_event', 'configure', 'evaluate', 'set_value', 'load_task_input', 'preview_activity', 'test_activity', 'mock_step', 'skip_activity', 'set_next', 'stop']
    activity_id: str | None = None
    task_id: str | None = None
    expression: str | None = None
    path: str | None = None
    value: Any = None
    fields: dict[str, Any] = Field(default_factory=dict)
    assertion: str = ''
    timeout_seconds: float = Field(default=10, ge=0.1, le=60)
    breakpoints: list[str] | None = None
    breakpoint_conditions: dict[str, str] | None = None
    breakpoint_rules: list[DebugBreakpointRule] | None = Field(default=None, max_length=500)
    watches: list[str] | None = None
    pause_on_error: bool | None = None
    pause_on_unhandled: bool | None = None
    pause_error_types: list[str] | None = Field(default=None, max_length=50)

class DebugInputCase(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    input: JsonValue
    expected: Literal['accept', 'reject']

class DebugInputCasesRequest(BaseModel):
    task_id: str
    cases: list[DebugInputCase] | None = Field(default=None, max_length=24)

class RunResult(BaseModel):
    run_id: str
    correlation_id: str = ''
    started_at: str = ''
    ended_at: str = ''
    duration_ms: float = 0
    status: Literal['completed', 'failed']
    output: dict[str, Any]
    logs: list[dict[str, Any]]
    activity_outputs: dict[str, Any] = Field(default_factory=dict)
    task_outputs: dict[str, Any] = Field(default_factory=dict)
    # Tracked field values of this job (name, value, masked/hash); empty when the Task declares none.
    tracked_fields: list[dict[str, Any]] = Field(default_factory=list, exclude_if=lambda value: not value)
