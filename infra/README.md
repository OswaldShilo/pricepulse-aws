# infra/

Copies of the AWS definitions that were created by hand in the console (account 065948378116, ap-south-1).
The console is not the only copy: these files let you rebuild in a new account.

| File | What it is | Attached to |
| --- | --- | --- |
| `stepfunctions/pricepulse-nightly.asl.json` | State machine definition (Amazon States Language) | State machine `pricepulse-nightly` |
| `iam/glue-lake-access.json` | Inline policy | Role `PricePulseGlueRole` (plus managed `AWSGlueServiceRole`) |
| `iam/stepfunctions-pipeline-access.json` | Inline policy | Role `PricePulseStepFunctionsRole` |
| `iam/analytics-lambda-policy.json` | Inline policy | Role `PricePulseAnalyticsRole` (plus managed `AWSLambdaBasicExecutionRole`) |
| `iam/transactions-lambda-policy.json` | Inline policy | Role for the `pricepulse-transactions` Lambda (plus managed `AWSLambdaBasicExecutionRole`). If the Kinesis stream uses a customer-managed KMS key, also allow `kms:GenerateDataKey` on that key |

Transactions (phase E3), created by hand:

- DynamoDB table `pricepulse-idempotency`: partition key `idempotency_key` (String), no sort key, on-demand. Turn on
  TTL with attribute `expires_at`. Items are `PENDING` (with `lease_until`) then `COMMITTED`; see
  `backend/transactions/handler.py`.
- Kinesis stream `pricepulse-bills`. Records are one JSON line per bill, partition key = store_id.
- The Lambda reads `serving/catalog/products.json`, written by the Gold job (`iam/glue-lake-access.json` allows it).

Schedule: EventBridge Scheduler `pricepulse-nightly-0200`, cron `0 2 ? * SUN *`, time zone Asia/Kolkata,
target Step Functions StartExecution on `pricepulse-nightly`, input `{}`.

If you change something in the console, export it again and commit the new version here.
