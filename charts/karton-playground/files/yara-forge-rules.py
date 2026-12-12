import hashlib
import io
import json
import os
import shutil
import ssl
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from urllib.request import Request, urlopen

import boto3
import yara
from botocore.exceptions import ClientError


ARCHIVE_LIMIT = 32 * 1024 * 1024
RULES_LIMIT = 128 * 1024 * 1024
BUCKET = "yara-forge"
SOURCE_ANNOTATION = "karton-playground/rules-source"
DIGEST_ANNOTATION = "karton-playground/rules-digest"
RULES_DIR = Path("/yara-forge/rules")
SERVICE_ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")


def read_archive(source):
    data = source.read(ARCHIVE_LIMIT + 1)
    if len(data) > ARCHIVE_LIMIT:
        raise ValueError("YARA Forge archive exceeds the download size limit")
    return data


def download_archive(url):
    print("Downloading YARA Forge rules", flush=True)
    with urlopen(url, timeout=30) as response:
        return read_archive(response)


def extract_rules(data, destination):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        rules = [
            entry
            for entry in archive.infolist()
            if not entry.is_dir() and entry.filename.endswith((".yar", ".yara"))
        ]
        if not rules:
            raise ValueError("YARA Forge archive contains no YARA rules")
        if sum(entry.file_size for entry in rules) > RULES_LIMIT:
            raise ValueError("YARA Forge rules exceed the uncompressed size limit")

        for entry in rules:
            target = destination / PurePosixPath(entry.filename).name
            with archive.open(entry) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output)

    yara.compile(
        filepaths={path.name: str(path) for path in destination.iterdir()},
        includes=False,
    )


def load_rules(s3, key, url):
    try:
        cached = s3.get_object(Bucket=BUCKET, Key=key)
    except (s3.exceptions.NoSuchBucket, s3.exceptions.NoSuchKey):
        data = download_archive(url)
    else:
        with cached["Body"] as body:
            data = read_archive(body)

    with tempfile.TemporaryDirectory(dir=RULES_DIR.parent) as temp_dir:
        imported = Path(temp_dir, "rules")
        imported.mkdir()
        extract_rules(data, imported)
        if RULES_DIR.exists():
            shutil.rmtree(RULES_DIR)
        imported.rename(RULES_DIR)

    print("Loaded and validated YARA Forge rules", flush=True)


def deployment_request(method, patch=None):
    namespace = (SERVICE_ACCOUNT / "namespace").read_text().strip()
    token = (SERVICE_ACCOUNT / "token").read_text().strip()
    name = os.environ["YARA_MATCHER_DEPLOYMENT"]
    host = os.environ["KUBERNETES_SERVICE_HOST"]
    port = os.environ["KUBERNETES_SERVICE_PORT"]
    if ":" in host:
        host = f"[{host}]"
    path = f"/apis/apps/v1/namespaces/{namespace}/deployments/{name}"
    request = Request(
        f"https://{host}:{port}{path}",
        data=json.dumps(patch).encode() if patch is not None else None,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/merge-patch+json",
        },
        method=method,
    )
    context = ssl.create_default_context(cafile=str(SERVICE_ACCOUNT / "ca.crt"))
    with urlopen(request, context=context, timeout=15) as result:
        return json.load(result)


def refresh_rules(s3, key, url, source_digest):
    data = download_archive(url)
    digest = hashlib.sha256(data).hexdigest()
    with tempfile.TemporaryDirectory() as temp_dir:
        extract_rules(data, Path(temp_dir))

    # Keep these objects outside the Karton bucket, where GC removes unreferenced objects.
    try:
        s3.head_bucket(Bucket=BUCKET)
    except ClientError as error:
        if error.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
            raise
        s3.create_bucket(Bucket=BUCKET)

    try:
        cached = s3.head_object(Bucket=BUCKET, Key=key)
    except ClientError as error:
        if error.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
            raise
        cached = {}

    if cached.get("Metadata", {}).get("sha256") != digest:
        s3.put_object(Bucket=BUCKET, Key=key, Body=data, Metadata={"sha256": digest})

    deployment = deployment_request("GET")
    annotations = deployment["spec"]["template"]["metadata"].get("annotations", {})
    if annotations.get(SOURCE_ANNOTATION) != source_digest:
        print("Matcher rule source changed; skipping rollout", flush=True)
        return
    if annotations.get(DIGEST_ANNOTATION) == digest:
        print("Matcher already has this YARA Forge archive", flush=True)
        return

    deployment_request(
        "PATCH",
        {
            "metadata": {"resourceVersion": deployment["metadata"]["resourceVersion"]},
            "spec": {"template": {"metadata": {"annotations": {DIGEST_ANNOTATION: digest}}}},
        },
    )
    print("Published validated YARA Forge rules and triggered matcher rollout", flush=True)


if __name__ == "__main__":
    url = os.environ["YARA_ARCHIVE_URL"]
    source_digest = hashlib.sha256(url.encode()).hexdigest()
    key = f"{source_digest}.zip"
    s3 = boto3.client(
        "s3",
        endpoint_url=os.environ["KARTON_S3_ADDRESS"],
        aws_access_key_id=os.environ["KARTON_S3_ACCESS_KEY"],
        aws_secret_access_key=os.environ["KARTON_S3_SECRET_KEY"],
        region_name="us-east-1",
    )
    if sys.argv[1] == "load":
        load_rules(s3, key, url)
    elif sys.argv[1] == "refresh":
        refresh_rules(s3, key, url, source_digest)
    else:
        raise ValueError(f"Unknown rule import mode: {sys.argv[1]}")
