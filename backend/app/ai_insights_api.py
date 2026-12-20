"""/api/ai/insights routes: explain, trace, impact, estimate, fix suggestions and design document.

Each route takes either the project being edited (``project``) or a saved project id (``project_id``).
Saved projects are read without revealing password properties, and every insight is computed from a
credential-scrubbed, redacted copy, so no secret reaches a response or a log line.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import ai_insights

router = APIRouter()
logger = logging.getLogger('mina.ai.insights')


class InsightRequest(BaseModel):
    project: dict[str, Any] | None = None
    project_id: str | None = Field(default=None, max_length=128)


class CriteriaRequest(InsightRequest):
    requirement: str = Field(min_length=3, max_length=20000)


class ImpactRequest(InsightRequest):
    field: str = Field(min_length=1, max_length=300)


class EstimateRequest(InsightRequest):
    messages_per_day: int = Field(default=10000, ge=0, le=1_000_000_000)


class FixRequest(InsightRequest):
    fault: str = Field(default='', max_length=50000)
    logs: list[dict[str, Any]] = Field(default_factory=list, max_length=500)
    use_recent_logs: bool = False
    environment: str = Field(default='local', max_length=64)


class DocumentRequest(InsightRequest):
    requirement: str = Field(default='', max_length=20000)
    messages_per_day: int = Field(default=10000, ge=0, le=1_000_000_000)


def _load(request: InsightRequest) -> dict:
    if request.project is not None:
        return request.project
    if not request.project_id:
        raise HTTPException(422, 'Send the project or a saved project id.')
    from .store import InvalidIdentifierError, WorkspaceReadError, get_project
    try:
        item = get_project(request.project_id, reveal_passwords=False)
    except (InvalidIdentifierError, WorkspaceReadError) as exc:
        raise HTTPException(400, str(exc)) from None
    if item is None:
        raise HTTPException(404, 'Project not found')
    return item.model_dump(mode='json')


async def _run(function, *args):
    try:
        return await asyncio.to_thread(function, *args)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    except (TypeError, KeyError, AttributeError) as exc:
        # Malformed project shapes: report without echoing project content.
        logger.warning('AI insight %s could not read the project: %s', getattr(function, '__name__', 'insight'), type(exc).__name__)
        raise HTTPException(422, 'The project could not be read. Save it and try again.') from None


@router.post('/api/ai/insights/explain')
async def ai_explain(request: InsightRequest):
    return await _run(ai_insights.explain_project, _load(request))


@router.post('/api/ai/insights/criteria')
async def ai_criteria(request: CriteriaRequest):
    return await _run(ai_insights.acceptance_criteria, request.requirement, _load(request))


@router.post('/api/ai/insights/impact')
async def ai_impact(request: ImpactRequest):
    return await _run(ai_insights.impact_analysis, _load(request), request.field)


@router.post('/api/ai/insights/estimate')
async def ai_estimate(request: EstimateRequest):
    return await _run(ai_insights.estimate, _load(request), request.messages_per_day)


def _recent_errors(project_id: str, environment: str) -> list[dict]:
    from .main import _project_log_directory
    from .project_logging import read_project_logs
    from .store import get_project
    item = get_project(project_id, reveal_passwords=False)
    if item is None:
        raise HTTPException(404, 'Project not found')
    if environment not in item.properties:
        raise HTTPException(400, f'Environment {environment!r} was not found')
    entries = read_project_logs(project_id, item.name, 400, _project_log_directory(item, environment))
    return [entry for entry in entries if isinstance(entry, dict)]


@router.post('/api/ai/insights/fix')
async def ai_fix(request: FixRequest):
    logs = list(request.logs)
    if request.use_recent_logs:
        if not request.project_id:
            raise HTTPException(422, 'Recent logs need a saved project id.')
        logs.extend(await asyncio.to_thread(_recent_errors, request.project_id, request.environment))
    project = _load(request) if (request.project is not None or request.project_id) else None
    return await _run(ai_insights.fix_suggestions, request.fault, logs, project)


@router.post('/api/ai/insights/document')
async def ai_document(request: DocumentRequest):
    return await _run(ai_insights.design_document, _load(request), request.requirement, request.messages_per_day)
