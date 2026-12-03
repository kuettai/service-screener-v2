This Docker image is currently hosted on yingtingaws/screener-scheduler repository. If you would like to update/ modify it, you can deploy it locally.

The scheduler stack pulls the image by digest, not by the `latest` tag, so a re-pushed tag never changes what runs in your account.

## Prerequisites
Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) to set up Docker in your environment.

## Deployment Guide 
1. Fork this repository or download the Dockerfiles (base image is in ./docker-base-image folder)
2. After making changes to the Dockerfile, run the following commands
```
## Build the base image. SSV2_REF is the Service Screener commit SHA to bake in (required)
docker build --build-arg SSV2_REF=<commit sha> -t <docker username>/<repository>-base:<version> ./docker-base-image
## Build the scheduler image on top of your base image
docker build --build-arg BASE_IMAGE=<docker username>/<repository>-base:<version> -t <docker username>/<repository>:<version> .
## Run Docker 
docker run <docker username>/<repository>:<version>
## Push to your registry (Docker Hub or your own Amazon ECR)
docker push <docker username>/<repository>:<version>
## Read the pushed digest
docker inspect --format '{{index .RepoDigests 0}}' <docker username>/<repository>:<version>
```

If you would like to use your own Docker image, set `SCREENER_IMAGE` before `cdk deploy`. Use the digest form, or a fixed version tag. A `latest` tag, or no tag, is refused at synth time.
```
export SCREENER_IMAGE="<docker username>/<repository>@sha256:<digest>"
```

### Private Amazon ECR images

The stack pulls the image with `ecs.ContainerImage.from_registry`, which works for public registries as is. It does not give the Batch job's execution role any ECR rights. A private ECR image therefore fails with `CannotPullContainerError` until you grant pull access.

After `cdk deploy`, find the job definition's execution role in the CloudFormation stack's resources (the `AWS::IAM::Role` whose logical ID starts with `ScreenerContainerExecutionRole`). Add this policy to it, with your Region, account and repository:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": "ecr:GetAuthorizationToken",
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "ecr:BatchGetImage",
        "ecr:GetDownloadUrlForLayer"
      ],
      "Resource": "arn:aws:ecr:<region>:<account id>:repository/<repository>"
    }
  ]
}
```

`ecr:GetAuthorizationToken` has no resource-level permissions, so it must be on `*`. The other two are limited to your repository. The managed policy `AmazonECSTaskExecutionRolePolicy` also covers them, but on every repository. If the repository is in another account, its repository policy must also allow this role `ecr:BatchGetImage` and `ecr:GetDownloadUrlForLayer`.
