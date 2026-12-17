"""Launch the single-container Render demo. Never connect to AWS."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import boto3
from botocore.config import Config
from botocore.exceptions import EndpointConnectionError


def ensure_table(db):
    schema = json.loads(Path(__file__).with_name("dynamodb.json").read_text())
    name = schema["TableName"]
    os.environ["DYNAMODB_TABLE_NAME"] = name
    client = boto3.client(
        "dynamodb",
        endpoint_url=os.environ["DYNAMODB_ENDPOINT_URL"],
        region_name=os.environ["AWS_REGION"],
        config=Config(retries={"max_attempts": 0}, connect_timeout=2),
    )
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if db.poll() is not None:
            raise RuntimeError("DynamoDB Local exited during startup")
        try:
            table = client.describe_table(TableName=name)["Table"]
            if table["TableStatus"] == "ACTIVE":
                print(f"Ready: {name}, {len(table.get('GlobalSecondaryIndexes', []))} indexes")
                return
        except client.exceptions.ResourceNotFoundException:
            client.create_table(**schema)
        except EndpointConnectionError:
            pass
        time.sleep(1)
    raise TimeoutError("DynamoDB Local did not become ready")


def shutdown(*_):
    raise SystemExit(0)


def main():
    os.environ.update(
        AWS_ACCESS_KEY_ID="dummy",
        AWS_SECRET_ACCESS_KEY="dummy",
        AWS_REGION="us-east-1",
        DYNAMODB_ENDPOINT_URL="http://127.0.0.1:8000",
    )
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    db = subprocess.Popen([
        "java", "-Xmx128m", "-XX:+UseSerialGC", "-XX:ActiveProcessorCount=2",
        "-Djava.library.path=DynamoDBLocal_lib", "-cp", ".:DynamoDBLocal.jar:DynamoDBLocal_lib/*",
        "LocalDatabase", "-sharedDb", "-dbPath", "/data", "-port", "8000", "-disableTelemetry",
    ], cwd="/db")
    processes = [db]
    try:
        ensure_table(db)
        api = subprocess.Popen([
            sys.executable, "-m", "uvicorn", "app.main:app",
            "--host", "0.0.0.0", "--port", os.environ["PORT"],
        ])
        processes.append(api)
        while all(p.poll() is None for p in processes):
            time.sleep(0.5)
        raise SystemExit("A demo service exited unexpectedly")
    finally:
        for process in reversed(processes):
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    main()
