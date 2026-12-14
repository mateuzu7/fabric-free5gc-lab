#!/bin/sh
set -eu
apk add --no-cache iproute2 >/dev/null
: "${DEST_SUBNET:?DEST_SUBNET é obrigatório}"
while true; do
  if ip link show uesimtun0 >/dev/null 2>&1; then
    SRC=$(ip -4 -o addr show dev uesimtun0 | awk '{split($4,a,"/");print a[1];exit}')
    if [ -n "$SRC" ]; then
      ip route replace "$DEST_SUBNET" dev uesimtun0 src "$SRC" || true
    fi
  fi
  sleep 3
done
