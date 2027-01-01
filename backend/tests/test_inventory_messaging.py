"""Kafka, Pub/Sub, EMS, JMS, AMQP, SAP and web starters answer the same in every area."""
import unittest

from tests import inventory_cases as cases
from tests.test_inventory_core import check


class MessagingInventory(unittest.TestCase):
    maxDiff = None

    def test_send_receive_and_request_reply(self):
        check(self, [*cases.messaging_flows(), *cases.request_flows()])

    def test_message_starters_take_what_was_published(self):
        check(self, [cases.publisher(), *cases.event_flows()])

    def test_sap_and_web_starters(self):
        check(self, [*cases.sap_flows(), *cases.inbound_flows()])
