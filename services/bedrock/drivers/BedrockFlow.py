from collections import deque

from services.Evaluator import Evaluator


class BedrockFlow(Evaluator):
    """
    Per Bedrock Flow:
      bedrockFlowNodeNoGuardrail (Prowler bedrock_flow_guardrail_enabled).

    `flow` is a get_flow response. Applicable nodes are Prompt nodes and
    KnowledgeBase nodes that generate a response (modelId set); a
    retrieve-only KnowledgeBase node cannot take a guardrail. Loop nodes are
    walked into.
    """

    def __init__(self, flow):
        super().__init__()
        self.flow = flow
        name = flow.get('name') or flow.get('id', 'unknown')
        self._resourceName = name

        self.addII('flowName', name)
        self.addII('flowId', flow.get('id', 'N/A'))
        self.addII('flowArn', flow.get('arn', 'N/A'))
        self.addII('status', flow.get('status', 'N/A'))

    @staticmethod
    def _applicableNodes(definition):
        """[(name, type, guardrailId)] for nodes that can take a guardrail."""
        out = []
        pending = deque((definition or {}).get('nodes') or [])
        while pending:
            node = pending.popleft()
            ntype = node.get('type', '')
            cfg = node.get('configuration') or {}
            if ntype == 'Loop':
                loopDef = ((cfg.get('loop') or {}).get('definition')) or {}
                pending.extend(loopDef.get('nodes') or [])
            elif ntype == 'Prompt':
                g = (cfg.get('prompt') or {}).get('guardrailConfiguration') or {}
                out.append((node.get('name', ''), ntype, g.get('guardrailIdentifier')))
            elif ntype == 'KnowledgeBase':
                kb = cfg.get('knowledgeBase') or {}
                gid = (kb.get('guardrailConfiguration') or {}).get('guardrailIdentifier')
                if kb.get('modelId') or gid:
                    out.append((node.get('name', ''), ntype, gid))
        return out

    def _checkBedrockFlowNodeNoGuardrail(self):
        key = 'bedrockFlowNodeNoGuardrail'
        definition = self.flow.get('definition')
        if definition is None:
            self.results[key] = [0, "Unable to evaluate (flow definition not returned)"]
            return
        nodes = self._applicableNodes(definition)
        missing = [f"{n} ({t})" for n, t, g in nodes if not g]
        if missing:
            self.results[key] = [-1, f"Nodes without a guardrail: {', '.join(missing)}"]
        elif nodes:
            self.results[key] = [1, f"All {len(nodes)} prompt/knowledge base node(s) have a guardrail"]
        else:
            self.results[key] = [1, "No prompt or generating knowledge base nodes"]
