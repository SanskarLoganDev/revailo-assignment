# Part 2 AWS proof

- Region: `us-east-2` (Ohio)
- First execution started: **2026-11-13T19:06:26.004Z**
- Replay finished: **2026-11-13T19:07:54.906Z**
- Observed job ID: `revailo-smoke-1519-9476-12543`

The UTC times above are converted from the timestamps in the AWS CLI output. The AWS account ID is redacted below. The original stack was destroyed. You can review the recorded evidence directly.

To reproduce the run, use **Windows Command Prompt (`cmd.exe`)** in the repository root and keep the same window open. You need Terraform, AWS CLI v2, and AWS credentials for an account where you can create, run, inspect, and delete the demo resources. Verify the account before creating anything:

```bat
aws sts get-caller-identity --output table
```

Check that `Account` and `Arn` identify the account and user or role you intend to use. The commands below use the Terraform default Region, `us-east-2`.

## Terraform checks and deployment

Enter `cloud/`, where the Terraform configuration lives. `terraform init` installs the providers selected by the lock file. `terraform fmt -check` checks formatting without rewriting files, and `terraform validate` checks the configuration. Run these first:

```bat
cd cloud
terraform init
terraform fmt -check
terraform validate
```

Local implementation checks recorded a successful `terraform fmt -check` (exit code 0, no output) and `terraform validate`:

```text
Success! The configuration is valid.
```

Run apply to review the proposed AWS changes. For a fresh deployment, expect **8 to add, 0 to change, 0 to destroy**. Type `yes` after confirming the plan matches. Apply creates the AWS resources and uploads the worker ZIP generated from `lambda/worker.py`. It does not start a workflow execution.

```bat
terraform apply
```

The deployment plan showed `Plan: 8 to add, 0 to change, 0 to destroy.` The apply completed with this output (account ID redacted):

```text
Apply complete! Resources: 8 added, 0 changed, 0 destroyed.

Outputs:
state_machine_arn = "arn:aws:states:us-east-2:<account-id>:stateMachine:revailo-takeoff-demo"
table_name = "revailo-takeoff-demo-results"
```

![Terraform apply completed with eight resources added](assets/after-terraform-apply.png)

## Prepare the smoke input

Stay in `cloud/`. The two `for /f` commands capture the deployed workflow ARN and table name from Terraform into CMD variables. The `set` lines choose a fresh job ID and paths under the Windows temporary directory. Each `echo ... >` line writes a JSON file. The input file tells Step Functions which pages to process. The keys file supplies the job ID for the DynamoDB query. These commands prepare the test locally.

```bat
set "AWS_REGION=us-east-2"
for /f "delims=" %A in ('terraform output -raw state_machine_arn') do set "SFN_ARN=%A"
for /f "delims=" %A in ('terraform output -raw table_name') do set "TABLE_NAME=%A"
echo %SFN_ARN%
echo %TABLE_NAME%
set "JOB_ID=revailo-smoke-%RANDOM%-%RANDOM%-%RANDOM%"
set "SMOKE_INPUT=%TEMP%\%JOB_ID%-input.json"
set "SMOKE_KEYS=%TEMP%\%JOB_ID%-keys.json"
echo {"job_id":"%JOB_ID%","pages":[1,2,3]}>"%SMOKE_INPUT%"
echo {":job":{"S":"%JOB_ID%"}}>"%SMOKE_KEYS%"
type "%SMOKE_INPUT%"
type "%SMOKE_KEYS%"
```

Observed Terraform outputs and job input:

```text
arn:aws:states:us-east-2:<account-id>:stateMachine:revailo-takeoff-demo
revailo-takeoff-demo-results
{"job_id":"revailo-smoke-1519-9476-12543","pages":[1,2,3]}
```

Both JSON files should show the same job ID. Keep them for both executions. The single `%A` in the loops is for interactive CMD. Use `%%A` if you move the commands into a batch file.

## First execution

Start the workflow with the `-first` execution name. Step Functions invokes the worker for pages 1, 2, and 3. The loop saves the execution ARN in `FIRST_ARN`, and `describe-execution` reads its status. If AWS reports `RUNNING`, repeat only the describe command until it reports `SUCCEEDED`. For any other terminal status, inspect `Error` and `Cause` before proceeding.

```bat
for /f "delims=" %A in ('aws stepfunctions start-execution --region %AWS_REGION% --state-machine-arn "%SFN_ARN%" --name "%JOB_ID%-first" --input "file://%SMOKE_INPUT%" --query executionArn --output text --no-cli-pager') do set "FIRST_ARN=%A"
echo %FIRST_ARN%
aws stepfunctions describe-execution --region %AWS_REGION% --execution-arn "%FIRST_ARN%" --query "{Name:name,Status:status,Started:startDate,Stopped:stopDate,Error:error,Cause:cause}" --output json --no-cli-pager
```

Observed execution ARN:

```text
arn:aws:states:us-east-2:<account-id>:execution:revailo-takeoff-demo:revailo-smoke-1519-9476-12543-first
```

Observed status:

```json
{
  "Name": "revailo-smoke-1519-9476-12543-first",
  "Status": "SUCCEEDED",
  "Started": "2026-11-13T14:06:26.004000-05:00",
  "Stopped": "2026-11-13T14:06:27.222000-05:00",
  "Error": null,
  "Cause": null
}
```

After the execution reaches `SUCCEEDED`, query the table by the job ID. The consistent read checks the latest writes, and `--query` formats the output to show the count and relevant fields. Expect three rows with page/area pairs **1/10, 2/20, and 3/30**.

```bat
aws dynamodb query --region %AWS_REGION% --table-name "%TABLE_NAME%" --key-condition-expression "job_id = :job" --expression-attribute-values "file://%SMOKE_KEYS%" --consistent-read --query "{Count:Count,Rows:Items[].{JobId:job_id.S,Page:page_no.N,AreaSqFt:area_sqft.N}}" --output json --no-cli-pager
```

Observed output:

```json
{
  "Count": 3,
  "Rows": [
    {"JobId": "revailo-smoke-1519-9476-12543", "Page": "1", "AreaSqFt": "10"},
    {"JobId": "revailo-smoke-1519-9476-12543", "Page": "2", "AreaSqFt": "20"},
    {"JobId": "revailo-smoke-1519-9476-12543", "Page": "3", "AreaSqFt": "30"}
  ]
}
```

## Replay

Start a second execution using the `-replay` name and the same input file. The new name makes this a separate workflow run. The unchanged job ID and page numbers make the worker encounter the existing rows. The loop stores the new ARN in `REPLAY_ARN`. Repeat the describe command if the status is still `RUNNING`, and proceed once it reaches `SUCCEEDED`.

```bat
for /f "delims=" %A in ('aws stepfunctions start-execution --region %AWS_REGION% --state-machine-arn "%SFN_ARN%" --name "%JOB_ID%-replay" --input "file://%SMOKE_INPUT%" --query executionArn --output text --no-cli-pager') do set "REPLAY_ARN=%A"
echo %REPLAY_ARN%
aws stepfunctions describe-execution --region %AWS_REGION% --execution-arn "%REPLAY_ARN%" --query "{Name:name,Status:status,Started:startDate,Stopped:stopDate,Error:error,Cause:cause}" --output json --no-cli-pager
```

Observed execution ARN:

```text
arn:aws:states:us-east-2:<account-id>:execution:revailo-takeoff-demo:revailo-smoke-1519-9476-12543-replay
```

Observed status:

```json
{
  "Name": "revailo-smoke-1519-9476-12543-replay",
  "Status": "SUCCEEDED",
  "Started": "2026-11-13T14:07:54.482000-05:00",
  "Stopped": "2026-11-13T14:07:54.906000-05:00",
  "Error": null,
  "Cause": null
}
```

Run the same query and compare the count, page numbers, and areas with the first result. Expect the same three rows and values.

```bat
aws dynamodb query --region %AWS_REGION% --table-name "%TABLE_NAME%" --key-condition-expression "job_id = :job" --expression-attribute-values "file://%SMOKE_KEYS%" --consistent-read --query "{Count:Count,Rows:Items[].{JobId:job_id.S,Page:page_no.N,AreaSqFt:area_sqft.N}}" --output json --no-cli-pager
```

Observed output:

```json
{
  "Count": 3,
  "Rows": [
    {"JobId": "revailo-smoke-1519-9476-12543", "Page": "1", "AreaSqFt": "10"},
    {"JobId": "revailo-smoke-1519-9476-12543", "Page": "2", "AreaSqFt": "20"},
    {"JobId": "revailo-smoke-1519-9476-12543", "Page": "3", "AreaSqFt": "30"}
  ]
}
```

Both executions succeeded. The second query returned exactly the same three page and area pairs as the first.

## Console screenshots

The Step Functions console shows the first execution and replay both succeeded.

![Both Step Functions executions succeeded](assets/step-function.png)

The DynamoDB console shows a query for the same job ID after replay, with all three page results.

![DynamoDB query returns three page results after replay](assets/dynamo-db.png)

## Teardown and verification

The pre-teardown state listed eight managed AWS resources and three data sources. This CMD command shows only the managed resources:

```bat
terraform state list | findstr /b /l /c:"aws_"
```

Observed before destroy:

```text
aws_cloudwatch_log_group.worker
aws_dynamodb_table.results
aws_iam_role.worker
aws_iam_role.workflow
aws_iam_role_policy.worker
aws_iam_role_policy.workflow
aws_lambda_function.worker
aws_sfn_state_machine.workflow
```

![Terraform state listed eight AWS resources and three data sources before teardown](assets/terraform-state-list-after-apply.png)

After saving both executions and query results, run teardown with the same AWS account and Region. Review the plan for the eight demo resources, then type `yes` to delete them, including the table and its test rows. Keep the workflow ARN and table name in the CMD variables for the service checks after the outputs are removed from state. If the smoke run fails, capture the error and still tear down the demo resources.

```bat
terraform destroy -var "aws_region=%AWS_REGION%"
```

The destroy completed for all eight resources:

```text
Destroy complete! Resources: 8 destroyed.
```

![Terraform destroy completed with eight resources destroyed](assets/after-terraform-destroy.png)

After destroy, `terraform state list` returned no entries.

![Terraform state list returned no entries after destroy](assets/terraform-state-list-after-destroy.png)

The following read-only AWS commands check the exact state machine, function, table, and roles. The log group lookup checks its name prefix. The final Terraform command checks the local state. Use the responses in the table below to distinguish confirmed removal from a permission error or a resource still being deleted.

```bat
aws stepfunctions describe-state-machine --region %AWS_REGION% --state-machine-arn "%SFN_ARN%"
aws lambda get-function --region %AWS_REGION% --function-name revailo-takeoff-demo-worker
aws dynamodb describe-table --region %AWS_REGION% --table-name "%TABLE_NAME%"
aws iam get-role --role-name revailo-takeoff-demo-worker
aws iam get-role --role-name revailo-takeoff-demo-workflow
aws logs describe-log-groups --region %AWS_REGION% --log-group-name-prefix "/aws/lambda/revailo-takeoff-demo-worker" --query "logGroups[].logGroupName" --output json
terraform state list
```

Observed results from read-only checks in the deployment account (AWS error messages shortened):

| Check | Result |
| --- | --- |
| Step Functions state machine | `StateMachineDoesNotExist` |
| Lambda worker | `ResourceNotFoundException` |
| DynamoDB results table | `ResourceNotFoundException` |
| Worker IAM role | `NoSuchEntity` |
| Workflow IAM role | `NoSuchEntity` |
| Lambda log group | `[]` |
| Terraform state | No entries |

The destroy output separately records removal of both inline IAM policies.

## What remains unverified

The live smoke test verified a successful run and replay. We did not test the case where DynamoDB saves a page result but Lambda fails before reporting success to Step Functions. Manually stopping the workflow would leave the timing of the write to chance. To reproduce the failure reliably, I would inject an error immediately after a selected page's write, confirm which rows were saved, then replay the same job with the error disabled. The replay should succeed, preserve the existing rows, and add only the missing pages.
