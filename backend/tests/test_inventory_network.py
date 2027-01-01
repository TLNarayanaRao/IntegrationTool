"""HTTP, API, file transfer, AWS, mail, directory, MQTT and HL7 activities against local servers, in every area."""
import unittest

from tests.inventory_servers import Servers
from tests.test_inventory_core import check


class NetworkInventory(unittest.TestCase):
    maxDiff = None

    def test_networked_activities(self):
        with Servers() as servers:
            check(self, servers.flows(), servers.resources)
