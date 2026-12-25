#!/usr/bin/env bash
# Install as a forced SSH command on an isolated host with rootless Docker.
set -eu
image="${SSH_ORIGINAL_COMMAND:?missing digest}"
namespace="$(cat /etc/lens-dockerhub-user)"
[[ "$namespace" =~ ^[a-z0-9_-]+$ && "$image" == "$namespace/runtimelens-replay@"* && "${image##*@}" =~ ^sha256:[0-9a-f]{64}$ ]]
docker pull "$image"
docker rm -f lens-candidate >/dev/null 2>&1 || true
docker run -d --name lens-candidate -p 127.0.0.1:8082:80 "$image"
curl -fsS --retry 5 --retry-connrefused http://127.0.0.1:8082/ | grep -q RuntimeLens
docker rm -f lens-candidate
docker rm -f lens-old >/dev/null 2>&1 || true
if docker inspect lens-web >/dev/null 2>&1; then
 docker stop lens-web
 docker rename lens-web lens-old
fi
if docker run -d --restart unless-stopped --name lens-web -p 127.0.0.1:8081:80 "$image" &&
   curl -fsS --retry 5 --retry-connrefused http://127.0.0.1:8081/ | grep -q RuntimeLens; then
 exit 0
fi
docker rm -f lens-web || true
docker rename lens-old lens-web && docker start lens-web
exit 1
