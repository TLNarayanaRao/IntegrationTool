"""Round 38: the servers of database connections, as the runtime reads the same settings."""
import unittest

from administrator.app.insight_topology import endpoint_key, endpoints_of


class DatabaseEndpoints(unittest.TestCase):
    def keys(self, **config):
        return [endpoint_key(item) for item in endpoints_of({'type': 'jdbc', 'config': config}, {'db.host': 'prod1'})[0]]

    def test_oracle(self):
        for url, expected in {
            'jdbc:oracle:thin:@db1:1522/svc': ['oracle://db1:1522'],
            'jdbc:oracle:thin:@db1:1522:SID': ['oracle://db1:1522'],
            'jdbc:oracle:thin:@//db1/svc': ['oracle://db1:1521'],
            'jdbc:oracle:thin:@tcps://db1:2484/svc?x=1': ['oracle://db1:2484'],
            'jdbc:oracle:thin:@//h1:1522,h2/svc': ['oracle://h1:1522', 'oracle://h2:1521'],
            'jdbc:oracle:thin:@(DESCRIPTION=(ADDRESS_LIST=(ADDRESS=(PROTOCOL=TCP)(HOST=r1)(PORT=1523))(ADDRESS=(PROTOCOL=TCP)(HOST = r2)(PORT = 1524)))(CONNECT_DATA=(SERVICE_NAME=s)))':
                ['oracle://r1:1523', 'oracle://r2:1524'],
            'db1:1522/svc': ['oracle://db1:1522'],
        }.items():
            with self.subTest(url):
                self.assertEqual(self.keys(driver='oracle', url=url), expected)

    def test_sql_server(self):
        for url, expected in {
            'jdbc:sqlserver://db1:1434;databaseName=x': ['sqlserver://db1:1434'],
            'jdbc:sqlserver://db1\\INST:1435;databaseName=x': ['sqlserver://db1:1435'],
            'jdbc:sqlserver://db1\\INST;databaseName=x': ['sqlserver://db1:'],
            'jdbc:sqlserver://;serverName=db1;portNumber=1500': ['sqlserver://db1:1500'],
            'jdbc:sqlserver://db1;databaseName=x': ['sqlserver://db1:1433'],
            'Server=db1,1444;Database=x': ['sqlserver://db1:1444'],
        }.items():
            with self.subTest(url):
                self.assertEqual(self.keys(driver='sqlserver', url=url), expected)
        self.assertEqual(self.keys(driver='sqlserver', host='db1\\INST', port='1435'), ['sqlserver://db1:1435'])
        self.assertEqual(self.keys(url='jdbc:jtds:sqlserver://h1:1433/db'), ['sqlserver://h1:1433'])

    def test_host_fields_use_the_usual_port_of_the_database(self):
        for driver, port in {'postgresql': 5432, 'mysql': 3306, 'oracle': 1521, 'sqlserver': 1433, 'db2': 50000}.items():
            self.assertEqual(self.keys(driver=driver, host='${properties.db.host}', port=''), [f'{driver}://prod1:{port}'])
        self.assertEqual(self.keys(driver='databricks', serverHostname='adb.azuredatabricks.net', httpPath='/x'), ['databricks://adb.azuredatabricks.net:443'])
        self.assertEqual(self.keys(driver='sqlite', url='C:/a.db', host='left-over'), [])

    def test_the_setting_that_the_runtime_uses(self):
        self.assertEqual(self.keys(driver='mysql', host='used', url='jdbc:mysql://ignored/db'), ['mysql://used:3306'])
        self.assertEqual(self.keys(driver='postgresql', host='ignored', url='jdbc:postgresql://used/db'), ['postgresql://used:5432'])
        self.assertEqual(self.keys(driver='mysql', url='jdbc:mysql:loadbalance://h1:3307,h2/db'), ['mysql://h1:3307', 'mysql://h2:3306'])


if __name__ == '__main__':
    unittest.main()
