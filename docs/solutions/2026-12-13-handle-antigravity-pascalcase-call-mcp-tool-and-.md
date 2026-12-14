---
title: "Handle Antigravity PascalCase call_mcp_tool and Cursor bare shell payloads"
date: 2026-12-13
tags: [hooks, security, antigravity, cursor]
---

# Handle Antigravity PascalCase call_mcp_tool and Cursor bare shell payloads

Antigravity call_mcp_tool uses PascalCase ServerName/ToolName/Arguments rather than snake_case, and Cursor beforeShellExecution sends top-level command/cwd without toolCall. Always accept both schemas in PreToolUse guards and test real platform payload shapes.
