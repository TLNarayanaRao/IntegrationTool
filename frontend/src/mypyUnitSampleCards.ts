export const mypyUnitSampleCards = [
  { title: 'Exact output and field assertions', description: 'Run a real DataCompose mapping and check its full output, selected fields and branch counts.', cases: ['Verify visual mapping'] },
  { title: 'Mocked output and error routing', description: 'Return a fixed output or inject a fault. Verify which branch ran and check the fault code.', cases: ['Fixed lookup output', 'Route a lookup fault'] },
  { title: 'Retries and mock sequences', description: 'Recover on the second attempt, repeat the final mock, or see a test fail when a sequence runs out.', cases: ['Retry once and recover', 'Repeat final mock', 'Exhausted mock sequence'] },
  { title: 'Subtasks and repeated activities', description: 'Assert an invocation inside a called task and verify counts for populated and empty collections.', cases: ['Verify nested call', 'Iterate three orders', 'Skip empty collection'] },
  { title: 'JSON and XML input contracts', description: 'Validate a JSON object and parse an XML document against the Subtask Start contract.', cases: ['Validate JSON input', 'Validate XML input'] },
  { title: 'Rejected input', description: 'See schema validation stop the suite before an activity runs when the input has the wrong XML root.', cases: ['Reject wrong XML root'] },
  { title: 'Expected failure', description: 'Verify that the task ends in failure and assert the structured fault from the activity that raised it.', cases: ['Expect terminal fault'] },
  { title: 'Failure reports and reruns', description: 'Run a passing case alongside a deliberate field mismatch, then rerun the failed case and download the report.', cases: ['Verify visual mapping', 'Report mismatched field'] },
  { title: 'Execution timeout', description: 'Set a one-second deadline on a fault followed by a longer retry delay. The case should time out.', cases: ['Reach case timeout'] },
  { title: 'Isolation checks', description: 'See Studio report a missing connector mock and block a JDBC transaction before it opens a connection.', cases: ['Block unmocked connector', 'Block JDBC transaction'] },
];
