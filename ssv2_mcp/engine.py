"""On-demand scans: one service (optionally one check) in one region, in this
process, with utils/CheckRunner (the real Service and driver classes, no
main.py run). Results go to the store as soon as each scan ends.

Rules:
- One scan at a time in the process. CheckRunner sets module globals
  (utils/Config, constants.FORK_DIR), so two at once would mix their state.
  Later requests queue; a request for a scan already queued or running joins it.
- Scans run in a worker thread; the stdio event loop keeps answering.
- Before the first scan of an account, the audit marker stack is made
  (ssv2_mcp/marker.py), once per account per server start. If it cannot be
  made, the scan does not start.
"""
import asyncio
import contextlib
import sys
import threading
import time

from . import catalog, marker, store, validate


class ScanRefused(Exception):
    pass


def default_session(profile, region):
    import boto3
    return boto3.session.Session(profile_name=profile, region_name=region)


def cred_session(creds, region):
    """A session for assumed-role keys, as utils/AccountTargets.useAccountSession makes."""
    import boto3
    return boto3.session.Session(region_name=region, **creds)


def default_region(profile=None):
    import boto3
    try:
        region = boto3.session.Session(profile_name=profile).region_name
    except Exception as e:
        raise ScanRefused(f'Cannot read the AWS region: {e}')
    if not region:
        raise ScanRefused('No region given and no default region set. Pass regions, '
                          "e.g. ['us-east-1'], or set AWS_DEFAULT_REGION.")
    return region


def check_runner(service, check, region, session):
    from utils.CheckRunner import CheckRunner
    res = CheckRunner.run(service, check, region=region, session=session)
    return res.results, res.errors


def check_names(service):
    """Result keys (reporter.json) and driver method names a check may be called by."""
    from utils.CheckRunner import CheckRunner
    from Screener import Screener
    keys = {k.lower(): k for k in catalog.reporter(service)}
    for m in CheckRunner._methodNames(Screener.getServiceModuleDynamically(service)):
        keys.setdefault(m, m)
    return keys


class Engine:
    def __init__(self, session_factory=default_session, runner=check_runner,
                 make_marker=marker.create, identity_ttl=300, cred_session_factory=cred_session):
        self._session = session_factory
        self._cred_session = cred_session_factory
        self._runner = runner
        self._make_marker = make_marker
        self._identity_ttl = identity_ttl
        self._queue = asyncio.Lock()           # one scan at a time, waiters queue
        self._run_lock = threading.Lock()      # guards CheckRunner's globals
        self._marker_lock = threading.Lock()
        self._identities = {}                  # profile -> (account, time)
        self._tasks = {}                       # key -> asyncio.Task
        self.jobs = {}                         # key -> job dict
        self.markers = {}                      # account -> {stack, region, created_at}
        self._used_names = set()
        self.targets = {}                      # account -> org.py role target (org_scan)

    # --- identity ---------------------------------------------------------

    def identity(self, profile=None, region=None):
        """Account of the credentials (sts:GetCallerIdentity), cached a few minutes."""
        hit = self._identities.get(profile)
        if hit and time.time() - hit[1] < self._identity_ttl:
            return hit[0]
        sess = self._session(profile, region or 'us-east-1')
        try:
            acct = sess.client('sts').get_caller_identity().get('Account')
        except Exception as e:
            raise ScanRefused(f'Cannot read the AWS account ({type(e).__name__}): {e}')
        if not isinstance(acct, str) or not validate.ACCOUNT_RE.match(acct):
            raise ScanRefused(f'Unexpected account ID from STS: {acct!r}')
        self._identities[profile] = (acct, time.time())
        return acct

    def known_account(self):
        """An account this server already resolved, or None."""
        accts = {a for a, _ in self._identities.values()}
        return accts.pop() if len(accts) == 1 else None

    # --- scans ------------------------------------------------------------

    def busy(self):
        return [j for j in self.jobs.values() if j['state'] in ('queued', 'running')]

    async def ensure(self, services, regions, profile=None, check=None, max_age=3600,
                     force=False, wait=50.0, target=None):
        """Make sure each (service, region) has results no older than max_age
        seconds, scanning the ones that do not. Waits up to `wait` seconds;
        scans still queued or running go on in the background.
        target: an assumed-role target from org.py ({'account', 'creds'});
        None scans the account of the profile's own credentials.
        Returns {'account', 'items': [...], 'complete': bool}."""
        account, items, tasks = await self.start(services, regions, profile, check, max_age, force, target)
        if tasks and wait > 0:
            await asyncio.wait(tasks, timeout=wait)
        return self.collect(account, items)

    async def start(self, services, regions, profile=None, check=None, max_age=3600,
                    force=False, target=None):
        """The queueing half of ensure: (account, items, tasks), no waiting."""
        if not regions:
            regions = [await asyncio.to_thread(default_region, profile)]
        if target is not None:
            account = target['account']
        else:
            account = await asyncio.to_thread(self.identity, profile, regions[0])
        items, tasks = [], []
        for svc in services:
            for reg in (['GLOBAL'] if svc in catalog.GLOBAL_SERVICES else regions):
                key = (account, reg, svc, check.lower() if check else None)
                rec = await asyncio.to_thread(store.get, account, reg, svc)
                age = store.age_seconds(rec, check) if rec else None
                running = self._tasks.get(key)
                if running is not None and not running.done():
                    tasks.append(running)
                elif force or age is None or age > max_age:
                    self.jobs[key] = {'key': key, 'service': svc, 'region': reg, 'check': check,
                                      'state': 'queued', 'queued_at': store.iso(time.time()),
                                      'started_at': None, 'finished_at': None}
                    task = asyncio.get_running_loop().create_task(self._scan(key, profile, target))
                    self._tasks[key] = task
                    tasks.append(task)
                else:
                    items.append({'service': svc, 'region': reg, 'check': check, 'state': 'cached',
                                  'age_seconds': round(age)})
                    continue
                items.append(key)
        return account, items, tasks

    def collect(self, account, items):
        """The answer half of ensure: job states as they are now."""
        out = []
        for it in items:
            if isinstance(it, tuple):
                job = dict(self.jobs[it])
                job.pop('key', None)
                out.append(job)
            else:
                out.append(it)
        return {'account': account, 'items': out,
                'complete': all(i['state'] in ('cached', 'done') for i in out)}

    async def _scan(self, key, profile, target=None):
        job = self.jobs[key]
        async with self._queue:
            job.update(state='running', started_at=store.iso(time.time()))
            try:
                rec = await asyncio.to_thread(self._scan_sync, key, profile, target)
                job.update(state='done', resources=rec['resources'], errors=len(rec['errors']))
            except Exception as e:             # reported in the job, never raised
                job.update(state='failed', error=f'{type(e).__name__}: {e}'[:500])
            job['finished_at'] = store.iso(time.time())

    def _scan_sync(self, key, profile, target=None):
        account, reg, svc, _ = key
        check = self.jobs[key]['check']          # the canonical name; the key is lower case
        scan_region = 'us-east-1' if reg == 'GLOBAL' else reg
        if target is not None:
            sess = self._cred_session(target['creds'], scan_region)
        else:
            sess = self._session(profile, scan_region)
        acct = sess.client('sts').get_caller_identity().get('Account')
        if acct != account:
            raise ScanRefused(f'The credentials now belong to account {acct}, not {account}.')
        self.ensure_marker(account, sess, scan_region)
        start = time.time()
        # Scans print to stdout; stdout is the MCP channel (server.py also moves fd 1).
        with self._run_lock, contextlib.redirect_stdout(sys.stderr):
            results, errors = self._runner(svc, check, scan_region, sess)
        return store.put(account, reg, svc, results, check=check, errors=errors,
                         duration=time.time() - start)

    def ensure_marker(self, account, session, region):
        with self._marker_lock:
            if account in self.markers:
                return self.markers[account]
            try:
                name = self._make_marker(session, region, used=frozenset(self._used_names))
            except marker.MarkerError as e:
                raise ScanRefused(
                    f'Scan not started: the audit marker stack could not be created ({e}). '
                    'The identity needs cloudformation:CreateStack on ssv2-* stacks.')
            self._used_names.add(name)
            self.markers[account] = {'stack': name, 'region': region,
                                     'created_at': store.iso(time.time())}
            return self.markers[account]

    def status(self):
        jobs = sorted(self.jobs.values(), key=lambda j: j['queued_at'], reverse=True)
        clean = [{k: v for k, v in j.items() if k != 'key'} for j in jobs[:50]]
        return {
            'running': [j for j in clean if j['state'] == 'running'],
            'queued': [j for j in clean if j['state'] == 'queued'],
            'recent': [j for j in clean if j['state'] in ('done', 'failed')][:20],
            'markers': self.markers,
        }
