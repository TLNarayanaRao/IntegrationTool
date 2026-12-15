import asyncio
import base64
import gzip
import importlib.util
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile
import zlib

from app.models import Project
from app.payload_codecs import PayloadCodecError, execute


def b64(data):
    return base64.b64encode(data).decode('ascii')


class PayloadCodecTests(unittest.TestCase):
    def test_zip_round_trip_keeps_names_and_bytes(self):
        files = [{'entryPath': 'reports/café.txt', 'textContent': 'Résumé ☃'},
                 {'entryPath': 'attachments/raw.bin', 'binaryContent': b64(b'\x00\xff')},
                 {'entryPath': 'empty.txt', 'textContent': ''}]
        for level in (0, 6):
            packed = execute('pack_zip_payload', {'payloadCompressionLevel': level}, files)
            with zipfile.ZipFile(io.BytesIO(base64.b64decode(packed['binaryContent']))) as archive:
                self.assertEqual(archive.namelist(), [file['entryPath'] for file in files])
                self.assertEqual(archive.read('reports/café.txt'), 'Résumé ☃'.encode())
            unpacked = execute('unpack_zip_payload', {}, packed)
            self.assertEqual(unpacked['entryCount'], 3)
            self.assertEqual([file['binaryContent'] for file in unpacked['entries']],
                             [b64('Résumé ☃'.encode()), b64(b'\x00\xff'), ''])
            self.assertEqual(unpacked['outputBytes'], packed['inputBytes'])
            self.assertEqual(unpacked['inputBytes'], packed['outputBytes'])
            repacked = execute('pack_zip_payload', {'payloadCompressionLevel': level}, unpacked)
            self.assertEqual(repacked, packed)
        empty = execute('pack_zip_payload', {}, [])
        self.assertEqual(execute('unpack_zip_payload', {}, empty['binaryContent'])['entries'], [])

    def test_zip_checks_limits_and_entry_contract(self):
        files = [{'entryPath': 'large.txt', 'textContent': 'x' * 2000}, {'entryPath': 'small.txt', 'textContent': 'y'}]
        packed = execute('pack_zip_payload', {}, files)['binaryContent']
        with self.assertRaisesRegex(PayloadCodecError, 'entry count limit'):
            execute('unpack_zip_payload', {'maxArchiveEntries': 1}, packed)
        with self.assertRaisesRegex(PayloadCodecError, 'output byte limit'):
            execute('unpack_zip_payload', {'maxPayloadOutputBytes': 100}, packed)
        with patch.object(zipfile.ZipFile, 'open') as open_entry:
            with self.assertRaisesRegex(PayloadCodecError, 'output byte limit'):
                execute('unpack_zip_payload', {'maxPayloadOutputBytes': 2000}, packed)
            open_entry.assert_not_called()
        with self.assertRaisesRegex(PayloadCodecError, 'output byte limit'):
            execute('pack_zip_payload', {'maxPayloadOutputBytes': 50}, files)
        with self.assertRaisesRegex(PayloadCodecError, 'input byte limit'):
            execute('pack_zip_payload', {'maxPayloadInputBytes': 2000}, files)
        with self.assertRaisesRegex(PayloadCodecError, 'ZIP central directory'):
            execute('unpack_zip_payload', {}, b64(b'not a ZIP'))
        with self.assertRaisesRegex(PayloadCodecError, 'exactly one'):
            execute('pack_zip_payload', {}, [{'entryPath': 'a', 'textContent': 'x', 'binaryContent': 'eA=='}])
        with self.assertRaisesRegex(PayloadCodecError, 'duplicate entry paths'):
            execute('pack_zip_payload', {}, [{'entryPath': path, 'textContent': ''} for path in ('A', 'a')])
        with io.BytesIO() as buffer:
            with zipfile.ZipFile(buffer, 'w') as archive:
                archive.writestr('reports/', b'')
                archive.writestr('reports/record.txt', 'content')
            self.assertEqual(execute('unpack_zip_payload', {}, b64(buffer.getvalue()))['entryCount'], 1)

    def test_compression_round_trips_and_validates_stream_boundaries(self):
        source = b'\x00\xff' * 40000
        for algorithm, decode in [('GZIP', gzip.decompress), ('Zlib', zlib.decompress)]:
            with self.subTest(algorithm=algorithm):
                config = {'payloadCompression': algorithm, 'payloadSourceFormat': 'Base64', 'payloadCompressionLevel': 0}
                encoded = execute('compress_payload', config, b64(source))
                self.assertEqual(decode(base64.b64decode(encoded['binaryContent'])), source)
                self.assertEqual(encoded['inputBytes'], len(source))
                decoded = execute('decompress_payload', {**config, 'maxPayloadOutputBytes': len(source)}, encoded['binaryContent'])
                self.assertEqual(decoded['binaryContent'], b64(source))
                self.assertEqual(decoded['outputBytes'], len(source))
        gzip_data = gzip.compress(b'one') + gzip.compress(b'two')
        self.assertEqual(execute('decompress_payload', {'payloadResultFormat': 'Text'}, b64(gzip_data))['text'], 'onetwo')
        with self.assertRaisesRegex(PayloadCodecError, 'Unexpected data'):
            execute('decompress_payload', {'payloadCompression': 'Zlib'}, b64(zlib.compress(b'a') + b'x'))
        with self.assertRaisesRegex(PayloadCodecError, 'Incomplete'):
            execute('decompress_payload', {}, b64(gzip_data[:-1]))
        corrupted = bytearray(gzip_data)
        corrupted[-5] ^= 1
        with self.assertRaisesRegex(PayloadCodecError, 'corrupted'):
            execute('decompress_payload', {}, corrupted)

    def test_limits_and_strict_character_conversion(self):
        with self.assertRaisesRegex(PayloadCodecError, 'output byte limit'):
            execute('decompress_payload', {'maxPayloadOutputBytes': 100}, b64(gzip.compress(b'x' * (1024 * 1024))))
        with self.assertRaisesRegex(PayloadCodecError, 'input byte limit'):
            execute('compress_payload', {'maxPayloadInputBytes': 3}, 'éé')
        with self.assertRaisesRegex(PayloadCodecError, 'input byte limit'):
            execute('transcode_payload_text', {'maxPayloadInputBytes': 2}, b64(b'abc'))
        with self.assertRaisesRegex(PayloadCodecError, 'Base64'):
            execute('decompress_payload', {}, 'not base64!')
        with self.assertRaisesRegex(PayloadCodecError, 'at byte 1'):
            execute('transcode_payload_text', {}, b64(b'\xff'))
        with self.assertRaisesRegex(PayloadCodecError, 'windows-1252'):
            execute('transcode_payload_text', {'targetEncoding': 'Windows-1252'}, b64('☃'.encode()))
        converted = execute('transcode_payload_text', {'sourceEncoding': 'EBCDIC-CP037', 'targetEncoding': 'UTF-16LE'},
                            b64('CAFÉ'.encode('cp037')))
        self.assertEqual(converted['text'], 'CAFÉ')
        self.assertEqual(base64.b64decode(converted['binaryContent']), 'CAFÉ'.encode('utf-16le'))

    def test_workflows_in_run_debug_and_both_archives(self):
        script = Path(__file__).parents[2] / 'scripts' / 'flow-throughput.py'
        spec = importlib.util.spec_from_file_location('payload_codec_flow_test', script)
        harness = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(harness)

        def node(name, operation, source, **config):
            return dict(id=name, name=name, type='basic',
                        config={'operation': operation, 'inputMappings': {'payload': source}, **config})

        def task(name, nodes):
            activities = [dict(id='Start', name='Start', type='start'), *nodes,
                          dict(id='End', name='End', type='end')]
            transitions = [dict(id=str(index), source=left['id'], target=right['id'])
                           for index, (left, right) in enumerate(zip(activities, activities[1:]))]
            return dict(id=name, name=name, kind='subtask', activities=activities, transitions=transitions)

        project = Project.model_validate({'id': 'payload-codec-qa', 'name': 'Payload Codec QA', 'tasks': [
            task('CompressAndRestore', [
                node('Compress', 'compress_payload', '${input.text}'),
                node('Restore', 'decompress_payload', '${Compress.binaryContent}', payloadResultFormat='Text'),
            ]),
            task('TranscodeAndCompress', [
                node('Transcode', 'transcode_payload_text', '${input.bytes}', sourceEncoding='Windows-1252', targetEncoding='UTF-16BE'),
                node('Compress', 'compress_payload', '${Transcode.binaryContent}', payloadSourceFormat='Base64', payloadCompression='Zlib'),
                node('Restore', 'decompress_payload', '${Compress.binaryContent}', payloadCompression='Zlib',
                     payloadResultFormat='Text', targetEncoding='UTF-16BE'),
            ]),
            task('OutputLimit', [
                node('Restore', 'decompress_payload', '${input.bytes}', maxPayloadOutputBytes=8),
            ]),
            task('RoundTripZip', [
                node('Pack', 'pack_zip_payload', '${input.entries}', inputMappings={'entries': '${input.entries}'}),
                dict(id='Write', name='Write', type='file', config={'operation': 'write', 'inputMappings': {
                    'path': '${input.path}', 'binaryContent': '${Pack.binaryContent}',
                }}),
                dict(id='Read', name='Read', type='file', config={'operation': 'read', 'readAs': 'Binary',
                     'inputMappings': {'path': '${input.path}'}}),
                node('Unpack', 'unpack_zip_payload', '${Read.binaryContent}'),
            ]),
        ]})

        async def verify(folder):
            for mode in ('run', 'debug', 'python-direct', 'python-engine'):
                with self.subTest(mode=mode):
                    executor = harness.Executor(mode, project, str(folder / (mode + '.log')))
                    try:
                        await executor.start()
                        restored = await executor.execute('CompressAndRestore', {'text': 'Hello café ☃'})
                        self.assertEqual(restored['text'], 'Hello café ☃')
                        expected = 'Payment: €12'
                        converted = await executor.execute('TranscodeAndCompress', {'bytes': b64(expected.encode('cp1252'))})
                        self.assertEqual(converted['text'], expected)
                        self.assertEqual(converted['binaryContent'], b64(expected.encode('utf-16be')))
                        unpacked = await executor.execute('RoundTripZip', {'path': str(folder / (mode + '.zip')), 'entries': [
                            {'entryPath': 'report.txt', 'textContent': 'café'},
                            {'entryPath': 'files/image.bin', 'binaryContent': b64(b'\x00\xff')},
                        ]})
                        self.assertEqual(unpacked['entries'], [
                            {'entryPath': 'report.txt', 'binaryContent': b64('café'.encode()), 'byteCount': 5},
                            {'entryPath': 'files/image.bin', 'binaryContent': b64(b'\x00\xff'), 'byteCount': 2},
                        ])
                        with self.assertRaisesRegex(RuntimeError, 'failed'):
                            await executor.execute('OutputLimit', {'bytes': b64(gzip.compress(b'x' * 2048))})
                    finally:
                        await executor.close()

        with TemporaryDirectory() as directory:
            asyncio.run(verify(Path(directory)))
