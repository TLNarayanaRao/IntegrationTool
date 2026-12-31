"""Run one isolated test in an extracted archive process."""
import asyncio
from importlib.util import find_spec
import json
from pathlib import Path
import sys

sys.path[:0] = [str(Path.cwd()), str(Path(__file__).resolve().parents[2] / 'backend')]

from app.faults import MinaFault
from app.mypyunit import Probes, check_case, input_rejection_observation


async def run(mode, environment, request):
    case = request['case']
    rejection = input_rejection_observation(case)
    if rejection is not None:
        return rejection

    from application import main

    probes = Probes(case, mock_only=request['mockOnly'])
    logs = []
    if hasattr(main, 'RUNTIME'):  # also handles a legacy mode name with a new archive
        from application.engine.faults import MinaFault as ArchiveFault

        probes.bind_runtime(main.RUNTIME, ArchiveFault)
        run_job = main.RUNTIME.run

        async def observed(*args, **options):
            result = await run_job(*args, **options)
            logs.extend(getattr(result, 'logs', None) or ())  # log assertions read the job log
            return result

        main.RUNTIME.run = observed
        call = main._run_cli_task(case['task'], case.get('input', {}), environment)
    else:
        from application import core

        execute = core.execute

        async def hooked(kind, raw, context, activity_id, name):
            return await probes.invoke((context.task_id, activity_id), kind, raw,
                                       lambda: execute(kind, raw, context, activity_id, name), MinaFault, context.last)

        core.execute = hooked
        if probes.mock_only and find_spec('application.native') and find_spec('application.native.jdbc'):
            from application.native.jdbc import jdbc_adapter

            jdbc_adapter.connect = probes.block_transaction
        call = main.managed_run(main.run_task(case['task'], case.get('input', {}), environment))
    try:
        output = await call
    except Exception:
        return probes.observation('failed', logs=logs)
    return probes.observation('completed', output, logs)


if __name__ == '__main__':
    # Keep archive output and logging from contaminating the result protocol.
    result_stream, sys.stdout = sys.stdout, sys.stderr
    request = json.load(sys.stdin)
    names = {(task, activity): name for task, activity, name in request.get('names', [])}
    result = check_case(request['case'], asyncio.run(run(*sys.argv[1:], request)), names)
    print(json.dumps({key: result[key] for key in ('status', 'passed', 'errors', 'coverage', 'order', 'trace')}), file=result_stream)
