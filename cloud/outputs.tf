output "state_machine_arn" {
  description = "ARN of the Standard workflow used for the smoke run."
  value       = aws_sfn_state_machine.workflow.arn
}

output "table_name" {
  description = "Name of the DynamoDB table containing page results."
  value       = aws_dynamodb_table.results.name
}

output "ocr_bucket_name" {
  description = "Private S3 bucket for OCR page images and extracted text."
  value       = aws_s3_bucket.ocr.id
}
