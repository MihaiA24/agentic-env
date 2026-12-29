# Troubleshoot a stdio MCP server

Start with the configured server in OMP. `/mcp list` can show cached tools. [Use `/mcp test` for a live probe](https://github.com/can1357/oh-my-pi/blob/v19.8.15/docs/mcp-runtime-lifecycle.md). The configurator checks saved settings only.

Use Inspector to check a real call outside OMP. Use Projections before an upgrade to see what the client may need to change. Neither tool is part of bootstrap or CI.

Run each example in a fresh disposable container without credentials, host mounts, or network access. Prepare the tools and verified server binaries before disconnecting. Both examples run server code. Use only trusted versions.

## Check a call with MCP Inspector

Use [Inspector 2.20.0](https://github.com/modelcontextprotocol/inspector/blob/2.20.0/clients/cli/README.md) with a compatible Node.js version, `jq`, and a fresh home directory. Set `server` to the absolute path of [codebase-memory-mcp 0.11.0](https://github.com/DeusData/codebase-memory-mcp/releases/tag/v0.11.0). Run the commands in order in the same shell. Stop at the first unexpected result.

```sh
inspect() {
  mcp-inspector --cli "$server" --connect-timeout 30000 --format json "$@"
}
inspect --method initialize > init.json
jq -e '.result | .protocolVersion and .serverInfo.name == "codebase-memory-mcp"' init.json

inspect --method tools/list > tools.json
jq -e '.result.tools[] | select(.name == "list_projects") | .inputSchema
  | .type == "object" and (.required // []) == []
    and any(.properties.format.enum[]?; . == "json")' tools.json

inspect --method tools/call --tool-name list_projects \
  --tool-args-json '{"format":"json"}' > call.json
jq -e '.result | (.isError | not) and
  (.content[0].text | fromjson | .projects == [] and .total == 0)' call.json
```

Expect exit 0 from each command and `true` from each `jq` check. Save each response before parsing it. A pipe to `jq` can hide Inspector's exit status. For another server, choose a documented read-only call and check its result against known data.

| First failure | What to check |
|---|---|
| `server_exited` (14) or `unreachable` (4) | Check the executable, permissions, and startup logs before debugging a tool. |
| `tool_not_found` (5) | Compare the name with `tools.json`. Try `list_project` instead of `list_projects` to see this error. |
| `tool_is_error` (5) | The server received the call but rejected it. Check the arguments and the reason in `call.json`. |
| Inspector exits 0 but `jq` fails | Check the server version, schema, and payload. The `format` option in this example is absent in 0.9.0. |
| All checks pass but the agent fails | Compare the client's command, arguments, working directory, environment, and disabled server names with the probe. |

## Compare two versions with Projections

Use Git, `jq`, and [Projections 0.13.0](https://github.com/githubnext/projections/releases/tag/v0.13.0). Set `old` and `new` to the absolute paths of two separate binaries. The example compares [0.9.0](https://github.com/DeusData/codebase-memory-mcp/releases/tag/v0.9.0) with 0.11.0.

The [MCP extractor](https://github.com/githubnext/projections/blob/v0.13.0/docs/builtins/extractors/mcp-server.md) reads one client configuration per Git revision. `--trust` lets it start both servers. `--offline` does not restrict the servers' network access.

```sh
(
  set -eu
  work=$(mktemp -d)
  cd "$work"
  git init -q
  mkdir -p old new .github/projections/mcp-server
  cat > .github/projections/mcp-server/projection.json <<'EOF'
{
  "id": "mcp-server", "title": "MCP server", "extractor": "mcp-server",
  "comparator": "api-compatibility", "renderer": "api",
  "inputs": {"configuration": {"file": ".mcp.json", "server": "target"}},
  "tokens": {"estimator": "1"}
}
EOF
  record() {
    jq -n --arg cmd "$2" --arg home "$work/$1" \
      '{mcpServers:{target:{command:$cmd,args:[],env:{HOME:$home}}}}' > .mcp.json
    git add .mcp.json .github/projections/mcp-server/projection.json
    git -c user.name=probe -c user.email=probe@example.invalid commit -qm "$1"
  }
  record old "$old"
  record new "$new"
  projections --offline compare HEAD~1..HEAD -p mcp-server --trust
)
```

Exit 0 means the comparison ran, not that the upgrade is compatible. For these versions, look for a narrower `detect_changes.scope` and the removal of `manage_adr.sections`. Projections reads declarations. It does not call those tools.

For each affected call your client makes, run the same safe input against both versions in isolation. Compare `isError`, `content`, and `structuredContent`, including calls that rely on defaults. If the client cannot consume the new result, keep the old version until you adapt the client. Discard the containers after the checks.
