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

    /** A writable JCo parameter list, structure or table: `fields` maps each name to null (scalar), 'S' or 'T' children. */
    public static final class Record {
        final Map<String, Object> fields = new LinkedHashMap<>();
        final Map<String, Object> shape;
        final List<Record> rows = new ArrayList<>();
        int row = -1;
        Record(Map<String, Object> shape) { this.shape = shape; }
        private Record target() { return row >= 0 ? rows.get(row) : this; }
        public Meta getMetaData() { return new Meta(shape.keySet().toArray(new String[0])); }
        public int getNumRows() { return rows.size(); }
        public void appendRow() { rows.add(new Record(shape)); row = rows.size() - 1; }
        public void setRow(int index) { row = index; }
        @SuppressWarnings("unchecked") private Record child(String name) {
            return (Record) target().fields.computeIfAbsent(name, key -> new Record((Map<String, Object>) shape.get(key)));
        }
        public Record getStructure(String name) { return child(name); }
        public Record getTable(String name) { return child(name); }
        public void setValue(String name, Object value) { target().fields.put(name, value); }
        public void setValue(int index, Object value) { target().fields.put("line", value); }
        Object plain() {
            if (!rows.isEmpty()) { List<Object> all = new ArrayList<>(); for (Record item : rows) all.add(item.plain()); return all; }
            Map<String, Object> out = new TreeMap<>();
            fields.forEach((name, value) -> out.put(name, value instanceof Record ? ((Record) value).plain() : value));
            return out;
        }
    }

    public static final class Function {
        final Record imports, tables;
        Function(Record imports, Record tables) { this.imports = imports; this.tables = tables; }
        public Record getImportParameterList() { return imports; }
        public Record getChangingParameterList() { return null; }
        public Record getTableParameterList() { return tables; }
    }

    private static Map<String, Object> shape(Object... values) {
        Map<String, Object> result = new LinkedHashMap<>();
        for (int index = 0; index < values.length; index += 2) result.put((String) values[index], values[index + 1]);
        return result;
    }

    private static void parameters(Class<?> bridge, Map<String, Object> output) throws Exception {
        Method fillTables = bridge.getDeclaredMethod("fillTables", Object.class, Properties.class);
        fillTables.setAccessible(true);
        Record imports = new Record(shape("HEADER", shape("VBELN", null, "ITEMS", shape("MATNR", null, "TEXTS", shape("T", null))), "IT_IDS", shape("line", null), "IT_ROWS", shape("A", null)));
        Record tables = new Record(shape("OPTIONS", shape("TEXT", null)));
        Properties values = new Properties();
        values.setProperty("cell.HEADER>ITEMS>#0>MATNR", "A");
        values.setProperty("cell.HEADER>ITEMS>#0>TEXTS>#1>T", "second");
        values.setProperty("cell.HEADER>ITEMS>#1>MATNR", "B");
        values.setProperty("cell.IT_IDS>#1", "8");
        values.setProperty("cell.IT_IDS>#0", "7");
        for (int index = 0; index < 12; index++) values.setProperty("tableArg.OPTIONS." + index + ".TEXT", "row" + index);
        values.setProperty("tableArg.IT_ROWS.0.A", "1");
        fillTables.invoke(null, new Function(imports, tables), values);
        output.put("imports", imports.plain());
        output.put("tables", tables.plain());
        values.setProperty("tableArg.MISSING.0.A", "1");
        try { fillTables.invoke(null, new Function(imports, tables), values); }
        catch (java.lang.reflect.InvocationTargetException error) { output.put("missing", error.getCause().getMessage()); }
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
        parameters(bridge, output);
        System.out.println(json.invoke(null, output));
    }
}
