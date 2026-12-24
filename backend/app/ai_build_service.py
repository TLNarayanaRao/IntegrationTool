"""Shared generation and verification pipeline for direct and imported requirements."""
from __future__ import annotations

import asyncio
import re
from . import ai_automation, ai_control_totals

from .ai_activity_catalog import activity_review
from .ai_build_assets import MAPPING_TASK_ID, attach_mapping, inline_field_mappings, prepare_assets, references, test_mapping_samples
from .ai_build_stages import STAGE_INSTRUCTIONS, apply_stages, inline_rules, test_policy_samples
from .ai_builder import (QUEUE_RECEIVERS, NoBuildActivities, _review_proposal, apply_confirmed_delivery,
                         confirmed_delivery_requested, generate, reject_inline_credentials)
from .ai_rule_inference import generate_policy_samples
from .ai_workbook_rules import inline_lookups
from .ai_build_tests import add_routing_suite
from .ai_delivery import compile_delivery, extract_delivery, extract_recovery, guard_routers, protect_delivery
from .ai_publication_route import apply_fanout, apply_route, extract_fanout, extract_route, merge_destinations
from .models import AIBuildRequest, AIBuildSample
from .store import get_project, project_dir


def _publication_inputs(project):
    """Keep the transformed value and only the context used by the final design."""
    tasks = {t['id']:t for t in project['tasks']}
    def references_in(value):
        if isinstance(value,dict):
            if 'deliveryRecovery' in value:
                yield 'request'
            for child in value.values():
                yield from references_in(child)
        elif isinstance(value,list):
            for child in value:
                yield from references_in(child)
        elif isinstance(value,str):
            yield from re.findall(r'\$\{input\.(request|original|enrichment)\b',value)

    for main in tasks.values():
        for call in main['activities']:
            if call['type'] != 'call_task':
                continue
            publication = tasks.get(call['config'].get('taskId'))
            if not publication or publication['name'] != 'Publication':
                continue
            bindings = call['config'].get('inputMappings',{})
            if 'value' not in bindings:
                continue
            used = set(references_in([publication.get(k) for k in ('activities','transitions','groups')]))
            for field in {'request','original','enrichment'} - used:
                bindings.pop(field,None)
                publication['input_schema']['properties'].pop(field,None)


def _bind_schema_roots(project, assets):
    """Use the selected XSD root at each task boundary, leaving transport metadata separate."""
    from .ai_build_stages import _replace

    tasks = {t['id']: t for t in project['tasks']}
    callers = {a['config'].get('taskId'): a for t in tasks.values() for a in t['activities']
               if a['type'] == 'call_task'}
    main = next((t for t in tasks.values() if t['name'] == 'Main' and t['id'] in callers), None)
    if not main:
        return
    stages = [tasks[a['config']['taskId']] for a in main['activities']
              if a['type'] == 'call_task' and a['config'].get('taskId') in tasks]
    for task in reversed([main, *stages]):
        start = task['activities'][0]
        cfg = start['config']
        publication = task['name'] == 'Publication'
        target = publication and 'target' in assets
        contract = assets['target' if target else 'source']
        schemas = assets.get('contracts') or assets['filterSchemas']
        if contract[3] != 'xml' or cfg.get('outputSchemaId') != schemas[int(target)]['id']:
            continue
        props = cfg.get('outputSchema', {}).get('properties', {})
        if len(props) != 1:
            continue
        root = next(iter(props))
        field = 'value' if publication else 'request'
        call = callers[task['id']]['config']['inputMappings']
        inputs = task['input_schema']['properties']
        if field not in call or field not in inputs or root in ('payload','request','value','transactionId','original','enrichment'):
            continue
        expression = call.pop(field)
        if not publication and task is not main:
            expression = '${input}'
        call[root] = expression[:-1] + '.' + root + '}'
        inputs.pop(field)
        inputs[root] = props[root]
        cfg['inputMappings'] = {root: '${input.' + root + '}'}
        cfg['mapRootDirectly'] = True
        # Start emits the document alone. Downstream expressions that need the
        # whole document must never include correlation or enrichment fields.
        for section in ('activities', 'transitions', 'groups'):
            if section in task:
                section_data = _replace(task[section], 'input.' + field + '.' + root, 'input.' + root)
                task[section] = _replace(section_data, 'input.' + field, 'activities.' + start['id'] + '.output')
        for key in ('original', 'transactionId'):
            if key not in inputs:
                continue
            if not any('${input.' + key in str(task.get(s)) for s in ('activities','transitions','groups')):
                inputs.pop(key)
                call.pop(key, None)
        if publication:
            transform = next((t for t in stages if t['name'] == 'Transformation'), None)
            if transform:
                end = transform['activities'][-1]['config'].get('inputMappings', {})
                if set(end) == {'value.document'}:
                    document = end.pop('value.document')
                    # End unwraps a sole result binding. Preserve a real XML element named result.
                    end[root] = document if root == 'result' else document[:-1] + '.' + root + '}'
                    transform['output_schema'] = cfg['outputSchema']
                    transform_id = callers[transform['id']]['id']
                    prefix = 'activities.' + transform_id + '.output'
                    for activity in main['activities']:
                        bindings = activity['config'].get('inputMappings', {})
                        bindings.update(_replace(bindings, prefix + '.value.document', prefix))


async def build_design(request: AIBuildRequest, *, allow_workspace_assets: bool = True, isolated_checks: bool = True):
    """Generate a reviewed design.

    ``isolated_checks=False`` skips the final bounded MYPYUnit pass. Only callers
    that run the generated suites themselves (the AI developer loop) use it.
    """
    staged = request.scope == 'project' or request.router_framework
    prompt, reference_tables = inline_lookups(request.requirement)
    prompt, totals = ai_control_totals.extract(prompt)
    if totals and not staged:
        raise ValueError('Batch reconciliation needs Add Tasks or Replace Project.')
    prompt, automation = ai_automation.extract(prompt, request.database_tables) if staged else (prompt, None)
    # Before generation or any model call (after the Router step parser's own
    # endpoint diagnostics): the requirement becomes the design description and
    # model input, so it must never carry credentials in any scope.
    reject_inline_credentials(request.requirement)
    prompt, recovery = extract_recovery(prompt)
    prompt, delivery, automatic = extract_delivery(prompt)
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
    if recovery and (not staged or route):
        raise ValueError('Duplicate prevention requires an ordered Router publication without conditional routes.')
    fanout = []
    if staged and not route:
        prompt, fanout = extract_fanout(prompt)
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
    if reference_tables and not (explicit_mappings or request.design_assets or mentioned):
        raise ValueError('Supply source and target contracts and a mapping for the lookup table.')
    has_files = bool(request.design_assets or mentioned or request.design_file_roles or explicit_mappings)
    if not staged and (has_files or declared_rules or samples):
        raise ValueError('Select Add Tasks or Replace Project to use design files, rule declarations or sample tests.')
    saved = await asyncio.to_thread(get_project, request.project_id) if allow_workspace_assets and has_files and request.project_id else None
    assets = await asyncio.to_thread(prepare_assets, requirement, request.design_assets,
                                     saved.schemas if saved else (), project_dir(saved.id) if saved else None,
                                     declared_rules=declared_rules, file_roles=request.design_file_roles,
                                     inline_mappings=explicit_mappings, inline_tables=reference_tables,
                                     rule_fields=request.rule_fields) if has_files or declared_rules else None
    if totals:
        assets = assets or {}
        assets['controlTotals'] = ai_control_totals.bind(totals, assets['source'][0] if assets.get('source') else None)
        if not assets.get('source') and not re.search(r'\bparse (?:the )?(?:json|xml)\b',requirement,re.I):
            if inbound := re.search(r'\b(?:receive|consume|ingest) (json|xml) from\b',requirement,re.I):
                requirement += '\nParse '+inbound[1]+'.'
    has_mapping = bool(assets and 'contracts' in assets)
    if reference_tables and not has_mapping:
        raise ValueError('Lookup tables require a source and target mapping.')
    book_plan = (assets or {}).get('delivery')
    if delivery and book_plan and (delivery[0] not in (None, book_plan[0]) or delivery[1] != book_plan[1]):
        raise ValueError('The delivery collection or batch size conflicts with the workbook Delivery Plan.')
    delivery = book_plan or delivery
    workbook_targets = (assets or {}).get('destinations')
    if route and workbook_targets:
        raise ValueError('Choose conditional routing or the Destinations worksheet, not both.')
    requirement, fanout = merge_destinations(requirement, fanout, workbook_targets)
    if delivery and route:
        raise ValueError('Use a single destination for per-item delivery.')
    if (delivery or recovery) and not has_mapping and not re.search(
            r'\b(?:parse\s+(?:the\s+)?(?:json|xml)|(?:do not|never|without)\s+pars(?:e|ing))\b',requirement,re.I):
        match = re.search(r'\b(?:receive|consume|ingest)\s+(json|xml)\s+from\b', requirement, re.I)
        if match:
            requirement += '\nParse ' + match[1] + '.'
    if mapping_samples and not has_mapping:
        raise ValueError('Add source and target design contracts to test a generated mapping.')
    stage_rules = (assets or {}).get('stageRules', {})
    has_rules = bool(totals) or any(stage_rules.values())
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
        # Explicit broker names take precedence over model guesses.
        from .ai_build_transports import broker_instructions, broker_name, named_destination, subscriber_topic
        broker_text = broker_instructions(re.sub(r'```.*?```', ' ', requirement, flags=re.S))
        activities = [a for t in proposal['project']['tasks'] for a in t['activities']]
        senders = [a for a in activities if a['type'] == 'kafka' and a['config'].get('operation') == 'publish']
        if len(senders) == 1 and (topic := named_destination(broker_text, 'kafka', 'target')):
            senders[0]['config']['topic'] = topic
        receivers = [a for a in activities if a['type'] == 'pubsub' and a['config'].get('operation') == 'subscribe']
        if len(receivers) == 1 and (topic := subscriber_topic(broker_text)):
            config = receivers[0]['config']
            config['sourceTopic'] = topic
            config.pop('topic', None)
            if subscription := broker_name(broker_text, 'subscription'):
                config['subscription'] = subscription
            elif config.get('subscription') == topic:
                config.pop('subscription')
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
                sample_design = {'project': {'tasks': [task], 'schemas': project['schemas'],
                                             'lookup_tables': project.get('lookup_tables', {})}}
        if staged:
            _review_proposal(proposal)
            policy_tasks.clear()
            apply_stages(proposal, requirement, assets, policy_tasks=policy_tasks if has_rules else None)
            if route:
                apply_route(proposal, route, assets)
            if fanout:
                apply_fanout(proposal, fanout, protected=bool(recovery))
            if delivery:
                compile_delivery(proposal, delivery, assets, protected=bool(recovery))
            if recovery:
                protect_delivery(proposal, recovery, assets)
            if handler:
                from .ai_delivery import add_router_handler
                add_router_handler(proposal, handler)
            if automation:
                ai_automation.apply(automation, proposal, assets)
            _publication_inputs(proposal['project'])
            if has_mapping or (assets and assets.get('filterSchemas')):
                _bind_schema_roots(proposal['project'], assets)
            if delivery or automatic or request.router_framework or fanout or recovery or automation:
                guard_routers(proposal)
        checked = _review_proposal(proposal, planned=bool(automation))
        if staged:
            from .ai_task_contracts import infer_custom_inputs
            infer_custom_inputs(checked)
            from .ai_schema_links import link
            link(checked['project'], assets, bool(request.design_file_roles and request.design_file_roles.infer_workbook_contracts))
        if declared_rules:
            checked.setdefault('planningDecisions', []).append(f'Compile {len(declared_rules)} inline rule(s) before workbook rules in each stage.')
        # Inline rules precede workbook rules in each stage, including schema-qualified fields.
        bound_rules = {stage: iter(entries) for stage, entries in stage_rules.items()}
        inferred = []
        for stage, condition, reason, location in declared_rules:
            bound, _ = next(bound_rules[stage])
            if location.endswith('(inferred rule)'):
                inferred.append({'stage': stage, 'condition': bound, 'description': reason, 'location': location})
        if inferred:
            checked['inferredRules'] = inferred
        if assets and assets.get('ruleFields'):
            from .ai_build_assets import rule_field_choices
            checked['ruleFields'], checked['sourceFields'] = assets['ruleFields'], rule_field_choices(assets['source'][0])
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
            checked = await generate(prompt, request.scope, request.current_task, design_context=context, finalize=finalize,
                                     excluded_groups=request.excluded_groups)
    except NoBuildActivities:
        if not has_mapping:
            raise
        checked = await generate('Transform the source document into the target document.\n' + prompt,
                                 request.scope, request.current_task, design_context=context, finalize=finalize,
                                 excluded_groups=request.excluded_groups)
    checked['activityReview'] = activity_review(checked['project'])
    if request.database_tables is not None and automation:
        ids = ['ai-step-'+name for name, action in automation['steps'].items()
               if action and action[0] in ai_automation.DATABASE]
        checked['databaseBindings'] = ids
        review = checked['activityReview']
        for item in review['setup']:
            if 'ai-step-'+item['task'] in ids:
                item['fields'] = [f for f in item['fields'] if f != 'JDBC connection settings']
        review['setup'] = [i for i in review['setup'] if i['fields']]
    if automation:
        tasks = checked['project']['tasks']
        checked['summary'] = (f'Generated {len(tasks)} tasks and {sum(len(t["activities"]) for t in tasks)} activities. '
                              'Review the verification results and environment settings before running.')
    elif fanout:
        tasks = checked['project']['tasks']
        checked['summary'] = (f'Generated {len(tasks)} tasks with {sum(len(t["activities"]) for t in tasks)} activities '
                              f'and {len(fanout)} ordered destinations. Review the connections before running.')
    if has_mapping:
        checked['mappingReview'] = assets.get('mappingReview', [])
    if has_rules:
        generated, gaps = await asyncio.to_thread(generate_policy_samples, stage_rules, assets['source'][0] if assets.get('source') else None)
        if totals:
            generated = list(ai_control_totals.fixtures(assets['controlTotals'], generated))
            gaps = [gap for gap in gaps if gap['outcome'] not in ('accepted', 'validation-failed')]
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
        profiles = {env for layers in assets.get('lookupTables', {}).values() for env in layers} - {'*', 'local'}
        for profile in sorted(profiles):
            [check] = await test_mapping_samples(sample_design, [automatic_sample], assets['target'][0], environment=profile)
            checked.setdefault('profileSampleResults', []).append({**check, 'name': f'{automatic_sample.name} ({profile})'})
    if staged:
        if use_properties or deadline:
            from .ai_resilience import configure_retry_options
            configure_retry_options(checked, use_properties, deadline)
        from .ai_mapping_sources import name_sources
        name_sources(checked['project'])
        add_routing_suite(checked, stage_rules, [route[1], *(row[0] for row in (route[4] if len(route) > 4 else []))] if route else None)
        ai_automation.branch_tests(checked['project'], automation)
        if isolated_checks:
            await ai_automation.verify(checked, automation)
    return checked
