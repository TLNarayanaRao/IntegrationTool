"""Read Jira Cloud stories and prepare reviewable MINA designs."""

import json
import re
from typing import Literal
from urllib.parse import unquote, urlsplit

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, SecretStr, ValidationError

from .ai_build_service import build_design
from .ai_builder import NoBuildActivities
from .ai_flow_design import FlowContext, FlowDesignRequest, design_existing_flow
from .models import AIBuildInputs, AIBuildRequest, Project

router = APIRouter(prefix='/api/ai/jira')
STORY_LIMIT = 20000
RESPONSE_LIMIT = 1024 * 1024
ISSUE_KEY = re.compile(r'[A-Z][A-Z0-9_]*-[0-9]+', re.ASCII | re.IGNORECASE)


class ReadStory(BaseModel):
    url: str = Field(max_length=2048)
    email: str = Field(default='', max_length=320)
    token: SecretStr = SecretStr('')
    acceptance_field: str = Field(default='', max_length=40)
    include_related: bool = False
class DesignStory(AIBuildInputs):
    story: str = Field(min_length=10, max_length=STORY_LIMIT)
    name: str = Field(max_length=160)
    scope: Literal['project', 'task', 'analyze']
    flow: FlowContext | None = None
    issue_key: str = Field(default='', max_length=80)


def issue_address(value: str) -> tuple[str, str]:
    try:
        parsed = urlsplit(value.strip())
    except ValueError:
        raise ValueError('Enter a Jira Cloud issue URL, such as https://example.atlassian.net/browse/INT-123.') from None
    match = re.fullmatch(r'/browse/([^/]+)/?', unquote(parsed.path))
    key = match[1] if match else ''
    if (parsed.scheme != 'https'
        or not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.atlassian\.net', parsed.netloc, re.IGNORECASE | re.ASCII)
        or not ISSUE_KEY.fullmatch(key)):
        raise ValueError('Enter a Jira Cloud issue URL, such as https://example.atlassian.net/browse/INT-123.')
    return f'https://{parsed.netloc.lower()}', key.upper()


def description_text(description: object) -> str:
    if isinstance(description, str):
        return description
    chunks = []
    pending = [description]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            chunks.append(item)
        if not isinstance(item, dict):
            continue
        node_type = item.get('type')
        if node_type == 'text' and isinstance(item.get('text'), str):
            chunks.append(item['text'])
        elif node_type == 'hardBreak':
            chunks.append('\n')
        elif node_type == 'mention':
            attrs = item.get('attrs')
            if isinstance(attrs, dict) and isinstance(attrs.get('text'), str):
                chunks.append(attrs['text'])
        children = item.get('content')
        if isinstance(children, list):
            if node_type in ('paragraph', 'heading', 'codeBlock', 'blockquote', 'tableRow'):
                pending.append('\n')
            if node_type == 'listItem':
                chunks.append('- ')
            pending.extend(reversed(children))
    return ''.join(chunks).strip()


@router.post('/read')
async def read_story(request: ReadStory):
    try:
        site, key = issue_address(request.url)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    email, token = request.email.strip(), request.token.get_secret_value().strip()
    if len(token) > 4096:
        raise HTTPException(422, 'The Jira API token is too long.')
    if bool(email) != bool(token):
        raise HTTPException(422, 'Enter both Jira email and API token, or leave both blank for a public issue.')
    acceptance_field = request.acceptance_field.strip().lower()
    if acceptance_field and not re.fullmatch(r'customfield_[0-9]+', acceptance_field):
        raise HTTPException(422, 'Use a Jira field ID such as customfield_10042 for acceptance criteria.')
    selected_fields = ['summary', 'description']
    if acceptance_field:
        selected_fields.append(acceptance_field)
    if request.include_related:
        selected_fields.extend(['parent', 'subtasks', 'status', 'issuetype'])
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as client:
            async with client.stream(
                'GET', f'{site}/rest/api/3/issue/{key}',
                params={'fields': ','.join(selected_fields)}, headers={'Accept': 'application/json'},
                auth=(email, token) if token else None,
            ) as response:
                if response.status_code in (401, 403, 404):
                    raise HTTPException(response.status_code, 'Jira could not return this issue. Check the issue link, credentials, and Browse permission.')
                if response.status_code == 429:
                    raise HTTPException(429, 'Jira is rate limiting requests. Try again shortly.')
                response.raise_for_status()
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > RESPONSE_LIMIT:
                        raise HTTPException(413, 'This Jira response is too large. Paste the relevant story text in Studio.')
                    body.extend(chunk)
    except httpx.HTTPError:
        raise HTTPException(502, 'Could not read the issue from Jira Cloud. Check connectivity or paste the story.') from None
    try:
        issue = json.loads(body)
        fields = issue['fields']
        title = fields['summary'].strip()
        if not title:
            raise ValueError()
        description = description_text(fields.get('description'))
        acceptance = description_text(fields.get(acceptance_field)) if acceptance_field else ''
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise HTTPException(502, 'Jira did not return a usable story.') from None
    if isinstance(issue.get('key'), str) and ISSUE_KEY.fullmatch(issue['key']):
        key = issue['key'].upper()
    sections = [f'{key} {title}', description]
    extras = {}
    if acceptance_field:
        if acceptance:
            sections.append(f'Acceptance criteria\n{acceptance}')
        else:
            extras['notice'] = 'The acceptance criteria field was empty or unavailable. Add criteria to the story if needed.'
    if request.include_related:
        parent = fields.get('parent')
        subtasks = fields.get('subtasks')
        relations = [('Parent', parent)]
        if isinstance(subtasks, list):
            relations.extend(('Subtask', item) for item in subtasks[:20])
        related = []
        for relation, item in relations:
            if not isinstance(item, dict) or not isinstance(item.get('key'), str) or not ISSUE_KEY.fullmatch(item['key']):
                continue
            item_fields = item.get('fields')
            summary = item_fields.get('summary') if isinstance(item_fields, dict) else None
            related.append(f"{relation} {item['key']}" + (f' — {summary[:240]}' if isinstance(summary, str) else ''))
        details = []
        for field, label in [('issuetype', 'Issue type'), ('status', 'Status')]:
            value = fields.get(field)
            if isinstance(value, dict) and isinstance(value.get('name'), str):
                details.append(f"{label} {value['name'][:80]}")
        if details or related:
            sections.append('Issue context\n' + '\n'.join([*details, *related]))
    story = '\n\n'.join(section for section in sections if section)
    if len(story) > STORY_LIMIT:
        raise HTTPException(413, 'This story exceeds 20,000 characters. Paste the relevant sections in Studio.')
    return {'key': key, 'title': title[:160], 'story': story, **extras}


@router.post('/design')
async def design_story(request: DesignStory):
    story = request.story.strip()
    name = '-'.join(request.name.split())
    issue_key = request.issue_key.strip().upper()
    if issue_key and not ISSUE_KEY.fullmatch(issue_key):
        raise HTTPException(422, 'The Jira issue key is invalid.')
    if len(story) < 10 or (request.scope != 'analyze' and not name) or (request.scope != 'project' and not request.flow):
        raise HTTPException(422, 'Provide the story and the project name or existing flow to review.')
    inputs = request.model_dump(include=set(AIBuildInputs.model_fields))
    try:
        if request.scope != 'project':
            if any(inputs.values()):
                raise ValueError('Attach design files and samples when generating a new project.')
            result = await design_existing_flow(FlowDesignRequest(
                requirement=story, scope=request.scope, flow=request.flow, name=name))
        else:
            try:
                result = await build_design(AIBuildRequest(requirement=story, scope='project', **inputs),
                                            allow_workspace_assets=False)
            except NoBuildActivities:
                result = {'provider': 'local-blueprint', 'summary': 'The story contains no actionable Studio activities.',
                          'project': {'tasks': [], 'resources': [], 'schemas': []}}
        if result['project'] is not None:
            issue_note = f'Designed from Jira issue {issue_key}: {name}' if issue_key else f'Designed from a Jira story: {name}'
            project = Project.model_validate({**result['project'], 'id': 'jira-draft', 'name': name, 'description': issue_note})
            if not result['project']['tasks']:
                project.tasks = []
            for task in project.tasks:
                task.description = issue_note
            if project.tasks:
                project.active_task_id = project.tasks[0].id
            result['project'] = project.model_dump()
        return result
    except httpx.HTTPError:
        raise HTTPException(502, 'The configured AI provider could not generate a design.') from None
    except (ValidationError, KeyError, TypeError, AttributeError, json.JSONDecodeError):
        raise HTTPException(422, 'The generated design did not pass MINA validation. Refine the story and try again.') from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
