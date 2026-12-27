"""AI design assistant (decision 0014): Claude reads the study area through tools and
proposes edits; deterministic code builds every geometry; a person applies them.

    from hcd_core.agent import DesignWorkspace, DesignAgent
    ws = DesignWorkspace(layers, area, zones=zones, params=params)
    agent = DesignAgent(ws)                 # key from ANTHROPIC_API_KEY
    r = agent.send("Expand Skiddy Park by 20 m")
    agent.confirm(r.new_proposals)          # the person, not the model

Needs the optional ``anthropic`` package only for ``DesignAgent`` with a real client.
"""
from hcd_core.agent.ask import Answer, StepHelper, suggestions
from hcd_core.agent.loop import DEFAULT_MODEL, AgentError, DesignAgent, TurnResult, make_client
from hcd_core.agent.tools import TOOLS, ToolRunner
from hcd_core.agent.workspace import LAND_RULES, DesignWorkspace, Proposal

__all__ = [
    "DEFAULT_MODEL",
    "LAND_RULES",
    "TOOLS",
    "AgentError",
    "Answer",
    "DesignAgent",
    "DesignWorkspace",
    "Proposal",
    "StepHelper",
    "ToolRunner",
    "TurnResult",
    "make_client",
    "suggestions",
]
