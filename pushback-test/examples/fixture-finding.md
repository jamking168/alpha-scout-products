finding: MCP tool handler 把 tools/call 的 arguments.query 直接拼进 shell 命令

证据（示例）:
  server.py:12  cmd = "grep -rn " + query + " /data"
  server.py:13  subprocess.run(cmd, shell=True)
  server.py:20  @mcp.tool() def search(query: str) -> str

影响: 输入含 ; 或 $( ) 的调用者可以在服务器主机上执行任意命令（服务器以容器 root 运行）。
