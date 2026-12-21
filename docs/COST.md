# What a scan costs

Service Screener only reads your account. Almost every read is free. The one
exception is the **Cost Explorer API: USD 0.01 per request**
([pricing](https://aws.amazon.com/aws-cost-management/pricing/)). Cost
Optimization Hub and Compute Optimizer, which the scan also reads, are free.

At the start of each account the scan prints how many Cost Explorer requests it
will send, for example:

```
Cost Explorer: ~9 calls for this account, about $0.09 (USD 0.01 per call). Skip with --skip-cost-explorer 1
```

## Requests per account

Each query is sent once per account, however many regions you scan.

| Part | Cost Explorer API | Requests | Shown as |
|------|-------------------|---------:|----------|
| EC2 (`--services ec2`) | `GetCostAndUsage` | 1 | EC2 Instance Family Pricing chart |
| EC2 | `GetReservationPurchaseRecommendation` | 1 | `CEReservedInstance` check |
| EC2 | `GetSavingsPlansPurchaseRecommendation` | 1 | `CESavingsPlans` check |
| RDS (`--services rds`) | `GetCostAndUsage` | 4 | RDS cost charts (service, instance type, engine, deployment option) |
| IAM (`--services iam`) | `ListCostAllocationTags` | 1 | `costAllocationTagsNotActivated` check |
| COH custom page | `GetRightsizingRecommendation` | 1 | Rightsizing rows on the COH page |
| **Total, default scan** | | **9** | about **USD 0.09** per account |

An RDS query can take more than one request when an account has very many
instance types or regions (one more per page, at most 5 per query). With
`--crossAccounts`, each account adds its own 9.

## Skip it

```
screener --regions ap-southeast-1 --skip-cost-explorer 1
```

This sends no Cost Explorer request. The scan then has no EC2 or RDS cost
charts, no `CEReservedInstance`, `CESavingsPlans` or
`costAllocationTagsNotActivated` result, and no rightsizing rows on the COH
page. Cost Optimization Hub recommendations stay.

`--disable-custom-pages 1` turns off the COH page (and the TA, Findings and
Modernize pages), so it drops only the rightsizing request.
