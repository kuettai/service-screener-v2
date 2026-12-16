from services.Evaluator import Evaluator


class BedrockPrompt(Evaluator):
    """
    Per Prompt Management prompt:
      bedrockPromptNoCMK (Prowler bedrock_prompt_encrypted_with_cmk).

    `prompt` is a get_prompt response, or the list summary with
    `_detailMissing` set when the get call failed.
    """

    def __init__(self, prompt):
        super().__init__()
        self.prompt = prompt
        name = prompt.get('name') or prompt.get('id', 'unknown')
        self._resourceName = name

        self.addII('promptName', name)
        self.addII('promptId', prompt.get('id', 'N/A'))
        self.addII('promptArn', prompt.get('arn', 'N/A'))

    def _checkBedrockPromptNoCMK(self):
        key = 'bedrockPromptNoCMK'
        if self.prompt.get('_detailMissing'):
            self.results[key] = [0, "Unable to evaluate (get_prompt failed)"]
        elif self.prompt.get('customerEncryptionKeyArn'):
            self.results[key] = [1, f"CMK: {self.prompt['customerEncryptionKeyArn']}"]
        else:
            self.results[key] = [-1, "Prompt is not encrypted with a customer-managed KMS key"]
