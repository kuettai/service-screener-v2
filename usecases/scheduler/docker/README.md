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
