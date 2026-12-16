'starter: Process Orders'
import os

from application.engine.models import Activity, GroupDefinition, TaskDefinition
from . import success, when, otherwise, on_error


def build_task() -> TaskDefinition:
    """Build fresh steps and routes. The engine follows the routes in declared order."""
    step_receive_order = make_step_receive_order()
    step_compose_order = make_step_compose_order()
    step_accept_order = make_step_accept_order()
    step_review_order = make_step_review_order()
    step_report_error = make_step_report_error()

    routes = [
        success(step_receive_order, step_compose_order, id='in-map'),
        when(step_compose_order, step_accept_order, condition='${last.total} > 0', id='map-ok'),
        otherwise(step_compose_order, step_review_order, id='map-review'),
        on_error(step_compose_order, step_report_error, id='map-fail'),
    ]

    return TaskDefinition(
        id='orders',
        name='Process Orders',
        kind='starter',
        package_path='Default',
        activities=[
            step_receive_order,
            step_compose_order,
            step_accept_order,
            step_review_order,
            step_report_error,
        ],
        transitions=routes,
        groups=[],
        description='',
        input_schema=dict(),
        output_schema=dict(),
        library_origin=None,
    )


def make_step_receive_order() -> Activity:
    return Activity(
        id='in',
        type='start',
        name='Receive Order',
        config=dict(),
    )


def make_step_compose_order() -> Activity:
    return Activity(
        id='map',
        type='mapper',
        name='Compose Order',
        config=dict(
            mappings=[
                dict(
                    target='customer',
                    source='upperCase(${input.customer})',
                ),
                dict(
                    target='total',
                    source='${input.total}',
                ),
            ],
        ),
    )


def make_step_accept_order() -> Activity:
    return Activity(
        id='ok',
        type='end',
        name='Accept Order',
        config=dict(
            inputMappings=dict(
                customer='${last.customer}',
                status="'accepted'",
            ),
        ),
    )


def make_step_review_order() -> Activity:
    return Activity(
        id='review',
        type='end',
        name='Review Order',
        config=dict(
            inputMappings=dict(
                customer='${last.customer}',
                status="'review'",
            ),
        ),
    )


def make_step_report_error() -> Activity:
    return Activity(
        id='fail',
        type='end',
        name='Report Error',
        config=dict(
            inputMappings=dict(
                status="'failed'",
            ),
        ),
    )


async def run(initial=None, *, resources=None, properties=None, project=None):
    """Run this task directly from a notebook or Python caller."""
    from application.main import DEFAULT_ENVIRONMENT, RUNTIME, prepare
    if project is None:
        project = prepare(os.environ.get("MINA_ENVIRONMENT", DEFAULT_ENVIRONMENT))
    if resources is None:
        resources = {r.id: r for r in project.resources}
    if properties is None:
        properties = {p.key: p.value for p in project.properties.get(project.active_environment, [])}
    return await RUNTIME.run(build_task(), {} if initial is None else initial, resources, properties, project=project)
