#!/usr/bin/env bash
# Stand-ins for S3, Azure, Google Cloud Storage and an OCI registry, for tests/driver/lake and tests/integrations. `up` prints the variables the tests read
# (add them to the environment), `down` removes the containers. Test credentials only.
set -euo pipefail
export MSYS_NO_PATHCONV=1  # Git Bash must not turn /tmp into a Windows path

NAMES=(av-standin-s3 av-standin-azure av-standin-gcs av-standin-oci)
AZURE_KEY="YXYtc3RhbmQtaW4tdGVzdC1rZXktbm90LWEtc2VjcmV0"  # base64 of a phrase; only the local stand-in knows it

case "${1:-}" in
  up)
    docker rm -f "${NAMES[@]}" >/dev/null 2>&1 || true
    docker run -d --name av-standin-s3 -p 127.0.0.1:7070:7070 -e ROOT_ACCESS_KEY=avtest -e ROOT_SECRET_KEY=avtestsecret \
      --entrypoint sh versity/versitygw@sha256:6c597c8e9f7aa4ea25ebc1c414349949d1b385a08eac84705e1ec2a876bb8158 \
      -c 'mkdir -p /tmp/s3 /tmp/versions && exec versitygw posix --versioning-dir /tmp/versions /tmp/s3' >/dev/null
    docker run -d --name av-standin-azure -p 127.0.0.1:10000:10000 -e "AZURITE_ACCOUNTS=avstandin:$AZURE_KEY" \
      mcr.microsoft.com/azure-storage/azurite@sha256:c26024d62bf4a5b88a40968afd217234c00e1fc9a4790dc6105d1ca7979f6eec \
      azurite-blob --blobHost 0.0.0.0 --skipApiVersionCheck >/dev/null
    docker run -d --name av-standin-gcs -p 127.0.0.1:4443:4443 \
      fsouza/fake-gcs-server@sha256:797ce226d62f947c009dc40246b30cfb456b8473d8241407f9d6f2c04e4d69ef \
      -scheme http -port 4443 -public-host 127.0.0.1:4443 -backend memory >/dev/null  # only this backend keeps versions
    docker run -d --name av-standin-oci -p 127.0.0.1:5000:5000 \
      registry@sha256:a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373 >/dev/null
    # redirected by the shell, not with -o: Windows curl has no /dev/null
    for port in 7070 10000 4443 5000; do
      for _ in $(seq 60); do curl -s "http://127.0.0.1:$port/" >/dev/null && break; sleep 1; done
    done
    echo "AV_TEST_OCI=127.0.0.1:5000"
    echo "AV_TEST_S3=http://127.0.0.1:7070"
    echo "AV_TEST_GCS=http://127.0.0.1:4443"
    echo "AV_TEST_AZURITE=DefaultEndpointsProtocol=http;AccountName=avstandin;AccountKey=$AZURE_KEY;BlobEndpoint=http://127.0.0.1:10000/avstandin;"
    ;;
  down)
    docker rm -f "${NAMES[@]}" >/dev/null 2>&1 || true
    ;;
  *)
    echo "usage: $0 up|down" >&2
    exit 2
    ;;
esac
