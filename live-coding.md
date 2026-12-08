# Live coding walkthrough — Page OCR on AWS

## The task

Extend the existing Step Functions workflow so it can read the text on each drawing page and save one text file per page to S3. The output name is `job_id_page_number.txt`. Limit how many requests reach the OCR service when multiple jobs run at the same time.

OCR stands for **optical character recognition**. This demo takes one uploaded PNG per page and uses Amazon Textract to extract plain text. The existing measurement stage still saves its demo area to DynamoDB. The OCR stage runs when the job input includes `"ocr_enabled": true`.

## What happens in one run

```text
Caller uploads page PNGs to S3
              |
Caller starts Step Functions with a job ID and page numbers
              |
         MeasurePages --> Measurement Lambda --> DynamoDB area rows
              |
        ShouldOcrPages -- OCR disabled --> Finish
              |
        OcrPages --> OCR Lambda <-- request and lines --> Textract
                        |
                        +--> DynamoDB shared slot to admit each call
                        |
                        +--> S3 text file for each page
```

For a job named `office-demo`, upload the first page as `inputs/office-demo/1.png`. Then start the workflow with this input.

```json
{"job_id":"office-demo","pages":[1],"ocr_enabled":true}
```

1. **Measure the page.** Step Functions sends `{"job_id":"office-demo","page_no":1}` to the measurement Lambda. It writes a demo area of `10` square feet to DynamoDB using the job ID and page number as the item key.
2. **Read the page.** Step Functions sends the same page identifiers to the OCR Lambda after the measurement stage finishes. The OCR Lambda uses them to find `inputs/office-demo/1.png` and gives Textract the S3 location. It takes the detected lines and joins them into UTF-8 text.
3. **Save the text.** The OCR Lambda writes `office-demo_1.txt` at the top level of the same private bucket. With the sample PNG, the file contains `FIRST FLOOR` and `OFFICE 101` on separate lines.

### What the S3 bucket contains

The console example shows job `ocr-demo-31342-18823` with one page. Here is how its input and output appear in the bucket.

```text
OCR bucket
├── inputs/
│   └── ocr-demo-31342-18823/
│       └── 1.png
└── ocr-demo-31342-18823_1.txt
```

- **`inputs/ocr-demo-31342-18823/1.png`** is the original uploaded page. In the S3 console, open **Objects → `inputs/` → `ocr-demo-31342-18823/` → `1.png`**. It appears as soon as the upload succeeds.
- **`ocr-demo-31342-18823_1.txt`** is the text the OCR Lambda saved. Click the bucket name in the breadcrumb to return to the top level, then select the file and choose **Open** or **Download**.

S3 calls each file's full name its **object key**. The console groups keys that share a prefix, such as `inputs/`, into folders. If the job also processed page 2, its input key would end in `/2.png` and its output would be `ocr-demo-31342-18823_2.txt` alongside the first text file. Your own job uses the value shown by `echo %JOB_ID%` in the CMD window.

### How we handle overlap and replay

- **Overlap.** The OCR Map processes one page at a time per execution. Separate executions can still overlap, so every OCR worker uses the same DynamoDB record to claim a slot before calling Textract. The claim is conditional, so only one worker can hold the slot at a time. The worker waits one second before the call to space out requests. If the slot is busy, Step Functions retries that page with a delay. The owner normally releases the slot once the service replies. A 60-second lease lets the demo recover if a worker stops or loses the connection.
- **Replay.** The text file records the source image's S3 key and ETag, an identifier returned by S3. The worker reuses an existing result when both values match. A conditional write protects the text file if two attempts try to save it. Use a new execution name to rerun the workflow with the same job ID and page images. Use a new job ID for revised images.
- **Partial failure.** If page 1 is saved and page 2's image is missing, the run fails on page 2. Upload the missing image and start a new execution with the same job ID and page list. The workflow reuses page 1's text and creates page 2's file.

### Where to look in the code

| File | What it contains |
| --- | --- |
| `cloud/main.tf` | Step Functions states, both Lambdas, the private S3 bucket, DynamoDB tables, and IAM permissions. Terraform packages the Python code and uploads it during apply. |
| `cloud/lambda/ocr_worker.py` | Source lookup, shared slot, Textract call, and conditional S3 write. Start at `handler()` and follow `_process_page()`. |
| `cloud/lambda/worker.py` | Original measurement Lambda and its DynamoDB write. |
| `cloud/variables.tf` and `cloud/outputs.tf` | Region and timeout settings, plus the deployed workflow ARN, bucket name, and results table name. |
| `cloud/tests/test_ocr_worker.py` | Local tests with simulated AWS responses. |
| `cloud/assets/ocr-page-1.png` and `cloud/assets/ocr-page-2.png` | Sample images with text for the live demo. |

## Run the live demo

Use **Windows Command Prompt (`cmd.exe`)** and keep the same window open. Start in the repository root. You need Terraform 1.5 or newer, AWS CLI v2, and AWS credentials for a test account where you can deploy and run the stack. The commands use **US East (Ohio)**. For an existing deployment in the same account and Terraform state, start at step 2 after running the first three commands to enter `cloud`, set the Region, and confirm the account.

### 1. Check the account and deploy

Confirm the account shown by `get-caller-identity`. Review the changes shown by `terraform plan` before applying the saved plan.

```cmd
cd cloud
set "AWS_REGION=us-east-2"
aws sts get-caller-identity --region %AWS_REGION% --no-cli-pager
terraform init
terraform fmt -check
terraform validate
terraform plan -var="aws_region=%AWS_REGION%" -out=ocr.tfplan
terraform apply ocr.tfplan
```

- `set` keeps the Region in the current CMD window. `get-caller-identity` shows the account and identity behind your CLI credentials. `--region` selects Ohio for the AWS CLI call, and `--no-cli-pager` prints the response directly in CMD.
- `terraform init` prepares the providers, `fmt -check` checks formatting, and `validate` checks the configuration. `plan` passes the Region into Terraform and saves the preview as `ocr.tfplan`. When you run `apply` manually, Terraform uses that reviewed plan to deploy the resources and upload the Lambda code.

### 2. Load the Terraform outputs

These two commands save the workflow identifier and generated bucket name in the current CMD window.

```cmd
for /f "delims=" %A in ('terraform output -raw state_machine_arn') do set "SFN_ARN=%A"
for /f "delims=" %A in ('terraform output -raw ocr_bucket_name') do set "OCR_BUCKET=%A"
```

Each `for /f` runs the command in single quotes and takes its output one line at a time. `-raw` prints the Terraform output as plain text. `"delims="` keeps the entire line in `%A`, and `do set` saves it to an environment variable. `SFN_ARN` identifies the deployed state machine. `OCR_BUCKET` holds the generated S3 bucket name. `%A` is the syntax for pasting into an interactive CMD window.

### 3. Upload one PNG and start the workflow

The commands below create a fresh job ID, upload the sample PNG, and write the JSON input to your temporary folder. The last command starts the workflow and saves this execution's ARN so you can check its status.

```cmd
set "JOB_ID=ocr-demo-%RANDOM%-%RANDOM%"
set "OCR_INPUT=%TEMP%\%JOB_ID%-input.json"
aws s3api put-object --region %AWS_REGION% --bucket "%OCR_BUCKET%" --key "inputs/%JOB_ID%/1.png" --body "assets\ocr-page-1.png" --content-type image/png --if-none-match "*" --no-cli-pager && >"%OCR_INPUT%" echo {"job_id":"%JOB_ID%","pages":[1],"ocr_enabled":true}
for /f "delims=" %A in ('aws stepfunctions start-execution --region %AWS_REGION% --state-machine-arn "%SFN_ARN%" --name "%JOB_ID%-first" --input "file://%OCR_INPUT%" --query executionArn --output text --no-cli-pager') do set "EXEC_ARN=%A"
```

- **Set the job ID and input path.** `%RANDOM%` adds a numeric suffix for a fresh job. `%TEMP%` is your Windows temporary folder. `%OCR_INPUT%` points to the local JSON file that will be created there.
- **Upload the PNG.** `put-object` sends `--body`, the local image file, to `--bucket`. `--key` gives the uploaded object its path inside S3. `--content-type image/png` identifies the file format, and `--if-none-match "*"` makes the upload succeed only if that key is new.
- **Write the JSON.** `&&` runs the `echo` command only after the upload succeeds. `>"%OCR_INPUT%"` writes the echoed JSON to the local file. The JSON gives the workflow the job ID, asks it to process page 1, and enables OCR.
- **Start the execution.** `--state-machine-arn` selects the workflow and `--name` labels this run. `--input "file://%OCR_INPUT%"` tells the AWS CLI to read the local JSON and send its contents to Step Functions. `--query executionArn --output text` returns just the run's ARN, and the `for /f` wrapper saves it as `EXEC_ARN`.

### 4. Check the execution and read the text

Run the first command again if the status is `RUNNING`. Once it shows `SUCCEEDED`, run the second command to print the text stored in S3.

```cmd
aws stepfunctions describe-execution --region %AWS_REGION% --execution-arn "%EXEC_ARN%" --query "{Status:status,Error:error,Cause:cause}" --no-cli-pager
aws s3 cp "s3://%OCR_BUCKET%/%JOB_ID%_1.txt" - --region %AWS_REGION% --no-cli-pager
```

`describe-execution` looks up the specific run identified by `EXEC_ARN`. Its `--query` keeps the status and any error details. The `s3 cp` command reads the text object at the given S3 path. The destination `-` prints its contents in CMD.

Expected output follows.

```text
FIRST FLOOR
OFFICE 101
```

In the AWS Console, open **Step Functions → State machines → `revailo-takeoff-demo` → Executions** to see `MeasurePages` and `OcrPages`. In **S3 → the bucket from `OCR_BUCKET` → Objects**, the PNG is under `inputs/<job_id>/` and the text file is at the top level. If the execution fails, open the failed state or check the `Error` and `Cause` fields from the first command.

### 5. Replay the same job (optional)

Start a new execution using the same JSON file. Run the `head-object` command both before and after replay to compare the text object's ETag and last-modified time. The OCR Lambda also writes an `ocr_reused` entry to its CloudWatch log group, `/aws/lambda/revailo-takeoff-demo-ocr`.

```cmd
aws s3api head-object --region %AWS_REGION% --bucket "%OCR_BUCKET%" --key "%JOB_ID%_1.txt" --query "{ETag:ETag,Modified:LastModified}" --no-cli-pager
for /f "delims=" %A in ('aws stepfunctions start-execution --region %AWS_REGION% --state-machine-arn "%SFN_ARN%" --name "%JOB_ID%-replay" --input "file://%OCR_INPUT%" --query executionArn --output text --no-cli-pager') do set "REPLAY_ARN=%A"
aws stepfunctions describe-execution --region %AWS_REGION% --execution-arn "%REPLAY_ARN%" --query "{Status:status,Error:error,Cause:cause}" --no-cli-pager
```

`head-object` reads the text file's metadata. `--query` shows its ETag and last-modified time. The `start-execution` command keeps the same input JSON and uses the new `-replay` execution name. Once the replay status is `SUCCEEDED`, run `head-object` again. Both values should match the first check because the workflow reused the saved file.

### 6. Clean up a dedicated test deployment

The S3 bucket uses the Terraform provider default `force_destroy = false`. Terraform leaves the bucket's contents for you to manage, and S3 requires an empty bucket before it can be deleted. This includes inputs and outputs from earlier test runs. Empty the bucket manually before you run `terraform destroy`.

1. Wait for your demo executions to finish. Run `echo %OCR_BUCKET%` to confirm the bucket name, or run `terraform output -raw ocr_bucket_name` if you opened a new CMD window in `cloud`.
2. In the AWS Console, go to **S3 → General purpose buckets**. Open your demo bucket and review its **Objects** tab. Download anything you want to keep.
3. Return to **General purpose buckets**, select the checkbox next to the demo bucket, and choose **Empty**. Enter the confirmation shown in the console, then select **Empty** and wait for the operation to finish. This removes all objects from the selected bucket and leaves the bucket itself in place.
4. Open the bucket again and confirm the **Objects** tab is empty. Back in the `cloud` directory in CMD, run the commands below manually if the stack and its DynamoDB data can be deleted.

```cmd
terraform destroy -var="aws_region=%AWS_REGION%"
terraform state list
```

`terraform destroy` removes the deployed resources after you review and confirm its plan. `terraform state list` checks which resources Terraform still tracks. For a fully removed demo stack, it should print no resources. [AWS guide to emptying a bucket](https://docs.aws.amazon.com/AmazonS3/latest/userguide/empty-bucket.html)

## Run the OCR tests locally

From `cloud/`, run the following in Command Prompt with Python 3.13 available. These tests use simulated AWS responses, so they can run without deploying resources.

```cmd
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

The implementation passed 11 OCR tests and 42 existing pipeline tests. The live AWS checks also covered the original measurement-only flow, OCR output, replay, recovery from a missing page, and overlapping jobs. Both overlapping jobs succeeded after two shared-slot retries. [Recorded AWS results](plan.md#verified-in-aws)
