package com.sap.conn.jco;

/** Test double for SAP JCo's AbapException: the key is the ABAP exception name. */
public class AbapException extends JCoException {
    public AbapException(String key, String message) {
        super(JCO_ERROR_ABAP_EXCEPTION, key, message);
    }
}
