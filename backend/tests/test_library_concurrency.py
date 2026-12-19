"""Use the same library IDs across consumers, profiles, jobs and Python archives."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from app import integration_libraries as libs, main
from app.debugger import DebugManager
from app.faults import MinaFault
from app.models import Activity, LibraryPin, Project
from app.runtime import WorkflowRuntime


def flow(identity, kind, steps):
    return dict(id=identity, name=identity, kind=kind, activities=[
        dict(id=key, name=key, type=activity, config=config) for key, activity, config in steps],
        transitions=[dict(id=f'e{i}', source=a[0], target=b[0])
                     for i, (a, b) in enumerate(zip(steps, steps[1:]))])


def common_release():
    source = Project(id='source', name='Source', resources=[
        dict(id='db', name='Database', type='jdbc', config={'driver':'sqlite','url':'${properties.database}'}),
        *[dict(id=t, type=t, name=t, config={'mode':'memory'}) for t in ('ems','jms','kafka','pubsub','amqp')]],
        properties={'local':[dict(key='tenant', value='unbound'), dict(key='database', value='')]},
        tasks=[flow('Read', 'subtask', [
            ('Start','start',{}),
            ('Wait','basic',{'operation':'sleep','duration':1}),
            ('ReadDB','jdbc',{'resourceId':'db','operation':'query','sql':'SELECT owner FROM tenant'}),
            ('End','end',{'inputMappings':{
                'result.rows':'${last.rows}', 'result.tenant':'${properties.tenant}',
                'result.code':'requireLookup(${input.key}, "Codes")', 'result.marker':'${input.marker}'}})])])
    release = libs.publish(source, 'common', 'Common', '1.0.0', '', {
        'tasks':['Read'], 'resources':[r.id for r in source.resources]})
    return libs.read_archive(libs.archive_bytes(release))


def consumer(root, identity, release):
    pin = LibraryPin(alias='shared', library=release.model_dump(), sha256=libs.digest(release))
    project = Project(id=identity, name=identity, libraries=[pin], lookup_tables={'Codes':{'*':{'X':'base'}}},
        tasks=[flow('main','starter',[
            ('Start','start',{}),
            ('Call','call_task',{'taskId':libs.asset_id('shared','Read'),'inputMappings':{'payload':'${input}'}}),
            ('End','end',{})])])
    configure(root, project)
    return project


def configure(root, project, revision=''):
    for env in ('local','qa'):
        tag = project.id + '-' + env + revision
        path = root / (tag + '.sqlite')
        with closing(sqlite3.connect(path)) as conn:
            conn.execute('create table tenant (owner text)')
            conn.execute('insert into tenant values (?)', ('db-' + tag,))
            conn.commit()
        props = {p.key:p for p in project.properties[env]}
        props['library.shared.database'].value = str(path)
        props['library.shared.tenant'].value = 'property-' + tag
        project.lookup_tables['Codes'][env] = {'X':'lookup-' + tag}


def expected(project, env, marker, revision):
    tag = project.id + '-' + env + revision
    return dict(rows=[{'owner':'db-' + tag}], tenant='property-' + tag, code='lookup-' + tag, marker=marker)


class LibraryConcurrency(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.release = common_release()
        self.apps = [consumer(self.root, identity, self.release) for identity in ('Alpha','Beta','Gamma')]
        self.cases = [(app, env) for app in self.apps for env in ('local','qa')]
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, {'MINA_LOOKUP_FILE':'','MINA_DEPLOYMENT_ID':''}).start()
        patch('app.store.PROJECTS_DIR', self.root / 'projects').start()
        patch('app.integration_libraries.catalog_location', return_value=self.root / 'catalog').start()
        libs.save_release(self.release)

    def test_interleaved_run_debug_reopen_and_retry(self):
        async def verify():
            from app.store import save_project, get_project
            runtime = WorkflowRuntime()
            debug = DebugManager(runtime)
            async def job(project, env, marker, mode, fail=False):
                args = {'key':'missing' if fail else 'X', 'marker':marker}
                resources = {item.id:item for item in project.resources}
                props = {item.key:item.value for item in project.properties[env]}
                if mode == 'run':
                    result = await runtime.run(project.tasks[0], args, resources, props, project=project, environment=env)
                    status, output = result.status, result.output
                else:
                    sid = debug.start(project, 'main', args, resources, props, [], environment=env,
                                      pause_on_error=False)['sessionId']
                    view = await debug.action(sid, 'continue')
                    status, output = view['status'], view.get('output')
                if fail:
                    self.assertEqual(status, 'failed')
                    self.assertFalse(output)
                else:
                    self.assertEqual(status, 'completed')
                    self.assertEqual(output, expected(project, env, marker, revision))

            for project in self.apps:
                save_project(project)
            for batch in range(4):
                apps = [get_project(p.id) for p in self.apps]
                revision = '-updated' if batch >= 2 else ''
                if batch == 2:
                    # Same project, pin and resource IDs, new database and values after failures.
                    for app in apps:
                        configure(self.root, app, revision)
                        save_project(app)
                await asyncio.gather(*(job(p, env, f'{batch}-{i}-{mode}-{env}-{k}', mode,
                    batch == 1 and i == 0 and env == 'qa')
                    for i,p in enumerate(apps) for env in ('local','qa') for mode in ('run','debug') for k in range(3)))
                self.assertFalse(runtime._active_execution)
                self.assertFalse(runtime._active_activity)
            self.assertEqual(libs.digest(self.release), libs.digest(common_release()))
        asyncio.run(verify())

    def test_concurrent_engine_archives(self):
        def verify(project):
            content, _, _, _ = main.build_deployment_archive(project, 'on-prem', ['local','qa'], ['main'], 'python-engine', None)
            archive = self.root / (project.id + '.pympkg')
            archive.write_bytes(content)
            script = """
import asyncio, sys
sys.path.insert(0,sys.argv[1])
from application.main import run_task
async def job(i):
    env = ['local','qa'][i%2]
    marker = str(i)
    tag = sys.argv[2]+'-'+env
    try:
        result = await run_task('main',dict(marker=marker,key='missing' if i==5 else 'X'),env)
    except RuntimeError as error:
        assert i==5 and 'Lookup Tables' in str(error), error
        return
    assert i!=5
    assert result == dict(rows=[{'owner':'db-'+tag}],tenant='property-'+tag,code='lookup-'+tag,marker=marker),result
async def test():
    for base in (0,12,24):
        await asyncio.gather(*(job(base+i) for i in range(12)))
asyncio.run(test())
"""
            result = subprocess.run([sys.executable, '-I', '-c', script, str(archive), project.id],
                                    cwd=self.root, text=True, capture_output=True, timeout=90)
            self.assertEqual(result.returncode, 0, result.stderr[-1500:])
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(verify, self.apps))

    def test_memory_brokers_and_settlement(self):
        async def verify():
            runtime = WorkflowRuntime()
            contexts = [dict(project=app, context={'environment':env}, last={}, input={}, vars={},
                             properties={}, logs=[], resources={r.id:r for r in app.resources}, _deliveryScope=set())
                        for app, env in self.cases]

            async def invoke(i, kind, operation, **options):
                cfg = dict(resourceId=libs.asset_id('shared', kind), operation=operation,
                           destination='orders', acknowledgeMode='Client', **options)
                if kind == 'amqp':
                    return await runtime.execute(Activity(id='q', name='q', type=kind, config=cfg), contexts[i])
                return await runtime.messaging(kind, cfg, contexts[i])

            for kind in ('ems', 'jms', 'kafka', 'pubsub', 'amqp'):
                for i in range(len(contexts)):
                    result = await invoke(i, kind, 'send', message=str(i))
                    if kind == 'kafka':
                        self.assertEqual(result['offset'], 0)
                for i in reversed(range(len(contexts))):
                    owner = runtime._memory_owner(contexts[i])
                    for attempt in range(2):
                        result = await invoke(i, kind, 'get')
                        actual = result['body'] if kind == 'amqp' else result['messages'][0]['data']
                        self.assertEqual(actual, str(i), kind)
                        handle = result['ackId']
                        with self.assertRaisesRegex(RuntimeError, 'different project'):
                            await runtime.confirm_messages([handle], owner=runtime._memory_owner(contexts[i ^ 1]))
                        if kind == 'amqp':
                            with self.assertRaisesRegex(MinaFault, 'Settlement token'):
                                await invoke((i + 2) % len(contexts), kind, 'dead_letter', settlementToken=handle)
                        if not attempt:
                            await runtime.release_delivery_scope(contexts[i]['_deliveryScope'])
                        else:
                            await runtime.confirm_messages([handle], owner=owner)
                self.assertFalse(runtime.acknowledgements)

            requests = [asyncio.create_task(invoke(i, 'jms', 'request_reply', message=str(i),
                        correlationId='same', replyTo='replies', requestTimeout=3000)) for i in range(len(contexts))]
            await asyncio.sleep(0)
            for i in reversed(range(len(contexts))):
                delivery = await invoke(i, 'jms', 'wait_request', receiveTimeout=500)
                self.assertEqual(delivery['body'], str(i))
                await invoke(i, 'jms', 'reply_message', requestAckId=delivery['ackId'], message='reply-'+str(i))
                self.assertNotIn(delivery['ackId'], runtime.acknowledgements)
            for i, response in enumerate(await asyncio.gather(*requests)):
                self.assertEqual(response['body'], 'reply-'+str(i))
            self.assertFalse(runtime._jms_requests)

            for i in range(len(contexts)):
                await invoke(i, 'ems', 'send', message=str(i))
            runtime.discard_memory_broker('Alpha')
            for i in range(len(contexts)):
                self.assertEqual((await invoke(i, 'ems', 'get'))['count'], int(i >= 2))
                self.assertEqual((await invoke(i, 'kafka', 'send'))['offset'], int(i >= 2))
            for app in self.apps:
                runtime.discard_memory_broker(app.id)
            self.assertFalse(runtime.messages)
            self.assertFalse(runtime.acknowledgements)
            self.assertFalse(runtime._kafka_offsets)
        asyncio.run(verify())
