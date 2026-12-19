import java.lang.reflect.Method;
import java.util.*;

/** Exercises the SAP parts of MinaJavaBridge against the JCo test doubles in fixtures/sapjco. */
public final class SapJcoBridgeHarness {
    public static final class Meta {
        private final String[] names;
        Meta(String... names) { this.names = names; }
        public int getFieldCount() { return names.length; }
        public String getName(int index) { return names[index]; }
    }

    /** A JCoTable-like record: rows, metadata, getValue/getString on the current row. */
    public static final class Table {
        private final List<Map<String, Object>> rows;
        private int row;
        Table(List<Map<String, Object>> rows) { this.rows = rows; }
        public int getNumRows() { return rows.size(); }
        public void setRow(int index) { row = index; }
        public Meta getMetaData() { return new Meta(rows.isEmpty() ? new String[0] : rows.get(0).keySet().toArray(new String[0])); }
        public Object getValue(String name) { return rows.get(row).get(name); }
        public String getString(String name) {
            Object value = getValue(name);
            if (value instanceof Date) return new java.text.SimpleDateFormat("yyyy-MM-dd").format((Date) value);
            return String.valueOf(value);
        }
    }

    /** A JCoStructure-like record with a nested table field. */
    public static final class Structure {
        private final Map<String, Object> values;
        Structure(Map<String, Object> values) { this.values = values; }
        public Meta getMetaData() { return new Meta(values.keySet().toArray(new String[0])); }
        public Object getValue(String name) { return values.get(name); }
        public String getString(String name) { return String.valueOf(values.get(name)); }
    }

    public static void main(String[] args) throws Exception {
        Class<?> bridge = Class.forName("com.mina.bridge.MinaJavaBridge");
        Method putError = bridge.getDeclaredMethod("putError", Map.class, Throwable.class);
        Method returnFailed = bridge.getDeclaredMethod("bapiReturnFailed", Map.class);
        Method jsonValue = bridge.getDeclaredMethod("jsonValue", Object.class);
        Method json = bridge.getDeclaredMethod("json", Object.class);
        for (Method method : List.of(putError, returnFailed, jsonValue, json)) method.setAccessible(true);

        Map<String, Object> output = new LinkedHashMap<>();
        Map<String, Object> abap = new LinkedHashMap<>();
        putError.invoke(null, abap, new com.sap.conn.jco.AbapException("TABLE_NOT_AVAILABLE", "Table not available"));
        output.put("abap", abap);
        Map<String, Object> logon = new LinkedHashMap<>();
        putError.invoke(null, logon, new java.lang.reflect.InvocationTargetException(
                new com.sap.conn.jco.JCoException(com.sap.conn.jco.JCoException.JCO_ERROR_LOGON_FAILURE, "RFC_ERROR_LOGON_FAILURE", "Name or password is incorrect")));
        output.put("logon", logon);
        Map<String, Object> plain = new LinkedHashMap<>();
        putError.invoke(null, plain, new IllegalStateException("not SAP"));
        output.put("plain", plain);

        Map<String, Object> failed = Map.of("tables", Map.of("RETURN", List.of(Map.of("TYPE", "S"), Map.of("TYPE", "E", "MESSAGE", "x"))));
        Map<String, Object> passed = Map.of("exports", Map.of("RETURN", Map.of("TYPE", "W")));
        output.put("returnFailed", returnFailed.invoke(null, failed));
        output.put("returnPassed", returnFailed.invoke(null, passed));

        Map<String, Object> first = new LinkedHashMap<>();
        first.put("POSNR", "000010");
        first.put("EDATU", new GregorianCalendar(2024, Calendar.JANUARY, 15).getTime());
        Map<String, Object> second = new LinkedHashMap<>(first);
        second.put("POSNR", "000020");
        Map<String, Object> header = new LinkedHashMap<>();
        header.put("VBELN", "4711");
        header.put("AMOUNT", new java.math.BigDecimal("1E+3"));
        header.put("ITEMS", new Table(new ArrayList<>(List.of(first, second))));
        output.put("structure", jsonValue.invoke(null, new Structure(header)));
        System.out.println(json.invoke(null, output));
    }
}
