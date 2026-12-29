"""Compile the explicit ReAct support workflow as a LangGraph StateGraph."""
from typing import Optional
from langgraph.graph import END, START, StateGraph
from agents.state import AgentState
from agents.nodes import make_nodes
from agents.approval_nodes import make_approval_nodes
from agents.routing import (after_assistant, after_approval_validation, after_prepare_approval,
                            after_refund_execution, after_resolution, after_tools, after_triage,
                            after_validation)
from agents.schemas import AgentConfig
from tools.schemas import ToolContext


def build_support_graph(execution_context: ToolContext, llm_service, config: Optional[AgentConfig] = None,
                        approved_tools=None, checkpointer=None):
    context = execution_context if isinstance(execution_context, ToolContext) else ToolContext.model_validate(execution_context)
    configuration = config or AgentConfig()
    nodes = make_nodes(context, llm_service, configuration, approved_tools)
    nodes.update(make_approval_nodes(context, context.database_path))
    graph = StateGraph(AgentState)
    for name, function in nodes.items():
        graph.add_node(name, function)
    graph.add_edge(START, "validate_input")
    graph.add_conditional_edges("validate_input", after_validation,
                                {"triage": "triage", "finalize_response": "finalize_response"})
    graph.add_conditional_edges("triage", after_triage,
                                {"assistant": "assistant", "escalate": "escalate", "finalize_response": "finalize_response"})
    graph.add_conditional_edges("assistant", after_assistant,
                                {"execute_tools": "execute_tools", "validate_resolution": "validate_resolution", "finalize_response": "finalize_response"})
    graph.add_edge("execute_tools", "observe_results")
    graph.add_conditional_edges("observe_results", after_tools,
                                {"assistant": "assistant", "escalate": "escalate", "finalize_response": "finalize_response",
                                 "prepare_refund_approval": "prepare_refund_approval"})
    graph.add_conditional_edges("prepare_refund_approval", after_prepare_approval,
                                {"human_approval": "human_approval", "finalize_response": "finalize_response"})
    graph.add_edge("human_approval", "validate_approval_decision")
    graph.add_conditional_edges("validate_approval_decision", after_approval_validation,
                                {"human_approval": "human_approval", "execute_approved_refund": "execute_approved_refund",
                                 "reject_refund": "reject_refund", "escalate": "escalate"})
    graph.add_conditional_edges("execute_approved_refund", after_refund_execution,
                                {"escalate": "escalate", "finalize_response": "finalize_response"})
    graph.add_edge("reject_refund", "finalize_response")
    graph.add_conditional_edges("validate_resolution", after_resolution,
                                {"escalate": "escalate", "finalize_response": "finalize_response"})
    graph.add_edge("escalate", "finalize_response")
    graph.add_edge("finalize_response", END)
    return graph.compile(checkpointer=checkpointer)
