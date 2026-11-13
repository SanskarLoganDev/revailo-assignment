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

# Lets the workflow invoke only the page worker Lambda.
resource "aws_iam_role_policy" "workflow" {
  name = "invoke-page-worker"
  role = aws_iam_role.workflow.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "lambda:InvokeFunction"
      Resource = aws_lambda_function.worker.arn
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

# Runs a Standard workflow with one worker invocation per page in the input.
resource "aws_sfn_state_machine" "workflow" {
  name     = local.name
  role_arn = aws_iam_role.workflow.arn
  type     = "STANDARD"
  definition = jsonencode({
    StartAt        = "MeasurePages"
    TimeoutSeconds = 60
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
        End        = true
      }
    }
  })

  depends_on = [aws_iam_role_policy.workflow]
}
