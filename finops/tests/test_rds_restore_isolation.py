import pathlib
import sys
import unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/"scripts"))
import rds_restore_execute as e
import rds_restore_status as s

class IsolationTests(unittest.TestCase):
    def tables(self):
        return [{"VpcId":"vpc-sandbox","RouteTableId":"rtb-main","Associations":[{"Main":True}],
                 "Routes":[{"GatewayId":"local","State":"active","DestinationCidrBlock":"10.0.0.0/16"}]}]

    def test_local_only(self):
        self.assertEqual(e.isolated_routes(self.tables(),"vpc-sandbox",["subnet-a"]),{"subnet-a":"rtb-main"})

    def test_external_route_rejected(self):
        for key in ("GatewayId","NatGatewayId","TransitGatewayId","VpcPeeringConnectionId"):
            rows=self.tables()
            rows[0]["Routes"].append({key:"outside","State":"active","DestinationCidrBlock":"0.0.0.0/0"})
            with self.assertRaises(ValueError):e.isolated_routes(rows,"vpc-sandbox",["subnet-a"])

    def test_missing_main_rejected(self):
        rows=self.tables()
        rows[0]["Associations"]=[]
        with self.assertRaises(ValueError):e.isolated_routes(rows,"vpc-sandbox",["subnet-a"])

class RestoreStatusTests(unittest.TestCase):
    def db(self):
        return {"DBInstanceIdentifier":"nova-restore-test","DBInstanceArn":"arn:aws:rds:us-east-1:123456789012:db:nova-restore-test",
                "DbiResourceId":"db-TEST","Engine":"postgres","EngineVersion":"16.13","PubliclyAccessible":False,
                "StorageEncrypted":True,"DeletionProtection":True,"DBSubnetGroup":{"VpcId":"vpc-sandbox","DBSubnetGroupName":"sandbox"},
                "VpcSecurityGroups":[{"VpcSecurityGroupId":"sg-test"}],"DBInstanceStatus":"available",
                "Endpoint":{"Address":"test.example.us-east-1.rds.amazonaws.com","Port":5432}}

    def check(self,db):
        return s.inspect(db,"123456789012","us-east-1","nova-restore-test","db-TEST","vpc-sandbox","sg-test","sandbox")

    def test_available_not_data_proof(self):
        result=self.check(self.db())
        self.assertEqual(result["status"],"AVAILABLE_METADATA_ONLY")
        self.assertEqual(result["data_validation"],"PENDING")

    def test_wrong_identity_or_public_rejected(self):
        for key,value in (("DbiResourceId","db-other"),("PubliclyAccessible",True),("DeletionProtection",False)):
            db=self.db()
            db[key]=value
            with self.assertRaises(ValueError):self.check(db)
