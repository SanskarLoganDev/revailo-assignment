"""Exercise the OCR worker with AWS SDK stubs and no deployed resources."""

from importlib import import_module
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import boto3
from botocore.exceptions import ClientError, ReadTimeoutError
from botocore.stub import Stubber


with patch("boto3.client"):
    worker = import_module("lambda.ocr_worker")

BUCKET = "ocr-test-bucket"
GATE_TABLE = "ocr-test-gate"
INPUT = "inputs/office-demo/1.png"
OUTPUT = "office-demo_1.txt"
EVENT = {"job_id": "office-demo", "page_no": 1}
SOURCE = {"source-key": INPUT, "source-etag": "original"}


class OcrWorkerTests(unittest.TestCase):
    def setUp(self):
        # Explicit dummy credentials keep the SDK from looking them up locally.
        session = boto3.Session(region_name="us-east-2", aws_access_key_id="test", aws_secret_access_key="test")
        self.s3 = self._stub(session, "s3")
        self.textract = self._stub(session, "textract")
        self.gate = self._stub(session, "dynamodb")
        self.enterContext(patch.dict(os.environ, OCR_BUCKET=BUCKET, OCR_GATE_TABLE=GATE_TABLE))
        self.enterContext(patch.object(worker, "uuid4", return_value=SimpleNamespace(hex="lease-owner")))
        self.enterContext(patch.object(worker.time, "time_ns", return_value=1_000_000_000))
        self.sleep = self.enterContext(patch.object(worker.time, "sleep"))

    def tearDown(self):
        self.s3.assert_no_pending_responses()
        self.textract.assert_no_pending_responses()
        self.gate.assert_no_pending_responses()

    def _stub(self, session, name):
        client = session.client(name)
        self.enterContext(patch.object(worker, name, client))
        return self.enterContext(Stubber(client))

    def _input_exists(self):
        self.s3.add_response("head_object", {"ETag": '"original"', "ContentLength": 100}, {"Bucket": BUCKET, "Key": INPUT})

    def _missing(self, key):
        self.s3.add_client_error("head_object", "404", http_status_code=404, expected_params={"Bucket": BUCKET, "Key": key})

    def _document(self):
        return {"Document": {"S3Object": {"Bucket": BUCKET, "Name": INPUT}}}

    def _acquire_params(self):
        return {
            "TableName": GATE_TABLE,
            "Key": {"gate_name": {"S": "textract-detect-document-text"}},
            "UpdateExpression": "SET lease_owner = :owner, lease_until = :until",
            "ConditionExpression": "attribute_not_exists(lease_until) OR lease_until <= :now",
            "ExpressionAttributeValues": {":owner": {"S": "lease-owner"}, ":now": {"N": "1000"}, ":until": {"N": "61000"}},
        }

    def _expect_acquire_and_release(self):
        self.gate.add_response("update_item", {}, self._acquire_params())
        self.gate.add_response("delete_item", {}, {
            "TableName": GATE_TABLE,
            "Key": {"gate_name": {"S": "textract-detect-document-text"}},
            "ConditionExpression": "lease_owner = :owner",
            "ExpressionAttributeValues": {":owner": {"S": "lease-owner"}},
        })

    def _textract_returns(self, blocks):
        self._expect_acquire_and_release()
        self.textract.add_response("detect_document_text", {"Blocks": blocks}, self._document())

    def _output_params(self, body):
        return {
            "Bucket": BUCKET,
            "Key": OUTPUT,
            "Body": body,
            "ContentType": "text/plain; charset=utf-8",
            "Metadata": SOURCE,
            "IfNoneMatch": "*",
        }

    # A fresh page saves only its detected lines with a conditional UTF-8 write.
    def test_saves_detected_lines_as_utf8(self):
        self._input_exists()
        self._missing(OUTPUT)
        self._textract_returns([
            {"BlockType": "PAGE"},
            {"BlockType": "LINE", "Text": "FIRST FLOOR"},
            {"BlockType": "WORD", "Text": "FIRST"},
            {"BlockType": "LINE", "Text": "CAFÉ 101"},
        ])
        self.s3.add_response("put_object", {}, self._output_params("FIRST FLOOR\nCAFÉ 101".encode("utf-8")))

        self.assertEqual(worker.handler(EVENT, None), {"key": OUTPUT, "reused": False})
        self.sleep.assert_called_once_with(1)

    # A readable page with no detected text still produces a result object.
    def test_saves_an_empty_file_for_a_blank_page(self):
        self._input_exists()
        self._missing(OUTPUT)
        self._textract_returns([{"BlockType": "PAGE"}])
        self.s3.add_response("put_object", {}, self._output_params(b""))

        self.assertEqual(worker.handler(EVENT, None), {"key": OUTPUT, "reused": False})

    # The same uploaded source can reuse its result without another OCR call.
    def test_replay_reuses_the_stored_result(self):
        self._input_exists()
        self.s3.add_response("head_object", {"Metadata": SOURCE}, {"Bucket": BUCKET, "Key": OUTPUT})

        self.assertEqual(worker.handler(EVENT, None), {"key": OUTPUT, "reused": True})
        self.sleep.assert_not_called()

    # A result for a different source must never be returned for this upload.
    def test_rejects_a_result_for_a_different_source(self):
        self._input_exists()
        self.s3.add_response("head_object", {"Metadata": {**SOURCE, "source-etag": "different"}}, {"Bucket": BUCKET, "Key": OUTPUT})

        with self.assertRaisesRegex(ValueError, "different source"):
            worker.handler(EVENT, None)
        self.sleep.assert_not_called()

    # If another delivery wins the conditional write, confirm the existing file matches.
    def test_reuses_matching_result_after_conditional_write_conflict(self):
        self._input_exists()
        self._missing(OUTPUT)
        self._textract_returns([{"BlockType": "LINE", "Text": "FIRST FLOOR"}])
        self.s3.add_client_error("put_object", "PreconditionFailed", http_status_code=412, expected_params=self._output_params(b"FIRST FLOOR"))
        self.s3.add_response("head_object", {"Metadata": SOURCE}, {"Bucket": BUCKET, "Key": OUTPUT})

        self.assertEqual(worker.handler(EVENT, None), {"key": OUTPUT, "reused": True})

    # Textract throttling is surfaced as a retryable Step Functions error.
    def test_textract_quota_error_is_retryable(self):
        self._input_exists()
        self._missing(OUTPUT)
        self._expect_acquire_and_release()
        self.textract.add_client_error(
            "detect_document_text", "ProvisionedThroughputExceededException",
            http_status_code=400, expected_params=self._document(),
        )

        with self.assertRaisesRegex(worker.RetryableOcrError, "ProvisionedThroughputExceededException"):
            worker.handler(EVENT, None)

    # An overlapping worker with no slot must retry without calling Textract.
    def test_busy_gate_retries_without_calling_textract(self):
        self._input_exists()
        self._missing(OUTPUT)
        self.gate.add_client_error("update_item", "ConditionalCheckFailedException", expected_params=self._acquire_params())

        with self.assertRaisesRegex(worker.RetryableOcrError, "shared OCR slot is busy"):
            worker.handler(EVENT, None)
        self.sleep.assert_not_called()

    # When the upstream call might still be running, retain the timed lease.
    def test_textract_timeout_retries_without_releasing_gate_early(self):
        self._input_exists()
        self._missing(OUTPUT)
        self.gate.add_response("update_item", {}, self._acquire_params())
        self.enterContext(patch.object(worker.textract, "detect_document_text", side_effect=ReadTimeoutError(endpoint_url="test")))

        with self.assertRaisesRegex(worker.RetryableOcrError, "AWS connection error"):
            worker.handler(EVENT, None)
        self.sleep.assert_called_once_with(1)

    # An S3 conflict other than an existing object is retried by the workflow.
    def test_s3_write_conflict_is_retryable(self):
        self._input_exists()
        self._missing(OUTPUT)
        self._textract_returns([])
        self.s3.add_client_error("put_object", "ConditionalRequestConflict", http_status_code=409, expected_params=self._output_params(b""))

        with self.assertRaisesRegex(worker.RetryableOcrError, "ConditionalRequestConflict"):
            worker.handler(EVENT, None)

    # A missing page fails explicitly so uploading it and replaying can recover.
    def test_missing_input_fails_before_ocr(self):
        self._missing(INPUT)

        with self.assertRaisesRegex(ValueError, f"Missing OCR input {INPUT}"):
            worker.handler(EVENT, None)

    # A permissions error must remain visible rather than being treated as missing.
    def test_permission_error_fails_without_retry(self):
        self.s3.add_client_error("head_object", "AccessDenied", http_status_code=403, expected_params={"Bucket": BUCKET, "Key": INPUT})

        with self.assertRaisesRegex(ClientError, "AccessDenied"):
            worker.handler(EVENT, None)
