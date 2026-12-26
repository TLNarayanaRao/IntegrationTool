import java.lang.reflect.*;
import java.sql.*;
import java.util.*;

/** A JDBC driver without a database: a query returns the session number and what happened in it. */
public class MiniJdbcDriver implements Driver {
    static int sessions;
    static { try { DriverManager.registerDriver(new MiniJdbcDriver()); } catch (SQLException error) { throw new RuntimeException(error); } }

    static Object defaults(Class<?> type) { return type == boolean.class ? (Object) false : type == int.class ? (Object) 0 : type == long.class ? (Object) 0L : null; }
    @SuppressWarnings("unchecked") static <T> T proxy(Class<T> type, InvocationHandler handler) {
        return (T) Proxy.newProxyInstance(MiniJdbcDriver.class.getClassLoader(), new Class[]{type}, handler);
    }

    public Connection connect(String url, Properties info) {
        if (!acceptsURL(url)) return null;
        String session = ProcessHandle.current().pid() + "-" + ++sessions;
        List<String> events = new ArrayList<>();
        return proxy(Connection.class, (self, method, values) -> {
            switch (method.getName()) {
                case "commit": case "rollback": events.add(method.getName()); return null;
                case "isValid": return true;
                case "prepareStatement": return statement(session, events, (String) values[0]);
                default: return defaults(method.getReturnType());
            }
        });
    }

    static PreparedStatement statement(String session, List<String> events, String sql) {
        return proxy(PreparedStatement.class, (self, method, values) -> {
            switch (method.getName()) {
                case "execute":
                    if (sql.contains("TIMEOUT")) throw new SQLTimeoutException("The query has timed out.");
                    if (sql.contains("FAIL")) throw new SQLException("Rejected");
                    events.add(sql.split(" ")[0]);
                    return sql.startsWith("SELECT");
                case "getUpdateCount": return 1;
                case "setTimestamp": case "setTime": case "setString": events.add(values[1].toString()); return null;
                case "getResultSet": return result(session + " " + String.join(",", events));
                default: return defaults(method.getReturnType());
            }
        });
    }

    static ResultSet result(String text) {
        int[] row = {0};
        ResultSetMetaData metadata = proxy(ResultSetMetaData.class, (self, method, values) -> {
            switch (method.getName()) {
                case "getColumnCount": return 1;
                case "getColumnLabel": return "seen";
                case "getColumnTypeName": return "varchar";
                default: return defaults(method.getReturnType());
            }
        });
        return proxy(ResultSet.class, (self, method, values) -> {
            switch (method.getName()) {
                case "getMetaData": return metadata;
                case "next": return row[0]++ == 0;
                case "getObject": return text;
                default: return defaults(method.getReturnType());
            }
        });
    }

    public boolean acceptsURL(String url) { return url.startsWith("jdbc:mini:"); }
    public DriverPropertyInfo[] getPropertyInfo(String url, Properties info) { return new DriverPropertyInfo[0]; }
    public int getMajorVersion() { return 1; }
    public int getMinorVersion() { return 0; }
    public boolean jdbcCompliant() { return false; }
    public java.util.logging.Logger getParentLogger() { return null; }
}
