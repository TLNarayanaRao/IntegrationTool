package com.mina.bridge;

import java.io.*;
import java.lang.reflect.*;
import java.nio.charset.StandardCharsets;
import java.nio.channels.FileChannel;
import java.nio.channels.FileLock;
import java.nio.channels.OverlappingFileLockException;
import java.nio.file.*;
import java.nio.file.attribute.BasicFileAttributes;
import java.sql.*;
import java.time.temporal.TemporalAccessor;
import java.util.*;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicLong;
import javax.naming.Context;
import javax.naming.InitialContext;

/** Vendor-neutral process bridge for licensed SAP JCo, JMS providers, and JDBC drivers. */
public final class MinaJavaBridge {
    private MinaJavaBridge() {}
    private static FileChannel listenerLockChannel;
    private static FileLock listenerLock;
    /** Dedicated JSON-lines protocol stream on the process stdout. SAP text can
     * contain characters outside the Windows console code page, so it is UTF-8. */
    private static final PrintStream PROTOCOL = new PrintStream(new FileOutputStream(FileDescriptor.out), true, StandardCharsets.UTF_8);

    public static void main(String[] args) {
        Map<String, Object> output = new LinkedHashMap<>();
        try {
            // Vendor libraries (JCo, JMS providers, JDBC drivers) may log with
            // System.out. Route that to stderr so it cannot corrupt the
            // JSON-lines protocol that the Python side reads from stdout.
            System.setOut(new PrintStream(new FileOutputStream(FileDescriptor.err), true, StandardCharsets.UTF_8));
            if (args.length != 1) throw new IllegalArgumentException("A bridge properties file is required");
            Properties p = new Properties();
            try (Reader reader = new InputStreamReader(new FileInputStream(args[0]), StandardCharsets.UTF_8)) { p.load(reader); }
            String command = required(p, "command");
            if (command.startsWith("sap.")) output = sap(command.substring(4), p);
            else if (command.startsWith("jms.")) output = jms(command.substring(4), p);
            else if (command.startsWith("jdbc.")) output = jdbc(command.substring(5), p);
            else throw new IllegalArgumentException("Unsupported bridge command: " + command);
            output.putIfAbsent("ok", true);
        } catch (Throwable error) {
            output.clear(); putError(output, error);
        }
        PROTOCOL.println(json(output));
    }

    /** SAP JCo is loaded reflectively because sapjco3.jar is a user-supplied, licensed driver. */
    private static Map<String, Object> sap(String operation, Properties p) throws Exception {
        Class<?> environment = Class.forName("com.sap.conn.jco.ext.Environment");
        Class<?> providerType = Class.forName("com.sap.conn.jco.ext.DestinationDataProvider");
        String destinationName = p.getProperty("destinationName", "mina-sap");
        Properties destination = new Properties();
        for (String key : p.stringPropertyNames()) if (key.startsWith("jco.client.") || key.startsWith("jco.destination.")) destination.setProperty(key, p.getProperty(key));
        Object provider = Proxy.newProxyInstance(providerType.getClassLoader(), new Class<?>[]{providerType}, (proxy, method, args) -> {
            if (method.getName().equals("getDestinationProperties")) return destination;
            if (method.getName().equals("supportsEvents")) return false;
            if (method.getName().equals("setDestinationData")) return null;
            throw new UnsupportedOperationException(method.getName());
        });
        Method isRegistered = environment.getMethod("isDestinationDataProviderRegistered");
        Method register = environment.getMethod("registerDestinationDataProvider", providerType);
        if (!(Boolean) isRegistered.invoke(null)) register.invoke(null, provider);

        // An inbound IDoc listener is an RFC server. It uses only
        // jco.server.* properties and must not initialize a client
        // destination, otherwise JCo rejects the empty client Properties.
        if (operation.equals("listen")) return listen(destinationName, p);

        Class<?> manager = Class.forName("com.sap.conn.jco.JCoDestinationManager");
        Object destinationObject = manager.getMethod("getDestination", String.class).invoke(null, destinationName);
        try {
            if (operation.equals("test")) {
                destinationObject.getClass().getMethod("ping").invoke(destinationObject);
                Object function = function(destinationObject, "STFC_CONNECTION");
                setValue(function, "REQUTEXT", p.getProperty("requestText", "MINA connection test"));
                invoke(function, "execute", destinationObject);
                Class<?> jcoType = Class.forName("com.sap.conn.jco.JCo");
                String jcoVersion = optionalStaticString(jcoType, "getVersion");
                if (jcoVersion.isBlank() && jcoType.getPackage() != null) jcoVersion = String.valueOf(jcoType.getPackage().getImplementationVersion());
                boolean jidocAvailable = false; String jidocVersion = "";
                try {
                    Class<?> jidocType = Class.forName("com.sap.conn.idoc.IDocFactory");
                    jidocAvailable = true;
                    if (jidocType.getPackage() != null) jidocVersion = String.valueOf(jidocType.getPackage().getImplementationVersion());
                } catch (ClassNotFoundException ignored) { }
                return map("message", "SAP JCo connection succeeded", "destination", destinationName, "jcoVersion", jcoVersion,
                        "jidocLibAvailable", jidocAvailable, "jidocLibVersion", jidocVersion,
                        "javaVersion", System.getProperty("java.version"), "architecture", System.getProperty("os.arch"));
            }
            if (operation.equals("call")) return executeSapFunction(destinationObject, p, false);
            if (operation.equals("idoc_validate")) return validateIdocXml(destinationObject, required(p, "idocXml"));
            if (operation.equals("worker")) return sapWorker(destinationObject);
            throw new IllegalArgumentException("Unsupported SAP JCo operation: " + operation);
        } finally { close(destinationObject); }
    }

    private static Object function(Object destination, String name) throws Exception {
        Object repository = invoke(destination, "getRepository");
        Object function = invoke(repository, "getFunction", name);
        if (function == null) throw new IllegalArgumentException("SAP function was not found: " + name);
        return function;
    }

    private static void setValue(Object function, String name, Object value) throws Exception {
        Object imports = invoke(function, "getImportParameterList");
        if (imports == null) throw new IllegalArgumentException("SAP function has no import parameter list");
        invoke(imports, "setValue", name, value);
    }

    /** Validate IDoc XML against the repository exposed by the optional,
     * separately licensed SAP Java IDoc Class Library (sapidoc3.jar). */
    private static Map<String, Object> validateIdocXml(Object destination, String xml) throws Exception {
        Class<?> jcoIdoc = Class.forName("com.sap.conn.idoc.jco.JCoIDoc");
        Method repositoryMethod = Arrays.stream(jcoIdoc.getMethods()).filter(method -> method.getName().equals("getIDocRepository") && method.getParameterCount() == 1 && method.getParameterTypes()[0].isInstance(destination)).findFirst().orElseThrow();
        Object repository = repositoryMethod.invoke(null, destination);
        Object factory = jcoIdoc.getMethod("getIDocFactory").invoke(null);
        Object processor = invoke(factory, "getIDocXMLProcessor");
        Object documents = invoke(processor, "parse", repository, xml);
        String version = optionalString(factory, "getVersion");
        return map("validated", true, "jidocLibVersion", version, "documentClass", documents.getClass().getName());
    }

    private static void jcoContext(Object destination, String action) throws Exception {
        Class<?> contextType = Class.forName("com.sap.conn.jco.JCoContext");
        Method method = Arrays.stream(contextType.getMethods())
                .filter(candidate -> candidate.getName().equals(action) && candidate.getParameterCount() == 1 && candidate.getParameterTypes()[0].isInstance(destination))
                .findFirst().orElseThrow(() -> new NoSuchMethodException("JCoContext." + action + "(JCoDestination)"));
        method.invoke(null, destination);
    }

    private static Map<String, Object> executeSapFunction(Object destination, Properties p, boolean existingContext) throws Exception {
        String functionName = required(p, "functionName");
        Object function = function(destination, functionName);
        for (String key : p.stringPropertyNames()) {
            if (key.startsWith("argument.")) setParameterPath(invoke(function, "getImportParameterList"), key.substring(9), p.getProperty(key));
            else if (key.startsWith("changing.")) setParameterPath(invoke(function, "getChangingParameterList"), key.substring(9), p.getProperty(key));
        }
        fillTables(function, p);
        if (functionName.equals("RFC_READ_TABLE")) fillReadTable(function, p);
        String protocol = p.getProperty("transactionProtocol", "sRFC").trim().toLowerCase(Locale.ROOT);
        boolean asynchronous = Set.of("trfc", "t-rfc", "qrfc", "q-rfc").contains(protocol);
        boolean autoCommit = bool(p, "autoCommit", false) && !asynchronous;
        // BAPI_TRANSACTION_COMMIT must run in the same SAP session as the BAPI.
        // Without a JCo context the pool can serve the commit from another
        // connection and the BAPI's update task is discarded.
        boolean localContext = !existingContext && !asynchronous && (bool(p, "transactional", false) || autoCommit);
        String tid = null;
        if (localContext) jcoContext(destination, "begin");
        try {
            if (asynchronous) {
                // A caller-supplied TID makes retries of the same message
                // idempotent in SAP: the system ignores a TID it already ran.
                String suppliedTid = p.getProperty("tid", "").trim();
                tid = suppliedTid.isEmpty() ? String.valueOf(invoke(destination, "createTID")) : suppliedTid;
                String queueName = p.getProperty("queueName", "").trim();
                if ((protocol.equals("qrfc") || protocol.equals("q-rfc")) && !queueName.isEmpty()) invoke(function, "execute", destination, tid, queueName);
                else invoke(function, "execute", destination, tid);
                invoke(destination, "confirmTID", tid);
            } else {
                invoke(function, "execute", destination);
            }
            Map<String, Object> result = functionResult(function);
            if (autoCommit) {
                if (bool(p, "failOnBapiReturnError", false) && bapiReturnFailed(result)) {
                    // Never commit a logical unit of work whose RETURN reports E or A.
                    invoke(function(destination, "BAPI_TRANSACTION_ROLLBACK"), "execute", destination);
                    result.put("committed", false); result.put("rolledBack", true);
                } else {
                    Object commit = function(destination, "BAPI_TRANSACTION_COMMIT");
                    setValue(commit, "WAIT", "X");
                    invoke(commit, "execute", destination);
                    result.put("committed", true);
                }
            }
            if (tid != null) { result.put("TID", tid); result.put("transactional", true); result.put("transactionProtocol", protocol); result.put("confirmed", true); }
            return result;
        } catch (Exception error) {
            if (localContext) try { invoke(function(destination, "BAPI_TRANSACTION_ROLLBACK"), "execute", destination); } catch (Throwable rollback) { error.addSuppressed(rollback); }
            if (tid != null) throw new SapTidException(tid, error);
            throw error;
        } finally {
            if (localContext) try { jcoContext(destination, "end"); } catch (Throwable error) { System.err.println("SAP JCo context cleanup failed: " + error); }
        }
    }

    /** True when a BAPI RETURN export structure or RETURN table holds an E or A message (BAPIRET2/BAPIRETURN). */
    static boolean bapiReturnFailed(Map<String, Object> result) {
        for (String section : List.of("exports", "tables", "changing")) {
            Object container = result.get(section);
            if (!(container instanceof Map<?, ?>)) continue;
            for (Map.Entry<?, ?> entry : ((Map<?, ?>) container).entrySet()) {
                if (!"RETURN".equalsIgnoreCase(String.valueOf(entry.getKey()))) continue;
                List<?> rows = entry.getValue() instanceof List<?> ? (List<?>) entry.getValue() : List.of(entry.getValue());
                for (Object row : rows) {
                    if (!(row instanceof Map<?, ?>)) continue;
                    for (Map.Entry<?, ?> field : ((Map<?, ?>) row).entrySet()) {
                        if ("TYPE".equalsIgnoreCase(String.valueOf(field.getKey()))) {
                            String type = String.valueOf(field.getValue()).trim().toUpperCase(Locale.ROOT);
                            if (type.equals("E") || type.equals("A")) return true;
                        }
                    }
                }
            }
        }
        return false;
    }

    /** Carries the tRFC/qRFC TID of a failed call so the caller can retry with it. */
    static final class SapTidException extends Exception {
        final String tid;
        SapTidException(String tid, Throwable cause) { super(rootMessage(cause), rootCause(cause)); this.tid = tid; }
    }

    private static Throwable rootCause(Throwable error) {
        Throwable cause = error;
        while (cause instanceof InvocationTargetException && cause.getCause() != null) cause = cause.getCause();
        return cause;
    }

    private static String rootMessage(Throwable error) {
        Throwable cause = rootCause(error);
        return String.valueOf(cause.getMessage() == null ? cause : cause.getMessage());
    }

    /** Error output; a failed tRFC/qRFC call reports the TID it used. */
    private static void putError(Map<String, Object> result, Throwable error) {
        Throwable cause = error instanceof SapTidException ? error.getCause() : rootCause(error);
        result.put("ok", false);
        result.put("message", rootMessage(error));
        result.put("errorType", (cause == null ? error : cause).getClass().getName());
        if (error instanceof SapTidException) { result.put("TID", ((SapTidException) error).tid); result.put("transactional", true); }
        putSapErrorDetails(result, cause == null ? error : cause);
    }

    /** JCo exception group/key so the caller can report a documented SAP fault type.
     * For an AbapException the key is the ABAP exception name (for example NOT_FOUND). */
    static void putSapErrorDetails(Map<String, Object> result, Throwable cause) {
        if (cause == null || !cause.getClass().getName().startsWith("com.sap.")) return;
        try {
            int group = ((Number) cause.getClass().getMethod("getGroup").invoke(cause)).intValue();
            result.put("sapErrorGroupNumber", group);
            String name = jcoGroupName(cause.getClass(), group);
            if (!name.isEmpty()) result.put("sapErrorGroup", name);
        } catch (ReflectiveOperationException | RuntimeException ignored) { }
        for (String[] item : new String[][]{{"sapErrorKey", "getKey"}, {"sapMessageClass", "getMessageClass"},
                {"sapMessageNumber", "getMessageNumber"}, {"sapMessageType", "getMessageType"}}) {
            try {
                Object value = cause.getClass().getMethod(item[1]).invoke(cause);
                if (value != null && !String.valueOf(value).isBlank()) result.put(item[0], String.valueOf(value).trim());
            } catch (ReflectiveOperationException | RuntimeException ignored) { }
        }
    }

    /** Name of the JCO_ERROR_* constant (declared on JCoException) with this group number. */
    static String jcoGroupName(Class<?> type, int group) {
        List<Class<?>> candidates = new ArrayList<>();
        for (Class<?> current = type; current != null; current = current.getSuperclass()) candidates.add(current);
        try { candidates.add(Class.forName("com.sap.conn.jco.JCoException", false, type.getClassLoader())); } catch (ClassNotFoundException ignored) { }
        for (Class<?> candidate : candidates) {
            for (java.lang.reflect.Field field : candidate.getFields()) {
                if (!field.getName().startsWith("JCO_ERROR_") || field.getType() != int.class || !Modifier.isStatic(field.getModifiers())) continue;
                try { if (field.getInt(null) == group) return field.getName(); } catch (IllegalAccessException ignored) { }
            }
        }
        return "";
    }

    /** Persistent client process. JCo's destination pool and optional stateful
     * context remain alive across calls instead of being recreated per RFC. */
    private static Map<String, Object> sapWorker(Object destination) throws Exception {
        PROTOCOL.println(json(map("event", "ready", "ok", true, "pid", ProcessHandle.current().pid()))); PROTOCOL.flush();
        boolean contextOpen = false;
        long used = System.nanoTime();
        try (BufferedReader commands = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8))) {
            String line;
            while ((line = commands.readLine()) != null) {
                String[] parts = line.split("\\t", 3);
                String action = parts.length > 0 ? parts[0] : "", requestId = parts.length > 1 ? parts[1] : "";
                Map<String, Object> result = new LinkedHashMap<>();
                try {
                    // SAP or a firewall may have ended the pooled connection meanwhile. Find out before
                    // the call: afterwards nobody knows whether SAP ran it. JCo replaces a connection that failed.
                    if (!contextOpen && (action.equals("call") || action.equals("begin")) && System.nanoTime() - used > 10_000_000_000L) {
                        try { invoke(destination, "ping"); } catch (Exception stale) { invoke(destination, "ping"); }
                    }
                    if (action.equals("begin")) { if (!contextOpen) { jcoContext(destination, "begin"); contextOpen = true; } result.put("contextOpen", true); }
                    else if (action.equals("end")) { if (contextOpen) { jcoContext(destination, "end"); contextOpen = false; } result.put("contextOpen", false); }
                    else if (action.equals("commit")) {
                        if (!contextOpen) throw new IllegalStateException("No SAP JCo context is open");
                        Object commit = function(destination, "BAPI_TRANSACTION_COMMIT");
                        setValue(commit, "WAIT", "X");
                        invoke(commit, "execute", destination);
                        jcoContext(destination, "end"); contextOpen = false;
                        result.put("committed", true); result.put("contextOpen", false);
                    }
                    else if (action.equals("rollback")) {
                        if (contextOpen) {
                            invoke(function(destination, "BAPI_TRANSACTION_ROLLBACK"), "execute", destination);
                            jcoContext(destination, "end"); contextOpen = false;
                        }
                        result.put("rolledBack", true); result.put("contextOpen", false);
                    }
                    else if (action.equals("call") && parts.length == 3) {
                        Properties call = new Properties();
                        String decoded = new String(Base64.getDecoder().decode(parts[2]), StandardCharsets.UTF_8);
                        call.load(new StringReader(decoded));
                        result.putAll(executeSapFunction(destination, call, contextOpen));
                    } else if (action.equals("ping")) { invoke(destination, "ping"); result.put("healthy", true); }
                    else if (action.equals("stop")) break;
                    else throw new IllegalArgumentException("Unsupported SAP worker action: " + action);
                    result.put("ok", true);
                } catch (Throwable error) {
                    result.clear(); putError(result, error);
                }
                used = System.nanoTime();
                result.put("requestId", requestId); PROTOCOL.println(json(result)); PROTOCOL.flush();
            }
        } finally {
            if (contextOpen) try { jcoContext(destination, "end"); } catch (Throwable ignored) { }
        }
        return map("stopped", true);
    }

    private static void setParameterPath(Object parameters, String path, Object value) throws Exception {
        if (parameters == null) throw new IllegalArgumentException("SAP function has no parameter list for " + path);
        String[] parts = path.split("\\.");
        Object current = parameters;
        for (int index = 0; index < parts.length - 1; index++) {
            current = invoke(current, "getStructure", parts[index]);
            if (current == null) throw new IllegalArgumentException("SAP structure parameter was not found: " + String.join(".", Arrays.copyOf(parts, index + 1)));
        }
        invoke(current, "setValue", parts[parts.length - 1], value);
    }

    private static Map<String, Object> functionResult(Object function) throws Exception {
        Map<String, Object> output = new LinkedHashMap<>();
        Object exports = invoke(function, "getExportParameterList");
        if (exports != null) output.put("exports", parameterValues(exports));
        Object changing = invoke(function, "getChangingParameterList");
        if (changing != null) output.put("changing", parameterValues(changing));
        Object tables = invoke(function, "getTableParameterList");
        if (tables != null) output.put("tables", tableValues(tables));
        return output;
    }

    private static Map<String, Object> listenerFunctionResult(Object function) throws Exception {
        Map<String, Object> output = functionResult(function);
        Object imports = invoke(function, "getImportParameterList");
        if (imports != null) output.put("imports", parameterValues(imports));
        return output;
    }

    /** Split one transactional IDoc package into one workflow event per IDoc.
     * The enclosing JCo callback is committed only after every child event
     * succeeds, preserving the atomic tRFC/qRFC transaction contract. */
    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> splitIdocPackage(Map<String, Object> payload) {
        Object rawTables = payload.get("tables");
        if (!(rawTables instanceof Map<?, ?>)) return List.of(payload);
        Map<String, Object> tables = (Map<String, Object>) rawTables;
        String controlName = null, dataName = null;
        List<Object> controls = null, records = null;
        for (Map.Entry<String, Object> entry : tables.entrySet()) {
            String normalized = entry.getKey().toUpperCase(Locale.ROOT).replaceAll("[^A-Z0-9]", "");
            if (normalized.contains("IDOCCONTROLREC") && entry.getValue() instanceof List<?>) {
                controlName = entry.getKey(); controls = (List<Object>) entry.getValue();
            }
            if (normalized.contains("IDOCDATAREC") && entry.getValue() instanceof List<?>) {
                dataName = entry.getKey(); records = (List<Object>) entry.getValue();
            }
        }
        if (controls == null || controls.isEmpty()) return List.of(payload);
        Map<String, Map<String, Object>> controlsByDocument = new LinkedHashMap<>();
        for (Object rawControl : controls) {
            if (!(rawControl instanceof Map<?, ?>)) throw new IllegalArgumentException("Invalid SAP IDoc control row");
            Map<String, Object> control = (Map<String, Object>) rawControl;
            String number = String.valueOf(control.getOrDefault("DOCNUM", "")).trim();
            if ((number.isEmpty() && controls.size() > 1) || controlsByDocument.putIfAbsent(number, control) != null) {
                throw new IllegalArgumentException("Missing or duplicate DOCNUM in SAP IDoc control rows");
            }
        }
        boolean singleDocument = controls.size() == 1;
        boolean hasDocumentNumber = !controlsByDocument.containsKey("");
        Map<String, List<Object>> recordsByDocument = new HashMap<>();
        for (Object rawRecord : records == null ? List.of() : records) {
            if (!(rawRecord instanceof Map<?, ?>)) throw new IllegalArgumentException("Invalid SAP IDoc segment row");
            Map<String, Object> record = (Map<String, Object>) rawRecord;
            String number = String.valueOf(record.getOrDefault("DOCNUM", "")).trim();
            if (!controlsByDocument.containsKey(number) && !(singleDocument && (!hasDocumentNumber || number.isEmpty()))) {
                throw new IllegalArgumentException("SAP IDoc segment has no matching control row");
            }
            if (!singleDocument) recordsByDocument.computeIfAbsent(number, key -> new ArrayList<>()).add(record);
        }
        if (singleDocument) return List.of(payload);
        List<Map<String, Object>> children = new ArrayList<>(controls.size());
        for (Map.Entry<String, Map<String, Object>> document : controlsByDocument.entrySet()) {
            Map<String, Object> childTables = new LinkedHashMap<>(tables);
            childTables.put(controlName, List.of(document.getValue()));
            if (dataName != null) childTables.put(dataName, recordsByDocument.getOrDefault(document.getKey(), List.of()));
            Map<String, Object> child = new LinkedHashMap<>(payload);
            child.put("tables", childTables);
            children.add(child);
        }
        return children;
    }

    /** Populate an RFC/BAPI listener response before returning to SAP. */
    private static void applyListenerResponse(Object function, Properties response) throws Exception {
        Object exports = invoke(function, "getExportParameterList");
        Object changing = invoke(function, "getChangingParameterList");
        Object tables = invoke(function, "getTableParameterList");
        for (String key : response.stringPropertyNames()) {
            if (key.startsWith("export.") && exports != null) {
                setParameterPath(exports, key.substring(7), response.getProperty(key));
                continue;
            }
            if (key.startsWith("changing.") && changing != null) {
                setParameterPath(changing, key.substring(9), response.getProperty(key));
                continue;
            }
            if (key.startsWith("cell.")) setCell(new Object[]{exports, changing, tables}, key.substring(5), response.getProperty(key));
        }
        fillTableRows(new Object[]{tables, exports, changing}, response, "table.");
    }

    /** Run a real JCo RFC server and emit one UTF-8 JSON event per inbound call. */
    private static Map<String, Object> listen(String serverName, Properties p) throws Exception {
        // Instances of one application may share a program ID on purpose; SAP then spreads the calls over them.
        if (!Boolean.parseBoolean(p.getProperty("sharedProgramId"))) acquireListenerLock(p.getProperty("jco.server.progid", "sap-listener"));
        PROTOCOL.println(json(map("event", "jco_log", "level", "INFO", "phase", "server_initialization", "message", "Initializing SAP JCo RFC server", "serverName", serverName, "programId", p.getProperty("jco.server.progid"), "gatewayHost", p.getProperty("jco.server.gwhost"), "gatewayService", p.getProperty("jco.server.gwserv"))));
        PROTOCOL.flush();
        Class<?> environment = Class.forName("com.sap.conn.jco.ext.Environment");
        Class<?> providerType = Class.forName("com.sap.conn.jco.ext.ServerDataProvider");
        Properties server = new Properties();
        for (String key : p.stringPropertyNames()) if (key.startsWith("jco.server.")) server.setProperty(key, p.getProperty(key));
        Object provider = Proxy.newProxyInstance(providerType.getClassLoader(), new Class<?>[]{providerType}, (proxy, method, args) -> {
            if (method.getName().equals("getServerProperties")) return server;
            if (method.getName().equals("supportsEvents")) return false;
            if (method.getName().equals("setServerData")) return null;
            throw new UnsupportedOperationException(method.getName());
        });
        Method isRegistered = environment.getMethod("isServerDataProviderRegistered");
        Method register = environment.getMethod("registerServerDataProvider", providerType);
        if (!(Boolean) isRegistered.invoke(null)) register.invoke(null, provider);
        PROTOCOL.println(json(map("event", "jco_log", "level", "INFO", "phase", "server_provider", "message", "SAP JCo server data provider registered")));
        PROTOCOL.flush();

        Class<?> factory = Class.forName("com.sap.conn.jco.server.JCoServerFactory");
        Object jcoServer = factory.getMethod("getServer", String.class).invoke(null, serverName);
        Class<?> serverType = Class.forName("com.sap.conn.jco.server.JCoServer");
        String repositoryName = p.getProperty("jco.server.repository_destination", "").trim();
        if (!repositoryName.isEmpty()) {
            Class<?> manager = Class.forName("com.sap.conn.jco.JCoDestinationManager");
            Object repositoryDestination = manager.getMethod("getDestination", String.class).invoke(null, repositoryName);
            Class<?> destinationType = Class.forName("com.sap.conn.jco.JCoDestination");
            serverType.getMethod("setRepository", destinationType).invoke(jcoServer, repositoryDestination);
            PROTOCOL.println(json(map("event", "jco_log", "level", "INFO", "phase", "repository", "message", "SAP JCo repository destination bound", "repositoryDestination", repositoryName)));
            PROTOCOL.flush();
            // IDoc RFC callbacks need the client destination to resolve the
            // function metadata and repository. Binding the destination alone
            // is lazy in JCo and can leave the server looking healthy while
            // the first SAP request fails with CPIC-CALL/ThSAPOCMINIT. Verify
            // the client channel before registering the listener as ready.
            invoke(repositoryDestination, "ping");
            PROTOCOL.println(json(map("event", "jco_log", "level", "INFO", "phase", "repository_connection", "message", "SAP JCo repository connection verified", "repositoryDestination", repositoryName)));
            PROTOCOL.flush();
        }
        boolean tidEnabled = !"disabled".equalsIgnoreCase(p.getProperty("jco.server.tid_management", "active"));
        if (tidEnabled) {
            Class<?> tidHandlerType = Class.forName("com.sap.conn.jco.server.JCoServerTIDHandler");
            Object tidHandler = tidHandler(p.getProperty("jco.server.tid_store"));
            serverType.getMethod("setTIDHandler", tidHandlerType).invoke(jcoServer, tidHandler);
            PROTOCOL.println(json(map("event", "jco_log", "level", "INFO", "phase", "tid_handler", "message", "SAP JCo TID handler installed", "tidStore", p.getProperty("jco.server.tid_store"), "mode", "active")));
        } else {
            PROTOCOL.println(json(map("event", "jco_log", "level", "INFO", "phase", "tid_handler", "message", "SAP JCo TID handler disabled by configuration", "mode", "disabled")));
        }
        PROTOCOL.flush();
        // Do not serialize/write a complete (often multi-megabyte) IDoc while
        // SAP's CPIC callback is still on the stack. A blocked stdout pipe or
        // JSON serialization pause can make SAP reset the connection after a
        // few large IDocs. Queue the extracted event and emit it from a
        // dedicated writer so callbacks return as quickly as possible.
        int connectionCount = Math.max(1, integer(p, "jco.server.connection_count", 8));
        int maxPendingEvents = Math.max(connectionCount, integer(p, "jco.server.max_pending_events", connectionCount * 2));
        BlockingQueue<Map<String, Object>> idocEvents = new LinkedBlockingQueue<>(maxPendingEvents);
        Map<String, CompletableFuture<Boolean>> pendingDeliveries = new ConcurrentHashMap<>();
        Map<String, Properties> pendingResponses = new ConcurrentHashMap<>();
        AtomicLong idocPackages = new AtomicLong();
        AtomicBoolean commandChannelClosed = new AtomicBoolean();
        long ackTimeoutNanos = TimeUnit.MILLISECONDS.toNanos(Math.max(1L, (long) (number(p, "jco.server.ack_timeout_seconds", 300) * 1000)));
        Thread commandReader = new Thread(() -> {
            try (BufferedReader commands = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8))) {
                String line;
                while ((line = commands.readLine()) != null) {
                    String[] parts = line.split("\\t", 4);
                    if (parts.length < 2) continue;
                    String action = parts[0].trim(), deliveryId = parts[1].trim();
                    if ("set".equalsIgnoreCase(action) && parts.length == 4) {
                        Properties response = pendingResponses.get(deliveryId);
                        if (response != null) response.setProperty(parts[2], new String(Base64.getDecoder().decode(parts[3]), StandardCharsets.UTF_8));
                        continue;
                    }
                    CompletableFuture<Boolean> decision = pendingDeliveries.get(deliveryId);
                    if (decision != null) decision.complete("commit".equalsIgnoreCase(action));
                }
            } catch (IOException error) {
                System.err.println("SAP JCo acknowledgement channel stopped: " + error);
            } finally {
                commandChannelClosed.set(true);
                pendingDeliveries.values().forEach(decision -> decision.complete(false));
            }
        }, "sap-idoc-ack-reader");
        commandReader.setDaemon(true);
        commandReader.start();
        Thread idocWriter = new Thread(() -> {
            try {
                while (!Thread.currentThread().isInterrupted()) {
                    Map<String, Object> event = idocEvents.take();
                    if (pendingDeliveries.containsKey(event.get("deliveryId"))) PROTOCOL.println(json(event));
                }
            } catch (InterruptedException ignored) {
                Thread.currentThread().interrupt();
            }
        }, "sap-idoc-event-writer");
        idocWriter.setDaemon(true);
        idocWriter.start();
        Class<?> handlerType = Class.forName("com.sap.conn.jco.server.JCoServerFunctionHandler");
        Object handler = Proxy.newProxyInstance(handlerType.getClassLoader(), new Class<?>[]{handlerType}, (proxy, method, args) -> {
            if (!method.getName().equals("handleRequest")) return null;
            Object function = args != null && args.length > 1 ? args[1] : null;
            if (function != null) {
                String transactionId = "";
                try {
                    String functionName = String.valueOf(invoke(function, "getName"));
                    Object serverContext = args != null && args.length > 0 ? args[0] : null;
                    transactionId = optionalString(serverContext, "getTID");
                    String connectionId = optionalString(serverContext, "getConnectionID");
                    Map<String, Object> requestPayload = listenerFunctionResult(function);
                    boolean idoc = functionName.toUpperCase(Locale.ROOT).startsWith("IDOC_INBOUND");
                    List<Map<String, Object>> requests = idoc ? splitIdocPackage(requestPayload) : List.of(requestPayload);
                    // Keep this diagnostic separate from the payload event so
                    // operations teams can distinguish SAP routing/network
                    // failures from extraction or workflow failures without
                    // logging business data.
                    if (!idoc || idocPackages.getAndIncrement() % 1000 == 0) {
                        PROTOCOL.println(json(map("event", "jco_log", "level", "INFO", "phase", "request_received", "message", "SAP JCo request callback received", "functionName", functionName, "TID", transactionId, "CPIC_ID", connectionId, "packageSize", requests.size())));
                    }
                    List<String> deliveryIds = new ArrayList<>();
                    List<CompletableFuture<Boolean>> decisions = new ArrayList<>();
                    List<Properties> responses = new ArrayList<>();
                    try {
                        long deadline = System.nanoTime() + ackTimeoutNanos;
                        for (Map<String, Object> request : requests) {
                            String deliveryId = UUID.randomUUID().toString();
                            CompletableFuture<Boolean> decision = new CompletableFuture<>();
                            Properties response = new Properties();
                            deliveryIds.add(deliveryId); decisions.add(decision); responses.add(response);
                            pendingDeliveries.put(deliveryId, decision);
                            pendingResponses.put(deliveryId, response);
                            if (commandChannelClosed.get()) throw new IOException("SAP acknowledgement channel closed");
                            if (!idocEvents.offer(map("event", "sap_request", "deliveryId", deliveryId, "functionName", functionName, "TID", transactionId, "CPIC_ID", connectionId, "packageSize", requests.size(), "payload", request),
                                    deadline - System.nanoTime(), TimeUnit.NANOSECONDS)) {
                                throw new IllegalStateException("Timed out queueing a SAP request or IDoc package");
                            }
                        }
                        for (CompletableFuture<Boolean> decision : decisions) {
                            long remaining = deadline - System.nanoTime();
                            if (remaining <= 0 || !Boolean.TRUE.equals(decision.get(remaining, TimeUnit.NANOSECONDS))) {
                                throw new IllegalStateException("MINA rolled back the SAP request or IDoc package");
                            }
                        }
                        if (responses.size() == 1 && !responses.get(0).isEmpty()) applyListenerResponse(function, responses.get(0));
                    } finally {
                        for (String deliveryId : deliveryIds) {
                            pendingDeliveries.remove(deliveryId);
                            pendingResponses.remove(deliveryId);
                        }
                    }
                } catch (Throwable error) {
                    Throwable cause = error;
                    while (cause instanceof InvocationTargetException && ((InvocationTargetException) cause).getCause() != null) cause = ((InvocationTargetException) cause).getCause();
                    PROTOCOL.println(json(map("event", "jco_log", "level", "ERROR", "phase", "request_callback", "message", "SAP JCo request callback failed", "TID", transactionId, "errorType", cause.getClass().getName(), "error", String.valueOf(cause.getMessage() == null ? cause : cause.getMessage()))));
                    PROTOCOL.flush();
                    throw new RuntimeException(cause);
                }
            }
            return null;
        });
        String functionName = p.getProperty("listenerFunction", "IDOC_INBOUND_ASYNCHRONOUS");
        // JCo 3 uses a DefaultServerHandlerFactory; JCoServer does not have
        // a setCallHandler(function, handler) method.
        Class<?> factoryType = Class.forName("com.sap.conn.jco.server.DefaultServerHandlerFactory$FunctionHandlerFactory");
        Object handlerFactory = factoryType.getConstructor().newInstance();
        Method registerHandler = Arrays.stream(factoryType.getMethods())
                .filter(method -> method.getName().equals("registerHandler") && method.getParameterCount() == 2
                        && method.getParameterTypes()[0].isAssignableFrom(String.class)
                        && method.getParameterTypes()[1].isAssignableFrom(handler.getClass()))
                .findFirst().orElseGet(() -> Arrays.stream(factoryType.getDeclaredMethods())
                        .filter(method -> method.getName().equals("registerHandler") && method.getParameterCount() == 2)
                        .findFirst().orElse(null));
        if (registerHandler == null) throw new NoSuchMethodException("JCo FunctionHandlerFactory.registerHandler");
        registerHandler.setAccessible(true);
        registerHandler.invoke(handlerFactory, functionName, handler);
        PROTOCOL.println(json(map("event", "jco_log", "level", "INFO", "phase", "function_handler", "message", "SAP JCo function handler registered", "functionName", functionName)));
        PROTOCOL.flush();
        Method setFactory = Arrays.stream(serverType.getMethods())
                .filter(method -> method.getName().equals("setCallHandlerFactory") && method.getParameterCount() == 1 && method.getParameterTypes()[0].isAssignableFrom(factoryType))
                .findFirst().orElseThrow(() -> new NoSuchMethodException("JCoServer.setCallHandlerFactory"));
        setFactory.invoke(jcoServer, handlerFactory);
        watchSapGateway(jcoServer, serverType);
        serverType.getMethod("start").invoke(jcoServer);
        PROTOCOL.println(json(map("event", "jco_log", "level", "INFO", "phase", "server_started", "message", "SAP JCo RFC server started", "programId", server.getProperty("jco.server.progid"), "gatewayHost", server.getProperty("jco.server.gwhost"), "gatewayService", server.getProperty("jco.server.gwserv"), "connectionCount", server.getProperty("jco.server.connection_count"))));
        PROTOCOL.flush();
        PROTOCOL.println(json(map("event", "listening", "serverName", serverName, "programId", server.getProperty("jco.server.progid"), "gatewayHost", server.getProperty("jco.server.gwhost"), "gatewayService", server.getProperty("jco.server.gwserv"), "repositoryDestination", repositoryName, "javaVersion", System.getProperty("java.version"), "javaVendor", System.getProperty("java.vendor"), "jcoServerClass", jcoServer.getClass().getName())));
        PROTOCOL.flush();
        synchronized (MinaJavaBridge.class) { MinaJavaBridge.class.wait(); }
        return map("message", "SAP JCo listener stopped");
    }

    /** Report when JCo loses the gateway and when it is registered again; JCo reconnects by itself. */
    private static void watchSapGateway(Object jcoServer, Class<?> serverType) {
        AtomicLong reported = new AtomicLong();
        for (Method method : serverType.getMethods()) {
            if (!Set.of("addServerErrorListener", "addServerExceptionListener", "addServerStateChangedListener").contains(method.getName()) || method.getParameterCount() != 1) continue;
            Class<?> type = method.getParameterTypes()[0];
            Object listener = Proxy.newProxyInstance(type.getClassLoader(), new Class<?>[]{type}, (proxy, called, args) -> {
                if (called.getName().equals("hashCode")) return System.identityHashCode(proxy);
                if (called.getName().equals("equals")) return proxy == args[0];
                if (called.getName().equals("toString")) return "MINA SAP gateway watch";
                if (called.getName().equals("serverStateChangeOccurred")) {
                    String state = String.valueOf(args[2]).toUpperCase(Locale.ROOT);
                    if (state.equals("STOPPED")) connectionLost("the SAP JCo server stopped");
                    reported.set(0);
                    PROTOCOL.println(json(map("event", "jco_log", "level", state.equals("DEAD") ? "WARNING" : "INFO", "phase", "gateway_state", "state", state,
                            "message", "SAP JCo server state changed from " + args[1] + " to " + state)));
                } else {
                    // JCo repeats this for every attempt; one line in five minutes is enough.
                    long now = System.nanoTime(), last = reported.get();
                    if (last != 0 && now - last < 300_000_000_000L || !reported.compareAndSet(last, now)) return null;
                    Object error = args[args.length - 1];
                    PROTOCOL.println(json(map("event", "jco_log", "level", "WARNING", "phase", "gateway_error", "message", "SAP JCo server reported an error",
                            "errorType", error == null ? "" : error.getClass().getName(), "error", optionalString(error, "getMessage"))));
                }
                PROTOCOL.flush();
                return null;
            });
            try { method.invoke(jcoServer, listener); }
            catch (ReflectiveOperationException | RuntimeException unsupported) { System.err.println("SAP JCo server events are not available: " + unsupported); }
        }
    }

    /**
     * A SAP registered-server program ID must have one active owner on a
     * machine. Without a process-level guard, running the browser backend and
     * the installed Studio together can register the same TP; SAP then routes
     * IDocs to either process and the operator may watch the wrong one.
     */
    private static void acquireListenerLock(String programId) throws IOException {
        String safe = programId.replaceAll("[^A-Za-z0-9_.-]", "_");
        Path path = Paths.get(System.getProperty("java.io.tmpdir"), "mina-sap-" + safe + ".lock");
        listenerLockChannel = FileChannel.open(path, StandardOpenOption.CREATE, StandardOpenOption.WRITE);
        try {
            listenerLock = listenerLockChannel.tryLock();
        } catch (OverlappingFileLockException error) {
            listenerLock = null;
        }
        if (listenerLock == null) {
            try { listenerLockChannel.close(); } catch (IOException ignored) { }
            listenerLockChannel = null;
            throw new IOException("SAP JCo program ID '" + programId + "' is already owned by another MINA listener on this machine");
        }
    }

    /** Durable tRFC TID state prevents duplicate IDoc delivery after retries. */
    private static Object tidHandler(String fileName) throws Exception {
        Class<?> type = Class.forName("com.sap.conn.jco.server.JCoServerTIDHandler");
        SapTidStore store = new SapTidStore(Path.of(fileName == null || fileName.isBlank() ? "sap-tids.properties" : fileName));
        return Proxy.newProxyInstance(type.getClassLoader(), new Class<?>[]{type}, (proxy, method, args) -> {
            String operation = method.getName();
            if (method.getDeclaringClass() == Object.class) {
                return switch (operation) {
                    case "hashCode" -> System.identityHashCode(proxy);
                    case "equals" -> proxy == args[0];
                    default -> "MINA SAP TID handler";
                };
            }
            String tid = null;
            for (Object argument : args == null ? new Object[0] : args) {
                if (argument instanceof String) { tid = (String) argument; break; }
            }
            if (tid == null || tid.isBlank()) return operation.equals("checkTID") ? Boolean.FALSE : null;
            try {
                switch (operation) {
                    case "checkTID": return store.check(tid);
                    case "commit": store.commit(tid); break;
                    case "rollback": store.rollback(tid); break;
                    case "confirmTID": store.confirm(tid); break;
                }
            } catch (IOException error) {
                throw new UncheckedIOException("SAP JCo TID store failed during " + operation, error);
            }
            return null;
        });
    }

    /** A committed TID has one marker until SAP confirms it. In-flight and rolled back TIDs need no disk state. */
    static final class SapTidStore {
        private final Path legacyFile;
        private final Path committedDirectory;
        private final Properties legacy = new Properties();
        private final Set<String> active = new HashSet<>();

        SapTidStore(Path file) throws IOException {
            legacyFile = file.toAbsolutePath();
            committedDirectory = Files.createDirectories(legacyFile.resolveSibling(legacyFile.getFileName() + ".committed"));
            try (InputStream input = Files.newInputStream(legacyFile)) { legacy.load(input); }
            catch (NoSuchFileException absent) { /* Fresh installation. */ }
        }

        private Path marker(String tid) {
            // Hex uses a single case so two TIDs cannot alias on Windows filesystems.
            return committedDirectory.resolve(HexFormat.of().formatHex(tid.getBytes(StandardCharsets.UTF_8)));
        }

        synchronized boolean check(String tid) throws IOException {
            String oldState = legacy.getProperty(tid);
            // Returning false tells SAP the TID was already executed. A TID that
            // is still in flight (SAP retried after a broken connection) may yet
            // roll back, so reject the retry and let SAP repeat it later (SM58).
            if (active.contains(tid)) throw new IllegalStateException("SAP tRFC TID " + tid + " is still being processed");
            if ("COMMITTED".equals(oldState) || "CONFIRMED".equals(oldState)) return false;
            try {
                Files.readAttributes(marker(tid), BasicFileAttributes.class);
                return false;
            } catch (NoSuchFileException absent) {
                // A missing marker is expected, a missing store is an I/O fault.
                Files.readAttributes(committedDirectory, BasicFileAttributes.class);
                return active.add(tid);
            }
        }

        synchronized void commit(String tid) throws IOException {
            try { Files.createFile(marker(tid)); }
            catch (FileAlreadyExistsException committed) { /* Commit can be retried. */ }
            if (System.getProperty("os.name", "").equals("Linux")) {
                // Persist the directory entry before acknowledging commit on Linux.
                try (FileChannel directory = FileChannel.open(committedDirectory, StandardOpenOption.READ)) {
                    directory.force(true);
                }
            }
            active.remove(tid);
        }

        synchronized void rollback(String tid) { active.remove(tid); }

        synchronized void confirm(String tid) throws IOException {
            if (legacy.containsKey(tid)) {
                Path temp = Files.createTempFile(legacyFile.getParent(), "sap-tids-", ".tmp");
                Properties remaining = new Properties();
                remaining.putAll(legacy);
                remaining.remove(tid);
                try {
                    try (OutputStream output = Files.newOutputStream(temp)) { remaining.store(output, "MINA SAP JCo tRFC transaction state"); }
                    try { Files.move(temp, legacyFile, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING); }
                    catch (AtomicMoveNotSupportedException unsupported) { Files.move(temp, legacyFile, StandardCopyOption.REPLACE_EXISTING); }
                    legacy.remove(tid);
                } finally {
                    Files.deleteIfExists(temp);
                }
            }
            Files.deleteIfExists(marker(tid));
            active.remove(tid);
        }
    }

    private static Map<String, Object> parameterValues(Object list) throws Exception {
        Map<String, Object> values = new LinkedHashMap<>();
        Object metadata = invoke(list, "getMetaData");
        int count = ((Number) invoke(metadata, "getFieldCount")).intValue();
        for (int index = 0; index < count; index++) {
            String name = String.valueOf(invoke(metadata, "getName", index));
            values.put(name, fieldValue(list, name));
        }
        return values;
    }

    private static Map<String, Object> tableValues(Object list) throws Exception {
        Map<String, Object> values = new LinkedHashMap<>();
        Object metadata = invoke(list, "getMetaData");
        int count = ((Number) invoke(metadata, "getFieldCount")).intValue();
        for (int index = 0; index < count; index++) {
            String name = String.valueOf(invoke(metadata, "getName", index));
            Object table = invoke(list, "getTable", name);
            values.put(name, tableRows(table));
        }
        return values;
    }

    private static List<Object> tableRows(Object table) throws Exception {
        int count = ((Number) invoke(table, "getNumRows")).intValue();
        List<Object> rows = new ArrayList<>(count);
        Object metadata = invoke(table, "getMetaData");
        int fields = ((Number) invoke(metadata, "getFieldCount")).intValue();
        String[] names = new String[fields];
        for (int field = 0; field < fields; field++) names[field] = String.valueOf(invoke(metadata, "getName", field));
        for (int row = 0; row < count; row++) {
            invoke(table, "setRow", row);
            Map<String, Object> item = new LinkedHashMap<>();
            for (String name : names) item.put(name, fieldValue(table, name));
            rows.add(item);
        }
        return rows;
    }

    private static void fillTables(Object function, Properties p) throws Exception {
        // In JCo, RFC table parameters (for example RFC_READ_TABLE's FIELDS
        // and OPTIONS) live in the function table-parameter list, not in the
        // scalar import record.
        Object[] lists = {invoke(function, "getTableParameterList"), invoke(function, "getImportParameterList"), invoke(function, "getChangingParameterList")};
        fillTableRows(lists, p, "tableArg.");
        for (String key : p.stringPropertyNames()) if (key.startsWith("cell.")) setCell(lists, key.substring(5), p.getProperty(key));
    }

    private static void fillReadTable(Object function, Properties p) throws Exception {
        fillTableRows(new Object[]{invoke(function, "getTableParameterList")}, p, "readTable.");
    }

    /** Write "prefix.TABLE.row.FIELD" values. Properties are unordered, so rows
     * are grouped first and the table is positioned on a row before writing it. */
    private static void fillTableRows(Object[] lists, Properties p, String prefix) throws Exception {
        Map<String, TreeMap<Integer, Map<String, String>>> values = new TreeMap<>();
        for (String key : p.stringPropertyNames()) {
            if (!key.startsWith(prefix)) continue;
            String[] parts = key.substring(prefix.length()).split("\\.", 3);
            if (parts.length != 3) continue;
            values.computeIfAbsent(parts[0], name -> new TreeMap<>())
                  .computeIfAbsent(Integer.parseInt(parts[1]), row -> new LinkedHashMap<>()).put(parts[2], p.getProperty(key));
        }
        for (Map.Entry<String, TreeMap<Integer, Map<String, String>>> entry : values.entrySet()) {
            Object table = invoke(parameterList(lists, entry.getKey()), "getTable", entry.getKey());
            for (Map.Entry<Integer, Map<String, String>> row : entry.getValue().entrySet()) {
                positionRow(table, row.getKey());
                for (Map.Entry<String, String> cell : row.getValue().entrySet()) setParameterPath(table, cell.getKey(), cell.getValue());
            }
        }
    }

    private static void positionRow(Object table, int row) throws Exception {
        int count = ((Number) invoke(table, "getNumRows")).intValue();
        for (; count <= row; count++) invoke(table, "appendRow");
        invoke(table, "setRow", row);
    }

    /** Write one value of a nested parameter: "HEADER>ITEMS>#0>MATNR" is field
     * MATNR of the first row of table ITEMS inside structure HEADER. */
    private static void setCell(Object[] lists, String path, String value) throws Exception {
        String[] parts = path.split(">");
        Object current = parameterList(lists, parts[0]);
        for (int index = 0; index < parts.length - 1; index++) {
            if (parts[index + 1].startsWith("#")) {
                current = invoke(current, "getTable", parts[index]);
                positionRow(current, Integer.parseInt(parts[++index].substring(1)));
            } else current = invoke(current, "getStructure", parts[index]);
        }
        String field = parts[parts.length - 1];
        // A table of single values has one unnamed line field.
        if (field.startsWith("#")) invoke(current, "setValue", 0, value); else invoke(current, "setValue", field, value);
    }

    /** Newer RFCs declare table types as import/export/changing parameters instead of TABLES. */
    private static Object parameterList(Object[] lists, String name) throws Exception {
        for (Object list : lists) if (list != null && hasField(list, name)) return list;
        throw new IllegalArgumentException("SAP parameter was not found: " + name);
    }

    private static boolean hasField(Object list, String name) throws Exception {
        Object metadata = invoke(list, "getMetaData");
        int count = ((Number) invoke(metadata, "getFieldCount")).intValue();
        for (int index = 0; index < count; index++) if (name.equalsIgnoreCase(String.valueOf(invoke(metadata, "getName", index)))) return true;
        return false;
    }

    /** One JCo record field as JSON. DATS/TIMS (java.util.Date) and RAW (byte[])
     * use JCo's own text form (yyyy-MM-dd, HH:mm:ss, hex) instead of Date.toString. */
    static Object fieldValue(Object record, String name) throws Exception {
        Object value = invoke(record, "getValue", name);
        if (value instanceof java.util.Date || value instanceof byte[]) {
            try { return String.valueOf(invoke(record, "getString", name)); }
            catch (Exception ignored) { }
            return value instanceof byte[] ? Base64.getEncoder().encodeToString((byte[]) value) : value.toString();
        }
        return jsonValue(value);
    }

    static Object jsonValue(Object value) {
        if (value == null || value instanceof String || value instanceof Number || value instanceof Boolean) return value;
        // A JCoTable is also a record with getMetaData/getValue; test for rows
        // first so a table-typed field is not flattened to its current row.
        try {
            int rows = ((Number) value.getClass().getMethod("getNumRows").invoke(value)).intValue();
            List<Object> result = new ArrayList<>();
            if (rows > 0) {
                Object metadata = value.getClass().getMethod("getMetaData").invoke(value);
                int fields = ((Number) metadata.getClass().getMethod("getFieldCount").invoke(metadata)).intValue();
                for (int row = 0; row < rows; row++) {
                    value.getClass().getMethod("setRow", int.class).invoke(value, row);
                    Map<String, Object> item = new LinkedHashMap<>();
                    for (int field = 0; field < fields; field++) {
                        String name = String.valueOf(metadata.getClass().getMethod("getName", int.class).invoke(metadata, field));
                        item.put(name, fieldValue(value, name));
                    }
                    result.add(item);
                }
            }
            return result;
        } catch (Exception ignored) { }
        try {
            // JCo import/export structures expose metadata and getValue.
            Object metadata = value.getClass().getMethod("getMetaData").invoke(value);
            int fields = ((Number) metadata.getClass().getMethod("getFieldCount").invoke(metadata)).intValue();
            Map<String, Object> structure = new LinkedHashMap<>();
            for (int field = 0; field < fields; field++) {
                String name = String.valueOf(metadata.getClass().getMethod("getName", int.class).invoke(metadata, field));
                structure.put(name, fieldValue(value, name));
            }
            return structure;
        } catch (Exception ignored) { return String.valueOf(value); }
    }

    private static Map<String, Object> jms(String operation, Properties p) throws Exception {
        Object factory;
        InitialContext context = null;
        trustCertificates(p);
        if (bool(p, "jndiEnabled", false)) {
            Hashtable<String, String> environment = new Hashtable<>();
            put(environment, Context.INITIAL_CONTEXT_FACTORY, required(p, "jndiContextFactory"));
            put(environment, Context.PROVIDER_URL, p.getProperty("jndiProviderUrl"));
            put(environment, Context.SECURITY_PRINCIPAL, p.getProperty("jndiUsername"));
            put(environment, Context.SECURITY_CREDENTIALS, p.getProperty("jndiPassword"));
            context = new InitialContext(environment);
            factory = context.lookup(required(p, "connectionFactory"));
        } else {
            String factoryClass = required(p, "connectionFactoryClass");
            Class<?> type = Class.forName(factoryClass);
            try { factory = type.getConstructor(String.class).newInstance(required(p, "serverUrl")); }
            catch (NoSuchMethodException ignored) {
                factory = type.getConstructor().newInstance();
                invoke(factory, "setServerUrl", required(p, "serverUrl"));
            }
        }
        configureFactory(factory, p);
        Object connection = null, session = null;
        try {
            String username = p.getProperty("username", ""), password = p.getProperty("password", "");
            // Empty credentials mean provider defaults/anonymous authentication.
            // Passing two empty strings can override factory/JNDI credentials
            // and is rejected by providers whose anonymous login needs nulls.
            connection = username.isEmpty() && password.isEmpty()
                ? invoke(factory, "createConnection")
                : invoke(factory, "createConnection", username, password);
            if (!p.getProperty("clientId", "").isBlank()) invoke(connection, "setClientID", p.getProperty("clientId"));
            watchJmsConnection(operation, connection, p);
            invoke(connection, "start");
            if (operation.equals("test")) return map("message", "Native JMS connection succeeded");
            session = invoke(connection, "createSession", false, operation.equals("listen") ? 2 : 1);
            if (operation.equals("sender_worker")) return jmsSenderWorker(connection, session, context);
            if (operation.equals("listen") && bool(p, "onDemand", false)) return jmsOnDemand(connection, session, context, p);
            String destinationName = required(p, "destination");
            Object destination;
            if (context != null && bool(p, "jndiDestination", false)) destination = context.lookup(destinationName);
            else destination = invoke(session, bool(p, "topic", false) ? "createTopic" : "createQueue", destinationName);
            if (operation.equals("listen")) {
                Object consumer = jmsConsumer(session, destination, p);
                try {
                    java.util.concurrent.BlockingQueue<String> commands = jmsCommands(connection);
                    PROTOCOL.println(json(map("event", "listening", "received", false, "destination", destinationName, "ok", true)));
                    PROTOCOL.flush();
                    while (true) {
                        Object message = invoke(consumer, "receive", 1000L);
                        if (message != null) jmsDeliver(session, consumer, message, destinationName, commands, p);
                    }
                } finally { close(consumer); }
            }
            if (operation.equals("send")) {
                Object producer = invoke(session, "createProducer", destination);
                try {
                    return jmsSend(session, producer, destinationName, context, p);
                } finally { close(producer); }
            }
            if (operation.equals("request")) return jmsRequest(session, destination, context, p);
            if (operation.equals("receive")) return jmsReceive(session, context, p, destination);
            throw new IllegalArgumentException("Unsupported JMS operation: " + operation);
        } finally {
            close(session); close(connection); if (context != null) context.close();
        }
    }

    /**
     * Commands from MINA, read on a thread of their own. The listener waits for messages, not for
     * input, so without this it outlived a killed MINA process and kept its client ID and messages.
     */
    private static java.util.concurrent.BlockingQueue<String> jmsCommands(Object connection) {
        java.util.concurrent.BlockingQueue<String> commands = new java.util.concurrent.LinkedBlockingQueue<>();
        Thread reader = new Thread(() -> {
            try {
                BufferedReader input = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
                String line;
                while ((line = input.readLine()) != null) commands.add(line);
            } catch (IOException closed) { }
            Thread end = new Thread(() -> close(connection), "mina-jms-close");
            end.setDaemon(true);
            end.start();
            try { end.join(3000); } catch (InterruptedException ignored) { }
            if (trustFile != null) try { Files.deleteIfExists(trustFile); } catch (IOException ignored) { }
            Runtime.getRuntime().halt(0);
        }, "mina-jms-commands");
        reader.setDaemon(true);
        reader.start();
        return commands;
    }

    /**
     * A warm connection for receives inside a job. It has a consumer only while a "next" command
     * waits for a message: an idle consumer would hold messages back from other receivers.
     */
    private static Map<String, Object> jmsOnDemand(Object connection, Object session, InitialContext context, Properties p) throws Exception {
        java.util.concurrent.BlockingQueue<String> commands = jmsCommands(connection);
        PROTOCOL.println(json(map("event", "listening", "received", false, "ok", true)));
        PROTOCOL.flush();
        while (true) {
            String command = commands.take();
            if (!command.startsWith("next\t")) continue;
            JMS_USED.set(System.nanoTime());
            Properties call = new Properties();
            for (String key : p.stringPropertyNames()) call.setProperty(key, p.getProperty(key));
            call.load(new StringReader(new String(Base64.getDecoder().decode(command.substring(5)), StandardCharsets.UTF_8)));
            String name = required(call, "destination");
            Object destination = context != null && bool(call, "jndiDestination", false) ? context.lookup(name)
                : invoke(session, bool(call, "topic", false) ? "createTopic" : "createQueue", name);
            Object consumer = jmsConsumer(session, destination, call);
            boolean empty = false;
            try {
                Object message = invoke(consumer, "receive", Math.max(1L, number(call, "timeoutMs", 30000)));
                if (message == null) empty = true;
                else jmsDeliver(session, consumer, message, name, commands, call);
            } finally { if (consumer != null) close(consumer); }
            JMS_USED.set(System.nanoTime());
            if (empty) { PROTOCOL.println(json(map("event", "empty", "received", false, "ok", true))); PROTOCOL.flush(); }
        }
    }

    /** Hand one message, or one batch, to MINA and carry out its decision. */
    private static void jmsDeliver(Object session, Object consumer, Object message, String destinationName,
                                   java.util.concurrent.BlockingQueue<String> commands, Properties p) throws Exception {
                        JMS_USED.set(System.nanoTime());
                        String deliveryId = UUID.randomUUID().toString();
                        Map<String, Object> first = jmsReceived(message, p);
                        Map<String, Object> event = new LinkedHashMap<>(first);
                        event.putAll(map("event", "message", "deliveryId", deliveryId, "destination", destinationName, "ok", true));
                        int limit = Math.max(1, Math.min(10000, integer(p, "maxMessages", 1)));
                        if (limit > 1 && invoke(message, "getJMSReplyTo") == null) {
                            List<Map<String, Object>> batch = new ArrayList<>();
                            batch.add(first);
                            long batchEnd = System.nanoTime() + number(p, "batchWaitMs", 0) * 1000000L;
                            while (batch.size() < limit) {
                                long wait = (batchEnd - System.nanoTime() + 999999L) / 1000000L;
                                Object next = wait > 0 ? invoke(consumer, "receive", wait) : invoke(consumer, "receiveNoWait");
                                if (next == null) break;
                                if (!bool(p, "batchRequests", false) && invoke(next, "getJMSReplyTo") != null)
                                    throw new IllegalArgumentException("Use maximum messages 1 for JMS requests requiring replies");
                                batch.add(jmsReceived(next, p));
                                JMS_USED.set(System.nanoTime());
                            }
                            event.put("messages", batch);
                            event.put("count", batch.size());
                        }
                        PROTOCOL.println(json(event));
                        PROTOCOL.flush();
                        String decision;
                        do { decision = commands.take(); }
                        while (!decision.equals("commit\t" + deliveryId) && !decision.equals("rollback\t" + deliveryId) && !decision.startsWith("reply\t" + deliveryId + "\t") && !decision.startsWith("message\t" + deliveryId + "\t"));
                        Map<String, Object> settled = map("event", "settled", "deliveryId", deliveryId, "ok", true);
                        if (decision.startsWith("reply\t") || decision.startsWith("message\t")) {
                            String[] parts = decision.split("\t", -1);
                            boolean typed = decision.startsWith("message\t");
                            if (!typed && parts.length % 2 != 1) throw new IllegalArgumentException("Invalid reply properties");
                            Object replyDestination = invoke(message, "getJMSReplyTo");
                            if (replyDestination == null) throw new IllegalStateException("JMS request does not contain JMSReplyTo");
                            Object producer = invoke(session, "createProducer", replyDestination);
                            try {
                                String replyBody = new String(Base64.getDecoder().decode(parts[2]), StandardCharsets.UTF_8);
                                Object reply;
                                if (typed) {
                                    Properties values = new Properties();
                                    values.load(new StringReader(replyBody));
                                    reply = jmsMessage(session, values);
                                    jmsProperties(reply, values);
                                    setIfPresent(reply, "setJMSType", values, "messageType");
                                    configureProducer(producer, values);
                                } else reply = invoke(session, "createTextMessage", replyBody);
                                for (int i = 3; !typed && i < parts.length; i += 2) {
                                    String name = new String(Base64.getDecoder().decode(parts[i]), StandardCharsets.UTF_8);
                                    String value = new String(Base64.getDecoder().decode(parts[i+1]), StandardCharsets.UTF_8);
                                    invoke(reply, "setStringProperty", name, value);
                                }
                                Object correlation = invoke(message, "getJMSCorrelationID");
                                if (correlation == null || String.valueOf(correlation).isBlank()) correlation = invoke(message, "getJMSMessageID");
                                invoke(reply, "setJMSCorrelationID", correlation);
                                invoke(producer, "send", reply);
                                settled.put("messageId", invoke(reply, "getJMSMessageID"));
                                invoke(message, "acknowledge");
                            } finally { close(producer); }
                        } else if (decision.startsWith("commit\t")) invoke(message, "acknowledge");
                        else invoke(session, "recover");
                        // On demand: messages the provider read ahead go back before the job continues.
                        if (bool(p, "onDemand", false)) close(consumer);
                        if (bool(p, "reportSettlement", false)) {
                            PROTOCOL.println(json(settled));
                            PROTOCOL.flush();
                        }
    }

    private static Map<String, Object> jmsReceive(Object session, InitialContext context, Properties p, Object suppliedDestination) throws Exception {
        String name = required(p, "destination");
        Object destination = suppliedDestination != null ? suppliedDestination : context != null && bool(p, "jndiDestination", false) ? context.lookup(name) : invoke(session, bool(p, "topic", false) ? "createTopic" : "createQueue", name);
        Object consumer = jmsConsumer(session, destination, p);
        try {
            int maximum = Math.max(1, Math.min(10000, integer(p, "maxMessages", 1)));
            long timeoutMs = number(p, "timeoutMs", 30000);
            long deadline = System.nanoTime() + Math.max(0L, timeoutMs) * 1000000L;
            Object message = invoke(consumer, "receive", timeoutMs);
            List<Map<String, Object>> messages = new ArrayList<>();
            while (message != null) {
                messages.add(jmsReceived(message, p));
                if (bool(p, "clientAcknowledge", false)) invoke(message, "acknowledge");
                if (messages.size() >= maximum) break;
                // A single batch deadline includes all delivery waits.
                // Zero retains the legacy first-message indefinite wait,
                // then drains only immediately available messages.
                if (timeoutMs <= 0) message = invoke(consumer, "receiveNoWait");
                else {
                    long remaining = deadline - System.nanoTime();
                    if (remaining <= 0) break;
                    message = invoke(consumer, "receive", Math.max(1L, (remaining + 999999L) / 1000000L));
                }
            }
            if (messages.isEmpty()) return map("received", false, "body", null, "headers", Map.of(), "properties", Map.of(), "count", 0);
            Map<String, Object> result = new LinkedHashMap<>(messages.get(0));
            result.put("count", messages.size());
            if (maximum > 1) result.put("messages", messages);
            return result;
        } finally { close(consumer); }
    }

    private static Map<String, Object> jmsReceived(Object message, Properties p) throws Exception {
        Map<String, Object> content = jmsBody(message, p);
        Map<String, Object> headers = new LinkedHashMap<>();
        copyHeader(headers, message, "JMSMessageID", "getJMSMessageID"); copyHeader(headers, message, "JMSCorrelationID", "getJMSCorrelationID"); jmsReplyTo(headers, message);
        copyHeader(headers, message, "JMSType", "getJMSType"); copyHeader(headers, message, "JMSTimestamp", "getJMSTimestamp");
        copyHeader(headers, message, "JMSPriority", "getJMSPriority"); copyHeader(headers, message, "JMSRedelivered", "getJMSRedelivered");
        copyHeader(headers, message, "JMSDeliveryMode", "getJMSDeliveryMode"); copyHeader(headers, message, "JMSExpiration", "getJMSExpiration");
        Map<String, Object> properties = new LinkedHashMap<>();
        Enumeration<?> names = (Enumeration<?>) invoke(message, "getPropertyNames");
        while (names.hasMoreElements()) { String name = String.valueOf(names.nextElement()); properties.put(name, invoke(message, "getObjectProperty", name)); }
        content.putAll(map("received", true, "headers", headers, "properties", properties, "count", 1));
        return content;
    }

    /** The plain name of the reply destination, so that it can be mapped to a destination field. */
    private static void jmsReplyTo(Map<String, Object> headers, Object message) {
        Object target;
        try { target = invoke(message, "getJMSReplyTo"); } catch (Exception unsupported) { return; }
        Object name = null;
        if (target != null) for (String getter : new String[]{"getQueueName", "getTopicName"}) {
            if (name == null && has(target, getter)) try { name = invoke(target, getter); } catch (Exception ignored) { }
        }
        headers.put("JMSReplyTo", name == null ? target : name);
    }

    private static boolean isMessage(Object message, String contract) {
        Deque<Class<?>> types = new ArrayDeque<>();
        for (Class<?> type = message.getClass(); type != null; type = type.getSuperclass()) types.addAll(Arrays.asList(type.getInterfaces()));
        while (!types.isEmpty()) {
            Class<?> type = types.removeFirst();
            if (type.getSimpleName().equals(contract)) return true;
            types.addAll(Arrays.asList(type.getInterfaces()));
        }
        return false;
    }

    /** The body of a received message as "body", with its "bodyType". Bytes that
     * are not UTF-8 text are base64 and marked with bodyEncoding=base64. */
    private static Map<String, Object> jmsBody(Object message, Properties p) throws Exception {
        Map<String, Object> result = new LinkedHashMap<>();
        if (isMessage(message, "MapMessage")) {
            Map<String, Object> body = new LinkedHashMap<>();
            Enumeration<?> names = (Enumeration<?>) invoke(message, "getMapNames");
            while (names.hasMoreElements()) { String name = String.valueOf(names.nextElement()); body.put(name, plainValue(invoke(message, "getObject", name))); }
            result.put("body", body); result.put("bodyType", "Map");
        } else if (isMessage(message, "BytesMessage")) {
            long length = ((Number) invoke(message, "getBodyLength")).longValue();
            if (length > 268435456L) throw new IllegalArgumentException("The JMS bytes message is larger than 256 MiB");
            byte[] data = new byte[(int) length];
            if (length > 0) invoke(message, "readBytes", (Object) data);
            String text = null;
            if (!bool(p, "bodyBase64", false)) {
                try { text = StandardCharsets.UTF_8.newDecoder().decode(java.nio.ByteBuffer.wrap(data)).toString(); }
                catch (java.nio.charset.CharacterCodingException binary) { }
            }
            result.put("body", text != null ? text : Base64.getEncoder().encodeToString(data));
            result.put("bodyType", "Bytes");
            if (text == null) result.put("bodyEncoding", "base64");
        } else if (isMessage(message, "StreamMessage")) {
            List<Object> items = new ArrayList<>();
            while (true) {
                try { items.add(plainValue(invoke(message, "readObject"))); }
                catch (InvocationTargetException end) {
                    if (end.getCause() != null && end.getCause().getClass().getSimpleName().contains("EOF")) break;
                    throw end;
                }
            }
            result.put("body", items); result.put("bodyType", "Stream");
        } else if (isMessage(message, "ObjectMessage")) {
            // Reading it would run Java deserialization on data from the broker.
            result.put("body", null); result.put("bodyType", "Object");
        } else {
            Object text = null;
            if (isMessage(message, "TextMessage") || has(message, "getText")) { text = invoke(message, "getText"); result.put("body", text); result.put("bodyType", "Text"); }
            else { result.put("body", null); result.put("bodyType", "Simple"); }
        }
        return result;
    }

    private static Object plainValue(Object value) {
        return value instanceof byte[] ? Base64.getEncoder().encodeToString((byte[]) value) : value instanceof Character ? String.valueOf(value) : value;
    }

    private static Object typedValue(String type, String value) {
        switch (type) {
            case "null": return null;
            case "boolean": return Boolean.valueOf(value);
            case "int": return Integer.valueOf(value);
            case "long": return Long.valueOf(value);
            case "double": return Double.valueOf(value);
            case "bytes": return Base64.getDecoder().decode(value);
            default: return value;
        }
    }

    private static String typeSuffix(String type) {
        switch (type) {
            case "boolean": return "Boolean"; case "int": return "Int"; case "long": return "Long";
            case "double": return "Double"; case "bytes": return "Bytes"; default: return "String";
        }
    }

    private static Object jmsMessage(Object session, Properties p) throws Exception {
        String type = p.getProperty("bodyType", "text"), body = p.getProperty("body", "");
        if (type.equals("none")) return invoke(session, "createMessage");
        if (type.equals("bytes")) {
            Object message = invoke(session, "createBytesMessage");
            invoke(message, "writeBytes", (Object) Base64.getDecoder().decode(body));
            return message;
        }
        if (type.equals("map") || type.equals("stream")) {
            boolean stream = type.equals("stream");
            Object message = invoke(session, stream ? "createStreamMessage" : "createMapMessage");
            int count = integer(p, "entryCount", 0);
            for (int index = 0; index < count; index++) {
                String valueType = p.getProperty("entry." + index + ".type", "string");
                Object value = typedValue(valueType, p.getProperty("entry." + index + ".value", ""));
                if (stream) invoke(message, "write" + typeSuffix(valueType), value);
                else invoke(message, "set" + typeSuffix(valueType), p.getProperty("entry." + index + ".name", ""), value);
            }
            return message;
        }
        return invoke(session, "createTextMessage", body);
    }

    private static void jmsProperties(Object message, Properties p) throws Exception {
        for (String name : p.stringPropertyNames()) if (name.startsWith("messageProperty.")) {
            String property = name.substring(16), type = p.getProperty("messagePropertyType." + property, "string");
            invoke(message, "set" + typeSuffix(type) + "Property", property, typedValue(type, p.getProperty(name)));
        }
    }

    private static Object jmsConsumer(Object session, Object destination, Properties p) throws Exception {
        String selector = emptyToNull(p.getProperty("selector", ""));
        String name = p.getProperty("subscriptionName", "").trim();
        boolean durable = bool(p, "durable", false), shared = bool(p, "sharedSubscription", false);
        if (bool(p, "topic", false) && (durable || shared)) {
            if (name.isEmpty()) throw new IllegalArgumentException("A durable or shared subscription needs a subscription name");
            if (shared) return invoke(session, durable ? "createSharedDurableConsumer" : "createSharedConsumer", destination, name, selector);
            return invoke(session, "createDurableSubscriber", destination, name, selector, false);
        }
        return selector == null ? invoke(session, "createConsumer", destination) : invoke(session, "createConsumer", destination, selector);
    }

    private static final AtomicLong JMS_USED = new AtomicLong(System.nanoTime()), JMS_PENDING = new AtomicLong();
    /** Clients that exchange heartbeats with their broker and report a silent connection themselves. */
    private static final List<String> JMS_HEARTBEAT = List.of("org.apache.activemq.", "org.hornetq.", "com.ibm.", "org.apache.qpid.", "com.solacesystems.");

    /**
     * End this process when the provider lost its connection. Without this a consumer whose
     * broker restarted can wait for ever: receive() only returns null. MINA starts a new process,
     * which also reads renewed certificates and resolves the broker name again.
     */
    private static void watchJmsConnection(String operation, Object connection, Properties p) {
        if (!operation.equals("listen") && !operation.equals("sender_worker")) return;
        for (Method method : connection.getClass().getMethods()) {
            if (!method.getName().equals("setExceptionListener") || method.getParameterCount() != 1 || !method.getParameterTypes()[0].isInterface()) continue;
            Class<?> type = method.getParameterTypes()[0];
            Object listener = Proxy.newProxyInstance(type.getClassLoader(), new Class<?>[]{type}, (proxy, called, args) -> {
                switch (called.getName()) {
                    case "hashCode": return System.identityHashCode(proxy);
                    case "equals": return proxy == args[0];
                    case "toString": return "MINA JMS connection watch";
                    default:
                }
                Object error = args == null ? null : args[0];
                String code = optionalString(error, "getErrorCode");
                // The provider moved to another broker of its list by itself.
                if (!code.equals("FAILOVER") && !code.startsWith("FT-SWITCH")) connectionLost(optionalString(error, "getMessage"));
                return null;
            });
            try { invoke(connection, "setExceptionListener", listener); }
            catch (Exception unsupported) { System.err.println("The JMS provider does not report lost connections: " + unsupported); }
            break;
        }
        long seconds = number(p, "idleProbeSeconds", 60), limit = number(p, "idleProbeTimeoutSeconds", 30);
        if (seconds <= 0 || JMS_HEARTBEAT.stream().anyMatch(connection.getClass().getName()::startsWith)) return;
        Thread watch = new Thread(() -> {
            try {
                while (true) {
                    long idle = TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - JMS_USED.get());
                    if (idle < seconds * 1000) { Thread.sleep(seconds * 1000 - idle); continue; }
                    Thread probe = new Thread(() -> probeJms(connection), "mina-jms-probe");
                    probe.setDaemon(true);
                    probe.start();
                    probe.join(limit * 1000);
                    if (probe.isAlive()) connectionLost("the broker did not answer for " + limit + " seconds");
                    Thread.sleep(seconds * 1000);
                }
            } catch (InterruptedException stopped) { Thread.currentThread().interrupt(); }
        }, "mina-jms-idle-watch");
        watch.setDaemon(true);
        watch.start();
    }

    /** One round trip to the broker. An error is an answer as well, for example a missing permission. */
    private static void probeJms(Object connection) {
        Object session = null, queue = null;
        try {
            session = invoke(connection, "createSession", false, 1);
            queue = invoke(session, "createTemporaryQueue");
            invoke(queue, "delete");
        } catch (Throwable answered) { } finally { close(session); }
    }

    private static void connectionLost(String reason) {
        // Calls in work receive their own error from the provider; the caller then ends this process.
        // Otherwise no call is accepted from here on, so MINA knows that one without an answer was
        // never started and can send it over a new connection.
        if (!JMS_PENDING.compareAndSet(0, Long.MIN_VALUE / 2)) return;
        PROTOCOL.println(json(map("event", "connection_lost", "ok", false, "message", "The connection was lost: " + reason)));
        PROTOCOL.flush();
        if (trustFile != null) try { Files.deleteIfExists(trustFile); } catch (IOException ignored) { }
        // Closing the connection or a shutdown hook of the provider can wait for the lost peer.
        Runtime.getRuntime().halt(1);
    }

    /** Apply the connection settings that JMS leaves to each provider's factory. */
    private static void configureFactory(Object factory, Properties p) throws Exception {
        boolean ems = factory.getClass().getName().startsWith("com.tibco.");
        int attempts = integer(p, "reconnectAttempts", 0), delay = integer(p, "reconnectDelayMs", 0);
        if (attempts > 0) {
            if (has(factory, "setReconnAttemptCount", int.class)) invoke(factory, "setReconnAttemptCount", attempts);
            else if (has(factory, "setReconnectAttempts", int.class)) invoke(factory, "setReconnectAttempts", attempts);
        }
        if (delay > 0) {
            if (has(factory, "setReconnAttemptDelay", int.class)) invoke(factory, "setReconnAttemptDelay", delay);
            else if (has(factory, "setRetryInterval", long.class)) invoke(factory, "setRetryInterval", (long) delay);
        }
        if (integer(p, "parallelSessions", 1) > 1) {
            // Clients read ahead by default (Artemis 1 MB, ActiveMQ 1000 messages), which
            // gives the whole backlog to one session while the others stay idle.
            if (has(factory, "setConsumerWindowSize", int.class) && Integer.valueOf(1024 * 1024).equals(invoke(factory, "getConsumerWindowSize")))
                invoke(factory, "setConsumerWindowSize", 0);
            else if (has(factory, "getPrefetchPolicy")) {
                Object policy = invoke(factory, "getPrefetchPolicy");
                if (Integer.valueOf(1000).equals(invoke(policy, "getQueuePrefetch"))) invoke(policy, "setQueuePrefetch", 1);
            }
        }
        if (ems && bool(p, "sslEnabled", false) && has(factory, "setSSLTrustedCertificate", String.class))
            for (String file : p.getProperty("sslTrustedCertificates", "").split("[;,]")) if (!file.isBlank()) invoke(factory, "setSSLTrustedCertificate", file.trim());
    }

    private static Path trustFile;

    /** Trust the configured CA certificates (PEM, JKS or PKCS12) in this bridge process. */
    private static void trustCertificates(Properties p) throws Exception {
        String configured = p.getProperty("sslTrustedCertificates", "").trim();
        if (!bool(p, "sslEnabled", false) || configured.isEmpty()) return;
        String lower = configured.toLowerCase(Locale.ROOT);
        if (lower.endsWith(".jks") || lower.endsWith(".p12") || lower.endsWith(".pfx")) {
            if (!Files.isReadable(Path.of(configured))) throw new IllegalArgumentException("SSL trusted certificates file cannot be read: " + configured);
            String type = lower.endsWith(".jks") ? "JKS" : "PKCS12", password = p.getProperty("sslTrustStorePassword", "");
            int trusted = 0;
            java.security.KeyStore configuredStore = java.security.KeyStore.getInstance(type);
            try (InputStream input = Files.newInputStream(Path.of(configured))) {
                configuredStore.load(input, password.isEmpty() ? null : password.toCharArray());
                for (String alias : Collections.list(configuredStore.aliases())) if (configuredStore.getCertificate(alias) != null) trusted++;
            } catch (IOException | java.security.GeneralSecurityException unreadable) {
                throw new IllegalArgumentException("The SSL trust store " + configured + " cannot be opened. Check the trust store password of the connection. " + unreadable.getMessage());
            }
            if (trusted == 0) throw new IllegalArgumentException("The SSL trust store " + configured + (password.isEmpty()
                ? " shows no trusted certificates without its password. Set the trust store password of the connection." : " has no trusted certificates."));
            System.setProperty("javax.net.ssl.trustStore", configured);
            System.setProperty("javax.net.ssl.trustStoreType", type);
            if (!password.isEmpty()) System.setProperty("javax.net.ssl.trustStorePassword", password);
            return;
        }
        java.security.KeyStore store = java.security.KeyStore.getInstance("PKCS12");
        store.load(null, null);
        int count = 0;
        for (String file : configured.split("[;,]")) {
            if (file.isBlank()) continue;
            Path path = Path.of(file.trim());
            if (!Files.isReadable(path)) throw new IllegalArgumentException("SSL trusted certificates file cannot be read: " + path);
            try (InputStream input = Files.newInputStream(path)) {
                for (java.security.cert.Certificate certificate : java.security.cert.CertificateFactory.getInstance("X.509").generateCertificates(input))
                    store.setCertificateEntry("mina-" + (++count), certificate);
            }
        }
        Path file = Files.createTempFile("mina-jms-trust", ".p12");
        file.toFile().deleteOnExit();
        trustFile = file;
        // Public certificates only; the password is required by the format.
        try (OutputStream output = Files.newOutputStream(file)) { store.store(output, "changeit".toCharArray()); }
        System.setProperty("javax.net.ssl.trustStore", file.toString());
        System.setProperty("javax.net.ssl.trustStoreType", "PKCS12");
        System.setProperty("javax.net.ssl.trustStorePassword", "changeit");
    }

    /** The configured reply destination: a JNDI name when destinations are JNDI names, else (or when unknown there) the broker's name. */
    private static Object jmsReplyDestination(Object session, InitialContext context, Properties p) throws Exception {
        String name = p.getProperty("replyTo");
        if (context != null && bool(p, "jndiDestination", false))
            try { synchronized (context) { return context.lookup(name); } } catch (javax.naming.NameNotFoundException physical) { }
        return invoke(session, bool(p, "replyTopic", false) ? "createTopic" : "createQueue", name);
    }

    /** Send a request and wait for its reply on this session. */
    private static Map<String, Object> jmsRequest(Object session, Object destination, InitialContext context, Properties p) throws Exception {
        boolean temporary = p.getProperty("replyTo", "").isBlank();
        Object producer = null, consumer = null, replyDestination = null;
        String correlation = p.getProperty("correlationId", "");
        if (correlation.isBlank()) correlation = UUID.randomUUID().toString();
        try {
            producer = invoke(session, "createProducer", destination);
            replyDestination = temporary ? invoke(session, "createTemporaryQueue") : jmsReplyDestination(session, context, p);
            // A shared reply queue must never consume a different request's reply.
            consumer = temporary ? invoke(session, "createConsumer", replyDestination)
                : invoke(session, "createConsumer", replyDestination, "JMSCorrelationID = '" + correlation.replace("'", "''") + "'");
            Object request = jmsMessage(session, p);
            invoke(request, "setJMSReplyTo", replyDestination);
            invoke(request, "setJMSCorrelationID", correlation);
            setIfPresent(request, "setJMSType", p, "messageType");
            jmsProperties(request, p);
            configureProducer(producer, p);
            invoke(producer, "send", request);
            Object response = invoke(consumer, "receive", number(p, "timeoutMs", 30000));
            if (response == null) return map("received", false, "body", null, "requestMessageId", invoke(request, "getJMSMessageID"));
            Map<String, Object> result = jmsReceived(response, p);
            result.remove("count");
            result.put("requestMessageId", invoke(request, "getJMSMessageID"));
            return result;
        } finally {
            close(consumer); close(producer);
            if (temporary && replyDestination != null) try { invoke(replyDestination, "delete"); } catch (Exception ignored) { }
        }
    }

    private static void configureProducer(Object producer, Properties p) throws Exception {
        invoke(producer, "setDeliveryMode", bool(p, "persistent", true) ? 2 : 1);
        invoke(producer, "setPriority", integer(p, "priority", 4));
        invoke(producer, "setTimeToLive", number(p, "expiration", 0));
        // Producers are reused: a call without the option must reset it.
        for (String[] hint : new String[][]{{"disableMessageId", "setDisableMessageID"}, {"disableTimestamp", "setDisableMessageTimestamp"}})
            if (has(producer, hint[1], boolean.class)) invoke(producer, hint[1], bool(p, hint[0], false));
    }

    private static Map<String, Object> jdbc(String operation, Properties p) throws Exception {
        Class.forName(required(p, "driverClass"));
        Properties credentials = new Properties();
        put(credentials, "user", p.getProperty("username")); put(credentials, "password", p.getProperty("password"));
        for (String name : p.stringPropertyNames()) if (name.startsWith("jdbcProperty.")) credentials.setProperty(name.substring(13), p.getProperty(name));
        DriverManager.setLoginTimeout(integer(p, "timeoutSeconds", 30));
        try (Connection connection = DriverManager.getConnection(required(p, "jdbcUrl"), credentials)) {
            if (operation.equals("test")) {
                boolean valid = connection.isValid(integer(p, "timeoutSeconds", 30));
                return map("ok", valid, "message", valid ? "JDBC connection succeeded" : "JDBC driver reported an invalid connection", "databaseProduct", connection.getMetaData().getDatabaseProductName(), "databaseVersion", connection.getMetaData().getDatabaseProductVersion());
            }
            if (operation.equals("metadata")) return jdbcMetadata(connection, p);
            if (operation.equals("execute")) {
                connection.setAutoCommit(false);
                try {
                    Map<String, Object> result = jdbcExecute(connection, p);
                    connection.commit();
                    return result;
                } catch (Exception error) {
                    try { connection.rollback(); } catch (SQLException rollback) { error.addSuppressed(rollback); }
                    throw error;
                }
            }
            if (operation.equals("worker")) return jdbcWorker(connection);
            throw new IllegalArgumentException("Unsupported JDBC operation: " + operation);
        }
    }

    /** Send through a serialized JMS session while retaining provider completion. */
    private static Map<String, Object> jmsSend(Object session, Object producer, String destinationName, InitialContext context, Properties p) throws Exception {
        Object message = jmsMessage(session, p);
        setIfPresent(message, "setJMSCorrelationID", p, "correlationId");
        setIfPresent(message, "setJMSType", p, "messageType");
        if (!p.getProperty("replyTo", "").isBlank()) {
            invoke(message, "setJMSReplyTo", jmsReplyDestination(session, context, p));
        }
        jmsProperties(message, p);
        configureProducer(producer, p);
        long started = System.nanoTime();
        invoke(producer, "send", message);
        return map("messageId", invoke(message, "getJMSMessageID"), "destination", destinationName, "published", true,
                   "providerSendMs", (System.nanoTime() - started) / 1000000.0);
    }

    private static final int JMS_SEND_SESSIONS = 8;

    /** One JMS session with its own thread and producers; a session must not be shared between threads. */
    private static final class JmsLane extends Thread {
        private static final String[] END = new String[0];
        private final Object session;
        private final InitialContext context;
        private final java.util.concurrent.BlockingQueue<Object[]> work = new java.util.concurrent.LinkedBlockingQueue<>();
        final java.util.concurrent.atomic.AtomicInteger pending = new java.util.concurrent.atomic.AtomicInteger();
        private final Map<String, Object> producers = new LinkedHashMap<>();

        JmsLane(Object session, InitialContext context, int index) {
            super("mina-jms-session-" + index);
            setDaemon(true);
            this.session = session; this.context = context;
        }

        void submit(String action, String requestId, Properties call) {
            if (JMS_PENDING.incrementAndGet() <= 0) return;  // connectionLost() is ending this process
            pending.incrementAndGet();
            work.add(new Object[] {action, requestId, call});
        }

        void finish() { work.add(END); }

        private Object destination(Properties call, String name) throws Exception {
            if (context == null || !bool(call, "jndiDestination", false))
                return invoke(session, bool(call, "topic", false) ? "createTopic" : "createQueue", name);
            synchronized (context) { return context.lookup(name); }
        }

        private Map<String, Object> execute(String action, Properties call) throws Exception {
            String name = required(call, "destination");
            if (action.equals("receive")) return jmsReceive(session, context, call, null);
            if (action.equals("request")) return jmsRequest(session, destination(call, name), context, call);
            String cacheKey = bool(call, "topic", false) + ":" + bool(call, "jndiDestination", false) + ":" + name;
            Object producer = producers.get(cacheKey);
            if (producer == null) {
                if (producers.size() >= 32) close(producers.remove(producers.keySet().iterator().next()));
                producer = invoke(session, "createProducer", destination(call, name));
                producers.put(cacheKey, producer);
            }
            return jmsSend(session, producer, name, context, call);
        }

        @Override public void run() {
            try {
                while (true) {
                    Object[] item = work.take();
                    if (item.length == 0) return;
                    Map<String, Object> result;
                    try {
                        result = execute((String) item[0], (Properties) item[2]);
                        result.put("ok", true);
                    } catch (Throwable error) { result = jmsFailure(error); }
                    // Free before the reply is visible: the caller's next message then uses the same session.
                    pending.decrementAndGet();
                    jmsReply(result, (String) item[1]);
                    JMS_USED.set(System.nanoTime());
                    JMS_PENDING.decrementAndGet();
                }
            } catch (InterruptedException stopped) { Thread.currentThread().interrupt(); }
            finally { for (Object producer : producers.values()) close(producer); }
        }
    }

    private static Map<String, Object> jmsFailure(Throwable error) {
        error = rootCause(error);  // the reason of the provider, not InvocationTargetException
        return map("ok", false, "message", String.valueOf(error.getMessage() == null ? error : error.getMessage()));
    }

    private static void jmsReply(Map<String, Object> result, String requestId) {
        result.put("requestId", requestId);
        String line = json(result);
        synchronized (PROTOCOL) { PROTOCOL.println(line); PROTOCOL.flush(); }
    }

    /**
     * Sends of parallel jobs use up to JMS_SEND_SESSIONS sessions of one connection, so
     * they do not wait for each other's broker confirmation. Order is kept where it is
     * defined: a free first session is always used first, and non-persistent messages
     * (which the provider may confirm before they are stored) never leave it.
     * Nothing is replayed after a failure; the caller retires this process.
     */
    private static Map<String, Object> jmsSenderWorker(Object connection, Object session, InitialContext context) throws Exception {
        List<JmsLane> lanes = new ArrayList<>();
        List<Object> sessions = new ArrayList<>();
        lanes.add(new JmsLane(session, context, 0));
        lanes.get(0).start();
        int limit = JMS_SEND_SESSIONS;
        try (BufferedReader commands = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8))) {
            PROTOCOL.println(json(map("event", "ready", "ok", true))); PROTOCOL.flush();
            String line;
            while ((line = commands.readLine()) != null) {
                String[] parts = line.split("\t", 3);
                if (parts[0].equals("stop")) break;
                String requestId = parts.length > 1 ? parts[1] : "";
                Properties call = new Properties();
                try {
                    if (!Set.of("send", "receive", "request").contains(parts[0]) || parts.length < 3) throw new IllegalArgumentException("Invalid JMS sender command");
                    call.load(new StringReader(new String(Base64.getDecoder().decode(parts[2]), StandardCharsets.UTF_8)));
                } catch (Exception error) { jmsReply(jmsFailure(error), requestId); continue; }
                JmsLane lane = lanes.get(0);
                if (parts[0].equals("send") && bool(call, "persistent", true) && lane.pending.get() > 0) {
                    for (JmsLane candidate : lanes) if (candidate.pending.get() < lane.pending.get()) lane = candidate;
                    if (lane.pending.get() > 0 && lanes.size() < limit) {
                        try {
                            Object extra = invoke(connection, "createSession", false, 1);
                            sessions.add(extra);
                            lane = new JmsLane(extra, context, lanes.size());
                            lanes.add(lane);
                            lane.start();
                        } catch (Exception refused) { limit = lanes.size(); } // The provider allows no more sessions.
                    }
                }
                lane.submit(parts[0], requestId, call);
            }
        } finally {
            // Let sends that were already accepted finish before the connection closes.
            for (JmsLane lane : lanes) lane.finish();
            long deadline = System.nanoTime() + 4_000_000_000L;
            for (JmsLane lane : lanes) lane.join(Math.max(1, (deadline - System.nanoTime()) / 1_000_000));
            for (Object extra : sessions) close(extra);
        }
        return map("stopped", true);
    }

    private static Map<String, Object> jdbcWorker(Connection connection) throws Exception {
        connection.setAutoCommit(false);
        PROTOCOL.println(json(map("event", "ready", "ok", true, "pid", ProcessHandle.current().pid(), "autoCommit", false))); PROTOCOL.flush();
        boolean active = true;
        try (BufferedReader commands = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8))) {
            String line;
            while ((line = commands.readLine()) != null) {
                String[] parts = line.split("\\t", 3);
                String action = parts.length > 0 ? parts[0] : "", requestId = parts.length > 1 ? parts[1] : "";
                Map<String, Object> result = new LinkedHashMap<>();
                try {
                    if (action.equals("begin")) {
                        if (!active) { connection.setAutoCommit(false); active = true; }
                        result.put("transactionOpen", true);
                    } else if (action.equals("execute") && parts.length == 3) {
                        if (!active) throw new IllegalStateException("No JDBC transaction is open");
                        Properties call = new Properties();
                        call.load(new StringReader(new String(Base64.getDecoder().decode(parts[2]), StandardCharsets.UTF_8)));
                        result.putAll(jdbcExecute(connection, call));
                        result.put("transactionOpen", true);
                    } else if (action.equals("commit")) {
                        if (!active) throw new IllegalStateException("No JDBC transaction is open");
                        connection.commit(); active = false;
                        result.put("committed", true); result.put("transactionOpen", false);
                    } else if (action.equals("rollback")) {
                        if (active) connection.rollback(); active = false;
                        result.put("rolledBack", true); result.put("transactionOpen", false);
                    } else if (action.equals("ping")) {
                        result.put("healthy", connection.isValid(5)); result.put("transactionOpen", active);
                    } else if (action.equals("stop")) break;
                    else throw new IllegalArgumentException("Unsupported JDBC worker action: " + action);
                    result.put("ok", true);
                } catch (Throwable error) {
                    result.clear(); result.put("ok", false); result.put("message", String.valueOf(error.getMessage() == null ? error : error.getMessage())); result.put("errorType", error.getClass().getName());
                }
                result.put("requestId", requestId); PROTOCOL.println(json(result)); PROTOCOL.flush();
            }
        } finally {
            if (active) try { connection.rollback(); } catch (Throwable ignored) { }
            try { connection.setAutoCommit(true); } catch (Throwable ignored) { }
        }
        return map("stopped", true);
    }

    private static Map<String, Object> jdbcMetadata(Connection connection, Properties p) throws SQLException {
        String catalog = emptyToNull(p.getProperty("catalog")), schema = emptyToNull(p.getProperty("schema"));
        List<Object> tables = new ArrayList<>(); DatabaseMetaData metadata = connection.getMetaData();
        try (ResultSet result = metadata.getTables(catalog, schema, "%", new String[]{"TABLE", "VIEW"})) {
            while (result.next()) {
                String tableCatalog = result.getString("TABLE_CAT"), tableSchema = result.getString("TABLE_SCHEM"), tableName = result.getString("TABLE_NAME");
                List<Object> columns = new ArrayList<>();
                try (ResultSet columnResult = metadata.getColumns(tableCatalog, tableSchema, tableName, "%")) {
                    while (columnResult.next()) columns.add(map("name", columnResult.getString("COLUMN_NAME"), "dataType", columnResult.getString("TYPE_NAME"), "notNull", columnResult.getInt("NULLABLE") == DatabaseMetaData.columnNoNulls, "ordinal", columnResult.getInt("ORDINAL_POSITION")));
                }
                tables.add(map("catalog", tableCatalog, "schema", tableSchema, "name", tableName, "type", result.getString("TABLE_TYPE"), "columns", columns));
            }
        }
        return map("driver", p.getProperty("databaseDriver"), "tables", tables);
    }

    private static Map<String, Object> jdbcExecute(Connection connection, Properties p) throws SQLException {
        String sql = required(p, "sql");
        if ("call".equals(p.getProperty("operation"))) return jdbcCall(connection, p, sql);
        try (PreparedStatement statement = connection.prepareStatement(sql)) {
            int timeout = integer(p, "queryTimeoutSeconds", 0);
            if (timeout > 0) statement.setQueryTimeout(timeout);
            int batch = integer(p, "batchCount", 0);
            String fallbackSql = p.getProperty("fallback.sql");
            if (fallbackSql != null) {
                try (PreparedStatement fallback = connection.prepareStatement(fallbackSql)) {
                    if (timeout > 0) fallback.setQueryTimeout(timeout);
                    long updated = 0;
                    for (int row = 0; row < Math.max(1, batch); row++) {
                        String rowPrefix = batch > 0 ? "batch." + row + "." : "";
                        bindJdbcParameters(statement, p, "", rowPrefix);
                        int count = statement.executeUpdate();
                        if (count == 0) {
                            bindJdbcParameters(fallback, p, "fallback.", rowPrefix);
                            count = fallback.executeUpdate();
                        }
                        updated = addJdbcCount(updated, count);
                    }
                    return map("noOfUpdates", updated, "rowCount", updated);
                }
            }
            if (batch > 0) {
                for (int row = 0; row < batch; row++) {
                    bindJdbcParameters(statement, p, "", "batch." + row + ".");
                    statement.addBatch();
                }
                long updated = 0;
                for (int count : statement.executeBatch()) updated = addJdbcCount(updated, count);
                return map("noOfUpdates", updated, "rowCount", updated);
            }
            bindJdbcParameters(statement, p, "", "");
            boolean hasResult = statement.execute();
            if (!hasResult) { int updates = statement.getUpdateCount(); return map("noOfUpdates", updates, "rowCount", updates); }
            try (ResultSet result = statement.getResultSet()) {
                ResultSetMetaData metadata = result.getMetaData(); int columns = metadata.getColumnCount();
                List<String> labels = resultColumnLabels(metadata);
                int maximum = integer(p, "maxRows", 0), offset = integer(p, "rowOffset", 0);
                int subset = integer(p, "subsetSize", 0);
                int remaining = maximum == 0 ? Integer.MAX_VALUE : Math.max(0, maximum - offset);
                int limit = subset == 0 ? remaining : Math.min(remaining, subset);
                List<Object> rows = new ArrayList<>(), columnOutput = new ArrayList<>();
                for (int index = 1; index <= columns; index++) columnOutput.add(map("name", labels.get(index - 1), "dataType", metadata.getColumnTypeName(index)));
                if (limit > 0) {
                    for (int index = 0; index < offset && result.next(); index++) { /* advance to requested page */ }
                }
                while (rows.size() < limit && result.next()) {
                    Map<String, Object> row = new LinkedHashMap<>();
                    for (int index = 1; index <= columns; index++) row.put(labels.get(index - 1), sqlValue(result.getObject(index)));
                    rows.add(row);
                }
                boolean hasNext = subset > 0 && rows.size() == limit && limit < remaining && result.next();
                return map("resultSet", map("Record", rows), "rows", rows, "rowCount", rows.size(), "columns", columnOutput,
                        "lastSubset", !hasNext, "nextRowOffset", hasNext ? (long) offset + rows.size() : null);
            }
        }
    }

    private static List<String> resultColumnLabels(ResultSetMetaData metadata) throws SQLException {
        List<String> labels = new ArrayList<>();
        Set<String> seen = new HashSet<>();
        int count = metadata.getColumnCount();
        for (int index = 1; index <= count; index++) {
            String label = metadata.getColumnLabel(index);
            if (!seen.add(label)) {
                throw new SQLException("Duplicate JDBC result column name. Give each selected column a unique alias.");
            }
            labels.add(label);
        }
        return labels;
    }

    private static int jdbcOutType(String type) throws SQLException {
        switch (type.toLowerCase(Locale.ROOT)) {
            case "integer": return Types.INTEGER;
            case "long": return Types.BIGINT;
            case "number": case "double": case "float": return Types.DOUBLE;
            case "decimal": return Types.DECIMAL;
            case "boolean": return Types.BOOLEAN;
            case "binary": return Types.VARBINARY;
            case "date": return Types.DATE;
            case "time": return Types.TIME;
            case "timestamp": case "datetime": return Types.TIMESTAMP;
            case "string": case "json": return Types.VARCHAR;
            default: throw new SQLException("Unsupported JDBC OUT parameter type: " + type);
        }
    }

    private static Map<String, Object> jdbcCall(Connection connection, Properties p, String sql) throws SQLException {
        try (CallableStatement statement = connection.prepareCall(sql)) {
            int count = integer(p, "parameterCount", 0), timeout = integer(p, "queryTimeoutSeconds", 0);
            if (timeout > 0) statement.setQueryTimeout(timeout);
            int maximum = integer(p, "maxRows", 0);
            if (maximum > 0) statement.setMaxRows(maximum);
            for (int index = 0; index < count; index++) {
                String key = "parameter." + index, direction = p.getProperty(key + ".direction", "IN");
                if (!direction.equals("IN")) statement.registerOutParameter(index + 1, jdbcOutType(p.getProperty(key + ".declaredType", "string")));
                if (!direction.equals("OUT")) setParameter(statement, index + 1, p.getProperty(key + ".type", "string"), p.getProperty(key + ".value"));
            }
            List<Object> sets = new ArrayList<>();
            boolean hasResult = statement.execute();
            while (true) {
                if (hasResult) {
                    try (ResultSet result = statement.getResultSet()) {
                        List<Object> rows = new ArrayList<>(); ResultSetMetaData metadata = result.getMetaData();
                        List<String> labels = resultColumnLabels(metadata);
                        while ((maximum == 0 || rows.size() < maximum) && result.next()) {
                            Map<String,Object> row = new LinkedHashMap<>();
                            for (int col = 1; col <= labels.size(); col++) row.put(labels.get(col - 1), sqlValue(result.getObject(col)));
                            rows.add(row);
                        }
                        sets.add(rows);
                    }
                } else if (statement.getUpdateCount() == -1) break;
                hasResult = statement.getMoreResults();
            }
            Map<String,Object> output = new LinkedHashMap<>();
            for (int index = 0; index < count; index++) {
                String key = "parameter." + index;
                if (!p.getProperty(key + ".direction", "IN").equals("IN")) output.put(p.getProperty(key + ".name", "Parameter" + (index + 1)), sqlValue(statement.getObject(index + 1)));
            }
            return map("resultSets", sets, "outParameters", output, "UnresolvedResultSets", new ArrayList<>());
        }
    }

    private static void bindJdbcParameters(PreparedStatement statement, Properties p, String prefix, String rowPrefix) throws SQLException {
        int count = integer(p, prefix + "parameterCount", 0);
        for (int index = 0; index < count; index++) {
            String key = prefix + rowPrefix + "parameter." + index;
            setParameter(statement, index + 1, p.getProperty(key + ".type", "string"), p.getProperty(key + ".value"));
        }
    }

    private static long addJdbcCount(long total, int count) throws SQLException {
        if (count == Statement.EXECUTE_FAILED) throw new SQLException("JDBC batch statement failed");
        return total < 0 || count < 0 ? Statement.SUCCESS_NO_INFO : total + count;
    }

    private static void setParameter(PreparedStatement statement, int index, String type, String value) throws SQLException {
        if ("null".equals(type)) statement.setObject(index, null);
        else if ("boolean".equals(type)) statement.setBoolean(index, Boolean.parseBoolean(value));
        else if ("integer".equals(type) || "long".equals(type)) statement.setLong(index, Long.parseLong(value));
        else if (Set.of("number", "decimal", "double", "float").contains(type)) statement.setBigDecimal(index, new java.math.BigDecimal(value));
        else if ("date".equals(type)) statement.setDate(index, java.sql.Date.valueOf(value));
        else if ("time".equals(type)) statement.setTime(index, java.sql.Time.valueOf(value));
        else if ("timestamp".equals(type) || "datetime".equals(type)) statement.setTimestamp(index, java.sql.Timestamp.valueOf(value.replace('T', ' ')));
        else if ("binary".equals(type)) statement.setBytes(index, Base64.getDecoder().decode(value));
        else statement.setString(index, value == null ? "" : value);
    }

    private static Object sqlValue(Object value) {
        if (value == null || value instanceof Number || value instanceof Boolean || value instanceof String) return value;
        if (value instanceof byte[]) return Base64.getEncoder().encodeToString((byte[]) value);
        if (value instanceof java.util.Date || value instanceof TemporalAccessor) return value.toString();
        if (value instanceof Clob) try { Clob clob = (Clob) value; return clob.getSubString(1, Math.toIntExact(clob.length())); } catch (SQLException ignored) {}
        return String.valueOf(value);
    }

    /** Method lookups per receiver class, method name and argument classes. A large
     * RFC table needs several calls per cell; scanning getMethods() each time
     * dominated the whole call. */
    private static final Map<List<Object>, Method> METHODS = new ConcurrentHashMap<>();

    private static Object invoke(Object target, String name, Object... args) throws Exception {
        Object[] signature = new Object[args.length + 2];
        signature[0] = target.getClass(); signature[1] = name;
        for (int index = 0; index < args.length; index++) signature[index + 2] = args[index] == null ? Void.class : args[index].getClass();
        List<Object> key = Arrays.asList(signature);
        Method method = METHODS.get(key);
        if (method == null) {
            method = findMethod(target, name, args);
            if (METHODS.size() < 5000) METHODS.put(key, method);
        }
        return method.invoke(target, args);
    }

    private static Method findMethod(Object target, String name, Object[] args) throws Exception {
        Method selected = null;
        for (Method method : target.getClass().getMethods()) {
            if (!compatible(method, name, args)) continue;
            selected = method;
            break;
        }
        if (selected == null) throw new NoSuchMethodException(target.getClass().getName() + "." + name + "/" + args.length);
        // Several JMS providers, including EMS, return package-private
        // implementation classes such as TibjmsxSessionImp. A public method on
        // that class is still inaccessible to callers in another package. Use
        // the equivalent method declared by its public JMS interface instead.
        Method callable = publicContractMethod(target.getClass(), name, args);
        if (callable != null) return callable;
        if (!selected.canAccess(target) && !selected.trySetAccessible()) {
            throw new IllegalAccessException("Cannot access " + selected + " through " + target.getClass().getName());
        }
        return selected;
    }

    private static boolean has(Object target, String name, Class<?>... types) {
        for (Method method : target.getClass().getMethods())
            if (method.getName().equals(name) && Arrays.equals(method.getParameterTypes(), types)) return true;
        return false;
    }

    private static String optionalString(Object target, String method) {
        if (target == null) return "";
        try {
            Object value = invoke(target, method);
            return value == null ? "" : String.valueOf(value);
        } catch (Exception ignored) {
            return "";
        }
    }

    private static String optionalStaticString(Class<?> target, String method) {
        try {
            Object value = target.getMethod(method).invoke(null);
            return value == null ? "" : String.valueOf(value);
        } catch (Exception ignored) {
            return "";
        }
    }

    private static Method publicContractMethod(Class<?> type, String name, Object[] args) {
        Set<Class<?>> visited = new HashSet<>();
        Deque<Class<?>> contracts = new ArrayDeque<>();
        Class<?> current = type;
        while (current != null) {
            contracts.addAll(Arrays.asList(current.getInterfaces()));
            current = current.getSuperclass();
        }
        while (!contracts.isEmpty()) {
            Class<?> contract = contracts.removeFirst();
            if (!visited.add(contract)) continue;
            contracts.addAll(Arrays.asList(contract.getInterfaces()));
            if (!Modifier.isPublic(contract.getModifiers())) continue;
            for (Method method : contract.getMethods()) if (compatible(method, name, args)) return method;
        }
        return null;
    }

    private static boolean compatible(Method method, String name, Object[] args) {
        if (!method.getName().equals(name) || method.getParameterCount() != args.length) return false;
        Class<?>[] types = method.getParameterTypes();
        for (int index = 0; index < args.length; index++) {
            if (args[index] != null && !wrap(types[index]).isAssignableFrom(wrap(args[index].getClass()))) return false;
        }
        return true;
    }

    private static Class<?> wrap(Class<?> type) {
        if (!type.isPrimitive()) return type;
        if (type == int.class) return Integer.class; if (type == long.class) return Long.class; if (type == boolean.class) return Boolean.class;
        if (type == double.class) return Double.class; if (type == float.class) return Float.class; if (type == short.class) return Short.class;
        if (type == byte.class) return Byte.class; if (type == char.class) return Character.class; return type;
    }

    private static void close(Object target) { if (target != null) try { invoke(target, "close"); } catch (Exception ignored) {} }
    private static void copyHeader(Map<String,Object> out, Object message, String key, String getter) { try { out.put(key, invoke(message, getter)); } catch (Exception ignored) {} }
    private static void setIfPresent(Object target, String method, Properties p, String key) throws Exception { if (!p.getProperty(key, "").isBlank()) invoke(target, method, p.getProperty(key)); }
    private static String required(Properties p, String key) { String value = p.getProperty(key, "").trim(); if (value.isEmpty()) throw new IllegalArgumentException(key + " is required"); return value; }
    private static boolean bool(Properties p, String key, boolean fallback) { String value = p.getProperty(key); return value == null || value.isBlank() ? fallback : Set.of("true", "1", "yes", "on").contains(value.toLowerCase(Locale.ROOT)); }
    private static int integer(Properties p, String key, int fallback) { try { return Integer.parseInt(p.getProperty(key, String.valueOf(fallback))); } catch (NumberFormatException ignored) { return fallback; } }
    private static long number(Properties p, String key, long fallback) { try { return Long.parseLong(p.getProperty(key, String.valueOf(fallback))); } catch (NumberFormatException ignored) { return fallback; } }
    private static String emptyToNull(String value) { return value == null || value.isBlank() ? null : value; }
    private static void put(Map<String,String> target, String key, String value) { if (value != null && !value.isBlank()) target.put(key, value); }
    private static void put(Properties target, String key, String value) { if (value != null && !value.isBlank()) target.setProperty(key, value); }
    private static Map<String,Object> map(Object... values) { Map<String,Object> result = new LinkedHashMap<>(); for (int i=0; i<values.length; i+=2) result.put(String.valueOf(values[i]), values[i+1]); return result; }

    // Only ASCII leaves the JVM: no console code page, no line reader and no half of an emoji can change a character.
    private static final char[] HEX = "0123456789abcdef".toCharArray();
    private static String json(Object value) {
        if (value == null) return "null";
        // SAP CURR/QUAN/DEC values arrive as BigDecimal; never emit "1E+3" exponent notation.
        if (value instanceof java.math.BigDecimal) return ((java.math.BigDecimal) value).toPlainString();
        if (value instanceof Double && !Double.isFinite((Double) value) || value instanceof Float && !Float.isFinite((Float) value)) return json(String.valueOf(value));
        if (value instanceof Boolean || value instanceof Number) return String.valueOf(value);
        if (value instanceof Map<?,?>) { StringJoiner join = new StringJoiner(",", "{", "}"); for (Map.Entry<?,?> entry : ((Map<?,?>) value).entrySet()) join.add(json(String.valueOf(entry.getKey())) + ":" + json(entry.getValue())); return join.toString(); }
        if (value instanceof Iterable<?>) { StringJoiner join = new StringJoiner(",", "[", "]"); for (Object item : (Iterable<?>) value) join.add(json(item)); return join.toString(); }
        String text = String.valueOf(value); StringBuilder out = new StringBuilder("\"");
        for (char ch : text.toCharArray()) { if (ch == '\\' || ch == '"') out.append('\\').append(ch); else if (ch == '\n') out.append("\\n"); else if (ch == '\r') out.append("\\r"); else if (ch == '\t') out.append("\\t"); else if (ch < 32 || ch > 126) out.append("\\u").append(HEX[ch >> 12]).append(HEX[ch >> 8 & 15]).append(HEX[ch >> 4 & 15]).append(HEX[ch & 15]); else out.append(ch); }
        return out.append('"').toString();
    }
}
