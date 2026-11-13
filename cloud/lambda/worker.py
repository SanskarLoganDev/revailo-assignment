"""Store one deterministic measurement per job and page."""

import os

import boto3


table = boto3.resource("dynamodb").Table(os.environ["RESULTS_TABLE"])


def handler(event, context):
    page_no = event["page_no"]
    try:
        table.put_item(
            Item={
                "job_id": event["job_id"],
                "page_no": page_no,
                "area_sqft": page_no * 10,
            },
            ConditionExpression="attribute_not_exists(job_id)",
        )
    except table.meta.client.exceptions.ConditionalCheckFailedException:
        # Another delivery already stored this exact job and page.
        pass
