"""Shared generation and verification pipeline for direct and imported requirements."""
from __future__ import annotations

import asyncio
import re

from .ai_activity_catalog import activity_review
from .ai_build_assets import MAPPING_TASK_ID, attach_mapping, inline_field_mappings, prepare_assets, references, test_mapping_samples
from .ai_build_stages import STAGE_INSTRUCTIONS, apply_stages, inline_rules, test_policy_samples
from .ai_builder import QUEUE_RECEIVERS, NoBuildActivities, _review_proposal, apply_confirmed_delivery, confirmed_delivery_requested, generate
from .ai_rule_inference import generate_policy_samples
from .ai_build_tests import add_routing_suite
from .ai_delivery import compile_delivery, extract_delivery, guard_routers
from .ai_publication_route import apply_route, extract_route
from .models import AIBuildRequest, AIBuildSample
from .store import get_project, project_dir


async def build_design(request: AIBuildRequest, *, allow_workspace_assets: bool = True):
    staged = request.scope == 'project' or request.router_framework
    prompt, delivery, automatic = extract_delivery(request.requirement)
    handler = None
    use_properties = False
    deadline = None
    if staged:
        def option(match):
            nonlocal handler, use_properties, deadline
            if match[1]:
                if handler:
                    raise ValueError('Choose one Router error outcome.')
                handler = 'rethrow' if match[1].lower() == 'rethrow' else 'fallback'
            elif match[2]:
                deadline = int(match[2])
                if not 1 <= deadline <= 604800:
                    raise ValueError('Retry time must be between 1 and 604800 seconds.')
            else:
                use_properties = True
            return ''
        directive = (r'(?im)(?:^|(?<=[.!?]))[ \t]*(?:on error,? log and (rethrow|return (?:a )?fallback)'
                     r'|limit retry time to (\d+) seconds?|use (?:environment |project )?retry properties)(?:\.|[ \t]*$)')
        parts = prompt.split('```')
        prompt = '```'.join(re.sub(directive, option, part) if i % 2 == 0 else part for i, part in enumerate(parts))
    prompt, route = extract_route(prompt)
    if (delivery or automatic) and not staged:
        raise ValueError('Per-item publication and automatic error handling need the Router framework.')
    if route and not staged:
        raise ValueError('Conditional delivery needs the Router framework.')
    requirement, declared_rules = inline_rules(prompt)
    requirement, explicit_mappings = inline_field_mappings(requirement)
    confirmed = confirmed_delivery_requested(requirement)
    samples = request.samples
    if request.sample_input is not None:
        if samples:
            raise ValueError('Submit sample_input or a list of named samples.')
        samples = [AIBuildSample(name='Sample input', content=request.sample_input)]
    if len({sample.name.casefold() for sample in samples}) != len(samples):
        raise ValueError('Use distinct filenames for the mapping samples.')
    for sample in samples:
        if len(sample.content.encode('utf-8')) > 262144:
            raise ValueError(f'{sample.name} exceeds the 256 KiB sample input limit.')
        if sample.expected and len(sample.expected.content.encode('utf-8')) > 262144:
            raise ValueError(f'The expected output for {sample.name} exceeds 256 KiB.')
        if sample.expected and sample.expected_outcome:
            raise ValueError(f'{sample.name}: choose either a mapping output comparison or an expected rule outcome.')
    mapping_samples = [sample for sample in samples if not sample.expected_outcome]
    policy_samples = [sample for sample in samples if sample.expected_outcome]
    mentioned = references(requirement)
    has_files = bool(request.design_assets or mentioned or request.design_file_roles or explicit_mappings)
    if not staged and (has_files or declared_rules or samples):
        raise ValueError('Select Add Tasks or Replace Project to use design files, rule declarations or sample tests.')
    saved = await asyncio.to_thread(get_project, request.project_id) if allow_workspace_assets and has_files and request.project_id else None
    assets = await asyncio.to_thread(prepare_assets, requirement, request.design_assets,
                                     saved.schemas if saved else (), project_dir(saved.id) if saved else None,
                                     declared_rules=declared_rules, file_roles=request.design_file_roles,
                                     inline_mappings=explicit_mappings) if has_files or declared_rules else None
    has_mapping = bool(assets and 'contracts' in assets)
    book_plan = (assets or {}).get('delivery')
    if delivery and book_plan and (delivery[0] not in (None, book_plan[0]) or delivery[1] != book_plan[1]):
        raise ValueError('The delivery collection or batch size conflicts with the workbook Delivery Plan.')
    delivery = book_plan or delivery
    if delivery and route:
        raise ValueError('Use a single destination for per-item delivery.')
    if delivery and not has_mapping and not re.search(r'\bparse\s+(?:the\s+)?(?:json|xml)\b', requirement, re.I):
        match = re.search(r'\b(?:receive|consume|ingest)\s+(json|xml)\s+from\b', requirement, re.I)
        if match:
            requirement += '\nParse ' + match[1] + '.'
    if mapping_samples and not has_mapping:
        raise ValueError('Add source and target design contracts to test a generated mapping.')
    stage_rules = (assets or {}).get('stageRules', {})
    has_rules = any(stage_rules.values())
    if policy_samples and not has_rules:
        raise ValueError('Add at least one filter or validation rule to check a rule outcome.')
    automatic_sample = assets.get('sourceSample') if has_mapping and not mapping_samples else None
    if automatic_sample:
        automatic_sample = AIBuildSample(**automatic_sample)
    graph_check = 'Verified that generated flows reach a terminal and have no cyclic transitions.'
    sample_design = None
    policy_tasks = []

    def finalize(proposal):
        nonlocal sample_design
        if staged:
            proposal['scope'] = 'project'
        for task in proposal['project']['tasks']:
            for activity in task['activities']:
                if activity['type'] in ('native_map', 'transform', 'ai_transform'):
                    activity['type'] = 'mapper'
        # Keep the established EMS/JMS confirmed-delivery recipe. Other
        # generated starters use the same source-specific settlement as normal builds.
        if confirmed and any((activity['type'], activity['config'].get('operation')) in QUEUE_RECEIVERS
                             for task in proposal['project']['tasks'] for activity in task['activities']):
            apply_confirmed_delivery(proposal, schema_mapping=has_mapping)
        if has_mapping:
            attach_mapping(proposal, assets, requirement)
            if mapping_samples or automatic_sample:
                # Sample verification runs the mapping in isolation, before
                # the stage compiler folds its activities into Transformation.
                project = proposal['project']
                task = next(item for item in project['tasks'] if item['id'] == MAPPING_TASK_ID)
                sample_design = {'project': {'tasks': [task], 'schemas': project['schemas']}}
        if staged:
            _review_proposal(proposal)
            policy_tasks.clear()
            apply_stages(proposal, requirement, assets, policy_tasks=policy_tasks if has_rules else None)
            if route:
                apply_route(proposal, route, assets)
            if delivery:
                compile_delivery(proposal, delivery, assets)
            if handler:
                from .ai_delivery import add_router_handler
                add_router_handler(proposal, handler)
            if delivery or automatic or request.router_framework:
                guard_routers(proposal)
        checked = _review_proposal(proposal)
        if declared_rules:
            checked.setdefault('planningDecisions', []).append(f'Compile {len(declared_rules)} inline rule(s) before workbook rules in each stage.')
        inferred = [{'stage': stage, 'condition': condition, 'description': reason, 'location': location}
                    for stage, condition, reason, location in declared_rules if location.endswith('(inferred rule)')]
        if inferred:
            checked['inferredRules'] = inferred
        checked.setdefault('planningDecisions', []).append(graph_check)
        return checked

    prompt = requirement
    for name, _ in mentioned:
        prompt = prompt.replace(name, 'design asset')
    context = ('The Studio will compile attached contracts and workbook mappings locally. '
               'Place exactly one mapper activity at the business-document transformation point. '
               'Do not generate replacement schemas or field mappings. Use the required source and target protocols. '
               if has_mapping else '')
    if staged:
        context += STAGE_INSTRUCTIONS
    if confirmed:
        context += (' Studio adds confirmation locally. Keep the receiver, mapper and publishers on one linear '
                    'success path to End. Omit separate acknowledgement and delivery subtasks.')
    try:
        if (request.design_file_roles and request.design_file_roles.infer_workbook_contracts and
                prompt.strip() in ('', 'Transform the source document into the target document.')):
            from .ai_builder import local_proposal
            checked = finalize(local_proposal('Transform the source document into the target document.', 'project'))
        else:
            checked = await generate(prompt, request.scope, request.current_task, design_context=context, finalize=finalize)
    except NoBuildActivities:
        if not has_mapping:
            raise
        checked = await generate('Transform the source document into the target document.\n' + prompt,
                                 request.scope, request.current_task, design_context=context, finalize=finalize)
    checked['activityReview'] = activity_review(checked['project'])
    if has_mapping:
        checked['mappingReview'] = assets.get('mappingReview', [])
    if has_rules:
        generated, gaps = await asyncio.to_thread(generate_policy_samples, stage_rules, assets['source'][0] if assets.get('source') else None)
        tests = await test_policy_samples(policy_tasks, generated)
        checked['generatedRuleTests'] = [{**result, 'fixture': sample.content} for result, sample in zip(tests, generated)]
        checked['ruleCoverageGaps'] = gaps
    if samples:
        results = await test_mapping_samples(sample_design, mapping_samples, assets['target'][0]) if mapping_samples else []
        if policy_samples:
            results.extend(await test_policy_samples(policy_tasks, policy_samples))
        if request.sample_input is not None:
            checked['sampleVerification'] = {key: value for key, value in results[0].items() if key != 'name'}
        else:
            by_name = {result['name']: result for result in results}
            checked['sampleResults'] = [by_name[sample.name] for sample in samples]
    if automatic_sample:
        [result] = await test_mapping_samples(sample_design, [automatic_sample], assets['target'][0])
        checked['automaticSampleResult'] = result
    if staged:
        if use_properties or deadline:
            from .ai_resilience import configure_retry_options
            configure_retry_options(checked, use_properties, deadline)
        add_routing_suite(checked, stage_rules, route[1] if route else None)
    return checked
