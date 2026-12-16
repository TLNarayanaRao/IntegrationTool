# Engine Python retirement changes

91 source, regression and documentation files. The patch excludes generated assets and earlier workspace changes.

| File | Added | Removed | Change |
|---|---:|---:|---|
| [backend/app/kafka_payload.py](D:/Integration-tool/IntegrationFabric/backend/app/kafka_payload.py) | +1 | −1 | Update the shared Kafka codec description. |
| [backend/app/mapper.py](D:/Integration-tool/IntegrationFabric/backend/app/mapper.py) | +1 | −1 | Update the mapping evaluation comment. |
| [backend/app/raw_python.py](D:/Integration-tool/IntegrationFabric/backend/app/raw_python.py) | +46 | −404 | Remove the independent generator helpers and normalize older project graphs. |
| [backend/app/raw_python_support/activities.py](D:/Integration-tool/IntegrationFabric/output/engine-only/changes.patch) | +0 | −161 | Remove obsolete standalone runtime implementation. |
| [backend/app/raw_python_support/connectors.py](D:/Integration-tool/IntegrationFabric/output/engine-only/changes.patch) | +0 | −630 | Remove obsolete standalone runtime implementation. |
| [backend/app/raw_python_support/core.py](D:/Integration-tool/IntegrationFabric/output/engine-only/changes.patch) | +0 | −785 | Remove obsolete standalone runtime implementation. |
| [backend/app/raw_python_support/engine_main.py](D:/Integration-tool/IntegrationFabric/backend/app/raw_python_support/engine_main.py) | +4 | −2 | Resolve wrapped starter activities in generated applications. |
| [backend/app/raw_python_support/inbound_http.py](D:/Integration-tool/IntegrationFabric/output/engine-only/changes.patch) | +0 | −28 | Remove obsolete standalone runtime implementation. |
| [backend/app/raw_python_support/main.py](D:/Integration-tool/IntegrationFabric/output/engine-only/changes.patch) | +0 | −223 | Remove obsolete standalone runtime implementation. |
| [backend/app/raw_python_support/observability.py](D:/Integration-tool/IntegrationFabric/output/engine-only/changes.patch) | +0 | −5 | Remove obsolete standalone runtime implementation. |
| [backend/app/runtime.py](D:/Integration-tool/IntegrationFabric/backend/app/runtime.py) | +25 | −6 | Support connection property shortcuts, SAP SNC settings and messaging output fields. |
| [backend/tests/connector_fixtures.py](D:/Integration-tool/IntegrationFabric/backend/tests/connector_fixtures.py) | +31 | −2 | Exercise real Engine messaging through a minimal test resource. |
| [backend/tests/legacy_direct.py](D:/Integration-tool/IntegrationFabric/output/engine-only/changes.patch) | +0 | −752 | Retire the comparison generator. |
| [backend/tests/test_ai_build_assets.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_ai_build_assets.py) | +24 | −31 | Verify ai build assets with Engine Python. |
| [backend/tests/test_ai_build_stages.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_ai_build_stages.py) | +34 | −49 | Verify ai build stages with Engine Python. |
| [backend/tests/test_ai_exception_data.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_ai_exception_data.py) | +9 | −11 | Verify ai exception data with Engine Python. |
| [backend/tests/test_api_blueprint.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_api_blueprint.py) | +11 | −12 | Verify api blueprint with Engine Python. |
| [backend/tests/test_avro_activity.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_avro_activity.py) | +20 | −21 | Verify avro activity with Engine Python. |
| [backend/tests/test_blueprint_update.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_blueprint_update.py) | +14 | −15 | Verify blueprint update with Engine Python. |
| [backend/tests/test_bw613_vendor_samples.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_bw613_vendor_samples.py) | +10 | −11 | Verify bw613 vendor samples with Engine Python. |
| [backend/tests/test_concurrent_variable_scopes.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_concurrent_variable_scopes.py) | +21 | −22 | Verify concurrent variable scopes with Engine Python. |
| [backend/tests/test_condition_parity.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_condition_parity.py) | +3 | −4 | Verify condition parity with Engine Python. |
| [backend/tests/test_continuous_connectors.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_continuous_connectors.py) | +23 | −24 | Verify continuous connectors with Engine Python. |
| [backend/tests/test_engine_export.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_engine_export.py) | +10 | −6 | Verify engine export with Engine Python. |
| [backend/tests/test_file_transfer_memory.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_file_transfer_memory.py) | +6 | −13 | Verify file transfer memory with Engine Python. |
| [backend/tests/test_flow_intake_reuse.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_flow_intake_reuse.py) | +3 | −4 | Verify flow intake reuse with Engine Python. |
| [backend/tests/test_format_activities.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_format_activities.py) | +10 | −11 | Verify format activities with Engine Python. |
| [backend/tests/test_group_operations.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_group_operations.py) | +42 | −42 | Verify group operations with Engine Python. |
| [backend/tests/test_http_activity_e2e.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_http_activity_e2e.py) | +20 | −21 | Verify http activity e2e with Engine Python. |
| [backend/tests/test_http_capabilities.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_http_capabilities.py) | +20 | −21 | Verify http capabilities with Engine Python. |
| [backend/tests/test_http_database_resources.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_http_database_resources.py) | +8 | −9 | Verify http database resources with Engine Python. |
| [backend/tests/test_http_production.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_http_production.py) | +4 | −5 | Verify http production with Engine Python. |
| [backend/tests/test_http_request_tree.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_http_request_tree.py) | +20 | −21 | Verify http request tree with Engine Python. |
| [backend/tests/test_http_response_tree.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_http_response_tree.py) | +66 | −67 | Verify http response tree with Engine Python. |
| [backend/tests/test_input_xpath_and_connectors.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_input_xpath_and_connectors.py) | +4 | −4 | Verify input xpath and connectors with Engine Python. |
| [backend/tests/test_integration_resilience.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_integration_resilience.py) | +20 | −23 | Verify integration resilience with Engine Python. |
| [backend/tests/test_live_messaging_regressions.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_live_messaging_regressions.py) | +31 | −36 | Verify live messaging regressions with Engine Python. |
| [backend/tests/test_messaging_throughput.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_messaging_throughput.py) | +24 | −23 | Verify messaging throughput with Engine Python. |
| [backend/tests/test_mypyunit_streaming.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_mypyunit_streaming.py) | +13 | −14 | Verify mypyunit streaming with Engine Python. |
| [backend/tests/test_mysql_live.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_mysql_live.py) | +12 | −13 | Verify mysql live with Engine Python. |
| [backend/tests/test_parallel_join.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_parallel_join.py) | +18 | −27 | Verify parallel join with Engine Python. |
| [backend/tests/test_platform_extensions.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_platform_extensions.py) | +3 | −2 | Verify platform extensions with Engine Python. |
| [backend/tests/test_postgresql_examples.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_postgresql_examples.py) | +12 | −13 | Verify postgresql examples with Engine Python. |
| [backend/tests/test_publisher_reuse.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_publisher_reuse.py) | +2 | −96 | Verify publisher reuse with Engine Python. |
| [backend/tests/test_pubsub_throughput.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_pubsub_throughput.py) | +29 | −33 | Verify pubsub throughput with Engine Python. |
| [backend/tests/test_python_mapper_parity.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_python_mapper_parity.py) | +97 | −98 | Verify python mapper parity with Engine Python. |
| [backend/tests/test_raw_python.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_raw_python.py) | +269 | −340 | Port generated flow, CLI, listener and group scenarios to Engine Python. |
| [backend/tests/test_remaining_activity_resources.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_remaining_activity_resources.py) | +38 | −64 | Verify remaining activity resources with Engine Python. |
| [backend/tests/test_repeating_connector_inputs.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_repeating_connector_inputs.py) | +14 | −15 | Verify repeating connector inputs with Engine Python. |
| [backend/tests/test_sap_idoc_throughput.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_sap_idoc_throughput.py) | +16 | −30 | Verify sap idoc throughput with Engine Python. |
| [backend/tests/test_schedule_preview.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_schedule_preview.py) | +10 | −11 | Verify schedule preview with Engine Python. |
| [backend/tests/test_schema_import.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_schema_import.py) | +10 | −11 | Verify schema import with Engine Python. |
| [backend/tests/test_sender_settings.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_sender_settings.py) | +7 | −7 | Verify sender settings with Engine Python. |
| [backend/tests/test_shared_variable_resources.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_shared_variable_resources.py) | +7 | −8 | Verify shared variable resources with Engine Python. |
| [backend/tests/test_transform_execution_parity.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_transform_execution_parity.py) | +6 | −7 | Verify transform execution parity with Engine Python. |
| [backend/tests/test_transformation_capabilities.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_transformation_capabilities.py) | +36 | −37 | Verify transformation capabilities with Engine Python. |
| [backend/tests/test_transition_retry_parity.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_transition_retry_parity.py) | +2 | −3 | Verify transition retry parity with Engine Python. |
| [backend/tests/test_xml_json_conformance.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_xml_json_conformance.py) | +12 | −13 | Verify xml json conformance with Engine Python. |
| [backend/tests/test_xsd_structure_selection.py](D:/Integration-tool/IntegrationFabric/backend/tests/test_xsd_structure_selection.py) | +9 | −10 | Verify xsd structure selection with Engine Python. |
| [docs/ACTIVITY_RESILIENCE.md](D:/Integration-tool/IntegrationFabric/docs/ACTIVITY_RESILIENCE.md) | +2 | −2 | Update Python export guidance or distinguish historical measurements. |
| [docs/COMPLETE_FLOW_THROUGHPUT.md](D:/Integration-tool/IntegrationFabric/docs/COMPLETE_FLOW_THROUGHPUT.md) | +4 | −2 | Update Python export guidance or distinguish historical measurements. |
| [docs/DATA_GROUPS_VALIDATION.md](D:/Integration-tool/IntegrationFabric/docs/DATA_GROUPS_VALIDATION.md) | +1 | −1 | Update Python export guidance or distinguish historical measurements. |
| [docs/DATA_NESTED_STREAMING.md](D:/Integration-tool/IntegrationFabric/docs/DATA_NESTED_STREAMING.md) | +1 | −1 | Update Python export guidance or distinguish historical measurements. |
| [docs/DEBUGGING.md](D:/Integration-tool/IntegrationFabric/docs/DEBUGGING.md) | +1 | −2 | Update Python export guidance or distinguish historical measurements. |
| [docs/DEPLOYMENT_RECOVERY.md](D:/Integration-tool/IntegrationFabric/docs/DEPLOYMENT_RECOVERY.md) | +1 | −1 | Update Python export guidance or distinguish historical measurements. |
| [docs/DOCUMENTATION.md](D:/Integration-tool/IntegrationFabric/docs/DOCUMENTATION.md) | +3 | −4 | Update Python export guidance or distinguish historical measurements. |
| [docs/EMS_ACTUAL_QUALIFICATION.md](D:/Integration-tool/IntegrationFabric/docs/EMS_ACTUAL_QUALIFICATION.md) | +3 | −1 | Update Python export guidance or distinguish historical measurements. |
| [docs/EMS_RUN_CONNECTION_REUSE.md](D:/Integration-tool/IntegrationFabric/docs/EMS_RUN_CONNECTION_REUSE.md) | +1 | −2 | Update Python export guidance or distinguish historical measurements. |
| [docs/FILE_TRANSFER_DATABASE_READINESS.md](D:/Integration-tool/IntegrationFabric/docs/FILE_TRANSFER_DATABASE_READINESS.md) | +2 | −0 | Update Python export guidance or distinguish historical measurements. |
| [docs/HTTP_REST_CAPABILITIES.md](D:/Integration-tool/IntegrationFabric/docs/HTTP_REST_CAPABILITIES.md) | +2 | −2 | Update Python export guidance or distinguish historical measurements. |
| [docs/JMS_BATCH_REUSE.md](D:/Integration-tool/IntegrationFabric/docs/JMS_BATCH_REUSE.md) | +3 | −1 | Update Python export guidance or distinguish historical measurements. |
| [docs/KAFKA_ACTUAL_THROUGHPUT.md](D:/Integration-tool/IntegrationFabric/docs/KAFKA_ACTUAL_THROUGHPUT.md) | +2 | −0 | Update Python export guidance or distinguish historical measurements. |
| [docs/KAFKA_PUBLISHING.md](D:/Integration-tool/IntegrationFabric/docs/KAFKA_PUBLISHING.md) | +4 | −4 | Update Python export guidance or distinguish historical measurements. |
| [docs/KAFKA_PUBLISH_PERFORMANCE.md](D:/Integration-tool/IntegrationFabric/docs/KAFKA_PUBLISH_PERFORMANCE.md) | +2 | −0 | Update Python export guidance or distinguish historical measurements. |
| [docs/LINUX_SETUP.md](D:/Integration-tool/IntegrationFabric/docs/LINUX_SETUP.md) | +2 | −3 | Update Python export guidance or distinguish historical measurements. |
| [docs/LIVE_MESSAGING_VERIFICATION.md](D:/Integration-tool/IntegrationFabric/docs/LIVE_MESSAGING_VERIFICATION.md) | +3 | −1 | Update Python export guidance or distinguish historical measurements. |
| [docs/MAPPER_ASSISTED_MAPPING.md](D:/Integration-tool/IntegrationFabric/docs/MAPPER_ASSISTED_MAPPING.md) | +1 | −1 | Update Python export guidance or distinguish historical measurements. |
| [docs/MAPPER_DOCUMENT_OPERATIONS.md](D:/Integration-tool/IntegrationFabric/docs/MAPPER_DOCUMENT_OPERATIONS.md) | +2 | −2 | Update Python export guidance or distinguish historical measurements. |
| [docs/MAPPING_CONFORMANCE.md](D:/Integration-tool/IntegrationFabric/docs/MAPPING_CONFORMANCE.md) | +1 | −1 | Update Python export guidance or distinguish historical measurements. |
| [docs/MAPPING_SUBTREE_VERIFICATION.md](D:/Integration-tool/IntegrationFabric/docs/MAPPING_SUBTREE_VERIFICATION.md) | +2 | −0 | Update Python export guidance or distinguish historical measurements. |
| [docs/MESSAGING_THROUGHPUT.md](D:/Integration-tool/IntegrationFabric/docs/MESSAGING_THROUGHPUT.md) | +2 | −0 | Update Python export guidance or distinguish historical measurements. |
| [docs/PARSE_RENDER_ACTIVITIES.md](D:/Integration-tool/IntegrationFabric/docs/PARSE_RENDER_ACTIVITIES.md) | +2 | −2 | Update Python export guidance or distinguish historical measurements. |
| [docs/PUBSUB_THROUGHPUT.md](D:/Integration-tool/IntegrationFabric/docs/PUBSUB_THROUGHPUT.md) | +2 | −0 | Update Python export guidance or distinguish historical measurements. |
| [docs/PYTHON_EXPORT.md](D:/Integration-tool/IntegrationFabric/docs/PYTHON_EXPORT.md) | +10 | −0 | Document migration, preflight, task invocation and deployment. |
| [docs/REMAINING_ACTIVITY_RESOURCE_VERIFICATION.md](D:/Integration-tool/IntegrationFabric/docs/REMAINING_ACTIVITY_RESOURCE_VERIFICATION.md) | +2 | −0 | Update Python export guidance or distinguish historical measurements. |
| [docs/SENDER_PERFORMANCE.md](D:/Integration-tool/IntegrationFabric/docs/SENDER_PERFORMANCE.md) | +1 | −1 | Update Python export guidance or distinguish historical measurements. |
| [frontend/scripts/connector-documentation.mjs](D:/Integration-tool/IntegrationFabric/frontend/scripts/connector-documentation.mjs) | +1 | −1 | Update Kafka setup guidance. |
| [frontend/scripts/developer-documentation.mjs](D:/Integration-tool/IntegrationFabric/frontend/scripts/developer-documentation.mjs) | +29 | −30 | Point the developer guide to the current runtime and group source. |
| [scripts/activity-resource-soak.py](D:/Integration-tool/IntegrationFabric/scripts/activity-resource-soak.py) | +0 | −3 | Use shared Excel and Python execution paths. |
| [scripts/kafka-local-qa.py](D:/Integration-tool/IntegrationFabric/scripts/kafka-local-qa.py) | +14 | −12 | Create test topics using the same Kafka dependency as Engine Python. |
| [scripts/linux/remote-data-plane-agent.py](D:/Integration-tool/IntegrationFabric/scripts/linux/remote-data-plane-agent.py) | +3 | −3 | Describe the current archive entry point. |

## Generated outputs

The build refreshed Studio help, PDFs, the distribution entry point and TypeScript build cache. Rebuild the distribution from the sources when moving workspaces.

- [frontend/public/help/documentation-data.json](D:/Integration-tool/IntegrationFabric/frontend/public/help/documentation-data.json)
- [frontend/public/help/documentation-data.js](D:/Integration-tool/IntegrationFabric/frontend/public/help/documentation-data.js)
- [frontend/public/help/documentation-build.json](D:/Integration-tool/IntegrationFabric/frontend/public/help/documentation-build.json)
- [frontend/public/help/developer-data.json](D:/Integration-tool/IntegrationFabric/frontend/public/help/developer-data.json)
- [frontend/public/help/MINA-Documentation.pdf](D:/Integration-tool/IntegrationFabric/frontend/public/help/MINA-Documentation.pdf)
- [frontend/public/help/MINA-Developer-Guide.pdf](D:/Integration-tool/IntegrationFabric/frontend/public/help/MINA-Developer-Guide.pdf)
- [frontend/dist/index.html](D:/Integration-tool/IntegrationFabric/frontend/dist/index.html)
- [frontend/tsconfig.tsbuildinfo](D:/Integration-tool/IntegrationFabric/frontend/tsconfig.tsbuildinfo)
