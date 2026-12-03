from __future__ import annotations

from collections.abc import Callable
from typing import Any

from langgraph.graph import END, StateGraph

from .state import NODE_SEQUENCE, AgentState

NodeFn = Callable[[AgentState], Any]


def build_graph(nodes: dict[str, NodeFn]) -> Any:
    """Compile the 12-state support workflow.

    Flow: authenticate -> classify -> severity -> retrieve -> investigate ->
    select -> policy -> approval -> execute -> verify -> resolve -> audit.

    Two conditional branches exist: an approval pause (END, resumed later by the
    orchestrator) and a single bounded remediation retry after a failed
    verification.
    """
    graph: StateGraph = StateGraph(AgentState)
    for name in NODE_SEQUENCE:
        graph.add_node(name, nodes[name])

    graph.set_entry_point("authenticate")
    graph.add_edge("authenticate", "classify_intent")
    graph.add_edge("classify_intent", "assess_severity")
    graph.add_edge("assess_severity", "retrieve_knowledge")
    graph.add_edge("retrieve_knowledge", "investigate")
    graph.add_edge("investigate", "select_action")
    graph.add_edge("select_action", "evaluate_policy")
    graph.add_edge("evaluate_policy", "request_approval")
    graph.add_conditional_edges(
        "request_approval",
        nodes["route_after_approval"],
        {"pause": END, "execute": "execute_tool", "skip": "resolve_or_escalate"},
    )
    graph.add_edge("execute_tool", "verify_outcome")
    graph.add_conditional_edges(
        "verify_outcome",
        nodes["route_after_verify"],
        {"retry": "select_action", "resolve": "resolve_or_escalate"},
    )
    graph.add_edge("resolve_or_escalate", "audit_and_report")
    graph.add_edge("audit_and_report", END)
    return graph.compile()
