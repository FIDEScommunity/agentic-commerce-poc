#!/bin/bash
# Read-only HTTP reachability probes. No credentials or transactions.
set -eu
failed=0
probe() {
  local code
  code=$(curl -q --noproxy '*' -s --max-time 3 -o /dev/null -w '%{http_code}' "http://127.0.0.1:$1") || code=000
  printf '%s (%s): HTTP %s (expected %s)\n' "$3" "$1" "$code" "$2"
  if [ "$code" != "$2" ]; then failed=1; fi
}
probe 5180/health 200 'Shopping Agent'
probe 5180/ 200 'Shopping UI'
probe 5190/ 200 'Business Wallet'
probe 5180/shops/dutch-office-store 200 'Dutch Office Store'
probe 5180/shops/tulip-office-store 200 'Tulip Office Store'
# Plain GET lacks MCP Accept headers and payment service authentication.
probe 8090/mcp 406 'Shopping MCP'
probe 8091/mcp 406 'Dutch MCP'
probe 8092/mcp 406 'Tulip MCP'
probe 8093/ 401 'Credential provider'
probe 8094/ 401 'Payment processor'
exit "$failed"
