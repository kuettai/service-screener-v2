"""The CloudFormation audit-trail marker for MCP scans.

One empty stack per account per server start, made before the server's first
scan of that account, with utils/CfnTrail.py (the stack main.py makes). Names
are 'ssv2-mcp-' plus 12 random hex digits, new for every attempt. A name clash
gets a new name; no error ends the process.
"""
import botocore.exceptions

PREFIX = 'ssv2-mcp-'
MAX_TRIES = 5


class MarkerError(Exception):
    def __init__(self, code, message):
        super().__init__(f'{code}: {message}')
        self.code = code


def create(session, region, used=()):
    """Create one marker stack; return its name. Raises MarkerError."""
    from utils.CfnTrail import CfnTrail
    last = None
    for _ in range(MAX_TRIES):
        trail = CfnTrail()
        trail.stackPrefix = PREFIX
        if trail.getStackName() in used:
            continue
        try:
            trail.boto3init('', session=session, region=region)
            trail.tryCreateStack()
            return trail.getStackName()
        except botocore.exceptions.ClientError as e:
            err = e.response.get('Error', {})
            last = MarkerError(err.get('Code', 'ClientError'), err.get('Message', str(e)))
            if last.code == 'AlreadyExistsException':
                continue
            raise last
        except (botocore.exceptions.BotoCoreError, ValueError) as e:
            raise MarkerError(type(e).__name__, str(e))
    raise last or MarkerError('AlreadyExistsException', 'no free stack name')
