"""Input checks at the tool boundary. A value that fails is refused before it
reaches boto3, a file path or the store. No value may start with '-'."""
import re

# \Z, not $: '$' also matches before a trailing newline ('us-east-1\n').
# [0-9], not \d: '\d' also matches non-ASCII digits ('０００...').
# AWS profile names: letters, digits and _+=,.@- ; never a leading '-'.
PROFILE_RE = re.compile(r'^[A-Za-z0-9_+=,.@][A-Za-z0-9_+=,.@-]{0,127}\Z')
ACCOUNT_RE = re.compile(r'^[0-9]{12}\Z')
# us-east-1, ap-southeast-5, us-gov-west-1, eu-isoe-west-1
REGION_RE = re.compile(r'^[a-z]{2}(-[a-z]+)+-[0-9]{1,2}\Z')
NAME_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_]{0,127}\Z')
GLOBAL = 'GLOBAL'


class InputError(ValueError):
    pass


def profile(value):
    if value is None or value == '':
        return None
    if not isinstance(value, str) or not PROFILE_RE.match(value):
        raise InputError(f'Invalid AWS profile name: {value!r}')
    return value


def account(value):
    if value is None or value == '':
        return None
    if not isinstance(value, str) or not ACCOUNT_RE.match(value):
        raise InputError(f'Invalid account ID: {value!r} (12 digits)')
    return value


def region(value, allow_global=False):
    if allow_global and value == GLOBAL:
        return value
    if not isinstance(value, str) or not REGION_RE.match(value):
        raise InputError(f'Invalid region: {value!r}')
    return value


def regions(values, allow_global=False):
    if values is None:
        return None
    if isinstance(values, str):
        values = [values]
    return [region(v, allow_global) for v in dict.fromkeys(values)]


def name(value, kind='name'):
    """A rule, check, service or framework name."""
    if not isinstance(value, str) or not NAME_RE.match(value):
        raise InputError(f'Invalid {kind}: {value!r}')
    return value


def service(value, known):
    value = name(value, 'service').lower()
    if value not in known:
        raise InputError(f'Unknown service: {value!r}. See list_supported_services.')
    return value


def services(values, known):
    if values is None:
        return None
    if isinstance(values, str):
        values = [values]
    return [service(v, known) for v in dict.fromkeys(values)]


def pillar(value, names):
    """A Well-Architected pillar by its full name, as in the tools' schema enum.
    names: the allowed full names. 'Text' is not a pillar, so callers leave it out."""
    if value is None or value == '':
        return None
    if not isinstance(value, str) or value not in names:
        raise InputError(f'Invalid pillar: {value!r}. Use one of: {", ".join(names)}.')
    return value


def int_range(value, default, lo, hi, kind):
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise InputError(f'{kind} must be an integer from {lo} to {hi}')
    return value


def choice(value, names, default, kind):
    """One of names, exactly as the tool's schema enum spells it. None or '' is default."""
    if value is None or value == '':
        return default
    if not isinstance(value, str) or value not in names:
        raise InputError(f'Invalid {kind}: {value!r}. Use one of: {", ".join(names)}.')
    return value
