variable "aws_region" {
  description = "Region for the temporary assessment stack."
  type        = string
  default     = "us-east-2"
}

variable "workflow_timeout_seconds" {
  description = "Time allowed for measurement, paced OCR calls, and retries in a small batch."
  type        = number
  default     = 300

  validation {
    condition     = var.workflow_timeout_seconds > 0 && floor(var.workflow_timeout_seconds) == var.workflow_timeout_seconds
    error_message = "The workflow timeout must be a positive whole number of seconds."
  }
}
