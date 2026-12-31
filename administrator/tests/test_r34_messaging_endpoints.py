"""Round 34: Kafka, Pub/Sub, EMS, JMS and SAP connections in the connection map and endpoint checks."""
import unittest

from administrator.app.insight_topology import endpoints_of


def servers(kind, config, properties=None):
    return [(item["scheme"], item["host"], item["port"]) for item in endpoints_of({"type": kind, "config": config}, properties or {})[0]]


class MessagingEndpointTests(unittest.TestCase):
    def test_ems_uses_the_address_of_the_chosen_connection_factory(self):
        both = {"serverUrl": "tcp://localhost:7222", "jndiProviderUrl": "tibjmsnaming://ems1:7222,tibjmsnaming://ems2"}
        self.assertEqual(servers("ems", {**both, "connectionFactoryType": "Direct"}), [("tcp", "localhost", 7222)])
        self.assertEqual(servers("ems", {**both, "connectionFactoryType": "JNDI"}),
                         [("tibjmsnaming", "ems1", 7222), ("tibjmsnaming", "ems2", 7222)])
        self.assertEqual(servers("ems", {"serverUrl": "ssl://ems1"}), [("ssl", "ems1", 7243)])
        self.assertEqual(servers("jms", {**both, "provider": "JBoss EAP", "jndiProviderUrl": "http-remoting://eap"}),
                         [("http-remoting", "eap", 8080)])

    def test_pubsub_is_google_or_the_emulator(self):
        self.assertEqual(servers("pubsub", {"projectId": "p"}), [("https", "pubsub.googleapis.com", 443)])
        self.assertEqual(servers("pubsub", {"projectId": "p", "emulatorHost": "${properties.e}"}, {"e": "emu:8085"}), [("http", "emu", 8085)])
        self.assertEqual(endpoints_of({"type": "pubsub", "config": {"emulatorHost": "${properties.e}"}}, {}), ([], True))

    def test_sap_shows_the_server_and_the_gateway(self):
        self.assertEqual(servers("sap", {"applicationServerHost": "app", "systemNumber": "1", "gatewayHost": "gw", "gatewayService": "sapgw07"}),
                         [("sap", "app", 3301), ("sap", "gw", 3307)])
        self.assertEqual(servers("sap", {"applicationServerHost": "app", "messageServerHost": "ms", "systemNumber": "00"}), [("sap", "ms", 3600)])
        self.assertEqual(servers("sap", {"gatewayHost": "gw", "systemNumber": "02"}), [("sap", "gw", 3302)])

    def test_kafka_with_its_schema_registry(self):
        self.assertEqual(servers("kafka", {"bootstrapServers": "k1:9092,k2", "schemaRegistryUrl": "https://sr"}),
                         [("https", "sr", 443), ("tcp", "k1", 9092), ("tcp", "k2", 9092)])


if __name__ == "__main__":
    unittest.main()