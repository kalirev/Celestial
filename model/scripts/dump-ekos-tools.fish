#!/usr/bin/env fish
# Dump the live Ekos MCP tool schemas into data/celestial/ekos-tools.json.
# This is the tool list the Celestial model learns to call; re-run after every KStars update.
# Usage: ./scripts/dump-ekos-tools.fish   (Ekos running, MCP enabled on 8765)

set -l url http://127.0.0.1:8765/mcp
set -l out ~/llm-tune/ekos-tools.json
mkdir -p (dirname $out)

# Read-only token is enough to list tools. Prompted, never stored.
read -s -P "Ekos read-only token: " token
echo

# Streamable HTTP: initialize first, keep the session id if the server hands one out.
set -l hdrs (mktemp)
curl -s -D $hdrs -o /dev/null $url \
    -H "Authorization: Bearer $token" \
    -H "Content-Type: application/json" \
    -H "Accept: application/json, text/event-stream" \
    -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"llm-tune","version":"0.1"}}}'

set -l sid (grep -i '^mcp-session-id:' $hdrs | cut -d' ' -f2 | tr -d '\r')
rm -f $hdrs
set -l sidhdr
if test -n "$sid"
    set sidhdr -H "Mcp-Session-Id: $sid"
end

curl -s $url \
    -H "Authorization: Bearer $token" \
    -H "Content-Type: application/json" \
    -H "Accept: application/json, text/event-stream" \
    $sidhdr \
    -d '{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}' \
    | sed 's/^data: //' | grep '^{' | jq '.result.tools' > $out   # handles plain JSON and SSE replies

set -e token
echo "Wrote "(jq length $out)" tools to $out"
jq -r '.[] | "\(.name)\t\(.annotations.readOnlyHint // false)"' $out | column -t
