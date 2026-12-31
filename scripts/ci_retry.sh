#!/usr/bin/env bash
# Image downloads break off now and then: three attempts. Only for steps that download or start a server, never for tests.
for attempt in 1 2 3; do
  "$@" && exit 0
  [ "$attempt" = 3 ] || sleep $((attempt * 15))
done
echo "::error::failed three times: $*"
exit 1
