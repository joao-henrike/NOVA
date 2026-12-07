import os
import pathlib
import sys
import unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/"scripts"))
import rds_restore_sql_probe as p

class FixtureTests(unittest.TestCase):
    def test_seeded_fixture(self):
        self.assertEqual(p.fixture("test",2),p.fixture("test",2))
        self.assertNotEqual(p.digest(p.fixture("test",2)),p.digest(p.fixture("other",2)))
        with self.assertRaises(ValueError):p.fixture("test",10001)

    def test_group_only_ingress(self):
        account="123456789012"
        base={"OwnerId":account,"VpcId":"vpc-test"}
        probe={**base,"GroupId":"sg-probe","Tags":[{"Key":"Project","Value":"NOVA"},{"Key":"Environment","Value":"restore-sandbox"},{"Key":"Component","Value":"restore-probe"}]}
        group={**base,"GroupId":"sg-db","IpPermissions":[{"IpProtocol":"tcp","FromPort":5432,"ToPort":5432,
                "UserIdGroupPairs":[{"GroupId":"sg-probe","UserId":account}]}]}
        p.check_ingress(group,probe,account,"vpc-test")
        group["IpPermissions"][0]["IpRanges"]=[{"CidrIp":"0.0.0.0/0"}]
        with self.assertRaises(ValueError):p.check_ingress(group,probe,account,"vpc-test")

    @unittest.skipUnless(os.getenv("NOVA_SQL_FIXTURE_CI")=="1","Requires disposable PostgreSQL CI service")
    def test_postgresql_real_fixture_and_tamper(self):
        import psycopg
        with psycopg.connect(host="127.0.0.1",port=5432,dbname=os.environ["DB_NAME"],user=os.environ["DB_USER"],
                             password=os.environ["DB_PASSWORD"],autocommit=True) as conn:
            conn.execute("CREATE SCHEMA nova_restore_probe")
            try:
                conn.execute("CREATE TABLE nova_restore_probe.fixture (id bigint PRIMARY KEY,payload text NOT NULL)")
                with conn.cursor() as cursor:
                    cursor.executemany("INSERT INTO nova_restore_probe.fixture VALUES (%s,%s)",p.fixture("ci",3))
                self.assertEqual(p.read_fixture(conn,"ci",3)["rows"],3)
                conn.execute("UPDATE nova_restore_probe.fixture SET payload='changed' WHERE id=1")
                with self.assertRaises(ValueError):p.read_fixture(conn,"ci",3)
            finally:
                conn.execute("DROP SCHEMA nova_restore_probe CASCADE")
