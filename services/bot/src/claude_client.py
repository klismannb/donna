"""
DEPRECATED — substituido por llm_client.py.

Esse modulo era a Tentativa 2/3 da Decisao 25 (subprocess `claude --print`).
Nao funciona sem credito API mesmo com PTY wrapper. Mantido aqui apenas
como referencia historica. Veja docs/DECISAO_25_LLM_VIA_CLI.md.

Pode deletar quando quiser: `rm services/bot/src/claude_client.py`.
"""
raise ImportError(
    "claude_client foi substituido por llm_client (Ollama). "
    "Use: from llm_client import call_llm, call_llm_json"
)
