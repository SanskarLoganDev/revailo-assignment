"""Read a single S3 page with Textract and save its plain text once."""

import logging
import os
import re
import time
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, ConnectionError, HTTPClientError


log = logging.getLogger(__name__)
log.setLevel(logging.INFO)

# Let the workflow retry each call so every Textract request is paced.
client_config = Config(connect_timeout=3, read_timeout=12, retries={"total_max_attempts": 1})
s3 = boto3.client("s3", config=client_config)
textract = boto3.client("textract", config=client_config)
dynamodb = boto3.client("dynamodb", config=client_config)
MAX_PAGE_BYTES = 5_000_000
GATE_KEY = {"gate_name": {"S": "textract-detect-document-text"}}
# The lease outlives the 45-second Lambda timeout, even if the handler stops.
GATE_LEASE_SECONDS = 60
RETRYABLE_CODES = {"ProvisionedThroughputExceededException", "ThrottlingException", "SlowDown"}


class RetryableOcrError(Exception):
    """A temporary OCR or storage failure that Step Functions can retry."""


def _acquire_gate(table, owner):
    now = time.time_ns() // 1_000_000
    try:
        dynamodb.update_item(
            TableName=table,
            Key=GATE_KEY,
            UpdateExpression="SET lease_owner = :owner, lease_until = :until",
            ConditionExpression="attribute_not_exists(lease_until) OR lease_until <= :now",
            ExpressionAttributeValues={
                ":owner": {"S": owner},
                ":now": {"N": str(now)},
                ":until": {"N": str(now + GATE_LEASE_SECONDS * 1_000)},
            },
        )
    except dynamodb.exceptions.ConditionalCheckFailedException as exc:
        raise RetryableOcrError("The shared OCR slot is busy") from exc


def _release_gate(table, owner):
    try:
        dynamodb.delete_item(
            TableName=table,
            Key=GATE_KEY,
            ConditionExpression="lease_owner = :owner",
            ExpressionAttributeValues={":owner": {"S": owner}},
        )
    except dynamodb.exceptions.ConditionalCheckFailedException:
        log.warning("event=ocr_gate_ownership_lost")


def _analyze_page(bucket, input_key, job_id, page_no):
    table = os.environ["OCR_GATE_TABLE"]
    owner = uuid4().hex
    _acquire_gate(table, owner)
    release = True
    try:
        # A new holder waits before calling Textract, even after a fast result.
        time.sleep(1)
        log.info("event=textract_call job_id=%s page_no=%s", job_id, page_no)
        return textract.detect_document_text(Document={"S3Object": {"Bucket": bucket, "Name": input_key}})
    except (ConnectionError, HTTPClientError):
        # We cannot tell if Textract received the call. Keep the lease until expiry.
        release = False
        log.warning("event=ocr_gate_held job_id=%s page_no=%s", job_id, page_no)
        raise
    finally:
        if release:
            _release_gate(table, owner)


def _head(bucket, key):
    try:
        return s3.head_object(Bucket=bucket, Key=key)
    except ClientError as exc:
        if exc.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
            return None
        raise


def _reuse_result(existing, source, output_key, job_id, page_no):
    if existing.get("Metadata", {}) != source:
        raise ValueError(f"OCR result {output_key} belongs to a different source. Use a new job ID.")
    log.info("event=ocr_reused job_id=%s page_no=%s", job_id, page_no)
    return {"key": output_key, "reused": True}


def _process_page(bucket, job_id, page_no):
    input_key = f"inputs/{job_id}/{page_no}.png"
    output_key = f"{job_id}_{page_no}.txt"
    page = _head(bucket, input_key)
    if page is None:
        raise ValueError(f"Missing OCR input {input_key}")
    if not 0 < page["ContentLength"] <= MAX_PAGE_BYTES:
        raise ValueError(f"OCR input {input_key} must be a nonempty PNG of at most 5 MB")

    source = {"source-key": input_key, "source-etag": page["ETag"].strip('"')}
    existing = _head(bucket, output_key)
    if existing is not None:
        return _reuse_result(existing, source, output_key, job_id, page_no)

    response = _analyze_page(bucket, input_key, job_id, page_no)
    lines = [block["Text"] for block in response["Blocks"] if block["BlockType"] == "LINE" and block.get("Text")]

    try:
        s3.put_object(
            Bucket=bucket,
            Key=output_key,
            Body="\n".join(lines).encode("utf-8"),
            ContentType="text/plain; charset=utf-8",
            Metadata=source,
            IfNoneMatch="*",
        )
    except ClientError as exc:
        if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
            raise
        existing = _head(bucket, output_key)
        if existing is None:
            raise RetryableOcrError(f"OCR result {output_key} disappeared after a conditional write") from exc
        return _reuse_result(existing, source, output_key, job_id, page_no)

    log.info("event=ocr_saved job_id=%s page_no=%s", job_id, page_no)
    return {"key": output_key, "reused": False}


def handler(event, context):
    job_id = event.get("job_id")
    page_no = event.get("page_no")
    if not isinstance(job_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", job_id):
        raise ValueError("OCR job_id must have 1–64 letters, digits, underscores, or hyphens")
    if type(page_no) is not int or page_no < 1:
        raise ValueError("OCR page_no must be a positive whole number")

    try:
        return _process_page(os.environ["OCR_BUCKET"], job_id, page_no)
    except ClientError as exc:
        status = exc.response["ResponseMetadata"]["HTTPStatusCode"]
        code = exc.response["Error"]["Code"]
        if status in (409, 429) or 500 <= status < 600 or code in RETRYABLE_CODES:
            raise RetryableOcrError(f"Temporary AWS error for OCR job {job_id} page {page_no}: {code}") from exc
        raise
    except (ConnectionError, HTTPClientError) as exc:
        raise RetryableOcrError(f"AWS connection error for OCR job {job_id} page {page_no}") from exc
