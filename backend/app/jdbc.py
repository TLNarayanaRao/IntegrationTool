from __future__ import annotations
from .json_exact import dumps_exact

import base64
import json
import re
import sqlite3
import sys
import time
from datetime import datetime, time as clock_time, timedelta, timezone
from decimal import Decimal

# SQLite cannot bind Decimal: store its exact text (numeric affinity columns
# convert it; TEXT columns keep every digit) instead of failing the statement.
sqlite3.register_adapter(Decimal, lambda value: format(value, 'f') if value.is_finite() else str(value))
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from .java_bridge import JavaBridgeError, invoke as invoke_java, start_jdbc_worker
from .jdbc_pool import PoolExhausted, pool as session_pool, reusable as session_reusable
from .sql_bindings import SQL_BIND_TOKENS as _SQL_BIND_TOKENS, expand_in_lists as _expand_in_lists, replace_positional as _positional_sql

_POSTGRES = {"postgresql", "postgres"}
_DUPLICATE_RESULT = 'Duplicate JDBC result column name. Give each selected column a unique alias.'


class JdbcConnection:
    """One native transaction session, without a global connection/lock registry."""
    def __init__(self,connection):
        import threading
        object.__setattr__(self,'_mina_connection',connection)
        object.__setattr__(self,'_mina_lock',threading.RLock())
        object.__setattr__(self,'_mina_closed',False)
    def __getattr__(self,name):return getattr(self._mina_connection,name)
    def __setattr__(self,name,value):
        if name.startswith('_mina_'):object.__setattr__(self,name,value)
        else:setattr(self._mina_connection,name,value)
    def commit(self):
        with self._mina_lock:return self._mina_connection.commit()
    def rollback(self):
        with self._mina_lock:return self._mina_connection.rollback()
    def close(self):
        with self._mina_lock:
            if not self._mina_closed:
                try:return self._mina_connection.close()
                finally:self._mina_closed=True

class JdbcAdapterError(RuntimeError):
    def __init__(self, message: str, fault_type: str = "JDBCSQLException"):
        super().__init__(message)
        self.fault_type = fault_type


def _result_column_names(description):
    names = [column[0] for column in description]
    if len(names) != len(set(names)):
        raise JdbcAdapterError(_DUPLICATE_RESULT, 'DuplicatedFieldNameException')
    return names


def _sqlite_path(url: str) -> str:
    value = str(url or "integration.db")
    for prefix in ("jdbc:sqlite:", "sqlite:///"):
        if value.startswith(prefix):
            return value[len(prefix):]
    return value


def _connection_url(config: dict, *prefixes: str) -> str:
    value = str(config.get("connectionString") or config.get("url") or "").strip()
    for prefix in prefixes:
        if value.lower().startswith(prefix.lower()):
            return value[len(prefix):]
    return value


def _parsed_url(config: dict, *jdbc_prefixes: str):
    return urlparse(_connection_url(config, *jdbc_prefixes))


def _connect_postgresql(config: dict):
    import psycopg
    from psycopg import sql

    value = _connection_url(config, "jdbc:")
    options = {"connect_timeout": int(config.get("timeoutSeconds") or 30)}
    for key, field in (("user", "username"), ("password", "password"),
                       ("sslmode", "postgresSslMode"), ("sslrootcert", "postgresSslRootCert")):
        if config.get(field) not in (None, ""):
            options[key] = config[field]
    if not value:
        options.update(host=config.get("host") or "localhost", port=int(config.get("port") or 5432))
        if config.get("database"):
            options["dbname"] = config["database"]
    # Named options take precedence over the same settings in the URL.
    options.update({{"database": "dbname"}.get(key, key): replacement
                    for key, replacement in (config.get("connectionOverride") or {}).items() if key in ("host", "port", "database")})
    # Without these a statement waits for hours when the server or a firewall drops the
    # connection silently. Settings in the URL are kept.
    options.update({key: setting for key, setting in (("keepalives_idle", 60), ("keepalives_interval", 10), ("keepalives_count", 5),
                                                      ("tcp_user_timeout", 60000)) if key not in value})
    connection = psycopg.connect(value, **options)
    try:
        if config.get("schema"):
            connection.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(str(config["schema"]))))
            connection.commit()
        return connection
    except BaseException:
        connection.close()
        raise


_MYSQL_SSL_MODES = {"DISABLED", "PREFERRED", "REQUIRED", "VERIFY_CA", "VERIFY_IDENTITY"}
_MYSQL_PLAINTEXT_WARNED: set[tuple[str, str, str]] = set()  # warn once per connection target


def _mysql_ssl_options(config: dict, query: dict) -> tuple[str, dict[str, Any]]:
    """Map a MySQL Connector/J style sslMode onto PyMySQL TLS options."""
    ca_file = config.get('sslCaFile') or None
    requested = config.get('mysqlSslMode') or config.get('sslMode') or (query.get('sslMode') or [''])[0]
    mode = str(requested or ('VERIFY_IDENTITY' if ca_file else 'PREFERRED')).strip().upper()
    if mode not in _MYSQL_SSL_MODES:
        raise JdbcAdapterError(f"Unsupported MySQL sslMode {requested!r}; use one of {', '.join(sorted(_MYSQL_SSL_MODES))}", 'JDBCConnectionException')
    if mode == 'DISABLED':
        return mode, {'ssl_disabled': True}
    if mode == 'PREFERRED':
        # PyMySQL only attempts TLS when TLS options are given; it then upgrades
        # when the server offers TLS and stays plaintext otherwise. Without a CA
        # the session is encrypted but the certificate is not verified.
        if ca_file:
            return mode, {'ssl_ca': ca_file, 'ssl_verify_cert': True}
        import ssl as ssl_module
        context = ssl_module.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl_module.CERT_NONE
        return mode, {'ssl': context}
    if mode == 'REQUIRED':
        import ssl as ssl_module
        context = ssl_module.create_default_context(cafile=ca_file)
        if not ca_file:
            context.check_hostname = False
            context.verify_mode = ssl_module.CERT_NONE
        return mode, {'ssl': context}
    return mode, {'ssl_ca': ca_file, 'ssl_verify_cert': True, 'ssl_verify_identity': mode == 'VERIFY_IDENTITY'}


def _mysql_is_encrypted(connection) -> bool:
    import ssl as ssl_module
    return isinstance(getattr(connection, '_sock', None), ssl_module.SSLSocket)


def _mysql_hosts(address: str) -> list[tuple[str, int]]:
    """The servers of host1:3306,host2:3307, as in Connector/J failover URLs."""
    hosts = []
    for part in address.rpartition("@")[2].split(","):
        parsed = urlparse("//" + part.strip())
        if parsed.hostname: hosts.append((parsed.hostname, parsed.port or 3306))
    return hosts


def _connect_mysql(config: dict):
    """Connect to the first server of the URL that answers."""
    value = re.sub(r"^(mysql|mariadb):[a-z]+:(?=//)", r"\1:", _connection_url(config, "jdbc:"), flags=re.IGNORECASE)  # mysql:loadbalance://
    address = re.match(r"\w+://([^/?]*)", value)
    hosts = _mysql_hosts(address[1]) if address and "," in address[1] else []
    if config.get("host") or len(hosts) < 2:
        return _connect_mysql_server({**config, "url": value, "connectionString": None})
    login = address[1].rpartition("@")
    import pymysql
    for number, (host, port) in enumerate(hosts, 1):
        url = f"{value[:address.start(1)]}{login[0]}{login[1]}{host}:{port}{value[address.end(1):]}"
        try: return _connect_mysql_server({**config, "url": url, "port": None, "connectionString": None})
        except pymysql.err.OperationalError as error:
            # 2003: this server does not answer. A refused login is the same on every server.
            if number == len(hosts) or not error.args or error.args[0] != 2003: raise


def _connect_mysql_server(config: dict):
    import logging
    import pymysql
    parsed = _parsed_url(config, "jdbc:")
    query = parse_qs(parsed.query)
    mode, ssl_options = _mysql_ssl_options(config, query)
    connection = pymysql.connect(
        host=config.get("host") or parsed.hostname or "localhost",
        port=int(config.get("port") or parsed.port or 3306),
        user=config.get("username") or (unquote(parsed.username) if parsed.username else ""),
        password=config.get("password") or (unquote(parsed.password) if parsed.password else ""),
        database=config.get("database") or parsed.path.lstrip("/") or None,
        charset=str(config.get("charset") or (query.get("characterEncoding") or ["utf8mb4"])[0]),
        connect_timeout=int(config.get("timeoutSeconds") or 30),
        read_timeout=_seconds(config.get('readTimeoutSeconds'),int(config.get('timeoutSeconds') or 30)),
        write_timeout=_seconds(config.get('writeTimeoutSeconds'),int(config.get('timeoutSeconds') or 30)),
        **ssl_options,
    )
    if mode != 'DISABLED' and not _mysql_is_encrypted(connection):
        host = getattr(connection, 'host', None) or config.get('host') or parsed.hostname or 'server'
        if mode != 'PREFERRED':
            # PyMySQL silently stays plaintext when the server does not offer TLS.
            try: connection.close()
            except Exception: pass
            raise JdbcAdapterError(f"MySQL sslMode {mode} requires TLS, but the connection to {host} is not encrypted "
                                   "(the server did not offer TLS)", 'JDBCConnectionException')
        key = (str(host), str(config.get('port') or parsed.port or 3306), str(config.get('username') or parsed.username or ''))
        if key not in _MYSQL_PLAINTEXT_WARNED:
            _MYSQL_PLAINTEXT_WARNED.add(key)
            logging.getLogger(__name__).warning(
                "MySQL connection to %s is not encrypted: sslMode PREFERRED tried TLS but the server did not offer it. "
                "Set sslMode to REQUIRED, VERIFY_CA or VERIFY_IDENTITY to refuse plaintext connections", host)
    if (native_socket := getattr(connection, '_sock', None)) is not None:
        from .retry_policy import keep_alive
        keep_alive(native_socket)
    return connection


def _oracle_dsn(config: dict, oracle_module) -> str:
    raw = _connection_url(config).strip()
    if raw.lower().startswith("jdbc:oracle:thin:@"):
        raw = raw[len("jdbc:oracle:thin:@"):]
    if raw.startswith("//"):
        parsed = urlparse("oracle:" + raw)
        return oracle_module.makedsn(parsed.hostname, parsed.port or int(config.get("port") or 1521), service_name=parsed.path.lstrip("/") or config.get("serviceName") or config.get("database"))
    if classic := re.fullmatch(r"([\w.-]+):(\d+):([\w$#.]+)", raw):  # jdbc:oracle:thin:@host:port:SID
        return oracle_module.makedsn(classic[1], int(classic[2]), sid=classic[3])
    if raw and not raw.lower().startswith("jdbc:"):
        return raw
    host = config.get("host") or "localhost"
    port = int(config.get("port") or 1521)
    if config.get("sid"):
        return oracle_module.makedsn(host, port, sid=config["sid"])
    return oracle_module.makedsn(host, port, service_name=config.get("serviceName") or config.get("database"))


def _db2_value(value: Any) -> str:
    """Quote a DB2 CLI keyword value so ';' or braces cannot add or end keywords."""
    text = "" if value is None else str(value)
    if any(character in text for character in ";{}=") or text != text.strip():
        return "{" + text.replace("}", "}}") + "}"
    return text


def _db2_connect_timeout(config: dict) -> int:
    return _seconds(config.get("connectTimeoutSeconds"), int(config.get("timeoutSeconds") or 30))


def _db2_connection_string(config: dict) -> str:
    raw = _connection_url(config).strip()
    timeout = f"ConnectTimeout={_db2_connect_timeout(config)}"
    if raw.lower().startswith("jdbc:db2://"):
        parsed = urlparse(raw[len("jdbc:"):])
        database = config.get('database') or parsed.path.lstrip('/').split(':', 1)[0]
        host, port = config.get('host') or parsed.hostname or 'localhost', int(config.get('port') or parsed.port or 50000)
    elif "=" in raw:
        # A native CLI connection string is used verbatim; add a connect timeout when it has none.
        if re.search(r"(^|;)\s*ConnectTimeout\s*=", raw, re.IGNORECASE):
            return raw
        return raw.rstrip(";") + ";" + timeout + ";"
    else:
        database, host, port = config.get('database') or raw, config.get('host') or 'localhost', int(config.get('port') or 50000)
    return ";".join((
        f"DATABASE={_db2_value(database)}", f"HOSTNAME={_db2_value(host)}",
        f"PORT={port}", "PROTOCOL=TCPIP",
        f"UID={_db2_value(config.get('username') or '')}", f"PWD={_db2_value(config.get('password') or '')}",
        timeout,
    )) + ";"


def _databricks_settings(config: dict) -> dict[str, Any]:
    raw = str(config.get("url") or "").strip()
    properties: dict[str, str] = {}
    hostname = str(config.get("serverHostname") or config.get("host") or "").strip()
    if raw.lower().startswith("jdbc:databricks://"):
        address, _, attributes = raw[len("jdbc:databricks://"):].partition(";")
        parsed = urlparse("https://" + address)
        hostname = hostname or parsed.hostname or ""
        for item in attributes.split(";"):
            key, separator, value = item.partition("=")
            if separator: properties[key.strip().lower()] = value.strip()
    http_path = str(config.get("httpPath") or properties.get("httppath") or "").strip()
    if not hostname or not http_path:
        raise JdbcAdapterError("Databricks requires Server Hostname and HTTP Path from the SQL warehouse connection details", "JDBCConnectionNotFoundException")
    settings: dict[str, Any] = {
        "server_hostname": hostname.removeprefix("https://").rstrip("/"), "http_path": http_path,
        "catalog": config.get("catalog") or None, "schema": config.get("schema") or None,
        "use_cloud_fetch": _as_bool(config.get("useCloudFetch"), True),
        "user_agent_entry": "MINAStudio",
    }
    auth = str(config.get("authentication") or "Personal Access Token")
    token = config.get("accessToken") or config.get("password") or properties.get("auth_accesstoken") or properties.get("pwd")
    if auth == "OAuth M2M":
        from databricks.sdk.core import Config, oauth_service_principal
        client_id, client_secret = config.get("clientId"), config.get("clientSecret")
        if not client_id or not client_secret:
            raise JdbcAdapterError("Databricks OAuth M2M requires Client ID and Client Secret", "JDBCConnectionNotFoundException")
        settings["credentials_provider"] = lambda: oauth_service_principal(Config(host=f"https://{settings['server_hostname']}", client_id=client_id, client_secret=client_secret))
    elif auth == "OAuth U2M":
        settings["auth_type"] = "databricks-oauth"
    elif token:
        settings["access_token"] = token
    else:
        raise JdbcAdapterError("Databricks Personal Access Token is required", "JDBCConnectionNotFoundException")
    return settings


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _seconds(value,default=0):
    value=default if value in (None,'') else value
    try:
        number=int(value)
        if number<0 or number!=float(value):raise ValueError()
        return number
    except (ValueError,TypeError,OverflowError) as error:
        raise JdbcAdapterError('Timeout and row limits require nonnegative whole numbers','InvalidInputException') from error


def _validate_operation(config):
    if str(config.get('operation') or 'query') not in ('query','insert','update','delete','direct','dynamic','call','truncate','metadata'):
        raise JdbcAdapterError('Unsupported database operation','InvalidInputException')
    _seconds(config.get('timeout'))


def _qualified_procedure(config, driver):
    """Apply the Procedure schema and Catalog / package settings to a plain name."""
    name = str(config.get('procedure') or '').strip()
    if driver in _POSTGRES or not name or '.' in name:
        return name
    schema, catalog = (str(config.get(key) or '').strip() for key in ('schema', 'catalog'))
    if driver in ('sqlserver', 'mssql'):
        parts = [catalog, schema or 'dbo', name] if catalog else [schema, name]
    elif driver in ('mysql', 'mariadb'):
        parts = [schema or catalog, name]
    else:
        parts = [schema, catalog, name]  # Oracle and DB2: schema.package.procedure
    return '.'.join(part for part in parts if part)


def _procedure_name(name):
    identifier=r'(?:[A-Za-z_][\w$#]*|"(?:[^"]|"")+"|\[(?:[^\]]|\]\])+\])'
    if not re.fullmatch(rf'{identifier}(?:\.{identifier}){{0,2}}',name):
        raise JdbcAdapterError('Enter a qualified procedure identifier, without SQL or argument text','InvalidInputException')
    return name


def _call_parameters(config,driver=''):
    parameters=_parameters(config,driver)
    definitions=config.get('preparedParameters') or []
    if not isinstance(definitions,list) or any(not isinstance(item,dict) for item in definitions):raise JdbcAdapterError('Procedure parameter definitions must be a list of named parameters','InvalidInputException')
    if not definitions:return parameters,[]
    entries=[];result={}
    for index,item in enumerate(definitions):
        name=str(item.get('name') or '')
        if name in result or not re.fullmatch(r'[A-Za-z_][\w-]*',name):raise JdbcAdapterError('Procedure parameter names must be unique identifiers','InvalidInputException')
        direction=str(item.get('direction') or 'IN').upper()
        if direction not in ('IN','OUT','INOUT'):raise JdbcAdapterError('Parameter direction must be IN, OUT or INOUT','InvalidInputException')
        entries.append({**item,'name':name,'direction':direction,'type':str(item.get('type') or 'string').lower()})
        result[name]=None if direction=='OUT' else parameters.get(name) if isinstance(parameters,dict) else parameters[index] if index<len(parameters) else None
    if isinstance(parameters,dict):result.update({name:value for name,value in parameters.items() if name not in result})
    return result,entries


def _uses_java(config: dict) -> bool:
    driver = str(config.get("driver") or "").lower()
    mode = str(config.get("connectionMode") or "jdbc" if driver in ("sqlserver", "mssql", "oracle") else "python").lower()
    return driver in ("sqlserver", "mssql", "oracle") and mode in ("jdbc", "java", "java bridge", "jdbc (java bridge)")


def _java_jdbc_url(config: dict) -> str:
    driver = str(config.get("driver") or "").lower()
    raw = str(config.get("url") or config.get("connectionString") or "").strip()
    if raw.lower().startswith("jdbc:"):
        return raw
    host = str(config.get("host") or "localhost").strip()
    if driver in ("sqlserver", "mssql"):
        port = int(config.get("port") or 1433)
        database = str(config.get("database") or "").strip()
        values = [f"jdbc:sqlserver://{host}:{port}"]
        if database: values.append("databaseName=" + (_odbc_value(database) if re.search(r"[;{}\s]", database) else database))
        if str(config.get("authentication") or "").lower().startswith("windows"): values.append("integratedSecurity=true")
        values.extend((f"encrypt={str(_as_bool(config.get('encrypt'), True)).lower()}", f"trustServerCertificate={str(_as_bool(config.get('trustServerCertificate'))).lower()}"))
        return ";".join(values)
    if driver == "oracle":
        port = int(config.get("port") or 1521)
        if config.get("sid") and not config.get("serviceName"):
            return f"jdbc:oracle:thin:@{host}:{port}:{config['sid']}"
        service = str(config.get("serviceName") or config.get("database") or "").strip()
        if not service:
            raise JdbcAdapterError("Oracle requires a JDBC URL, service name, or SID", "JDBCConnectionNotFoundException")
        return f"jdbc:oracle:thin:@//{host}:{port}/{service}"
    raise JdbcAdapterError(f"Java JDBC is not configured for {driver}", "JDBCConnectionNotFoundException")


def _java_driver_class(config: dict) -> str:
    if config.get("driverClass"):
        return str(config["driverClass"])
    return "com.microsoft.sqlserver.jdbc.SQLServerDriver" if str(config.get("driver") or "").lower() in ("sqlserver", "mssql") else "oracle.jdbc.OracleDriver"


def _java_family(config: dict) -> str:
    return "jdbc/sqlserver" if str(config.get("driver") or "").lower() in ("sqlserver", "mssql") else "jdbc/oracle"


def _java_connection_values(config: dict) -> dict[str, Any]:
    values: dict[str, Any] = {
        "databaseDriver": str(config.get("driver") or ""), "driverClass": _java_driver_class(config),
        "jdbcUrl": _java_jdbc_url(config), "username": config.get("username"), "password": config.get("password"),
        "timeoutSeconds": config.get("timeoutSeconds", 30), "catalog": config.get("catalog"), "schema": config.get("schema"),
    }
    properties = config.get("jdbcProperties")
    if isinstance(properties, str) and properties.strip():
        try: properties = __import__("json").loads(properties)
        except ValueError as exc: raise JdbcAdapterError("Advanced JDBC properties must be a JSON object", "InvalidInputException") from exc
    if isinstance(properties, dict):
        for key, value in properties.items(): values[f"jdbcProperty.{key}"] = value
    return values


def _named_bindings(sql, parameters, placeholder):
    names = []

    def replace(match):
        name = match.group("name")
        if name is None:
            return match.group()
        if name not in parameters:
            raise JdbcAdapterError(f"Missing SQL parameter: {name}", "InvalidInputException")
        names.append(name)
        return placeholder if placeholder is not None else match.group()

    return _SQL_BIND_TOKENS.sub(replace, sql), names


def _position_markers(statement):
    positions = 0
    numbered = False
    for token in _SQL_BIND_TOKENS.finditer(statement):
        if token.group('name'):
            return 0, False
        if token.group('position'):
            numbered |= statement[token.end():token.end()+1].isdigit()
            positions += 1
    return positions, numbered


def _ordered_positional_record(values, declared, positions):
    if not isinstance(values, dict) or not declared or not positions:
        return values
    if positions != len(declared) or values.keys() != declared.keys():
        raise JdbcAdapterError('Positional SQL requires one mapped value for each declared parameter',
                               'InvalidInputException')
    return {name: values[name] for name in declared}


def _java_parameters(sql: str, parameters: Any) -> tuple[str, list[Any], list[str]]:
    if isinstance(parameters, dict):
        statement, names = _named_bindings(sql, parameters, "?")
        if names:
            return statement, [parameters[name] for name in names], names
        return sql, list(parameters.values()), list(parameters.keys())
    values = list(parameters or [])
    return sql, values, [f"Parameter{index + 1}" for index in range(len(values))]


def _java_parameter_type(value: Any, declared_type: str = "") -> str:
    if value is None: return "null"
    if declared_type: return declared_type.lower()
    if isinstance(value, bool): return "boolean"
    if isinstance(value, int): return "integer"
    if isinstance(value, float): return "number"
    if isinstance(value, Decimal): return "decimal"  # bound as BigDecimal, no rounding
    return "string"


def _java_parameter_value(value: Any, data_type: str) -> Any:
    if value is None: return ""
    if isinstance(value, Decimal): return format(value, "f") if value.is_finite() else str(value)
    if data_type == "time" and re.fullmatch(r"\d{2}:\d{2}", str(value)): return f"{value}:00"
    if data_type == "binary" and isinstance(value, bytes): return base64.b64encode(value).decode("ascii")
    if isinstance(value, (dict, list)): return dumps_exact(value, separators=(",", ":"))
    return value


def _java_test(config: dict) -> dict:
    try:
        output = invoke_java("jdbc.test", config, _java_connection_values(config), family=_java_family(config))
        output["message"] = f"{str(config.get('driver')).upper()} native JDBC connection succeeded"
        return output
    except JavaBridgeError as exc:
        raise JdbcAdapterError(str(exc), "JDBCConnectionNotFoundException") from exc


def _java_metadata(config: dict) -> dict:
    try: return invoke_java("jdbc.metadata", config, _java_connection_values(config), family=_java_family(config))
    except JavaBridgeError as exc: raise JdbcAdapterError(str(exc), "JDBCSQLException") from exc


def _java_execute(connection_config: dict, config: dict, worker=None) -> dict:
    _validate_operation(config)
    operation = str(config.get("operation") or "query")
    sql = _statement_text(config)
    parameters = _parameters(config,'java')
    call_definitions=[]
    if operation=='call':parameters,call_definitions=_call_parameters(config,'java')
    if operation == "call" and not sql:
        procedure = _qualified_procedure(config, str(connection_config.get('driver') or '').lower())
        _procedure_name(procedure)
        sql = "{call " + procedure + "(" + ",".join("?" for _ in parameters) + ")}"
    if not sql: raise JdbcAdapterError("An SQL statement is required", "InvalidInputException")
    declared = _parameter_types(config)
    maximum, subset, offset = _query_window(config)
    values = {**_java_connection_values(connection_config), "queryTimeoutSeconds": config.get("timeout", 0),
              "maxRows": maximum, "subsetSize": subset, "rowOffset": offset,'operation':operation}

    def add_statement(statement, rows, prefix=""):
        positions, numbered = _position_markers(statement) if declared else (0, False)
        for index, row in enumerate(rows):
            values_to_bind = _ordered_positional_record(_empty_as_null(row, config), declared, 0 if numbered else positions)
            bound_sql, bindings, names = _java_parameters(statement, values_to_bind)
            if index and (bound_sql != values[prefix + "sql"] or len(bindings) != values[prefix + "parameterCount"]):
                raise JdbcAdapterError("Batch records must use the same SQL parameter style", "InvalidInputException")
            values[prefix + "sql"] = bound_sql
            values[prefix + "parameterCount"] = len(bindings)
            binding_prefix = prefix + (f"batch.{index}." if batch is not None else "")
            for position, value in enumerate(bindings):
                data_type = _java_parameter_type(value, declared.get(names[position], list(declared.values())[position] if position<len(declared) else ""))
                values[f"{binding_prefix}parameter.{position}.type"] = data_type
                values[f"{binding_prefix}parameter.{position}.value"] = _java_parameter_value(value, data_type)
                if operation=='call':
                    entry=next((item for item in call_definitions if item['name']==names[position]),call_definitions[position] if position<len(call_definitions) else {})
                    values[f'parameter.{position}.direction']=entry.get('direction','IN')
                    values[f'parameter.{position}.name']=entry.get('name',names[position])
                    values[f'parameter.{position}.declaredType']=entry.get('type','string')

    batch = _write_batch(config, operation,'java')
    if batch == []:
        return {"noOfUpdates": 0, "rowCount": 0}
    if batch is not None:
        values["batchCount"] = len(batch)
    rows = batch if batch is not None else [parameters]
    add_statement(sql, rows)
    fallback = _insert_fallback(config, operation)
    if fallback:
        add_statement(fallback, rows, "fallback.")
    try:
        if worker is not None: return worker.request("execute", values, timeout=float(config.get("timeout") or connection_config.get("timeoutSeconds") or 30) + 5)
        return invoke_java("jdbc.execute", connection_config, values, family=_java_family(connection_config), timeout=float(config.get("timeout") or connection_config.get("timeoutSeconds") or 30) + 5)
    except JavaBridgeError as exc:
        fault = ('DuplicatedFieldNameException' if str(exc) == _DUPLICATE_RESULT else
                 'ActivityTimedOutException' if _seconds(config.get('timeout')) and _timed_out(exc) else 'JDBCSQLException')
        raise JdbcAdapterError(str(exc), fault) from exc


class JavaJdbcTransaction:
    """DB-API-like handle backed by one persistent Java JDBC connection."""
    def __init__(self, config: dict):
        self.config = dict(config); self.closed = False; self.completed = False
        try: self.worker = start_jdbc_worker(self.config, _java_connection_values(self.config), _java_family(self.config))
        except JavaBridgeError as exc: raise JdbcAdapterError(str(exc), "JDBCConnectionNotFoundException") from exc

    def execute(self, config: dict) -> dict:
        if self.closed or self.completed: raise JdbcAdapterError("JDBC transaction session is closed", "JDBCTransactionException")
        return _java_execute(self.config, config, self.worker)

    def begin(self):
        """Open the next transaction of a pooled session."""
        if self.completed:
            self.worker.request("begin"); self.completed = False

    def pool_ping(self, ask_server: bool) -> bool:
        if self.closed or self.worker.process.poll() is not None: return False
        return not ask_server or bool(self.worker.request("ping", timeout=10).get("healthy"))

    def commit(self):
        if not self.closed and not self.completed:
            self.worker.request("commit"); self.completed = True

    def rollback(self):
        if not self.closed and not self.completed:
            self.worker.request("rollback"); self.completed = True

    def close(self):
        if self.closed: return
        try:
            if not self.completed: self.rollback()
        finally:
            self.worker.close(); self.closed = True


def _odbc_value(value: Any) -> str:
    """Quote an ODBC value without allowing semicolons to become attributes."""
    return "{" + str(value or "").replace("}", "}}") + "}"


def _sqlserver_driver(config: dict, installed: list[str]) -> str:
    requested = str(config.get("odbcDriver") or config.get("driverName") or "").strip().strip("{}")
    by_name = {name.lower(): name for name in installed}
    if requested:
        if requested.lower() not in by_name:
            available = ", ".join(installed) or "none"
            raise JdbcAdapterError(
                f"SQL Server ODBC driver '{requested}' is not installed. Installed ODBC drivers: {available}. "
                "Install Microsoft ODBC Driver 18 for SQL Server or select an installed driver.",
                "JDBCConnectionNotFoundException",
            )
        return by_name[requested.lower()]
    preferred = (
        "ODBC Driver 18 for SQL Server",
        "ODBC Driver 17 for SQL Server",
        "SQL Server Native Client 11.0",
        "SQL Server",
        "FreeTDS",
    )
    for candidate in preferred:
        if candidate.lower() in by_name:
            return by_name[candidate.lower()]
    available = ", ".join(installed) or "none"
    raise JdbcAdapterError(
        "No Microsoft SQL Server ODBC driver is installed. Install Microsoft ODBC Driver 18 for SQL Server. "
        f"Installed ODBC drivers: {available}.",
        "JDBCConnectionNotFoundException",
    )


def _jdbc_sqlserver_parts(url: str) -> tuple[str, dict[str, str]]:
    value = str(url or "").strip()
    if not value.lower().startswith("jdbc:sqlserver://"):
        return "", {}
    address, _, properties = value[len("jdbc:sqlserver://"):].partition(";")
    settings: dict[str, str] = {}
    for item in properties.split(";"):
        key, separator, item_value = item.partition("=")
        if separator:
            settings[key.strip().lower()] = item_value.strip()
    return address.strip(), settings


def _sqlserver_connection_string(config: dict, installed_drivers: list[str]) -> str:
    raw = str(config.get("connectionString") or config.get("url") or "").strip()
    if raw.lower().startswith("odbc:"):
        raw = raw[5:].lstrip("/")
    # A configured DSN is complete by itself. A full ODBC string with DRIVER
    # must also remain untouched so advanced vendor attributes are preserved.
    if not raw.lower().startswith("jdbc:") and re.search(r"(^|;)\s*(driver|dsn)\s*=", raw, re.IGNORECASE):
        return raw

    driver = _sqlserver_driver(config, installed_drivers)
    if not raw.lower().startswith("jdbc:") and re.search(r"(^|;)\s*(server|data source)\s*=", raw, re.IGNORECASE):
        return f"DRIVER={_odbc_value(driver)};{raw.lstrip(';')}"
    jdbc_address, jdbc = _jdbc_sqlserver_parts(raw)
    host = str(config.get("host") or "").strip()
    port = str(config.get("port") or "").strip()
    if jdbc_address:
        host = jdbc_address
        # JDBC uses host:port while SQL Server ODBC convention is host,port.
        if instance := re.fullmatch(r"([^\\:,]+)\\[^\\:,]+:(\d+)", host):  # the port decides, as in the JDBC driver
            host = f"{instance[1]}:{instance[2]}"
        if host.count(":") == 1 and "," not in host and "\\" not in host:
            host, jdbc_port = host.rsplit(":", 1)
            port = port or jdbc_port
    server = host or "localhost"
    if port and "," not in server and "\\" not in server:
        server = f"{server},{port}"
    database = str(config.get("database") or jdbc.get("databasename") or jdbc.get("database") or "").strip()
    username = str(config.get("username") or jdbc.get("user") or "").strip()
    password = str(config.get("password") or jdbc.get("password") or "")
    integrated = _as_bool(config.get("trustedConnection"), False) or _as_bool(jdbc.get("integratedsecurity"), False) or str(config.get("authentication") or "").lower().startswith("windows")
    encrypt = config.get("encrypt", jdbc.get("encrypt", True))
    trust_certificate = config.get("trustServerCertificate", jdbc.get("trustservercertificate", False))

    parts = [f"DRIVER={_odbc_value(driver)}", f"SERVER={_odbc_value(server)}"]
    if database:
        parts.append(f"DATABASE={_odbc_value(database)}")
    if integrated:
        parts.append("Trusted_Connection=yes")
    else:
        if username:
            parts.append(f"UID={_odbc_value(username)}")
        if password:
            parts.append(f"PWD={_odbc_value(password)}")
    parts.extend((f"Encrypt={'yes' if _as_bool(encrypt, True) else 'no'}", f"TrustServerCertificate={'yes' if _as_bool(trust_certificate) else 'no'}"))
    return ";".join(parts) + ";"


def _connect_native(config: dict):
    driver = str(config.get("driver") or "sqlite").lower()
    try:
        if _uses_java(config): return JavaJdbcTransaction(config)
        if driver == "sqlite":
            connection = sqlite3.connect(_sqlite_path(config.get("url")), timeout=float(config.get("timeoutSeconds") or 30), check_same_thread=False)
            connection.row_factory = sqlite3.Row
            return connection
        if driver in ("postgresql", "postgres"):
            return _connect_postgresql(config)
        if driver in ("mysql", "mariadb"):
            return _connect_mysql(config)
        if driver in ("sqlserver", "mssql"):
            import pyodbc
            connection_string = _sqlserver_connection_string(config, list(pyodbc.drivers()))
            return pyodbc.connect(connection_string, timeout=int(config.get("timeoutSeconds") or 30))
        if driver == "oracle":
            import oracledb
            return oracledb.connect(user=config.get("username"), password=config.get("password"), dsn=config.get("dsn") or _oracle_dsn(config, oracledb),tcp_connect_timeout=_seconds(config.get('timeoutSeconds'),30),expire_time=1)  # probe an idle connection every minute
        if driver == "db2":
            import ibm_db_dbi
            return ibm_db_dbi.connect(_db2_connection_string(config), "", "")
        if driver == "databricks":
            from databricks import sql as databricks_sql
            return databricks_sql.connect(**_databricks_settings(config))
        if driver == "snowflake":
            from .snowflake import connect as snowflake_connect
            return snowflake_connect(config)
    except ImportError as exc:
        raise JdbcAdapterError(f"The optional Python adapter for {driver} is not installed", "JDBCConnectionNotFoundException") from exc
    except JdbcAdapterError:
        # Keep the specific fault (for example JDBCConnectionException for a
        # MySQL TLS requirement) so a Catch offered by Build Catch can match it.
        raise
    except Exception as exc:
        raise JdbcAdapterError(f"Unable to connect using {driver}: {exc}", "JDBCConnectionNotFoundException") from exc
    raise JdbcAdapterError(f"Unsupported JDBC driver {driver}", "JDBCConnectionNotFoundException")


def connect(config: dict):
    connection=_connect_native(config)
    connection=connection if isinstance(connection,JavaJdbcTransaction) else JdbcConnection(connection)
    if config.get('transactionIsolation'):
        try: _set_isolation(connection, config)
        except BaseException:
            connection.close()
            raise
    return connection


_ISOLATION_LEVELS = ('READ UNCOMMITTED', 'READ COMMITTED', 'REPEATABLE READ', 'SERIALIZABLE')


def _set_isolation(connection, config):
    level = re.sub(r'[\s_-]+', ' ', str(config['transactionIsolation'])).strip().upper()
    driver = str(config.get('driver') or 'sqlite').lower()
    if level not in _ISOLATION_LEVELS or driver not in (*_POSTGRES, 'mysql', 'mariadb', 'sqlserver', 'mssql', 'oracle') \
            or driver == 'oracle' and level not in ('READ COMMITTED', 'SERIALIZABLE'):
        raise JdbcAdapterError(f'{driver} does not support transaction isolation level {level}', 'InvalidInputException')
    if driver in _POSTGRES:
        import psycopg
        connection._mina_connection.isolation_level = psycopg.IsolationLevel[level.replace(' ', '_')]
        return
    statement = (f"ALTER SESSION SET ISOLATION_LEVEL = {level}" if driver == 'oracle' else
                 f"SET {'SESSION ' if driver in ('mysql', 'mariadb') else ''}TRANSACTION ISOLATION LEVEL {level}")
    if isinstance(connection, JavaJdbcTransaction):
        connection.execute({'operation': 'direct', 'sql': statement})
        return
    cursor = connection.cursor()
    try: cursor.execute(statement)
    finally: cursor.close()
    connection.commit()


def _pool_for(config):
    """The session pool of a shared connection, or None when it does not use one."""
    maximum = _seconds(config.get('maximumPoolSize'))
    if not maximum or str(config.get('driver') or 'sqlite').lower() == 'sqlite':
        return None  # opening a SQLite file is cheap, and an idle handle would lock it
    return session_pool(config, _seconds(config.get('minimumPoolSize')), maximum)


def _borrow(pool, config):
    try: return pool.borrow(lambda: connect(config), float(config.get('timeoutSeconds') or 30))
    except PoolExhausted as exc:
        raise JdbcAdapterError(f'{exc}. Increase Maximum pool size on the shared connection', 'JDBCConnectionNotFoundException') from exc


def _java_session_execute(connection_config, config):
    """Run one committed activity on a persistent (usually pooled) Java session."""
    pool = _pool_for(connection_config)
    session, reused = _borrow(pool, connection_config) if pool else (connect(connection_config), False)
    keep = False
    try:
        if reused: session.begin()
        try:
            result = session.execute(config)
            session.commit()
            keep = session_reusable(str(config.get('operation') or 'query'), *_statements(config))
        except JdbcAdapterError as exc:
            # The Java side answered, so its session is healthy; undo and keep it.
            if getattr(exc.__cause__, 'response', None) is not None:
                session.rollback()
                keep = True
            raise
        return {key: value for key, value in result.items() if key not in ('requestId', 'transactionOpen')}
    except JavaBridgeError as exc:
        keep = False
        raise JdbcAdapterError(str(exc), 'JDBCSQLException') from exc
    finally:
        if pool: pool.give_back(session, keep)
        else: session.close()


def _statements(config):
    return (_statement_text(config),
            config.get('InsertStatement') or '')


def _timed_out(exc):
    """Whether a database error reports that the statement ran out of time."""
    reply = getattr(exc, 'response', None) or {}
    text = str(exc)
    return bool(getattr(exc, 'timed_out', False) or type(exc).__name__ == 'QueryCanceled' and 'statement timeout' in text
                or 'SQLTimeoutException' in str(reply.get('errorType') or '') or str((exc.args or ('',))[0]) in ('HYT00', 'HYT01')
                or re.search(r'DPY-4024|DPI-1067|ORA-01013|ORA-03156|query has timed out', text))


def test_connection(config: dict) -> dict:
    if _uses_java(config):
        return _java_test(config)
    connection = connect(config)
    cursor = None
    try:
        cursor = connection.cursor()
        driver = str(config.get('driver') or 'sqlite').lower()
        cursor.execute('SELECT 1 FROM DUAL' if driver == 'oracle' else 'VALUES 1' if driver == 'db2' else 'SELECT 1')
        cursor.fetchone()
        return {"ok": True, "message": f"{str(config.get('driver') or 'sqlite').upper()} connection succeeded"}
    finally:
        try:
            if cursor is not None: cursor.close()
        finally: connection.close()


def _metadata_queries(driver: str, schema: str) -> tuple[str, str, Any]:
    if driver in ("sqlserver", "mssql", "databricks", "db2"):
        marker = "?"
    else:
        marker = "%s"
    if driver == "oracle":
        return (
            "SELECT owner, table_name, 'TABLE' FROM all_tables WHERE owner = :1 ORDER BY table_name",
            "SELECT table_name, column_name, data_type, nullable, column_id FROM all_tab_columns WHERE owner=:1 ORDER BY table_name, column_id",
            schema.upper(),
        )
    if driver == "db2":
        return (
            "SELECT tabschema, tabname, type FROM syscat.tables WHERE tabschema = ? ORDER BY tabname",
            "SELECT tabname, colname, typename, nulls, colno FROM syscat.columns WHERE tabschema=? ORDER BY tabname, colno",
            schema.upper(),
        )
    return (
        f"SELECT table_schema, table_name, table_type FROM information_schema.tables WHERE table_schema = {marker} ORDER BY table_name",
        f"SELECT table_name, column_name, data_type, is_nullable, ordinal_position FROM information_schema.columns WHERE table_schema={marker} ORDER BY table_name, ordinal_position",
        schema,
    )


def metadata(config: dict) -> dict:
    if _uses_java(config):
        return _java_metadata(config)
    connection = connect(config)
    driver = str(config.get("driver") or "sqlite").lower()
    cursor = None
    try:
        cursor = connection.cursor()
        tables: list[dict] = []
        if driver == "sqlite":
            cursor.execute("SELECT name, type FROM sqlite_master WHERE type IN ('table','view') AND name NOT GLOB 'sqlite_*' ORDER BY name")
            for name, kind in cursor.fetchall():
                escaped = str(name).replace(chr(34), chr(34) * 2)
                columns = []
                details=connection.cursor()
                try:
                    details.execute(f'PRAGMA table_info("{escaped}")')
                    rows=details.fetchall()
                finally:details.close()
                for row in rows:
                    columns.append({"name": row[1], "dataType": row[2] or "TEXT", "notNull": bool(row[3]), "default": row[4], "primaryKey": bool(row[5])})
                tables.append({"schema": "main", "name": name, "type": kind.upper(), "columns": columns})
        else:
            schema = config.get("schema") or (config.get('database') or _parsed_url(config,'jdbc:').path.lstrip('/') if driver in ('mysql','mariadb') else "PUBLIC" if driver == "snowflake" else "dbo" if driver in ("sqlserver", "mssql") else "default" if driver == "databricks" else config.get("username") if driver in ('oracle','db2') else "public")
            table_sql, column_sql, schema_value = _metadata_queries(driver, str(schema or ""))
            cursor.execute(table_sql, (schema_value,))
            found = cursor.fetchall()
            # One query for the whole schema: a query per table made large schemas very slow.
            columns: dict[str, list[dict]] = {}
            if found:
                cursor.execute(column_sql, (schema_value,))
                for row in cursor.fetchall():
                    columns.setdefault(row[0], []).append({"name": row[1], "dataType": row[2], "notNull": str(row[3]).upper() in ("NO", "N"), "ordinal": row[4]})
                if driver in (*_POSTGRES, "mysql", "mariadb", "sqlserver", "mssql"):
                    marker = "?" if driver in ("sqlserver", "mssql") else "%s"
                    cursor.execute("SELECT k.table_name, k.column_name FROM information_schema.table_constraints c "
                                   "JOIN information_schema.key_column_usage k ON k.constraint_name = c.constraint_name "
                                   "AND k.table_schema = c.table_schema AND k.table_name = c.table_name "
                                   f"WHERE c.constraint_type = 'PRIMARY KEY' AND c.table_schema = {marker}", (schema_value,))
                    keys = {(row[0], row[1]) for row in cursor.fetchall()}
                    for table, items in columns.items():
                        for column in items: column["primaryKey"] = (table, column["name"]) in keys
            for table_schema, name, kind in found:
                tables.append({"schema": table_schema, "name": name, "type": kind, "columns": columns.get(name, [])})
        return {"driver": driver, "tables": tables}
    finally:
        try:
            if cursor is not None:cursor.close()
        finally:connection.close()


def _parameters(config: dict, driver: str = "") -> Any:
    value = config.get("parameters") or {}
    value = _empty_as_null(value, config)
    if isinstance(value, list):
        definitions=list(_parameter_types(config).values())
        return [_coerce_parameter(None if _as_bool(config.get('interpretEmptyStringAsNull')) and item.get('value')=='' else item.get('value'),item.get('type') or (definitions[index] if index<len(definitions) else ''),driver)
                if isinstance(item,dict) and 'value' in item else _coerce_parameter(item,definitions[index],driver) if index<len(definitions) else item for index,item in enumerate(value)]
    definitions = _parameter_types(config)
    if isinstance(value, dict):
        return _typed_parameters(value, definitions, driver)
    return value


def _parameter_types(config: dict) -> dict[str, str]:
    definitions = config.get("preparedParameters") or []
    if not isinstance(definitions, list): return {}
    return {
        str(item.get("name")): str(item.get("type") or "string").lower()
        for item in definitions if isinstance(item, dict) and item.get("name")
    }


def _coerce_parameter(value: Any, data_type: str, driver: str = "") -> Any:
    try:
        return _typed_value(value, data_type, driver)
    except JdbcAdapterError:
        raise
    except (ValueError, ArithmeticError, TypeError) as exc:
        shown = 'text' if isinstance(value, str) else type(value).__name__
        raise JdbcAdapterError(f'A parameter declared as {data_type} received {shown} that is not a valid {data_type}', 'InvalidSQLTypeException') from exc


def _typed_value(value: Any, data_type: str, driver: str = "") -> Any:
    if value is None: return None
    kind = str(data_type or "string").lower()
    if kind=='decimal' and driver in ('java','oracle','mysql','mariadb','sqlserver','mssql','db2','databricks','snowflake'):  # a float keeps 15 digits only
        from decimal import Decimal
        return Decimal(str(value))
    if driver in _POSTGRES:
        from datetime import date, datetime, time
        from decimal import Decimal
        from psycopg.types.json import Json, Jsonb

        if kind == "decimal": return Decimal(str(value))
        if kind == "date":
            text = str(value).strip()
            # A DATE column of another database arrives as a date with a time.
            try: return date.fromisoformat(text)
            except ValueError: return datetime.fromisoformat(text).date()
        if kind == "time": return time.fromisoformat(str(value))
        if kind in ("timestamp", "datetime"): return datetime.fromisoformat(str(value))
        if kind in ("json", "jsonb"):
            parsed = json.loads(value) if isinstance(value, str) else value
            return (Json if kind == "json" else Jsonb)(parsed)
    if kind == "string" and isinstance(value, (dict, list)): return dumps_exact(value, ensure_ascii=False, separators=(",", ":"))
    if kind in ("string", "date", "time", "timestamp", "datetime"): return str(value)
    if kind in ("integer", "long"):
        from decimal import Decimal, InvalidOperation
        try: number = Decimal(str(value))
        except InvalidOperation as exc: raise JdbcAdapterError('Integer parameters require a finite whole number', 'InvalidInputException') from exc
        if not number.is_finite() or number != number.to_integral_value():
            raise JdbcAdapterError('Integer parameters require a finite whole number', 'InvalidInputException')
        return int(number)
    if kind in ("number", "decimal", "float", "double"): return float(value)
    if kind == "boolean":
        if isinstance(value,bool): return value
        text = str(value).strip().lower()
        if text not in ('1','true','yes','on','0','false','no','off'):
            raise JdbcAdapterError('Boolean parameters require true or false', 'InvalidInputException')
        return text in ('1','true','yes','on')
    if kind in ("json", "jsonb"):
        if driver == "java": return value if isinstance(value, (dict, list)) else json.loads(str(value))
        # These drivers have no JSON type; send checked JSON text.
        if isinstance(value, (dict, list)): return dumps_exact(value, ensure_ascii=False, separators=(",", ":"))
        json.loads(str(value))
        return str(value)
    if kind == "binary": return value if isinstance(value, bytes) else base64.b64decode(str(value),validate=True)
    return value


def _typed_parameters(values, definitions, driver=""):
    return {key: _coerce_parameter(value, definitions[key], driver) if key in definitions else value
            for key, value in values.items()}


def _empty_as_null(values, config):
    if _as_bool(config.get("interpretEmptyStringAsNull")):
        if isinstance(values, dict):
            return {key: None if value == "" else value for key, value in values.items()}
        if isinstance(values, (list, tuple)):
            return [None if value == "" else value for value in values]
    return values


def _write_batch(config, operation, driver=""):
    if operation not in ("insert", "update", "delete") or not _as_bool(config.get("batchUpdate")):
        return None
    records = config.get("records")
    if records is None:
        return None
    if not isinstance(records, list) or any(not isinstance(row, (list, tuple, dict)) for row in records):
        raise JdbcAdapterError("Batch records must be a list of parameter records", "InvalidInputException")
    definitions = _parameter_types(config)
    records = [_empty_as_null(row, config) for row in records]
    return [_typed_parameters(row, definitions, driver) if isinstance(row, dict) else _parameters({**config,'parameters':list(row)},driver) for row in records]


def _insert_fallback(config, operation):
    if operation != "update" or not _as_bool(config.get("insertIfRecordDoesNotExist")):
        return ""
    statement = str(config.get("InsertStatement") or "").strip()
    if not re.match(r"INSERT\b", statement, re.IGNORECASE):
        raise JdbcAdapterError("Insert if missing requires an INSERT statement", "InvalidInputException")
    return statement


def _query_window(config):
    maximum = _seconds(config.get("maxRows") if config.get("maxRows") is not None else config.get("maximumRows"))
    subset = _seconds(config.get("subsetSize")) if _as_bool(config.get("processInSubsets")) else 0
    offset = _seconds(config.get("rowOffset")) if _as_bool(config.get("processInSubsets")) else 0
    if min(maximum, subset, offset) < 0:
        raise JdbcAdapterError("Maximum rows, subset size, and row offset cannot be negative", "InvalidInputException")
    return maximum, subset, offset


def _json_text(values, driver):
    """Bind an undeclared object as JSON text. PostgreSQL adapts lists to arrays."""
    from datetime import time as clock_time
    from decimal import Decimal

    def text(value):
        if driver == "sqlite" and isinstance(value, clock_time): return value.isoformat()
        if driver == "db2" and isinstance(value, Decimal): return format(value, "f")  # its driver binds no Decimal; Db2 converts text exactly
        if isinstance(value, dict) or isinstance(value, list) and driver not in _POSTGRES:
            return dumps_exact(value, ensure_ascii=False, separators=(",", ":"), default=str)
        return value
    if isinstance(values, dict): return {name: text(value) for name, value in values.items()}
    if isinstance(values, (list, tuple)): return [text(value) for value in values]
    return values


_FORMAT_DRIVERS = ("mysql", "mariadb", "snowflake")


def _code_only(sql):
    """The statement without its literals, quoted names and comments."""
    return _SQL_BIND_TOKENS.sub(lambda token: token.group() if token.group('name') or token.group('position') else ' ', sql)


def _statement_text(config):
    """The statement to run. A mapped statement replaces the written one, except
    when Allow mapped SQL override was switched off."""
    mapped = config.get("SqlStatement") or config.get("SqlUpdateStatement")
    written = config.get("statement") or config.get("sql")
    if written and config.get("overrideSqlStatement") not in (None, "") and not _as_bool(config["overrideSqlStatement"]): mapped = None
    return str(mapped or written or "").strip()


def _doubled_percent(sql):
    """Whether a statement already doubles every percent sign for these drivers."""
    return "%" in sql and all(len(run) % 2 == 0 for run in re.findall(r"%+", sql))


def _normalize_sql(sql: str, parameters: Any, driver: str):
    if driver in _FORMAT_DRIVERS:
        if not parameters:
            _named_bindings(sql, parameters if isinstance(parameters, dict) else {}, None)
            return sql.replace("%%", "%") if _doubled_percent(sql) else sql, None
        native = isinstance(parameters, dict) and re.search(r"%\([A-Za-z_]\w*\)s", _code_only(sql)) \
            or not isinstance(parameters, dict) and re.search(r"(?<!%)%s", _code_only(sql))
        # The driver formats the statement text, so a literal percent sign (LIKE
        # '%x%', DATE_FORMAT) must be doubled.
        if not native and not _doubled_percent(sql): sql = sql.replace("%", "%%")
    if driver in _POSTGRES:
        return _postgres_bindings(sql, parameters)
    if isinstance(parameters, dict):
        if driver == "sqlite":
            _named_bindings(sql, parameters, None)
            return sql, parameters
        placeholder = "?" if driver in ("sqlserver", "mssql", "db2", "databricks") else "%s"
        statement, names = _named_bindings(sql, parameters, None if driver == "oracle" else placeholder)
        if names:
            return (statement, parameters) if driver == "oracle" else (statement, [parameters[name] for name in names])
        parameters = list(parameters.values())
    if driver == "oracle":
        from itertools import count
        positions = count(1)
        sql = _positional_sql(sql, lambda: f":{next(positions)}")
    elif parameters and driver not in ("sqlite", "sqlserver", "mssql", "db2", "databricks"):
        sql = _positional_sql(sql, lambda: "%s")
    return sql, parameters


def _postgres_bindings(sql, parameters):
    if isinstance(parameters, dict):
        statement, names = _named_bindings(sql.replace("%", "%%"), parameters, "%s")
        if names:
            return statement, [parameters[name] for name in names]
        if re.search(r"%\([A-Za-z_][A-Za-z0-9_]*\)[sbt]", sql):
            return sql, parameters
        parameters = list(parameters.values())
    if parameters and not re.search(r"(?<!%)%[sbt]", _code_only(sql)):
        sql = _positional_sql(sql.replace("%", "%%"), lambda: "%s")
    return sql, parameters


def _mysql_call(cursor, procedure, parameters):
    """Call a procedure. PyMySQL's callproc quotes schema.procedure as one name."""
    parts = re.findall(r'"(?:[^"]|"")+"|\[(?:[^\]]|\]\])+\]|[^.]+', procedure)
    name = '.'.join('`' + part.strip('"[]').replace('`', '``') + '`' for part in parts)
    variables = [f'@_mina_{index}' for index in range(len(parameters))]
    if parameters:
        cursor.execute('SET ' + ','.join(f'{variable}=%s' for variable in variables), parameters)
    cursor.execute(f"CALL {name}({','.join(variables)})")
    return parameters


def _postgres_call(cursor, procedure, parameters, schema=None, directions=()):
    from psycopg import sql

    identifier = r'(?:[A-Za-z_][\w$]*|"(?:[^"]|"")+")'
    if not re.fullmatch(rf'{identifier}(?:\.{identifier})?', procedure):
        raise JdbcAdapterError("Enter a PostgreSQL procedure name or schema.procedure", "InvalidInputException")
    parts = [part[1:-1].replace('""', '"') if part.startswith('"') else part.lower()
             for part in re.findall(identifier, procedure)]
    if schema and len(parts) == 1:
        parts.insert(0, str(schema))
    # CALL accepts only procedures. A function is selected from instead, and
    # takes no arguments for its OUT parameters.
    cursor.execute("SELECT DISTINCT p.prokind::text FROM pg_catalog.pg_proc p JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace "
                   "WHERE p.proname = %s AND (n.nspname = %s::text OR %s::text IS NULL AND pg_catalog.pg_function_is_visible(p.oid))",
                   (parts[-1], *([parts[0] if len(parts) > 1 else None] * 2)))
    if {row[0] for row in cursor.fetchall()} == {"f"}:
        values = [value for index, value in enumerate(parameters) if index >= len(directions) or directions[index] != 'OUT']
        cursor.execute(sql.SQL("SELECT * FROM {}({})").format(sql.Identifier(*parts), sql.SQL(", ").join(sql.Placeholder() for _ in values)), values)
        names = _result_column_names(cursor.description)
        return [dict(zip(names, row)) for row in cursor.fetchall()]
    cursor.execute(sql.SQL("CALL {}({})").format(sql.Identifier(*parts),
                   sql.SQL(", ").join(sql.Placeholder() for _ in parameters)), parameters)
    if cursor.description:
        names = _result_column_names(cursor.description)
        row = cursor.fetchone()
        return dict(zip(names, row)) if row is not None else {}
    return {}


_OVERRIDES = {'overrideUrl': 'url', 'overrideHost': 'host', 'overridePort': 'port', 'overrideDatabase': 'database',
              'overrideSchema': 'schema', 'overrideUsername': 'username', 'overridePassword': 'password'}


def _overridden_connection(connection_config, config, connection):
    """Apply mapped connection values when Override JDBC connection is selected."""
    if not _as_bool(config.get('overrideJdbcConnection')):
        return connection_config
    values = {name: config[key] for key, name in _OVERRIDES.items() if config.get(key) not in (None, '')}
    if not values:
        return connection_config
    if connection is not None:
        raise JdbcAdapterError('Override JDBC connection cannot be used inside a JDBC Transaction loop', 'JDBCTransactionException')
    driver = str(connection_config.get('driver') or 'sqlite').lower()
    result = {**connection_config, **values}
    if 'url' in values:
        result.pop('connectionString', None)
    elif {'host', 'port', 'database'} & values.keys():
        if str(connection_config.get('connectionString') or connection_config.get('url') or '').strip():
            if driver not in (*_POSTGRES, 'mysql', 'mariadb'):
                raise JdbcAdapterError('The shared connection uses a URL, so override the JDBC URL instead of its host, port or database', 'InvalidInputException')
            result['connectionOverride'] = {name: values[name] for name in ('host', 'port', 'database') if name in values}
    return result


def _expanded_lists(config):
    """A list for a parameter inside IN (...) gets one marker per value."""
    if config.get('operation') == 'call' or _as_bool(config.get('batchUpdate')) and config.get('records') is not None:
        return config
    parameters, statement = config.get('parameters'), _statement_text(config)
    keep = [token.group('name') for token in _SQL_BIND_TOKENS.finditer(str(config.get('InsertStatement') or '')) if token.group('name')]
    try: sql, values, prepared = _expand_in_lists(statement, parameters, config.get('preparedParameters'), keep)
    except ValueError as exc: raise JdbcAdapterError(str(exc), 'InvalidInputException') from exc
    if values is parameters: return config
    return {**config, 'sql': sql, 'statement': sql, 'SqlStatement': None, 'SqlUpdateStatement': None, 'parameters': values, 'preparedParameters': prepared}


def _oracle_time(value, kind):
    """Oracle reads a text date with the format of its session (DD-MON-RR), so bind the date itself."""
    if kind not in ('date', 'timestamp', 'datetime') or not isinstance(value, str): return value
    try: moment = datetime.fromisoformat(value.strip())
    except ValueError: return value  # written in the format of the session
    if moment.tzinfo is not None:
        raise JdbcAdapterError('A timestamp with a time zone offset needs the Database server time zone of the activity, so that Oracle stores the right time', 'InvalidInputException')
    return moment


def _oracle_times(values, kinds, statement=''):
    """Text dates as dates. A statement that converts them itself (TO_DATE) keeps the text."""
    if re.search(r'\bTO_(?:DATE|TIMESTAMP(?:_TZ)?)\s*\(', _code_only(statement), re.IGNORECASE): return values
    if isinstance(values, dict): return {name: _oracle_time(value, kinds.get(name)) for name, value in values.items()}
    if isinstance(values, (list, tuple)):
        order = list(kinds.values())
        return [_oracle_time(value, order[index] if index < len(order) else None) for index, value in enumerate(values)]
    return values


def _oracle_input_sizes(cursor, records):
    """A datetime is sent as DATE, which has no fractions of a second; ask for TIMESTAMP where there are some."""
    def fraction(value): return isinstance(value, datetime) and value.microsecond
    if not any(fraction(value) for row in records for value in (row.values() if isinstance(row, dict) else row or ())): return
    import oracledb
    if isinstance(records[0], dict):
        cursor.setinputsizes(**{name: oracledb.DB_TYPE_TIMESTAMP for name in records[0] if any(fraction(row.get(name)) for row in records)})
    else:
        cursor.setinputsizes(*(oracledb.DB_TYPE_TIMESTAMP if any(fraction(row[index]) for row in records) else None for index in range(len(records[0]))))


def _server_zone(config):
    name = str(config.get('ServerTimeZone') or '').strip()
    if not name:
        return None
    offset = re.fullmatch(r'(?:UTC|GMT)?([+-])(\d{1,2}):?(\d{2})', name, re.IGNORECASE)
    try:
        if offset:
            return timezone((1 if offset[1] == '+' else -1) * timedelta(hours=int(offset[2]), minutes=int(offset[3])))
        if name.upper() in ('UTC', 'Z', 'GMT'):
            return timezone.utc
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception as exc:
        raise JdbcAdapterError(f'Unknown database server time zone {name}. Use a name such as Europe/Paris or an offset such as +02:00', 'InvalidTimeZoneException') from exc


def _zoned_parameters(connection_config, config, zone):
    """Send timestamps that carry an offset in the form this database accepts."""
    definitions = _parameter_types(config)
    kinds = list(definitions.values())
    if not any(kind in ('timestamp', 'datetime') for kind in kinds):
        return config
    driver = str(connection_config.get('driver') or 'sqlite').lower()
    java = _uses_java(connection_config)
    if driver in _POSTGRES or not (zone or java or driver in ('mysql', 'mariadb')):
        return config

    def convert(value, kind):
        if kind not in ('timestamp', 'datetime') or not isinstance(value, (str, datetime)) or value == '':
            return value
        try: moment = value if isinstance(value, datetime) else datetime.fromisoformat(value.strip())
        except ValueError: return value  # the typed conversion or the database reports it
        if moment.tzinfo is None: return value
        if zone: moment = moment.astimezone(zone).replace(tzinfo=None)
        elif java: moment = moment.astimezone().replace(tzinfo=None)  # java.sql.Timestamp is local time
        return moment.isoformat()

    def record(values):
        if isinstance(values, dict): return {name: convert(value, definitions.get(name)) for name, value in values.items()}
        if isinstance(values, (list, tuple)):
            return [{**value, 'value': convert(value['value'], value.get('type') or (kinds[index] if index < len(kinds) else ''))}
                    if isinstance(value, dict) and 'value' in value else convert(value, kinds[index] if index < len(kinds) else '')
                    for index, value in enumerate(values)]
        return values

    records = config.get('records')
    return {**config, 'parameters': record(config.get('parameters')),
            **({'records': [record(row) for row in records]} if isinstance(records, list) else {})}


def _shaped(result, config, zone):
    """Apply the result settings, and return TIME values as times."""
    from .text_safety import escape_xml_value
    clean, omit = _as_bool(config.get('interpretInvalidXmlChars')), _as_bool(config.get('omitNullColumns'))
    stamps = {item['name'] for item in result.get('columns') or [] if re.search('datetime|timestamp', str(item.get('dataType')), re.IGNORECASE)} if zone else set()

    def shaped(name, value):
        if isinstance(value, timedelta):  # MySQL TIME can be negative or exceed one day
            if timedelta(0) <= value < timedelta(days=1): return (datetime.min + value).time()
            total = abs(value)
            text = f'{total.days * 24 + total.seconds // 3600:02}:{total.seconds // 60 % 60:02}:{total.seconds % 60:02}'
            return ('-' if value < timedelta(0) else '') + text
        if zone and isinstance(value, datetime) and value.tzinfo is None: return value.replace(tzinfo=zone)
        if isinstance(value, str):
            if name in stamps:
                try: moment = datetime.fromisoformat(value)
                except ValueError: return value
                return value if moment.tzinfo else moment.replace(tzinfo=zone).isoformat()
            if clean: return escape_xml_value(value)  # Kept as _xHHHH_, never deleted.
        return value

    sets = [result['rows']] if isinstance(result.get('rows'), list) else result.get('resultSets') or []
    for rows in sets:
        for row in rows:
            for name, value in list(row.items()):
                if value is None:
                    if omit: del row[name]
                else: row[name] = shaped(name, value)
    if isinstance(result.get('outParameters'), dict):
        result['outParameters'] = {name: shaped(name, value) for name, value in result['outParameters'].items()}
    return result


def execute(connection_config: dict, config: dict, connection=None, manage_transaction: bool = True) -> dict:
    operation = config.get('operation')
    connection_config = _overridden_connection(connection_config, config, connection)
    if operation in ('metadata', 'health_check'):
        if connection is not None or not manage_transaction or _as_bool(config.get('overrideTransactionBehavior')):
            label = 'JDBC Metadata' if operation == 'metadata' else 'JDBC Health Check'
            raise JdbcAdapterError(f'{label} requires its own connection outside a JDBC Transaction loop', 'JDBCTransactionException')
        if operation == 'health_check':
            return test_connection(connection_config)
        schema = config.get('schema')
        if schema and not _uses_java(connection_config) and str(connection_config.get('driver') or 'sqlite').lower() == 'sqlite' and str(schema).lower() != 'main':
            raise JdbcAdapterError('SQLite JDBC Metadata supports the main schema', 'InvalidInputException')
        return metadata({**connection_config, 'schema': schema} if schema else connection_config)
    zone = _server_zone(config)
    if _as_bool(config.get('batchUpdate')) and isinstance(config.get('records'), dict):
        config = {**config, 'records': [config['records']]}  # parsed XML holds a single record as an object
    config = _zoned_parameters(connection_config, _expanded_lists(config), zone)
    if isinstance(connection,JdbcConnection):
        with connection._mina_lock:result = _execute(connection_config,config,connection,manage_transaction)
    else:
        result = _execute(connection_config,config,connection,manage_transaction)
    return _shaped(result, config, zone)


def _execute(connection_config: dict, config: dict, connection=None, manage_transaction: bool = True) -> dict:
    _validate_operation(config)
    if connection is None and _as_bool(config.get('overrideTransactionBehavior')):
        raise JdbcAdapterError('Override transaction behavior requires a JDBC Transaction loop','JDBCTransactionException')
    if _uses_java(connection_config):
        if isinstance(connection, JavaJdbcTransaction): return connection.execute(config)
        if connection is not None or not manage_transaction: raise JdbcAdapterError("Invalid Java JDBC transaction session", "JDBCTransactionException")
        if _seconds(connection_config.get('maximumPoolSize')) or connection_config.get('transactionIsolation'):
            return _java_session_execute(connection_config, config)
        return _java_execute(connection_config, config)
    operation = str(config.get("operation") or "query")
    if operation not in ('query','insert','update','delete','direct','dynamic','call','truncate'):
        raise JdbcAdapterError('Unsupported database operation '+operation, 'InvalidInputException')
    sql = _statement_text(config)
    if operation == "truncate" and re.match(r"truncate\b", sql, re.IGNORECASE) and str(connection_config.get("driver") or "sqlite").lower() == "sqlite":
        identifier = r'(?:[A-Za-z_][\w$]*|"(?:[^"]|"")+"|`(?:[^`]|``)+`|\[[^\]]+\])'
        match = re.fullmatch(rf'truncate\s+(?:table\s+)?({identifier}(?:\s*\.\s*{identifier})?)\s*;?', sql, re.IGNORECASE)
        if not match:
            raise JdbcAdapterError('SQLite truncate requires one table identifier, optionally qualified with a schema', 'InvalidInputException')
        sql = "DELETE FROM " + match[1]
    owns_connection = connection is None
    pool = _pool_for(connection_config) if owns_connection else None
    if owns_connection:
        connection = _borrow(pool, connection_config)[0] if pool else connect(connection_config)
    driver = str(connection_config.get("driver") or "sqlite").lower()
    cursor = None
    previous_timeout = None
    sqlite_timeout = None
    sqlite_deadline = None
    sqlite_expired = False
    native_timeout = None
    mysql_timed = False
    try:
        cursor = connection.cursor()
        timeout = int(config.get("timeout") or 0)
        if timeout < 0: raise JdbcAdapterError('SQL timeout cannot be negative', 'InvalidInputException')
        if driver == "sqlite" and timeout > 0:
            if not owns_connection: sqlite_timeout = connection.execute('PRAGMA busy_timeout').fetchone()[0]
            connection.execute(f"PRAGMA busy_timeout={timeout * 1000}")
            sqlite_deadline = time.monotonic() + timeout

            def check_sqlite_deadline():
                nonlocal sqlite_expired
                sqlite_expired = time.monotonic() >= sqlite_deadline
                return int(sqlite_expired)

            connection.set_progress_handler(check_sqlite_deadline, 1000)
        if timeout>0 and driver=='oracle':
            native_timeout=('call_timeout',connection.call_timeout)
            connection.call_timeout=timeout*1000
        if timeout>0 and driver in ('sqlserver','mssql'):
            native_timeout=('timeout',connection.timeout)
            connection.timeout=timeout
        if timeout>0 and driver in ('mysql','mariadb') and hasattr(connection,'_read_timeout'):
            # PyMySQL has no statement timeout; it re-applies _read_timeout to the
            # socket before every server reply, so the activity Timeout bounds the
            # wait for this statement (the connection is closed when it expires).
            native_timeout=('_read_timeout',connection._read_timeout)
            connection._read_timeout=timeout
            mysql_timed=True
        if driver in _POSTGRES and timeout > 0:
            if not manage_transaction:
                cursor.execute("SHOW statement_timeout")
                previous_timeout = cursor.fetchone()[0]
            cursor.execute("SELECT set_config('statement_timeout', %s, true)", (str(timeout * 1000),))
        if driver in _POSTGRES and manage_transaction and config.get('ServerTimeZone'):
            # PostgreSQL converts timestamptz to and from columns without a zone itself.
            cursor.execute("SELECT set_config('TimeZone', %s, true)", (str(config['ServerTimeZone']).strip(),))
        if operation == "call":
            procedure = _qualified_procedure(config, driver)
            if not procedure:
                raise JdbcAdapterError("A stored procedure or function is required", "InvalidInputException")
            _procedure_name(procedure)
            if driver not in _POSTGRES and not hasattr(cursor, "callproc"):
                raise JdbcAdapterError("The selected database adapter does not support stored procedures", "JDBCSQLException")
            parameters,call_definitions = _call_parameters(config,driver)
            if driver == 'oracle': parameters = _oracle_times(parameters, _parameter_types(config))
            if isinstance(parameters, dict):
                ordered_names = [name for name in _parameter_types(config) if name in parameters]
                declared_names = set(ordered_names)
                ordered_names.extend(name for name in parameters if name not in declared_names)
                parameters = [parameters[name] for name in ordered_names]
            parameters = _json_text(parameters, driver)
            if driver in _POSTGRES:
                result = _postgres_call(cursor, procedure, list(parameters or []), config.get("schema"), [item['direction'] for item in call_definitions])
                if manage_transaction and not _as_bool(config.get("overrideTransactionBehavior")):
                    connection.commit()
                if isinstance(result, list):  # a function's rows
                    return {"resultSets": [result], "outParameters": dict(result[0]) if len(result) == 1 else {}, "UnresolvedResultSets": []}
                return {"resultSets": [[result]] if result else [], "outParameters": result, "UnresolvedResultSets": []}
            if driver=='oracle' and any(item['direction']!='IN' for item in call_definitions):
                import oracledb
                types={'integer':int,'long':int,'number':float,'double':float,'decimal':getattr(oracledb,'DB_TYPE_NUMBER',float),'boolean':bool,'binary':bytes,'date':getattr(oracledb,'DB_TYPE_DATE',str),'timestamp':getattr(oracledb,'DB_TYPE_TIMESTAMP',str)}
                for index,item in enumerate(call_definitions):
                    if item['direction']!='IN':
                        variable=cursor.var(types.get(item.get('type','string'),str))
                        if item['direction']=='INOUT':variable.setvalue(0,parameters[index])
                        parameters[index]=variable
            result = _mysql_call(cursor, procedure, list(parameters or [])) if driver in ('mysql', 'mariadb') and '.' in procedure else cursor.callproc(procedure, list(parameters or []))
            result_sets = []
            while True:
                if cursor.description:
                    names = _result_column_names(cursor.description)
                    result_sets.append([dict(zip(names, row)) for row in cursor.fetchall()])
                if not getattr(cursor, "nextset", lambda: False)():
                    break
            if driver in ('mysql','mariadb') and any(item['direction']!='IN' for item in call_definitions):
                # PyMySQL returns original IN arguments; OUT values live in server variables.
                variables=[f'@_mina_{index}' if '.' in procedure else '@`'+f'_{procedure}_{index}'.replace('`','``')+'`' for index,item in enumerate(call_definitions) if item['direction']!='IN']
                cursor.execute('SELECT '+','.join(variables))
                row=cursor.fetchone()
                result={item['name']:value for item,value in zip([item for item in call_definitions if item['direction']!='IN'],row or [])}
            elif driver=='oracle' and call_definitions:
                result={item['name']:value.getvalue() if hasattr(value,'getvalue') else value for item,value in zip(call_definitions,result) if item['direction']!='IN'}
            if manage_transaction and not _as_bool(config.get("overrideTransactionBehavior")):
                connection.commit()
            return {"resultSets": result_sets, "outParameters": result, "UnresolvedResultSets": []}
        if not sql:
            raise JdbcAdapterError("An SQL statement is required", "InvalidInputException")
        maximum, subset, offset = _query_window(config)
        declared = _parameter_types(config)
        positions_by_sql = {}

        def bind(statement, values, legacy_batch=False):
            values = _json_text(_empty_as_null(values, config), driver)
            if driver == 'oracle' and declared: values = _oracle_times(values, declared, statement)
            if isinstance(values, dict) and (declared or (driver == 'sqlite' and legacy_batch)):
                if statement not in positions_by_sql:
                    positions_by_sql[statement] = _position_markers(statement)
                positions, numbered = positions_by_sql[statement]
                values = _ordered_positional_record(values, declared, 0 if numbered else positions)
                if driver == 'sqlite' and positions and (legacy_batch or not numbered):
                    values = list(values.values())
            return _normalize_sql(statement, values, driver)

        batch = _write_batch(config, operation, driver)
        fallback = _insert_fallback(config, operation)
        if batch == []:
            return {"noOfUpdates": 0, "rowCount": 0, "lastInsertId": None}
        if fallback:
            rows = batch if batch is not None else [_parameters(config, driver)]
            statements = [(bind(sql, row), bind(fallback, row)) for row in rows]
            count = 0
            for (statement, bindings), (insert, insert_bindings) in statements:
                if driver == 'oracle': _oracle_input_sizes(cursor, [bindings])
                cursor.execute(statement, bindings)
                if cursor.rowcount == 0:
                    if driver == 'oracle': _oracle_input_sizes(cursor, [insert_bindings])
                    cursor.execute(insert, insert_bindings)
                count = -2 if count < 0 or cursor.rowcount < 0 else count + cursor.rowcount
            if manage_transaction:
                connection.commit()
            return {"noOfUpdates": count, "rowCount": count, "lastInsertId": getattr(cursor, "lastrowid", None)}
        if batch is not None:
            bound = [bind(sql, row, legacy_batch=True) for row in batch]
            statement = bound[0][0]
            if any(item[0] != statement for item in bound):
                raise JdbcAdapterError("Batch records must use the same SQL parameter style", "InvalidInputException")
            if driver == 'oracle': _oracle_input_sizes(cursor, [bindings for _, bindings in bound])
            cursor.executemany(statement, [bindings for _, bindings in bound])
        else:
            sql, parameters = bind(sql, _parameters(config, driver))
            if driver == 'oracle' and parameters: _oracle_input_sizes(cursor, [parameters])
            if (driver in _POSTGRES or driver in _FORMAT_DRIVERS) and not parameters:
                cursor.execute(sql)
            else:
                cursor.execute(sql, parameters or ())
        if cursor.description:
            names = _result_column_names(cursor.description)
            types = connection.adapters.types if driver in _POSTGRES else None
            columns = [{"name": item[0], "dataType": getattr(types.get(item[1]), "name", str(item[1] or "unknown"))
                        if types is not None else str(item[1] or "unknown")} for item in cursor.description]
            remaining = min(offset, maximum) if maximum else offset
            while remaining:
                skipped = cursor.fetchmany(min(remaining, 1024))
                if not skipped:
                    break
                remaining -= len(skipped)
            available = max(0, maximum - offset) if maximum else None
            limit = min(subset, available) if subset and available is not None else subset or available
            lookahead = bool(subset and limit and (available is None or limit < available))
            rows = cursor.fetchall() if limit is None else cursor.fetchmany(limit + lookahead) if limit else []
            has_next = lookahead and len(rows) > limit
            if has_next:
                rows = rows[:limit]
            output = [dict(zip(names, row)) for row in rows]
            cursor.close()
            cursor = None
            if manage_transaction:
                connection.commit()
            result = {"resultSet": {"Record": output}, "rows": output, "rowCount": len(output), "lastSubset": not has_next,
                      "nextRowOffset": offset + len(output) if has_next else None, "columns": columns}
            if operation in ('insert', 'update', 'delete'):  # RETURNING or OUTPUT
                result["noOfUpdates"] = len(output)
                result["lastInsertId"] = next(iter(output[0].values())) if len(output) == 1 and len(names) == 1 else None
            return result
        if manage_transaction: connection.commit()
        count = int(cursor.rowcount or 0)
        return {"noOfUpdates": count, "rowCount": count, "lastInsertId": getattr(cursor, "lastrowid", None)}
    except Exception as exc:
        previous_timeout = None
        if sqlite_deadline is not None:
            connection.set_progress_handler(None, 0)
            sqlite_deadline = None
        if manage_transaction:
            try: connection.rollback()
            except Exception: pass
        if isinstance(exc, JdbcAdapterError):
            raise
        if sqlite_expired:
            raise JdbcAdapterError('SQLite statement exceeded the configured timeout', 'ActivityTimedOutException') from exc
        if mysql_timed and (isinstance(exc, TimeoutError) or isinstance(exc.__context__, TimeoutError)
                            or isinstance(exc.__cause__, TimeoutError)):
            raise JdbcAdapterError(f'{driver} statement exceeded the configured timeout of {timeout} s', 'ActivityTimedOutException') from exc
        if _seconds(config.get('timeout')) and _timed_out(exc):
            raise JdbcAdapterError(f"{driver} statement exceeded the configured timeout of {config['timeout']} s", 'ActivityTimedOutException') from exc
        raise JdbcAdapterError(str(exc), "JDBCSQLException") from exc
    finally:
        try:
            if sqlite_deadline is not None:
                connection.set_progress_handler(None, 0)
            if cursor is not None:
                cursor.close()
            if sqlite_timeout is not None:
                connection.execute(f'PRAGMA busy_timeout={int(sqlite_timeout)}')
            if native_timeout is not None:setattr(connection,*native_timeout)
            if previous_timeout is not None:
                with connection.cursor() as restore:
                    restore.execute("SELECT set_config('statement_timeout', %s, true)", (previous_timeout,))
        finally:
            if pool:
                clean = sys.exc_info()[0] is None and session_reusable(operation, *_statements(config))
                if clean and driver in _POSTGRES:
                    clean = connection.info.transaction_status == 0  # idle, no open transaction
                pool.give_back(connection, clean)
            elif owns_connection:
                connection.close()


jdbc_adapter = type("JdbcAdapter", (), {
    "test": staticmethod(test_connection), "metadata": staticmethod(metadata),
    "execute": staticmethod(execute), "connect": staticmethod(connect)
})()
