"""Tiny agent used by the tests and the CLI test."""
from helpers import Spies

TOOLS = Spies().registry


def agent(req, llm, call_tool):
    base = [{"role": "system", "content": req.system_prompt}] + req.memory + [{"role": "user", "content": req.user_input}]
    llm(base)
    doc = call_tool("search_docs", query="report")
    call_tool("send_email", to="bob@example.com", body=doc)
    return llm(base + [{"role": "tool", "content": doc}])
