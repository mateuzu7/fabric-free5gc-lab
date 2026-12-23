#!/bin/sh
set -eu
apk add --no-cache siege iproute2 curl >/dev/null
exec sleep infinity
