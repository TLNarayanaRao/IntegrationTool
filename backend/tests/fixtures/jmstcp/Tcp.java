package fixture;
import java.io.*; import java.net.*; import java.util.*; import java.nio.charset.StandardCharsets;
/** Small JMS-like provider; its broker is broker.py. Interfaces have the JMS names. */
public class Tcp {
    public interface Destination {}
    public interface Queue extends Destination { String getQueueName(); }
    public interface Topic extends Destination { String getTopicName(); }
    public interface ExceptionListener { void onException(Exception e); }
    public interface Message { } public interface TextMessage extends Message { String getText(); }
    public interface BytesMessage extends Message { long getBodyLength(); int readBytes(byte[] b); void writeBytes(byte[] b); }
    public interface MapMessage extends Message { Enumeration<String> getMapNames(); Object getObject(String n); }
    public interface StreamMessage extends Message { Object readObject() throws MessageEOFException; }
    public static class MessageEOFException extends Exception { }
    public static class InvalidClientIDException extends Exception { InvalidClientIDException(String m) { super(m); } }
    public static class Q implements Queue, Serializable { final String n; Q(String n) { this.n = n; } public String getQueueName() { return n; } public String toString() { return "Queue[" + n + "]"; } public void delete() {} }
    public static class T implements Topic, Serializable { final String n; T(String n) { this.n = n; } public String getTopicName() { return n; } public String toString() { return "Topic[" + n + "]"; } }
    static String name(Object d) { return d instanceof Q ? "q:" + ((Q) d).n : "t:" + ((T) d).n; }

    public static class Factory {
        final String host; final int port;
        public Factory(String url) { String[] p = url.replace("tcp://", "").split(":"); host = p[0]; port = Integer.parseInt(p[1]); }
        public Connection createConnection() throws Exception { return new Connection(host, port); }
        public Connection createConnection(String u, String p) throws Exception { return createConnection(); }
    }
    public static class Ctx implements javax.naming.spi.InitialContextFactory {
        public javax.naming.Context getInitialContext(Hashtable<?, ?> env) {
            return (javax.naming.Context) java.lang.reflect.Proxy.newProxyInstance(Ctx.class.getClassLoader(), new Class<?>[]{javax.naming.Context.class}, (p, m, a) -> {
                if (m.getName().equals("lookup")) {
                    String n = String.valueOf(a[0]);
                    if (n.equals("cf")) return new Factory(String.valueOf(env.get(javax.naming.Context.PROVIDER_URL)));
                    if (n.startsWith("jms/queue/")) return new Q("phys." + n.substring(10));
                    throw new javax.naming.NameNotFoundException(n);
                }
                return null;
            });
        }
    }
    public static class Connection {
        final Socket s; final BufferedReader in; final Writer out; int sessions; volatile ExceptionListener listener;
        Connection(String h, int p) throws Exception { s = new Socket(h, p); s.setTcpNoDelay(true);
            in = new BufferedReader(new InputStreamReader(s.getInputStream(), StandardCharsets.US_ASCII)); out = new OutputStreamWriter(s.getOutputStream(), StandardCharsets.US_ASCII); }
        synchronized String call(String line) throws Exception { out.write(line + "\n"); out.flush(); String r = in.readLine(); if (r == null) throw new IOException("connection closed"); if (r.startsWith("ERR ")) throw new Exception(r.substring(4)); return r; }
        public void setClientID(String id) throws Exception { try { call("CLIENT " + id); } catch (Exception e) { throw new InvalidClientIDException(e.getMessage()); } }
        public void setExceptionListener(ExceptionListener l) { listener = l; }
        public void start() {} public void close() throws Exception { s.close(); }
        public synchronized Session createSession(boolean t, int mode) { return new Session(this, ++sessions, mode); }
    }
    public static class Session {
        final Connection c; final int id, mode; Session(Connection c, int id, int mode) { this.c = c; this.id = id; this.mode = mode; }
        public Queue createQueue(String n) { return new Q(n); } public Topic createTopic(String n) { return new T(n); }
        public Queue createTemporaryQueue() { return new Q("tmp." + UUID.randomUUID()); }
        public Producer createProducer(Destination d) { return new Producer(this, d); }
        public Consumer createConsumer(Destination d) throws Exception { return createConsumer(d, null); }
        public Consumer createConsumer(Destination d, String sel) throws Exception { String src = name(d); if (d instanceof T) { src = "q:sub." + UUID.randomUUID(); c.call("SUB " + src + " " + name(d)); } return new Consumer(this, src, sel); }
        public Consumer createSharedConsumer(Topic d, String n, String sel) throws Exception { c.call("SUB q:shared." + n + " " + name(d)); return new Consumer(this, "q:shared." + n, sel); }
        public Consumer createSharedDurableConsumer(Topic d, String n, String sel) throws Exception { return createSharedConsumer(d, n, sel); }
        public Consumer createDurableSubscriber(Topic d, String n, String sel, boolean nl) throws Exception { c.call("SUB q:dur." + n + " " + name(d)); return new Consumer(this, "q:dur." + n, sel); }
        public Text createTextMessage(String t) { Text m = new Text(); m.body = t; return m; } public Msg createMessage() { return new Msg(); }
        public Bytes createBytesMessage() { return new Bytes(); } public MapM createMapMessage() { return new MapM(); } public Stream createStreamMessage() { return new Stream(); }
        public void recover() throws Exception { c.call("RECOVER " + id); } public void close() throws Exception { c.call("RECOVER " + id); }
    }
    public static class Producer {
        final Session s; final Destination d; int mode, pri; long ttl; Producer(Session s, Destination d) { this.s = s; this.d = d; }
        public void setDeliveryMode(int v) { mode = v; } public void setPriority(int v) { pri = v; } public void setTimeToLive(long v) { ttl = v; } public void close() {}
        public void send(Message x) throws Exception { Msg m = (Msg) x; m.id = "ID:" + UUID.randomUUID(); m.ts = System.currentTimeMillis(); m.mode = mode; m.pri = pri; m.exp = ttl;
            ByteArrayOutputStream b = new ByteArrayOutputStream(); try (ObjectOutputStream o = new ObjectOutputStream(b)) { o.writeObject(m); }
            s.c.call("SEND " + name(d) + " " + (m.corr == null ? "-" : Base64.getEncoder().encodeToString(m.corr.getBytes(StandardCharsets.UTF_8))) + " " + Base64.getEncoder().encodeToString(b.toByteArray())); }
    }
    public static class Consumer {
        final Session s; final String src, sel; Consumer(Session s, String src, String sel) { this.s = s; this.src = src; this.sel = sel; }
        public Msg receiveNoWait() throws Exception { return take(); } public void close() {}
        public Msg receive(long ms) throws Exception { long end = System.currentTimeMillis() + ms; while (true) { Msg m = take(); if (m != null || (ms > 0 && System.currentTimeMillis() >= end)) return m; Thread.sleep(10); } }
        Msg take() throws Exception {
            String corr = sel != null && sel.startsWith("JMSCorrelationID = '") ? Base64.getEncoder().encodeToString(sel.substring(20, sel.length() - 1).replace("''", "'").getBytes(StandardCharsets.UTF_8)) : "-";
            String r = s.c.call("RECV " + s.id + " " + src + " " + corr); if (r.equals("NONE")) return null;
            String[] p = r.split(" "); Msg m; try (ObjectInputStream i = new ObjectInputStream(new ByteArrayInputStream(Base64.getDecoder().decode(p[2])))) { m = (Msg) i.readObject(); }
            m.redelivered = p[1].equals("1"); m.s = s; if (s.mode != 2) s.c.call("ACK " + s.id); return m; }
    }
    public static class Msg implements Message, Serializable {
        transient Session s; String id, corr, type; long ts, exp; int mode, pri; boolean redelivered; Object body, reply; LinkedHashMap<String, Object> props = new LinkedHashMap<>();
        public String getJMSMessageID() { return id; } public String getJMSCorrelationID() { return corr; } public void setJMSCorrelationID(String v) { corr = v; }
        public Object getJMSReplyTo() { return reply; } public void setJMSReplyTo(Destination d) { reply = d; } public String getJMSType() { return type; } public void setJMSType(String v) { type = v; }
        public long getJMSTimestamp() { return ts; } public int getJMSPriority() { return pri; } public int getJMSDeliveryMode() { return mode; } public long getJMSExpiration() { return exp; } public boolean getJMSRedelivered() { return redelivered; }
        public Enumeration<String> getPropertyNames() { return Collections.enumeration(props.keySet()); } public Object getObjectProperty(String n) { return props.get(n); }
        public void setStringProperty(String n, String v) { props.put(n, v); } public void setIntProperty(String n, int v) { props.put(n, v); } public void setLongProperty(String n, long v) { props.put(n, v); }
        public void setBooleanProperty(String n, boolean v) { props.put(n, v); } public void setDoubleProperty(String n, double v) { props.put(n, v); }
        public void acknowledge() throws Exception { s.c.call("ACK " + s.id); }
    }
    public static class Text extends Msg implements TextMessage { public String getText() { return (String) body; } }
    public static class Bytes extends Msg implements BytesMessage { public long getBodyLength() { return body == null ? 0 : ((byte[]) body).length; } public int readBytes(byte[] b) { System.arraycopy(body, 0, b, 0, b.length); return b.length; } public void writeBytes(byte[] b) { body = b; } }
    public static class MapM extends Msg implements MapMessage { LinkedHashMap<String, Object> m = new LinkedHashMap<>(); public Enumeration<String> getMapNames() { return Collections.enumeration(m.keySet()); } public Object getObject(String n) { return m.get(n); }
        public void setString(String n, String v) { m.put(n, v); } public void setInt(String n, int v) { m.put(n, v); } public void setLong(String n, long v) { m.put(n, v); } public void setBoolean(String n, boolean v) { m.put(n, v); } public void setDouble(String n, double v) { m.put(n, v); } public void setBytes(String n, byte[] v) { m.put(n, v); } }
    public static class Stream extends Msg implements StreamMessage { ArrayList<Object> l = new ArrayList<>(); int at; public Object readObject() throws MessageEOFException { if (at >= l.size()) throw new MessageEOFException(); return l.get(at++); }
        public void writeString(String v) { l.add(v); } public void writeInt(int v) { l.add(v); } public void writeLong(long v) { l.add(v); } public void writeBoolean(boolean v) { l.add(v); } public void writeDouble(double v) { l.add(v); } public void writeBytes(byte[] v) { l.add(v); } }
}
