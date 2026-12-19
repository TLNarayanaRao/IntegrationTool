package com.sap.conn.jco;

/** Test double for SAP JCo's JCoException: group constants, getGroup and getKey only. */
public class JCoException extends Exception {
    public static final int JCO_ERROR_COMMUNICATION = 102;
    public static final int JCO_ERROR_LOGON_FAILURE = 103;
    public static final int JCO_ERROR_SYSTEM_FAILURE = 104;
    public static final int JCO_ERROR_ABAP_EXCEPTION = 123;
    private final int group;
    private final String key;

    public JCoException(int group, String key, String message) {
        super(message);
        this.group = group;
        this.key = key;
    }

    public int getGroup() { return group; }
    public String getKey() { return key; }
    public String getMessageClass() { return "V1"; }
    public String getMessageNumber() { return "311"; }
    public String getMessageType() { return "E"; }
}
