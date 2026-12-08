terraform {
  required_version = ">= 1.5"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.0"
    }
  }
}

provider "aws" {
  region = var.aws_region
}

data "aws_caller_identity" "current" {}

data "aws_partition" "current" {}

locals {
  name         = "revailo-takeoff-demo"
  worker_name  = "${local.name}-worker"
  ocr_name     = "${local.name}-ocr"
  account_id   = data.aws_caller_identity.current.account_id
  workflow_arn = "arn:${data.aws_partition.current.partition}:states:${var.aws_region}:${local.account_id}:stateMachine:${local.name}"
}

# Lambda assumes this execution role when running the page worker.
resource "aws_iam_role" "worker" {
  name = local.worker_name
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

# Lets the worker write results to this table and logs to this log group.
resource "aws_iam_role_policy" "worker" {
  name = "write-results-and-logs"
  role = aws_iam_role.worker.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "dynamodb:PutItem"
        Resource = aws_dynamodb_table.results.arn
      },
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.worker.arn}:log-stream:*"
      }
    ]
  })
}

# Step Functions assumes this role for the named workflow in this account.
resource "aws_iam_role" "workflow" {
  name = "${local.name}-workflow"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "states.amazonaws.com" }
      Condition = {
        ArnEquals    = { "aws:SourceArn" = local.workflow_arn }
        StringEquals = { "aws:SourceAccount" = local.account_id }
      }
    }]
  })
}

# Lets the workflow invoke its measurement and OCR Lambdas.
resource "aws_iam_role_policy" "workflow" {
  name = "invoke-page-worker"
  role = aws_iam_role.workflow.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "lambda:InvokeFunction"
      Resource = [aws_lambda_function.worker.arn, aws_lambda_function.ocr.arn]
    }]
  })
}

# Stores one measurement per job and page and supports querying by job ID.
resource "aws_dynamodb_table" "results" {
  name         = "${local.name}-results"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "job_id"
  range_key    = "page_no"

  attribute {
    name = "job_id"
    type = "S"
  }

  attribute {
    name = "page_no"
    type = "N"
  }
}

# Keeps worker logs for seven days and lets Terraform remove them at teardown.
resource "aws_cloudwatch_log_group" "worker" {
  name              = "/aws/lambda/${local.worker_name}"
  retention_in_days = 7
}

# Packages worker.py locally and supplies the ZIP hash for Lambda code updates.
data "archive_file" "worker" {
  type        = "zip"
  source_file = "${path.module}/lambda/worker.py"
  output_path = "${path.module}/worker.zip"
}

# Runs worker.handler for one page and writes its calculated area to DynamoDB.
resource "aws_lambda_function" "worker" {
  function_name    = local.worker_name
  role             = aws_iam_role.worker.arn
  runtime          = "python3.13"
  handler          = "worker.handler"
  filename         = data.archive_file.worker.output_path
  source_code_hash = data.archive_file.worker.output_base64sha256
  timeout          = 10

  environment {
    variables = { RESULTS_TABLE = aws_dynamodb_table.results.name }
  }

  depends_on = [aws_iam_role_policy.worker]
}

# Stores uploaded page images and the text extracted from each page.
resource "aws_s3_bucket" "ocr" {
  bucket_prefix = "${local.ocr_name}-"
}

# Keeps both the drawing images and text private.
resource "aws_s3_bucket_public_access_block" "ocr" {
  bucket = aws_s3_bucket.ocr.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# Encrypts the input and output objects at rest with S3-managed keys.
resource "aws_s3_bucket_server_side_encryption_configuration" "ocr" {
  bucket = aws_s3_bucket.ocr.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# Lambda assumes this separate role when extracting text from a page.
resource "aws_iam_role" "ocr" {
  name = local.ocr_name
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "lambda.amazonaws.com" }
    }]
  })
}

# Stores the shared lease that admits one OCR caller across workflow executions.
resource "aws_dynamodb_table" "ocr_gate" {
  name         = "${local.ocr_name}-gate"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "gate_name"

  attribute {
    name = "gate_name"
    type = "S"
  }
}

# Allows OCR, access to the dedicated S3 bucket, and writes to its log group.
resource "aws_iam_role_policy" "ocr" {
  name = "read-pages-and-write-ocr-text"
  role = aws_iam_role.ocr.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = "textract:DetectDocumentText"
        Resource = "*"
      },
      {
        Effect   = "Allow"
        Action   = "s3:ListBucket"
        Resource = aws_s3_bucket.ocr.arn
      },
      {
        Effect   = "Allow"
        Action   = "s3:GetObject"
        Resource = ["${aws_s3_bucket.ocr.arn}/inputs/*", "${aws_s3_bucket.ocr.arn}/*.txt"]
      },
      {
        Effect   = "Allow"
        Action   = "s3:PutObject"
        Resource = "${aws_s3_bucket.ocr.arn}/*.txt"
      },
      {
        Effect   = "Allow"
        Action   = ["dynamodb:UpdateItem", "dynamodb:DeleteItem"]
        Resource = aws_dynamodb_table.ocr_gate.arn
      },
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.ocr.arn}:log-stream:*"
      }
    ]
  })
}

# Keeps OCR call and reuse logs for the smoke test and troubleshooting.
resource "aws_cloudwatch_log_group" "ocr" {
  name              = "/aws/lambda/${local.ocr_name}"
  retention_in_days = 7
}

# Packages the OCR worker separately so changes update only its Lambda code.
data "archive_file" "ocr" {
  type        = "zip"
  source_file = "${path.module}/lambda/ocr_worker.py"
  output_path = "${path.module}/ocr_worker.zip"
}

# Runs the OCR worker and points every invocation to the shared gate table.
resource "aws_lambda_function" "ocr" {
  function_name    = local.ocr_name
  role             = aws_iam_role.ocr.arn
  runtime          = "python3.13"
  handler          = "ocr_worker.handler"
  filename         = data.archive_file.ocr.output_path
  source_code_hash = data.archive_file.ocr.output_base64sha256
  timeout          = 45

  environment {
    variables = {
      OCR_BUCKET     = aws_s3_bucket.ocr.id
      OCR_GATE_TABLE = aws_dynamodb_table.ocr_gate.name
    }
  }

  depends_on = [aws_iam_role_policy.ocr]
}

# Measures all pages, then runs OCR for jobs that opt in.
resource "aws_sfn_state_machine" "workflow" {
  name     = local.name
  role_arn = aws_iam_role.workflow.arn
  type     = "STANDARD"
  definition = jsonencode({
    StartAt        = "MeasurePages"
    TimeoutSeconds = var.workflow_timeout_seconds
    States = {
      MeasurePages = {
        Type           = "Map"
        ItemsPath      = "$.pages"
        MaxConcurrency = 3
        ItemSelector = {
          "job_id.$"  = "$.job_id"
          "page_no.$" = "$$.Map.Item.Value"
        }
        ItemProcessor = {
          ProcessorConfig = { Mode = "INLINE" }
          StartAt         = "MeasurePage"
          States = {
            MeasurePage = {
              Type     = "Task"
              Resource = aws_lambda_function.worker.arn
              End      = true
            }
          }
        }
        ResultPath = null
        Next       = "ShouldOcrPages"
      }
      ShouldOcrPages = {
        Type = "Choice"
        Choices = [{
          And = [
            { Variable = "$.ocr_enabled", IsPresent = true },
            { Variable = "$.ocr_enabled", BooleanEquals = true }
          ]
          Next = "OcrPages"
        }]
        Default = "Finished"
      }
      OcrPages = {
        Type           = "Map"
        ItemsPath      = "$.pages"
        MaxConcurrency = 1
        ItemSelector = {
          "job_id.$"  = "$.job_id"
          "page_no.$" = "$$.Map.Item.Value"
        }
        ItemProcessor = {
          ProcessorConfig = { Mode = "INLINE" }
          StartAt         = "OcrPage"
          States = {
            OcrPage = {
              Type     = "Task"
              Resource = aws_lambda_function.ocr.arn
              Retry = [{
                ErrorEquals = [
                  "Lambda.TooManyRequestsException",
                  "Lambda.ServiceException",
                  "Lambda.AWSLambdaException",
                  "Lambda.SdkClientException",
                  "RetryableOcrError"
                ]
                IntervalSeconds = 2
                MaxAttempts     = 8
                BackoffRate     = 2
                MaxDelaySeconds = 20
                JitterStrategy  = "FULL"
              }]
              End = true
            }
          }
        }
        ResultPath = null
        End        = true
      }
      Finished = {
        Type = "Succeed"
      }
    }
  })

  depends_on = [aws_iam_role_policy.workflow]
}
