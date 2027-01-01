from __future__ import annotations

import csv
import json
import logging
import re
import tempfile
import uuid
from pathlib import Path
from typing import Any
from .sql_bindings import expand_in_lists, replace_positional

logger = logging.getLogger(__name__)


class SnowflakeAdapterError(RuntimeError):
    def __init__(self, message: str, code: str = "MINA-SNOWFLAKE_DATABASE_JDBC-500009"):
        super().__init__(message)
        self.code = code


SNOWFLAKE_TO_XSD = {
    "NUMBER": "decimal", "DECIMAL": "decimal", "NUMERIC": "decimal",
    "INT": "integer", "INTEGER": "integer", "BIGINT": "integer", "SMALLINT": "integer",
    "DOUBLE": "double", "FLOAT": "double", "REAL": "double",
    "VARCHAR": "string", "CHAR": "string", "CHARACTER": "string", "STRING": "string", "TEXT": "string",
    "BINARY": "base64Binary", "VARBINARY": "base64Binary", "BOOLEAN": "boolean",
    "DATE": "date", "TIME": "time", "TIMESTAMP": "dateTime", "TIMESTAMP_LTZ": "dateTime",
    "TIMESTAMP_NTZ": "dateTime", "TIMESTAMP_TZ": "dateTime", "VARIANT": "anyType",
    "OBJECT": "anyType", "ARRAY": "anyType",
}


def _bool(value: Any) -> bool:
    return value is True or str(value).lower() in ("true", "1", "yes", "on")


def _identifier(value: str) -> str:
    parts = [part.strip() for part in str(value or "").split(".") if part.strip()]
    if not parts:
        raise SnowflakeAdapterError("A Snowflake table/entity is required")
    return ".".join(f'"{part.strip(chr(34)).replace(chr(34), chr(34) * 2)}"' for part in parts)


_UNQUOTED_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
_FILE_FORMAT_TYPES = {"CSV", "JSON", "AVRO", "ORC", "PARQUET", "XML"}
_ON_ERROR = re.compile(r"^(CONTINUE|ABORT_STATEMENT|SKIP_FILE|SKIP_FILE_[0-9]+|SKIP_FILE_[0-9]+(\.[0-9]+)?%)$")


def _object_name(value: Any, label: str) -> str:
    """Return a safe Snowflake object name; unquoted-style parts keep Snowflake's case folding."""
    parts = [part.strip() for part in str(value or "").split(".")]
    if not parts or any(not part for part in parts):
        raise SnowflakeAdapterError(f"A valid Snowflake {label} is required")
    safe = []
    for part in parts:
        if _UNQUOTED_IDENTIFIER.match(part):
            safe.append(part)
        else:
            inner = part[1:-1] if len(part) > 1 and part.startswith('"') and part.endswith('"') else part
            safe.append('"' + inner.replace('"', '""') + '"')
    return ".".join(safe)


def _stage_reference(value: Any) -> str:
    """Quote a named stage as name[/path] without allowing SQL to be appended."""
    text = str(value or "").strip().lstrip("@")
    name, _, path = text.partition("/")
    if path and not re.fullmatch(r"[A-Za-z0-9_\-./=]*", path):
        raise SnowflakeAdapterError("Named stage path may contain only letters, digits, '_', '-', '.', '=' and '/'")
    return "@" + _object_name(name, "named stage") + (f"/{path}" if path else "")


def _file_format_sql(value: Any) -> str:
    name = str(value or "DelimitedFiles").strip()
    if name == "DelimitedFiles":
        return "TYPE=CSV SKIP_HEADER=1"
    if name.upper() not in _FILE_FORMAT_TYPES:
        raise SnowflakeAdapterError(f"Unsupported Snowflake file format {name!r}")
    return f"TYPE={name.upper()}"


# Options of COPY INTO that the Load options input can add. The stage, files, pattern of
# errors, purge and validation have settings of their own.
_COPY_OPTIONS = {"SIZE_LIMIT": "number", "RETURN_FAILED_ONLY": "boolean", "ENFORCE_LENGTH": "boolean", "TRUNCATECOLUMNS": "boolean",
                 "FORCE": "boolean", "LOAD_UNCERTAIN_FILES": "boolean",
                 "MATCH_BY_COLUMN_NAME": ("CASE_SENSITIVE", "CASE_INSENSITIVE", "NONE")}
_FORMAT_OPTIONS = {"COMPRESSION": "text", "RECORD_DELIMITER": "text", "FIELD_DELIMITER": "text", "MULTI_LINE": "boolean", "PARSE_HEADER": "boolean",
                   "SKIP_HEADER": "number", "SKIP_BLANK_LINES": "boolean", "DATE_FORMAT": "text", "TIME_FORMAT": "text",
                   "TIMESTAMP_FORMAT": "text", "BINARY_FORMAT": ("HEX", "BASE64", "UTF8"), "ESCAPE": "text", "ESCAPE_UNENCLOSED_FIELD": "text",
                   "TRIM_SPACE": "boolean", "FIELD_OPTIONALLY_ENCLOSED_BY": "text", "NULL_IF": "list", "ERROR_ON_COLUMN_COUNT_MISMATCH": "boolean",
                   "REPLACE_INVALID_CHARACTERS": "boolean", "EMPTY_FIELD_AS_NULL": "boolean", "SKIP_BYTE_ORDER_MARK": "boolean", "ENCODING": "text",
                   "ENABLE_OCTAL": "boolean", "ALLOW_DUPLICATE": "boolean", "STRIP_OUTER_ARRAY": "boolean", "STRIP_NULL_VALUES": "boolean",
                   "IGNORE_UTF8_ERRORS": "boolean", "PRESERVE_SPACE": "boolean", "STRIP_OUTER_ELEMENT": "boolean", "DISABLE_AUTO_CONVERT": "boolean",
                   "BINARY_AS_TEXT": "boolean", "USE_LOGICAL_TYPE": "boolean", "USE_VECTORIZED_SCANNER": "boolean"}


def _option_sql(name: str, kind: Any, value: Any) -> str:
    def quoted(item):
        return "'" + str(item).replace("\\", "\\\\").replace("'", "''") + "'"
    if kind == "boolean":
        text = str(value).strip().lower()
        if text not in ("true", "false", "1", "0", "yes", "no", "on", "off"):
            raise SnowflakeAdapterError(f"Load option {name} must be true or false")
        return f"{name}={'TRUE' if _bool(value) else 'FALSE'}"
    if kind == "number":
        text = str(value).strip()
        if isinstance(value, bool) or not re.fullmatch(r"[0-9]+(\.0+)?", text):
            raise SnowflakeAdapterError(f"Load option {name} must be a whole number")
        return f"{name}={text.split('.')[0]}"
    if kind == "list":
        return f"{name}=({', '.join(quoted(item) for item in (value if isinstance(value, list) else [value]))})"
    if isinstance(kind, tuple):
        if str(value).strip().upper() not in kind:
            raise SnowflakeAdapterError(f"Load option {name} must be one of {', '.join(kind)}")
        return f"{name}={str(value).strip().upper()}"
    return f"{name}={quoted(value)}"


def _load_options(value: Any) -> tuple[dict, str]:
    """The file format options (by name) and the copy options of the Load options input."""
    if value in (None, "", {}):
        return {}, ""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = None
    if not isinstance(value, dict):
        raise SnowflakeAdapterError("Load options must be an object, for example {\"FORCE\": true}")
    formats, copies = {}, []
    for key, item in value.items():
        name = str(key).strip().upper()
        if item is None:
            continue
        if name in _FORMAT_OPTIONS:
            formats[name] = _option_sql(name, _FORMAT_OPTIONS[name], item)
        elif name in _COPY_OPTIONS:
            copies.append(" " + _option_sql(name, _COPY_OPTIONS[name], item))
        else:
            raise SnowflakeAdapterError(f"Load option {name!r} is not supported. Use the option names of COPY INTO; the stage, error, purge and validation options have settings of their own")
    return formats, "".join(copies)


def _on_error_value(cfg: dict) -> str:
    value = str(cfg.get("onError") or "ABORT_STATEMENT").strip()
    try:
        if value == "SKIP_FILE_<num>":
            value = f"SKIP_FILE_{int(cfg.get('skipFileErrorCount') or 1)}"
        elif value == "SKIP_FILE_<num>%":
            value = f"SKIP_FILE_{float(cfg.get('skipFileErrorPercentage') or 1)}%"
    except (TypeError, ValueError) as exc:
        raise SnowflakeAdapterError("Skip file error count/percentage must be numeric") from exc
    value = value.upper()
    if not _ON_ERROR.match(value):
        raise SnowflakeAdapterError(f"Unsupported Snowflake ON_ERROR value {value!r}")
    return value


def _columns(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [item.strip() for item in str(value or "").split(",") if item.strip()]


def _records(cfg: dict, payload: Any) -> list[dict]:
    value = cfg.get("values", cfg.get("records", cfg.get("data", payload)))
    if isinstance(value, dict) and "records" in value:
        value = value["records"]
    if value in (None, ""):
        return []
    if isinstance(value, list):
        return [item if isinstance(item, dict) else {"value": item} for item in value]
    return [value if isinstance(value, dict) else {"value": value}]


def _all_columns(records: list[dict]) -> list[str]:
    """The fields of every record: a later one can have fields that the first one lacks."""
    return list(dict.fromkeys(key for record in records for key in record))


def _bind_value(value: Any) -> Any:
    """Objects and lists as JSON text. The connector refuses objects and spreads lists over several markers."""
    if isinstance(value, (dict, list, tuple)):
        from .json_exact import dumps_exact
        return dumps_exact(value, ensure_ascii=False, separators=(",", ":"), default=str)
    return value


def _qualified_table(connection: dict, cfg: dict) -> str:
    table = cfg.get("tableName") or cfg.get("entity")
    database = cfg.get("overrideDatabaseName") or connection.get("database")
    schema = cfg.get("overrideSchemaName") or connection.get("schema")
    if table and "." in str(table):
        return _identifier(str(table))
    prefix = [item for item in (database, schema, table) if item]
    return _identifier(".".join(str(item) for item in prefix))


def _other_properties(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    result = {}
    for entry in str(value or "").split(";"):
        if "=" in entry:
            key, item = entry.split("=", 1)
            if key.strip():
                result[key.strip()] = item.strip()
    return result


def _private_key(config: dict):
    path = config.get("privateKeyFile")
    if not path:
        return None
    try:
        from cryptography.hazmat.primitives import serialization
    except ImportError as exc:
        raise SnowflakeAdapterError("Key Pair Authentication requires the optional cryptography package") from exc
    password = config.get("privateKeyPassphrase")
    key = serialization.load_pem_private_key(Path(path).read_bytes(), password=str(password).encode() if password else None)
    return key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())


def _validate_connection(config: dict) -> None:
    if config.get("mode") == "mock":
        return
    account = str(config.get("account") or "").strip()
    if not account:
        raise SnowflakeAdapterError("Snowflake Account is required")
    if "_" in account:
        raise SnowflakeAdapterError("Snowflake Account must use hyphens, not underscores")
    minimum = int(config.get("minimumConnections") or 2)
    maximum = int(config.get("maximumConnections") or 8)
    if minimum < 0 or maximum < 1 or minimum > maximum:
        raise SnowflakeAdapterError("Connection pool requires 0 <= minimum connections <= maximum connections")
    if int(config.get("serviceThreads") or 8) < 1:
        raise SnowflakeAdapterError("Service Threads must be at least 1")


def connect(config: dict):
    _validate_connection(config)
    try:
        import snowflake.connector
    except ImportError as exc:
        raise SnowflakeAdapterError("External Snowflake connections require snowflake-connector-python", "MINA-SNOWFLAKE_DATABASE_JDBC-500017") from exc
    authentication = str(config.get("authenticationType") or "Username/Password").lower()
    provider = str(config.get("provider") or "Snowflake")
    options: dict[str, Any] = {
        "account": config.get("account"), "user": config.get("username"),
        "warehouse": config.get("warehouse") or None, "database": config.get("database") or None,
        "schema": config.get("schema") or None, "role": config.get("role") or None,
        "login_timeout": int(config.get("loginTimeoutSeconds") or 60),
    }
    if authentication == "username/password":
        options["password"] = config.get("password")
    elif authentication.startswith("federated"):
        options["authenticator"] = config.get("oktaEndpointUrl") if provider.lower() == "okta" else "externalbrowser"
        options["password"] = config.get("oktaPassword") or config.get("password")
        options["user"] = config.get("oktaUsername") or config.get("username")
    elif authentication == "oauth":
        options["authenticator"] = "oauth"
        options["token"] = config.get("accessToken") or config.get("oauthToken")
        if not options["token"]:
            raise SnowflakeAdapterError("OAuth requires an access token; authorization-code exchange is performed outside the runtime")
    elif authentication.startswith("key pair"):
        options["private_key"] = _private_key(config)
    options.update(_other_properties(config.get("otherProperties")))
    options = {key: value for key, value in options.items() if value not in (None, "")}
    return snowflake.connector.connect(**options)


def test_connection(config: dict) -> dict:
    if config.get("mode") == "mock":
        return {"ok": True, "message": "Snowflake design-time mock connection is ready"}
    connection = connect(config)
    cursor = None
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT CURRENT_ACCOUNT(), CURRENT_WAREHOUSE(), CURRENT_DATABASE(), CURRENT_SCHEMA()")
        account, warehouse, database, schema = cursor.fetchone()
        return {"ok": True, "message": f"Snowflake connection succeeded: {account} · {warehouse or 'no warehouse'} · {database or 'no database'}.{schema or ''}"}
    finally:
        try:
            if cursor is not None:cursor.close()
        finally:connection.close()


def list_entities(config: dict, database: str = "", schema: str = "", pattern: str = "") -> list[dict]:
    if config.get("mode") == "mock":
        items = config.get("mockEntities") or []
        return [item for item in items if not pattern or pattern.lower().replace("%", "") in str(item.get("name", "")).lower()]
    connection = connect(config)
    cursor = None
    try:
        database = database or config.get("database")
        schema = schema or config.get("schema") or "PUBLIC"
        if not database:
            raise SnowflakeAdapterError("Entity retrieval requires a database")
        cursor = connection.cursor()
        cursor.execute(
            f'SELECT TABLE_CATALOG,TABLE_SCHEMA,TABLE_NAME,TABLE_TYPE FROM {_identifier(database)}.INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA=%s AND TABLE_NAME ILIKE %s ORDER BY TABLE_NAME',
            (schema, pattern or "%"),
        )
        return [{"database": row[0], "schema": row[1], "name": row[2], "entityType": row[3]} for row in cursor.fetchall()]
    finally:
        try:
            if cursor is not None:cursor.close()
        finally:connection.close()


def entity_metadata(config: dict, database: str, schema: str, entity: str) -> dict:
    if config.get("mode") == "mock":
        found = next((item for item in config.get("mockEntities", []) if item.get("name") == entity), None)
        if not found:
            raise SnowflakeAdapterError(f"Mock Snowflake entity {entity!r} was not found")
        return found
    connection = connect(config)
    cursor = None
    try:
        cursor = connection.cursor()
        cursor.execute(
            f'SELECT COLUMN_NAME,DATA_TYPE,IS_NULLABLE,NUMERIC_PRECISION,NUMERIC_SCALE,CHARACTER_MAXIMUM_LENGTH,ORDINAL_POSITION FROM {_identifier(database)}.INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s ORDER BY ORDINAL_POSITION',
            (schema, entity),
        )
        columns = []
        for name, data_type, nullable, precision, scale, length, position in cursor.fetchall():
            normalized = str(data_type).upper().split("(", 1)[0]
            xsd = "integer" if normalized in ("NUMBER", "DECIMAL", "NUMERIC") and scale in (None, 0) else SNOWFLAKE_TO_XSD.get(normalized, "string")
            columns.append({"name": name, "dataType": data_type, "xsdType": xsd, "notNull": nullable == "NO", "precision": precision, "scale": scale, "dimension": length, "ordinal": position, "primaryKey": False})
        try:
            cursor.execute(f"SHOW PRIMARY KEYS IN TABLE {_identifier(f'{database}.{schema}.{entity}')}")
            primary = {row[4] for row in cursor.fetchall()}
            for column in columns:
                column["primaryKey"] = column["name"] in primary
        except Exception:
            pass
        return {"database": database, "schema": schema, "name": entity, "entityType": "TABLE_OR_VIEW", "columns": columns}
    finally:
        try:
            if cursor is not None:cursor.close()
        finally:connection.close()


def _query_limit(cfg: dict) -> int:
    maximum = cfg.get("maximumRows")
    maximum = 100 if maximum is None or maximum == "" else int(maximum)
    if maximum < 0:
        raise SnowflakeAdapterError("Maximum Rows cannot be negative", "MINA-SNOWFLAKE_DATABASE_JDBC-500014")
    return maximum


def _prepared_names(value: Any) -> list[str]:
    """Names from the editor's "name:type, ..." text or a list of {name, type}."""
    if isinstance(value, list):
        items = [item.get("name") if isinstance(item, dict) else item for item in value]
    else:
        items = str(value or "").split(",")
    return [str(item).split(":", 1)[0].strip() for item in items if item is not None and str(item).split(":", 1)[0].strip()]


def _query_bindings(statement: str, parameters: Any, prepared: Any = None) -> tuple[str, list]:
    """Bind ?, :name or %s markers for the connector's pyformat paramstyle.

    The Input tab maps parameters as an object. Passed unchanged, the
    connector would %-format the whole dict into the first marker.
    """
    from .sql_bindings import SQL_BIND_TOKENS
    if parameters in (None, "", [], {}):
        return replace_positional(statement, lambda: "%s"), []
    statement, parameters, prepared = expand_in_lists(statement, parameters, prepared)
    if isinstance(parameters, dict) and re.search(r"(?<!%)%\([A-Za-z_][A-Za-z0-9_]*\)s", statement):
        return statement, parameters  # already pyformat-named
    legacy_markers = bool(re.search(r"(?<!%)%s", statement))
    text = statement if legacy_markers else statement.replace("%", "%%")
    values: list = []
    if isinstance(parameters, dict):
        def named(match):
            name = match.group("name")
            prefix = text[match.start() - 1] if match.start() else ""
            # col:field is a Snowflake semi-structured path, not a bind marker.
            return name is not None and name in parameters and not (prefix.isalnum() or prefix in '_"$]')
        markers = [match for match in SQL_BIND_TOKENS.finditer(text) if named(match)]
        if markers:
            values = [parameters[match.group("name")] for match in markers]
            marked = {match.start() for match in markers}
            text = SQL_BIND_TOKENS.sub(lambda match: "%s" if match.start() in marked else match.group(), text)
        else:
            order = [name for name in _prepared_names(prepared) if name in parameters]
            order += [name for name in parameters if name not in order]
            values = [parameters[name] for name in order]
    else:
        values = list(parameters) if isinstance(parameters, (list, tuple)) else [parameters]
    return replace_positional(text, lambda: "%s"), values


def _mock_execute(operation: str, cfg: dict, records: list[dict]) -> dict:
    if operation == "query":
        rows = list(cfg.get("mockRows") or [])
        maximum = _query_limit(cfg)
        rows = rows[:maximum] if maximum else rows
        return {"rows": rows, "rowCount": len(rows)}
    if operation == "insert":
        failed = int(cfg.get("mockFailedRows") or 0)
        return {"rowsAttempted": len(records), "rowsAffected": max(0, len(records) - failed), "batchFailures": [] if not failed else [{"batch": 1, "reason": "Configured mock failure", "failedRows": failed}]}
    if operation in ("update", "delete"):
        return {"rowsAffected": int(cfg["mockRowsAffected"] if cfg.get("mockRowsAffected") not in (None, "") else len(records) or 1)}
    if operation == "bulk_load":
        return {"loadResults": cfg.get("mockLoadResults") or [{"FILE": cfg.get("filePath") or "mock.csv", "STATUS": "LOADED", "ROWS_PARSED": len(records), "ROWS_LOADED": len(records), "ERROR_LIMIT": 0, "ERRORS_SEEN": 0, "FIRST_ERROR": None, "FIRST_ERROR_LINE": None, "FIRST_ERROR_CHARACTER": None, "FIRST_ERROR_COLUMN_NAME": None}]}
    raise SnowflakeAdapterError(f"Unsupported Snowflake operation {operation}")


def _create_table(cursor, table: str, cfg: dict):
    metadata = cfg.get("columns") or cfg.get("entityMetadata", {}).get("columns") or []
    if not metadata:
        raise SnowflakeAdapterError("Create Table from XSD requires resolved column metadata", "MINA-SNOWFLAKE_DATABASE_JDBC-500022")
    fields = []
    xsd_to_snowflake = {"integer": "NUMBER", "decimal": "NUMBER", "double": "DOUBLE", "boolean": "BOOLEAN", "date": "DATE", "time": "TIME", "dateTime": "TIMESTAMP_TZ", "base64Binary": "BINARY", "anyType": "VARIANT", "string": "VARCHAR"}
    for column in metadata:
        data_type = column.get("dataType") or xsd_to_snowflake.get(column.get("xsdType"), "VARCHAR")
        fields.append(f'{_identifier(column["name"])} {data_type}{" NOT NULL" if column.get("notNull") else ""}')
    cursor.execute(f"CREATE TABLE IF NOT EXISTS {table} ({', '.join(fields)})")


def execute(connection_config: dict, cfg: dict, payload: Any) -> dict:
    operation = str(cfg.get("operation") or "query")
    records = [{key: _bind_value(value) for key, value in record.items()} for record in _records(cfg, payload)]
    if _bool(cfg.get("interpretEmptyStringAsNull")):
        records = [{key: None if value == "" else value for key, value in record.items()} for record in records]
    if connection_config.get("mode") == "mock":
        return _mock_execute(operation, cfg, records)
    connection = connect(connection_config)
    cursor = None
    temporary = None
    cleanup_stage = ""
    atomic_insert = False
    try:
        cursor = connection.cursor()
        timeout = int(cfg.get("timeout") or cfg.get("queryTimeoutSeconds") or 0)
        if timeout > 0:
            cursor.execute(f"ALTER SESSION SET STATEMENT_TIMEOUT_IN_SECONDS={timeout}")
        table = _qualified_table(connection_config, cfg) if operation != "query" or cfg.get("entity") or cfg.get("tableName") else ""
        if _bool(cfg.get("createTableFromXsd")) or _bool(cfg.get("createTableIfNoneExists")):
            _create_table(cursor, table, cfg)
        if operation == "query":
            maximum = _query_limit(cfg)
            statement = str(cfg.get("statement") or cfg.get("sql") or (f"SELECT * FROM {table}" if table else ""))
            statement, parameters = _query_bindings(statement, cfg.get("parameters"), cfg.get("preparedParameters"))
            cursor.execute(statement, parameters)
            names = [item[0] for item in cursor.description or []]
            if len(names) != len(set(names)):
                raise SnowflakeAdapterError("Duplicate Snowflake result column name. Give each selected column a unique alias.")
            rows = cursor.fetchall() if maximum == 0 else cursor.fetchmany(maximum)
            return {"rows": [dict(zip(names, row)) for row in rows], "rowCount": len(rows)}
        if operation == "insert":
            if not records:
                return {"rowsAttempted": 0, "rowsAffected": 0, "batchFailures": []}
            configured = _columns(cfg.get("valueColumns"))
            columns = configured or _all_columns(records)
            merge_columns = _columns(cfg.get("mergeOnColumns"))
            affected, failures, size = 0, [], max(1, int(cfg.get("batchSize") or 100))
            if _bool(cfg.get("merge")) and (size != 1 or not merge_columns):
                raise SnowflakeAdapterError("Insert Merge requires Batch Size 1 and Merge On Columns")
            if _bool(cfg.get("faultOnBatchFailure")):
                connection.autocommit(False)
                atomic_insert = True
            for offset in range(0, len(records), size):
                batch = records[offset:offset + size]
                try:
                    if _bool(cfg.get("merge")):
                        source = batch[0]
                        columns = configured or list(source)  # an absent field keeps its value in the table
                        on_clause = " AND ".join(f't.{_identifier(key)}=s.{_identifier(key)}' for key in merge_columns)
                        select = ",".join(f'%s AS {_identifier(key)}' for key in columns)
                        update = ",".join(f't.{_identifier(key)}=s.{_identifier(key)}' for key in columns if key not in merge_columns)
                        insert_names = ",".join(_identifier(key) for key in columns)
                        insert_values = ",".join(f's.{_identifier(key)}' for key in columns)
                        cursor.execute(f"MERGE INTO {table} t USING (SELECT {select}) s ON {on_clause} WHEN MATCHED THEN UPDATE SET {update} WHEN NOT MATCHED THEN INSERT ({insert_names}) VALUES ({insert_values})", [source.get(key) for key in columns])
                        affected += max(cursor.rowcount, 0)
                    else:
                        statement = f"INSERT INTO {table} ({','.join(_identifier(key) for key in columns)}) VALUES ({','.join(['%s'] * len(columns))})"
                        cursor.executemany(statement, [[row.get(key) for key in columns] for row in batch])
                        affected += max(cursor.rowcount, 0)
                except Exception as exc:
                    failures.append({"batch": offset // size + 1, "reason": str(exc), "failedRows": len(batch)})
                    if atomic_insert:
                        raise
            connection.commit()
            return {"rowsAttempted": len(records), "rowsAffected": affected, "batchFailures": failures}
        if operation in ("update", "delete"):
            value_columns = _columns(cfg.get("valueColumns"))
            parameter_columns = _columns(cfg.get("parameterColumns"))
            if not parameter_columns and not _bool(cfg.get("merge")) and not _bool(cfg.get("allowAllRows")):
                # An empty WHERE clause would rewrite or delete the whole table once per record.
                raise SnowflakeAdapterError(
                    f"Snowflake {operation.title()} requires Parameter Columns for its WHERE clause; "
                    "set allowAllRows to true to intentionally affect every row")
            inputs = records or [{}]
            affected = 0
            for record in inputs:
                where = " AND ".join(f'{_identifier(key)}=%s' for key in parameter_columns)
                if _bool(cfg.get("merge")):
                    merge_columns = _columns(cfg.get("mergeOnColumns")) or parameter_columns
                    if not merge_columns:
                        raise SnowflakeAdapterError("Merge requires Merge On Columns")
                    columns = list(dict.fromkeys(value_columns + parameter_columns)) or list(record)
                    select = ",".join(f'%s AS {_identifier(key)}' for key in columns)
                    on_clause = " AND ".join(f't.{_identifier(key)}=s.{_identifier(key)}' for key in merge_columns)
                    if operation == "update":
                        update_columns = [key for key in columns if key not in merge_columns]
                        if not update_columns:
                            raise SnowflakeAdapterError("Update Merge requires at least one value column")
                        update_clause = ",".join(f't.{_identifier(key)}=s.{_identifier(key)}' for key in update_columns)
                        insert_names = ",".join(_identifier(key) for key in columns)
                        insert_values = ",".join(f's.{_identifier(key)}' for key in columns)
                        statement = f"MERGE INTO {table} t USING (SELECT {select}) s ON {on_clause} WHEN MATCHED THEN UPDATE SET {update_clause} WHEN NOT MATCHED THEN INSERT ({insert_names}) VALUES ({insert_values})"
                    else:
                        statement = f"MERGE INTO {table} t USING (SELECT {select}) s ON {on_clause} WHEN MATCHED THEN DELETE"
                    values = [record.get(key) for key in columns]
                elif operation == "update":
                    changed = value_columns or [key for key in record if key not in parameter_columns]
                    if not changed:
                        continue  # nothing but the key
                    statement = f"UPDATE {table} SET {','.join(f'{_identifier(key)}=%s' for key in changed)}" + (f" WHERE {where}" if where else "")
                    values = [record.get(key) for key in changed + parameter_columns]
                else:
                    statement = f"DELETE FROM {table}" + (f" WHERE {where}" if where else "")
                    values = [record.get(key) for key in parameter_columns]
                cursor.execute(statement, values)
                affected += max(cursor.rowcount, 0)
            connection.commit()
            return {"rowsAffected": affected}
        if operation == "bulk_load":
            stage_type = str(cfg.get("stageType") or "UserStage")
            if stage_type == "TableStage":
                # Snowflake places the % immediately before the table name.
                namespace, separator, name = table.rpartition(".")
                stage = f"@{namespace}{separator}%{name}"
            elif stage_type == "UserStage":
                stage = "@~"
            else:
                stage = _stage_reference(cfg.get("namedStage"))
            format_sql = _file_format_sql(cfg.get("fileFormat"))
            format_options, copy_options = _load_options(cfg.get("loadOptions"))
            if format_options and stage_type != "AmazonS3" and not cfg.get("filePath"):
                raise SnowflakeAdapterError(f"Load option {next(iter(format_options))} describes a file. Map Local file, or remove the option: MINA writes the file of mapped rows itself")
            if "PARSE_HEADER" in format_options or "SKIP_HEADER" in format_options:
                format_sql = format_sql.replace(" SKIP_HEADER=1", "")
            format_sql = " ".join([format_sql, *format_options.values()])
            on_error = _on_error_value(cfg)
            file_path = cfg.get("filePath")
            temporary = None
            files_clause = ""
            if stage_type != "AmazonS3":
                # Never COPY or PURGE a sibling job's files from a shared stage.
                stage = f"{stage.rstrip('/')}/mina_{uuid.uuid4().hex}/"
                if not _bool(cfg.get("keepStageFiles")):
                    cleanup_stage = stage
                if not file_path:
                    temporary = tempfile.NamedTemporaryFile("w", suffix=".csv", newline="", delete=False, encoding="utf-8")
                    columns = _columns(cfg.get("valueColumns")) or _all_columns(records)
                    writer = csv.DictWriter(temporary, fieldnames=columns, extrasaction="ignore"); writer.writeheader(); writer.writerows(records); temporary.close(); file_path = temporary.name
                source_uri = Path(file_path).resolve().as_posix().replace("'", "''")
                cursor.execute(f"PUT 'file://{source_uri}' {stage} AUTO_COMPRESS={'TRUE' if _bool(cfg.get('compressData', True)) else 'FALSE'} OVERWRITE=TRUE")
                if cursor.description:
                    names = [column[0].lower() for column in cursor.description]
                    uploads = [dict(zip(names, row)) for row in cursor.fetchall()]
                    if not uploads or any(str(row.get("status", "")).upper() != "UPLOADED" for row in uploads):
                        raise SnowflakeAdapterError("Bulk Load did not upload every file to its staging directory")
                    if len(uploads) == 1 and uploads[0].get("target"):
                        target = str(uploads[0]["target"]).replace("'", "''")
                        files_clause = f" FILES=('{target}')"
            validation = " VALIDATION_MODE=RETURN_ERRORS" if _bool(cfg.get("validationMode")) else ""
            copy_target = table
            temporary_table = ""
            if _bool(cfg.get("merge")) and not validation:
                merge_columns = _columns(cfg.get("mergeOnColumns"))
                columns = _columns(cfg.get("valueColumns")) or [str(item.get("name")) for item in (cfg.get("entityMetadata", {}).get("columns") or []) if item.get("name")]
                if not merge_columns or not columns:
                    raise SnowflakeAdapterError("Bulk Load Merge requires Merge On Columns and resolved entity columns")
                temporary_table = _identifier(f"IF_BULK_{uuid.uuid4().hex[:12]}")
                cursor.execute(f"CREATE TEMP TABLE {temporary_table} LIKE {table}")
                copy_target = temporary_table
            cursor.execute(f"COPY INTO {copy_target} FROM {stage}{files_clause} FILE_FORMAT=({format_sql}) ON_ERROR='{on_error}' PURGE={'TRUE' if _bool(cfg.get('purgeStageFiles')) else 'FALSE'}{copy_options}{validation}")
            names = [item[0] for item in cursor.description or []]
            rows = [dict(zip(names, row)) for row in cursor.fetchall()] if cursor.description else []
            if temporary_table:
                on_clause = " AND ".join(f't.{_identifier(key)}=s.{_identifier(key)}' for key in merge_columns)
                update_columns = [key for key in columns if key not in merge_columns]
                if not update_columns:
                    raise SnowflakeAdapterError("Bulk Load Merge requires at least one non-key column")
                update_clause = ",".join(f't.{_identifier(key)}=s.{_identifier(key)}' for key in update_columns)
                insert_names = ",".join(_identifier(key) for key in columns)
                insert_values = ",".join(f's.{_identifier(key)}' for key in columns)
                cursor.execute(f"MERGE INTO {table} t USING {temporary_table} s ON {on_clause} WHEN MATCHED THEN UPDATE SET {update_clause} WHEN NOT MATCHED THEN INSERT ({insert_names}) VALUES ({insert_values})")
                cursor.execute(f"DROP TABLE {temporary_table}")
            connection.commit()
            return {"loadResults": rows}
        raise SnowflakeAdapterError(f"Unsupported Snowflake operation {operation}")
    except Exception as exc:
        if atomic_insert:
            try:
                connection.rollback()
            except Exception:
                raise SnowflakeAdapterError("Snowflake insert failed and its transaction could not be rolled back") from exc
        if isinstance(exc, SnowflakeAdapterError):
            raise
        raise SnowflakeAdapterError(f"Snowflake {operation} failed: {exc}") from exc
    finally:
        if cleanup_stage and cursor is not None:
            # Remove this load's private stage folder whether the COPY succeeded or not.
            try:
                cursor.execute(f"REMOVE {cleanup_stage}")
            except Exception as cleanup_error:  # pragma: no cover - best effort
                logger.warning("Could not remove Snowflake stage folder %s: %s", cleanup_stage, cleanup_error)
        try:
            try:
                if cursor is not None:cursor.close()
            finally:connection.close()
        finally:
            if temporary is not None:
                try:temporary.close()
                finally:Path(temporary.name).unlink(missing_ok=True)


snowflake_adapter = type("SnowflakeAdapter", (), {
    "test": staticmethod(test_connection), "list_entities": staticmethod(list_entities),
    "entity_metadata": staticmethod(entity_metadata), "execute": staticmethod(execute),
})()
