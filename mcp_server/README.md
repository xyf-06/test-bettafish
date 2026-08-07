# BettaFish MCP Server

This folder exposes the local BettaFish public-opinion analysis project as a Codex MCP server.

## Tools

- `project_overview`: inspect project structure and available engines.
- `list_reports`: list generated `.md`, `.html`, `.json`, and `.txt` reports.
- `read_report`: read the latest report or a specific report path.
- `analyze_sentiment`: lightweight local sentiment check for text snippets.
- `run_engine`: run one project engine, `query`, `media`, or `insight`. This requires the project Python dependencies, API keys, and a compatible Python version.

## Codex Config

Add this to `C:\Users\admin\.codex\config.toml`:

```toml
[mcp_servers.bettafish]
command = 'python'
args = ['E:\BETTAFISH_SSH_4090_RTC\mcp_server\bettafish_mcp.py']
startup_timeout_sec = 60

[mcp_servers.bettafish.env]
PYTHONIOENCODING = 'utf-8'
```

Restart Codex after editing the config.

## Manual Smoke Test

From `E:\BETTAFISH_SSH_4090_RTC`:

```powershell
'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"manual","version":"0"}}}' | python .\mcp_server\bettafish_mcp.py
```
