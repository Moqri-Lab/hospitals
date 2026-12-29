#!/usr/bin/env python3
"""Test copying one file from the project's S3 bucket to Harvard Dataverse.

Collection: https://dataverse.harvard.edu/dataverse/hospital-price-transparency
Bucket:     s3://hospital-price-transparency-uploads (us-east-1)

What it does:
  1. Downloads one object (--s3-key) from the bucket. Put the test file in
     S3 first, e.g. under dataverse-test/; this script does not upload to S3.
  2. Checks the Dataverse token and prints the signed-in user.
  3. Creates a DRAFT dataset "Upload test (delete me)" in the collection, or
     reuses one given with --dataset-pid.
  4. Adds the file to the draft and lists the draft's files to confirm.
  5. With --cleanup: deletes the draft dataset (the S3 object is left alone).

It never publishes anything. Drafts are visible only to collection admins and
can be deleted.

Needs:
  DATAVERSE_API_TOKEN   from https://dataverse.harvard.edu (your name >
                        API Token), with permission to add datasets here.
  AWS credentials       any key that can read the bucket (for example one of
                        the hpt-uploader keys, or AWS CloudShell).
  pip install boto3 requests

Examples:
  python3 scripts/dataverse_test_upload.py --s3-key dataverse-test/test.csv \
      --contact-email you@example.org
  python3 scripts/dataverse_test_upload.py --s3-key dataverse-test/test.csv \
      --contact-email you@example.org --cleanup
  python3 scripts/dataverse_test_upload.py --s3-key dataverse-test/test.csv \
      --dataset-pid doi:10.7910/DVN/XXXX
"""
import argparse
import json
import os
import sys
import tempfile

import boto3
import requests

SERVER = "https://dataverse.harvard.edu"
COLLECTION = "hospital-price-transparency"
BUCKET = "hospital-price-transparency-uploads"
REGION = "us-east-1"


def dv(method, path, token, **kw):
    r = requests.request(method, SERVER + path,
                         headers={"X-Dataverse-key": token}, timeout=300, **kw)
    try:
        body = r.json()
    except ValueError:
        body = {"raw": r.text[:500]}
    if r.status_code >= 300 or body.get("status") == "ERROR":
        sys.exit(f"Dataverse {method} {path} failed ({r.status_code}): "
                 f"{json.dumps(body)[:800]}")
    return body["data"] if "data" in body else body


def create_draft(token, contact_email, author):
    field = lambda name, value, multiple=False, cls="primitive": {
        "typeName": name, "multiple": multiple, "typeClass": cls, "value": value}
    meta = {"datasetVersion": {"metadataBlocks": {"citation": {"fields": [
        field("title", "Upload test (delete me)"),
        field("author", [{"authorName": field("authorName", author)}],
              True, "compound"),
        field("datasetContact", [{
            "datasetContactName": field("datasetContactName", author),
            "datasetContactEmail": field("datasetContactEmail", contact_email),
        }], True, "compound"),
        field("dsDescription", [{"dsDescriptionValue": field(
            "dsDescriptionValue",
            "Draft created by scripts/dataverse_test_upload.py to test "
            "copying a file from S3. Not for publication.")}], True, "compound"),
        field("subject", ["Medicine, Health and Life Sciences"], True,
              "controlledVocabulary"),
    ]}}}}
    data = dv("POST", f"/api/dataverses/{COLLECTION}/datasets", token,
              json=meta)
    return data["persistentId"]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--s3-key", required=True,
                    help="object in the bucket to copy, e.g. dataverse-test/test.csv")
    ap.add_argument("--dataset-pid", help="existing draft dataset to add to")
    ap.add_argument("--contact-email", help="needed when creating a dataset")
    ap.add_argument("--author", default="Hospital Price Transparency Hub")
    ap.add_argument("--cleanup", action="store_true",
                    help="delete the draft dataset afterwards")
    a = ap.parse_args()

    token = os.environ.get("DATAVERSE_API_TOKEN")
    if not token:
        sys.exit("Set DATAVERSE_API_TOKEN first.")
    if not a.dataset_pid and not a.contact_email:
        sys.exit("--contact-email is needed to create the test dataset.")

    me = dv("GET", "/api/users/:me", token)
    print(f"Dataverse user: {me.get('identifier')}")

    s3 = boto3.client("s3", region_name=REGION)
    key = a.s3_key

    with tempfile.TemporaryDirectory() as tmp:
        local = os.path.join(tmp, os.path.basename(key))
        s3.download_file(BUCKET, key, local)
        size = os.path.getsize(local)
        print(f"Downloaded s3://{BUCKET}/{key} ({size:,} bytes)")

        pid = a.dataset_pid or create_draft(token, a.contact_email, a.author)
        print(f"Draft dataset: {pid}")

        with open(local, "rb") as f:
            dv("POST", f"/api/datasets/:persistentId/add?persistentId={pid}",
               token,
               files={"file": (os.path.basename(key), f)},
               data={"jsonData": json.dumps({
                   "description": f"Copied from s3://{BUCKET}/{key}",
                   "restrict": "false"})})

    files = dv("GET", f"/api/datasets/:persistentId/versions/:draft/files"
               f"?persistentId={pid}", token)
    names = [(x["dataFile"]["filename"], x["dataFile"].get("filesize"))
             for x in files]
    print("Files in draft:", names)
    ok = any(n == os.path.basename(key) and s == size for n, s in names)
    print("CHECK:", "OK, file is in the draft with the same size" if ok
          else "file not found with the expected size")
    print(f"View: {SERVER}/dataset.xhtml?persistentId={pid}&version=DRAFT")

    if a.cleanup:
        dv("DELETE", f"/api/datasets/:persistentId/versions/:draft"
           f"?persistentId={pid}", token)
        print(f"Deleted draft {pid}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
