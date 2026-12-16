import asyncio
import base64
from io import BytesIO
from pathlib import Path
import unittest
from unittest.mock import patch

from openpyxl import Workbook

from app.ai_build_service import AIBuildRequest, build_design
from app.models import Project
from app.runtime import WorkflowRuntime


class WorkbookOnlyTests(unittest.TestCase):
    def design(self, rows=None, requirement='Transform the source document into the target document.'):
        if rows is None:
            data = (Path(__file__).resolve().parents[2] / 'frontend/public/samples/ai-build-orders.xlsx').read_bytes()
        else:
            book = Workbook()
            for row in rows:
                book.active.append(row)
            output = BytesIO()
            book.save(output)
            data = output.getvalue()
        request = AIBuildRequest(scope='project', router_framework=True, requirement=requirement,
                                 design_assets=[{'name':'orders.xlsx', 'content':base64.b64encode(data).decode()}],
                                 design_file_roles={'infer_workbook_contracts':True})
        with patch.dict('os.environ', {'OPENAI_API_KEY':''}):
            return asyncio.run(build_design(request))

    def test_reusable_transformation_and_transport(self):
        order = {'id':'123', 'customer':'amy', 'lines':[{'qty':2,'price':2.5},{'qty':4,'price':10}]}
        expected = {'shipment':{'orderId':'123', 'buyer':'AMY',
                                'items':[{'units':2,'amount':5},{'units':4,'amount':40}]}}
        for prompt, kind in [('Transform the source document into the target document.', 'start'),
                             ('Host POST /orders with an HTTP Listener.', 'http_listener')]:
            result = self.design(requirement=prompt)
            self.assertTrue(result['automaticSampleResult']['expectedMatched'])
            project = Project.model_validate(dict(result['project'], id='qa'))
            self.assertEqual(len(project.schemas), 2)
            self.assertEqual(project.tasks[0].activities[0].type, kind)
            self.assertIn('AI Resilience Lab', project.test_suites)
            run = asyncio.run(WorkflowRuntime().run(project.tasks[0], order if kind=='start' else {'body':order},
                              project=project, resources={item.id:item for item in project.resources}))
            self.assertEqual(run.status,'completed')
            self.assertEqual(run.output if kind=='start' else run.output['body'],expected)

    def test_minimal_headers_and_mismatch(self):
        headers = ['Source','Target','Transformation Rule']
        result = self.design([headers,['name','buyer','Uppercase']])
        self.assertNotIn('automaticSampleResult',result)
        self.assertTrue(any('Defaulted to string' in decision for decision in result['planningDecisions']))
        result = self.design([headers+['Sample Input','Sample Output'],['name','buyer','Uppercase','amy','Amy']])
        self.assertEqual(result['automaticSampleResult']['status'],'failed')

    def test_conflicts_and_formulas_report_row(self):
        headers = ['Source','Target','Transformation Rule','Sample Input']
        for row in [['lines.qty','units','Copy',2],['lines[].qty','units','Copy',3],['other','units','Copy','=2+2']]:
            with self.subTest(row=row), self.assertRaisesRegex(ValueError,'orders.xlsx: Sheet row 3'):
                self.design([headers,['lines[].qty','items[].count','Copy',2],row])
