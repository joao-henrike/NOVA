import hashlib
import json
import pathlib
import sys
import unittest
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[2]/"scripts"))
import publish_monitoring_images as p

ACCOUNT="123456789012"
REGION="us-east-1"
ID="sha256:"+"a"*64


class WrapperPublicationTests(unittest.TestCase):
    def response(self,config=ID):
        raw=json.dumps({"schemaVersion":2,"mediaType":"application/vnd.oci.image.manifest.v1+json","config":{"digest":config},"layers":[]})
        return {"images":[{"imageManifest":raw,"imageId":{"imageDigest":"sha256:"+hashlib.sha256(raw.encode()).hexdigest()}}],"failures":[]}

    def test_scope_isolation(self):
        p.check_scope(ACCOUNT,"222222222222",REGION)
        with self.assertRaises(ValueError):p.check_scope(ACCOUNT,ACCOUNT,REGION)

    def test_exact_remote_config(self):
        response=self.response()
        self.assertEqual(p.remote_image(response,ID),response["images"][0]["imageId"]["imageDigest"])
        with self.assertRaises(ValueError):p.remote_image(response,"sha256:"+"b"*64)

    def test_manifest_hash_rejected(self):
        response=self.response()
        response["images"][0]["imageManifest"]+=" "
        with self.assertRaises(ValueError):p.remote_image(response,ID)

    def test_missing_is_not_permission_failure(self):
        self.assertIsNone(p.remote_image({"images":[],"failures":[{"failureCode":"ImageNotFound"}]},ID))
        with self.assertRaises(ValueError):
            p.remote_image({"images":[],"failures":[{"failureCode":"AccessDenied"}]},ID)

    def test_repo_immutable_scope(self):
        name,url=p.repository(ACCOUNT,REGION,"grafana")
        item={"registryId":ACCOUNT,"repositoryName":name,"repositoryUri":url,
              "repositoryArn":f"arn:aws:ecr:{REGION}:{ACCOUNT}:repository/{name}",
              "imageTagMutability":"IMMUTABLE","imageScanningConfiguration":{"scanOnPush":True}}
        self.assertEqual(p.validate_repo(item,ACCOUNT,REGION,"grafana"),item["repositoryArn"])
        item["imageTagMutability"]="MUTABLE"
        with self.assertRaises(ValueError):p.validate_repo(item,ACCOUNT,REGION,"grafana")
