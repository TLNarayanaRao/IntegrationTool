"""/api/ai routes for understanding-first AI Build.

POST /api/ai/understand              interpret a requirement (editable understanding, questions, samples)
POST /api/ai/understand/answer       resolve clarifying questions with answers
POST /api/ai/understand/refine       apply a follow-up instruction to an understanding (and its draft)
POST /api/ai/understand/build        build a project from a (possibly edited) understanding
GET  /api/ai/templates               requirement examples for common integration patterns
"""
from __future__ import annotations

import asyncio
import copy
import os
from typing import Any, Literal

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, ValidationError

from .ai_build_service import build_design
from .ai_language import SYSTEMS, describe_trigger, understand
from .ai_plain_english import clarify, complete
from .ai_redaction import redact, redact_value
from .ai_rule_fields import RuleFieldError
from .ai_understanding_build import TRANSFORM_STEP, add_requested_failure_steps, apply_understanding, render
from .ai_understanding_features import (DIALECT, apply_answers, build_samples, interpret, refine, sample_documents, should_interpret, summary_line,
                                        templates)
from .ai_transformation import QUESTION_ID, file_context, has_mapping_step, mapping_summary
from .models import AIBuildAsset, AIBuildFileRoles, AIBuildRequest

router = APIRouter()
CONTINUE_WITHOUT = 'Continue without it; I will map the fields in Studio'


class DesignFiles(BaseModel):
    """The mapping workbook and schemas attached in the dialog."""
    project_id: str | None = Field(default=None, max_length=128)
    design_assets: list[AIBuildAsset] = Field(default_factory=list, max_length=12)
    design_file_roles: AIBuildFileRoles | None = None
    rule_fields: dict[str, str] = Field(default_factory=dict, max_length=50)


class UnderstandRequest(DesignFiles):
    requirement: str = Field(min_length=3, max_length=20000)


class AnswerRequest(DesignFiles):
    understanding: dict[str, Any]
    answers: dict[str, str] = Field(default_factory=dict, max_length=40)


class RefineRequest(DesignFiles):
    understanding: dict[str, Any]
    instruction: str = Field(min_length=2, max_length=2000)
    rebuild: bool = False
    proposal: dict[str, Any] | None = None


class BuildRequest(DesignFiles):
    understanding: dict[str, Any]
    answers: dict[str, str] = Field(default_factory=dict, max_length=40)
    scope: Literal['project'] = 'project'
    verify_samples: bool = True


def _check(u: dict) -> dict:
    """Validate an edited understanding: known systems, bounded sizes, well-formed rules."""
    if not isinstance(u, dict):
        raise HTTPException(422, 'Send the understanding returned by /api/ai/understand.')
    u = copy.deepcopy(u)
    for key, role in (('sources', 'source'), ('destinations', 'target'), ('enrichment', 'enrichment')):
        items = u.get(key) or []
        if not isinstance(items, list) or len(items) > 12:
            raise HTTPException(422, f'{key} must be a list of at most 12 systems.')
        clean = []
        for item in items:
            system = item.get('system') if isinstance(item, dict) else item
            if system not in SYSTEMS:
                raise HTTPException(422, f'Unknown system “{system}”. Choose one of: ' + ', '.join(sorted(SYSTEMS)) + '.')
            details = item.get('details') if isinstance(item, dict) and isinstance(item.get('details'), dict) else {}
            details = {k: str(v)[:300] for k, v in details.items() if isinstance(v, (str, int)) and k in (
                'topic', 'queue', 'subscription', 'table', 'bucket', 'index', 'collection', 'path', 'url', 'method', 'action')}
            if str(details.get('action', 'list')).lower() != 'list':
                details.pop('action')  # only "list" (enumerate the location) is an endpoint action
            clean.append({'system': system, 'label': SYSTEMS[system]['label'], 'role': role, 'kind': SYSTEMS[system]['kind'],
                          **({'inbound': True} if isinstance(item, dict) and item.get('inbound') else {}), 'details': details})
        u[key] = clean
    trigger = u.get('trigger') if isinstance(u.get('trigger'), dict) else {}
    if trigger.get('type') not in ('listener', 'event', 'schedule', 'file', 'manual'):
        trigger = {'type': 'manual'}
    if trigger.get('cron') is not None and not (isinstance(trigger['cron'], str) and len(trigger['cron'].split()) == 5):
        raise HTTPException(422, 'A schedule needs a five-field cron expression, for example */15 * * * *.')
    u['trigger'] = {k: v for k, v in trigger.items() if k in ('type', 'cron', 'intervalSeconds')}
    u['trigger']['description'] = describe_trigger(u['trigger'], u['sources'])
    for key in ('rules', 'routes', 'mappings', 'operations', 'onError', 'formats', 'assumptions', 'openQuestions', 'missingDetails'):
        value = u.get(key) or []
        if not isinstance(value, list) or len(value) > 250:
            raise HTTPException(422, f'{key} must be a list of at most 250 entries.')
        u[key] = value
    for rule in u['rules']:
        if not isinstance(rule, dict) or not isinstance(rule.get('field'), str) or rule.get('op') not in (
                '=', '!=', '>', '>=', '<', '<=', 'in', 'not in', 'exists', 'not exists', 'contains', 'not contains'):
            raise HTTPException(422, 'Each rule needs a field and one of the operators =, !=, >, >=, <, <=, in, not in, exists.')
    for mapping in u['mappings']:
        if not isinstance(mapping, dict) or not mapping.get('source') or not mapping.get('target'):
            raise HTTPException(422, 'Each mapping needs a source and a target field.')
    u.setdefault('retry', None)
    u.setdefault('ack', False)
    u.setdefault('errorDetails', {})
    asked = u.get('transformation')
    u['transformation'] = {'requested': True, 'keyword': str(asked.get('keyword') or '')[:80], 'formatOnly': bool(asked.get('formatOnly')),
                           'document': asked.get('document') if asked.get('document') in ('workbook', 'schema', 'file') else None} \
        if isinstance(asked, dict) and asked.get('requested') else None
    return u


async def _files(u: dict, request: DesignFiles) -> dict | None:
    if not request.design_assets:
        return None
    return await asyncio.to_thread(file_context, u, request.design_assets, request.design_file_roles, request.project_id,
                                   request.rule_fields)


async def _response(u: dict, request: DesignFiles) -> dict:
    mapping, files = None, None
    try:
        files = await _files(u, request)
        mapping = mapping_summary(files, request.design_assets)
    except ValueError as exc:
        # Show the interpretation anyway; the message says what to fix in the files.
        mapping = {'files': [asset.name for asset in request.design_assets], 'error': str(exc)}
    rendered = render(u, files)
    return {'mapping': mapping, 'understanding': redact_value(u), 'summary': summary_line(u), 'compiledRequirement': redact(rendered['requirement']),
            'buildNotes': rendered['notes'], 'samples': sample_documents(u),
            'systems': [{'id': key, 'label': row['label'], 'kind': row['kind']} for key, row in sorted(SYSTEMS.items(), key=lambda r: r[1]['label'])],
            'ready': not u.get('openQuestions')}


def _error(exc: Exception):
    if isinstance(exc, HTTPException):
        raise exc
    if isinstance(exc, httpx.HTTPError):
        raise HTTPException(502, 'AI Build could not reach its model provider. Check the runtime connection and try again.') from None
    if isinstance(exc, ValidationError):
        raise HTTPException(422, 'AI Build produced an invalid design from this understanding. Adjust it and try again.') from None
    if isinstance(exc, RuleFieldError):
        raise exc  # answered with the schema fields to choose from
    if isinstance(exc, ValueError):
        raise HTTPException(422, str(exc)) from None
    raise exc


@router.post('/api/ai/understand')
async def ai_understand(request: UnderstandRequest):
    try:
        u = await interpret(request.requirement)
        result = await _response(u, request)
        document = (u.get('transformation') or {}).get('document')
        if document and not request.design_assets:
            name = {'workbook': 'an Excel sheet', 'schema': 'a schema'}.get(document, 'a mapping document')
            result['understanding']['openQuestions'].append({'id': QUESTION_ID, 'question': f'The requirement maps the data with {name}, but no file is attached. '
                'Attach it under Add design files and read the requirement again, or continue without it.', 'suggestions': [CONTINUE_WITHOUT]})
            result['ready'] = False
        return result
    except Exception as exc:  # noqa: BLE001 - mapped to HTTP errors
        _error(exc)


@router.post('/api/ai/understand/answer')
async def ai_understand_answer(request: AnswerRequest):
    return await _response(apply_answers(_check(request.understanding), request.answers), request)


@router.get('/api/ai/templates')
async def ai_templates():
    return {'templates': templates()}


async def _build(u: dict, project_id: str | None, verify_samples: bool, files: DesignFiles | None = None, tested: AIBuildRequest | None = None):
    """Build an understanding. ``tested`` carries the samples the user attached to the original request."""
    context = await _files(u, files) if files else None
    rendered = render(u, context)
    compiled_rules = 'Filter when' in rendered['requirement'] or 'Reject when' in rendered['requirement']
    samples = build_samples(u) if verify_samples and compiled_rules else []
    request = AIBuildRequest(requirement=rendered['requirement'], scope='project', router_framework=True,
                             project_id=project_id, design_assets=rendered['designAssets'],
                             design_file_roles=rendered['designFileRoles'], samples=samples if not rendered['designAssets'] else [])
    if tested and (tested.samples or tested.sample_input is not None):
        request = request.model_copy(update={'samples': tested.samples, 'sample_input': tested.sample_input})
    proposal = await build_design(request)
    if context and context['ruleFields']:
        proposal['ruleFields'], proposal['sourceFields'] = context['ruleFields'], context['sourceFields']
    return apply_understanding(proposal, u, rendered)


@router.post('/api/ai/understand/build')
async def ai_understand_build(request: BuildRequest):
    u = _check(request.understanding)
    if request.answers:
        u = apply_answers(u, request.answers)
    blocking = [q for q in u.get('openQuestions') or [] if not str(q.get('id', '')).startswith('model-')
                and not (q.get('id') == QUESTION_ID and request.design_assets)]
    if blocking:
        raise HTTPException(409, 'Answer the open questions first: ' + ' '.join(q['question'] for q in blocking))
    if not u['sources'] and not u['destinations']:
        raise HTTPException(422, 'Name at least a source or a destination before building.')
    try:
        proposal = await _build(u, request.project_id, request.verify_samples, request)
        return complete(proposal, str(u.get('requirement') or ''))
    except Exception as exc:  # noqa: BLE001
        _error(exc)


@router.post('/api/ai/understand/refine')
async def ai_understand_refine(request: RefineRequest):
    u, changes = refine(_check(request.understanding), request.instruction)
    result = {**await _response(u, request), 'changes': changes}
    if request.rebuild:
        if u.get('openQuestions'):
            result['proposal'] = None
            result['rebuildSkipped'] = 'Answer the open questions before rebuilding the draft.'
            return result
        try:
            proposal = await _build(u, request.project_id, True, request)
        except Exception as exc:  # noqa: BLE001
            _error(exc)
        result['proposal'] = proposal
        if request.proposal:
            result['impact'] = draft_impact(request.proposal, proposal)
    return result


# Rejections of free wording that the interpretation reads correctly.
RETRY_AS_ENGLISH = ('Use a field comparison such as', 'Attach the source and target schemas when the workbook contains field mappings')


async def generate_design(request: AIBuildRequest):
    """Generate a design and add the failure steps the requirement names."""
    stated = request.requirement
    if request.scope == 'project' and not os.getenv('OPENAI_API_KEY') and not DIALECT.search(stated):
        request = request.model_copy(update={'requirement': clarify(stated)})
    proposal = await _generate(request)
    if request.scope == 'project' and request.router_framework and not os.getenv('OPENAI_API_KEY') and not proposal.get('understanding'):
        add_requested_failure_steps(proposal, request.requirement)
    return complete(proposal, stated) if request.scope == 'project' else proposal


async def _generate(request: AIBuildRequest):
    """Generate from a requirement: the literal dialect first, plain English from its interpretation."""
    free = request.scope == 'project' and not os.getenv('OPENAI_API_KEY') and not DIALECT.search(request.requirement)
    if not free:
        return await build_design(request)
    files = DesignFiles(project_id=request.project_id, design_assets=request.design_assets, design_file_roles=request.design_file_roles,
                        rule_fields=request.rule_fields)
    understood = should_interpret(request.requirement, has_files=bool(
        request.design_assets or request.design_file_roles or request.samples or request.sample_input is not None))
    if understood:
        return await _build(understood, request.project_id, True)
    try:
        proposal = await build_design(request)
    except ValueError as exc:
        if not any(text in str(exc) for text in RETRY_AS_ENGLISH):
            raise
        reading = understand(request.requirement)
        if reading['openQuestions'] or not reading['sources'] or not reading['destinations']:
            raise
        return await _build(reading, request.project_id, True, files, request)
    if request.router_framework and not has_mapping_step(proposal):
        asked = understand(request.requirement).get('transformation')
        if asked and not asked['formatOnly']:
            # "Convert the orders into the partner layout": the Transformation stage needs its step.
            try:
                return await build_design(request.model_copy(update={'requirement': request.requirement.rstrip() + '\n' + TRANSFORM_STEP}))
            except ValueError:
                pass
    return proposal


def draft_impact(before: dict, after: dict) -> dict:
    """Compare two drafts activity by activity, so a refinement shows exactly what it changed."""
    def index(proposal):
        rows = {}
        for task in (proposal.get('project') or {}).get('tasks') or []:
            for activity in task.get('activities') or []:
                rows[(task.get('name'), activity.get('id'))] = activity
        return rows
    old, new = index(before or {}), index(after or {})
    added = sorted(f'{task} / {name}' for task, name in new.keys() - old.keys())
    removed = sorted(f'{task} / {name}' for task, name in old.keys() - new.keys())
    changed = sorted(f'{task} / {name}' for key in new.keys() & old.keys() for task, name in [key]
                     if new[key].get('config') != old[key].get('config') or new[key].get('type') != old[key].get('type'))
    return {'added': added, 'removed': removed, 'changed': changed,
            'unchanged': len(new.keys() & old.keys()) - len(changed)}
