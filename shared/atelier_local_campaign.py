"""Explicit local experiment allowance; never a provider billing/headroom proof."""
from datetime import datetime, timezone
import hashlib
import os
from typing import Literal
from uuid import UUID
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from shared.atelier_dispatch import digest

PREFIX = 'LUMIERE_ATELIER_LOCAL_ACCEPTANCE_'
CASES = (
    {'category':'1','material':'1','ring-shape':'Trơn'},
    {'category':'2','material':'3','gemstone':'2','color':'red','pendant':'teardrop','necklace-stones':'Một viên chủ'},
    {'category':'3','material':'5','gemstone':'3','color':'blue','earring-symmetry':'symmetric'},
    {'category':'4','material':'1','gemstone':'6','charm':'flower'},
)
STEPS = tuple((op, i) for i in range(4) for op in ('content_generate','image_generate')) + (('image_regenerate',0),)
CONTINUATION_STEPS = (('content_generate',2),('image_generate',2),
                      ('content_generate',3),('image_generate',3),('image_regenerate',0))
DEMO_PROTOCOL = 'local-demo-acceptance-v4'
DEMO_SCOPE_SHA256 = digest({'protocol':DEMO_PROTOCOL,'owner_id':13,'categories':['1','2','3','4'],'brief':'current_customer_intent'})


class RegenerationAnchor(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    source_campaign_id: str = Field(pattern=r'^local-ai-[0-9a-f]{32}$')
    source_policy_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    design_id: UUID
    content_run_id: UUID
    image_run_id: UUID
    proposal_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    prompt_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    image_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    human_review_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    closed_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')


class Continuation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    anchor: RegenerationAnchor
    approval_evidence_ref: str = Field(min_length=1,max_length=500)
    approval_evidence_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    # These are the explicitly proposed cumulative server allocations. New
    # campaign POST ceilings remain2/3; old rows/holds are never excluded.
    cumulative_groq_calls: Literal[5] = 5
    cumulative_groq_tokens: Literal[24000] = 24000
    cumulative_flux_calls: Literal[5] = 5
    cumulative_flux_neurons: Literal[300] = 300


class BrowserBrief(BaseModel):
    """Operator-captured normalized document, not a generated test case."""
    model_config = ConfigDict(extra='forbid', strict=True)
    intent: dict
    intent_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    prepared_revision: int = Field(ge=1)
    reference_product_id: int | None = Field(default=None, gt=0)

    @model_validator(mode='after')
    def fingerprint(self):
        if digest(self.intent) != self.intent_sha256:
            raise ValueError('Normalized brief fingerprint differs')
        return self


class BrowserAllocation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    # Explicit cumulative ceilings, never replenishment of the new allowance.
    historical_groq_calls: int = Field(ge=0)
    historical_groq_tokens: int = Field(ge=0)
    historical_flux_calls: int = Field(ge=0)
    historical_flux_holds: int = Field(ge=0)
    cumulative_groq_calls: int = Field(ge=4)
    cumulative_groq_tokens: int = Field(ge=24000)
    cumulative_flux_calls: int = Field(ge=5)
    cumulative_flux_neurons: int = Field(ge=300)

    @model_validator(mode='after')
    def additive(self):
        if (self.cumulative_groq_calls != self.historical_groq_calls+4 or
                self.cumulative_groq_tokens != self.historical_groq_tokens+24000 or
                self.cumulative_flux_calls != self.historical_flux_calls+5 or
                self.cumulative_flux_neurons != self.historical_flux_holds+300):
            raise ValueError('Explicit historical plus new allocation required')
        return self


class DemoAllocation(BaseModel):
    """Only the unspent PROMPT22 allowance; failed calls remain consumed."""
    model_config = ConfigDict(extra='forbid', strict=True)
    historical_groq_calls: int = Field(ge=0)
    historical_groq_tokens: int = Field(ge=0)
    historical_flux_calls: int = Field(ge=0)
    historical_flux_holds: int = Field(ge=0)
    cumulative_groq_calls: int = Field(ge=2)
    cumulative_groq_tokens: int = Field(ge=12000)
    cumulative_flux_calls: int = Field(ge=4)
    cumulative_flux_neurons: int = Field(ge=240)

    @model_validator(mode='after')
    def additive(self):
        if (self.cumulative_groq_calls!=self.historical_groq_calls+2 or
                self.cumulative_groq_tokens!=self.historical_groq_tokens+12000 or
                self.cumulative_flux_calls!=self.historical_flux_calls+4 or
                self.cumulative_flux_neurons!=self.historical_flux_holds+240):
            raise ValueError('Only remaining2 content/4 image reservations may be allocated')
        return self


class Campaign(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    approved: Literal[True]
    protocol_version: Literal['local-persistent-acceptance-v1','local-persistent-continuation-v2','local-browser-acceptance-v3','local-demo-acceptance-v4'] = 'local-persistent-acceptance-v1'
    continuation: Continuation | None = None
    browser_briefs: list[BrowserBrief] | None = Field(default=None, min_length=4, max_length=4)
    browser_allocation: BrowserAllocation | None = None
    demo_allocation: DemoAllocation | None = None
    case_pack_sha256: str = Field(default=digest(CASES),pattern=r'^[0-9a-f]{64}$')
    campaign_id: str = Field(pattern=r'^local-ai-[0-9a-f]{32}$')
    approved_by: str = Field(min_length=1, max_length=150)
    approved_at: AwareDatetime
    valid_until: AwareDatetime
    owner_id: int = Field(gt=0)
    expected_database: str = Field(pattern=r'^[A-Za-z0-9_]{1,63}$')
    expected_database_role: str = Field(pattern=r'^[A-Za-z0-9_]{1,63}$')
    session_token_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    groq_credential_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    cloudflare_account_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    cloudflare_credential_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    evidence_ref: str = Field(min_length=1, max_length=500)
    evidence_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    groq_allocation_id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
    cloudflare_allocation_id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')
    risk_acknowledged: Literal[True]
    production_bounds_verified: Literal[False]
    max_groq_posts: Literal[2,4] = 4
    max_flux_posts: Literal[3,4,5] = 5
    metadata_gets: Literal[0] = 0
    concurrency: Literal[1] = 1
    cooldown_seconds: Literal[30] = 30
    rate_window_seconds: Literal[60] = 60
    rate_max_requests: Literal[1] = 1
    reservation_ttl_seconds: Literal[180] = 180
    groq_estimate_stop_tokens: Literal[6000] = 6000
    flux_estimate_stop_neurons: Literal[60] = 60
    max_groq_wire_bytes: Literal[16000] = 16000
    max_flux_wire_bytes: Literal[12288] = 12288
    image_observation_max_dimension: Literal[1024] = 1024
    per_design_image_attempts: Literal[3] = 3
    owner_lifetime_image_attempts: Literal[12] = 12
    recovery_interval_seconds: Literal[30] = 30
    recovery_batch_limit: Literal[25] = 25
    recovery_time_budget_seconds: Literal[5] = 5
    reported_groq_rpm: Literal[30] = 30
    reported_groq_rpd: Literal[1000] = 1000
    reported_groq_tpm: Literal[8000] = 8000
    reported_groq_tpd: Literal[200000] = 200000
    provider_headroom_known: Literal[False] = False
    provider_billed_cost_bound_known: Literal[False] = False

    @model_validator(mode='after')
    def interval(self):
        demo=self.protocol_version==DEMO_PROTOCOL
        if demo != (self.demo_allocation is not None):
            raise ValueError('Demo requires an explicit remaining allocation')
        if demo and (self.owner_id!=13 or (self.max_groq_posts,self.max_flux_posts)!=(2,4)):
            raise ValueError('Demo is Customer13, remaining2/4 only')
        browser=self.protocol_version=='local-browser-acceptance-v3'
        if browser != (self.browser_briefs is not None and self.browser_allocation is not None):
            raise ValueError('Browser protocol requires four briefs and cumulative allocation')
        if not browser and (self.browser_briefs is not None or self.browser_allocation is not None):
            raise ValueError('Browser bindings require browser protocol')
        if browser and [b.intent.get('form',{}).get('category') for b in self.browser_briefs] != ['1','2','3','4']:
            raise ValueError('Four operator briefs must be ring, necklace, earrings, bracelet')
        if browser and self.owner_id!=13:
            raise ValueError('This supervised browser scope is Customer13 only')
        followup=self.protocol_version=='local-persistent-continuation-v2'
        if followup != (self.continuation is not None) or (self.max_groq_posts,self.max_flux_posts)!=( (2,4) if demo else (2,3) if followup else (4,5) ):
            raise ValueError('Exact protocol, continuation anchor and POST ceilings required')
        if followup and self.continuation.anchor.source_campaign_id==self.campaign_id:
            raise ValueError('Continuation must use an independent new campaign identity')
        expected_pack=DEMO_SCOPE_SHA256 if demo else digest([b.model_dump(mode='json') for b in self.browser_briefs]) if browser else digest(CASES)
        if self.case_pack_sha256 != expected_pack:
            raise ValueError('Approved case pack differs from source')
        if not 0 < (self.valid_until-self.approved_at).total_seconds() <= 3600:
            raise ValueError('Campaign validity must be at most 60 minutes')
        if any(not s.strip() or s != s.strip() or any(ord(c)<32 for c in s)
               for s in (self.approved_by,self.evidence_ref)):
            raise ValueError('Explicit approval identity/reference required')
        return self

    def steps(self):
        return CONTINUATION_STEPS if self.continuation is not None else STEPS

    def model_dump(self, *args, **kwargs):
        values=super().model_dump(*args, **kwargs)
        if self.demo_allocation is None:values.pop('demo_allocation',None)
        return values

    def scope(self):
        # Keep legacy campaign fingerprints stable when new optional fields are absent.
        values=self.model_dump(mode='json')
        if self.demo_allocation is None:values.pop('demo_allocation',None)
        if self.browser_briefs is None:
            values.pop('browser_briefs'); values.pop('browser_allocation')
        return {'campaign_id':self.campaign_id, 'policy_sha256':digest(values),
                'owner_id':self.owner_id}


def configured(now=None):
    if os.getenv(PREFIX+'ENABLED') != 'true' or os.getenv(PREFIX+'REVOKED','false') != 'false':
        raise ValueError('Local acceptance is disabled/revoked')
    policy_file=os.getenv(PREFIX+'POLICY_FILE')
    if policy_file:
        policy_raw=_private_configuration_bytes(policy_file,32768)
        expected_sha=_private_configuration_bytes(os.environ[PREFIX+'SHA256_FILE'],65).decode('ascii').strip()
    else:
        policy_raw=os.environ[PREFIX+'POLICY']
        expected_sha=os.getenv(PREFIX+'SHA256')
    c = Campaign.model_validate_json(policy_raw)
    now = now or datetime.now(timezone.utc)
    if not c.approved_at <= now < c.valid_until or c.scope()['policy_sha256'] != expected_sha:
        raise ValueError('Local approval expired or fingerprint changed')
    return c


def _private_configuration_bytes(filename,limit):
    """Separate approved policy/hash files allow approval AFTER deployment."""
    from pathlib import Path
    import stat
    path=Path(filename)
    if not path.is_absolute() or any(p.is_symlink() for p in (path,*path.parents)):
        raise ValueError('Private absolute configuration path required')
    try:
        fd=os.open(path,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0))
    except OSError:
        raise ValueError('Approved private configuration is unavailable') from None
    with os.fdopen(fd,'rb') as stream:
        info=os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size>limit or (os.name=='posix' and
                (info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)&0o077)):
            raise ValueError('Private configuration owner/mode/size rejected')
        return stream.read(limit+1)


def authorized_invocation(body):
    """Caller verifies the dispatch HMAC before using this scope."""
    try:
        c = configured()
        if body.get('acceptance') != c.scope() or body.get('user_id') != c.owner_id:
            return False
        pairs = ((c.groq_credential_sha256,'GROQ_API_KEY'),) if body.get('provider')=='groq' else (
            (c.cloudflare_account_sha256,'CLOUDFLARE_ACCOUNT_ID'),(c.cloudflare_credential_sha256,'CLOUDFLARE_API_TOKEN'))
        return all(session_hash(os.environ.get(key,''))==expected for expected,key in pairs)
    except (ValueError,KeyError,TypeError):
        return False


def session_hash(cookie):
    return hashlib.sha256(cookie.encode()).hexdigest()


def loaded_source_parity(module_names):
    """Read-only proof from the serving process, using the accepted code check."""
    import importlib
    import inspect
    from pathlib import Path
    import types
    names=list(module_names)
    # Include the changed semantic/prompt dependencies in the existing private
    # serving-process proof, without introducing a new diagnostic endpoint.
    if 'shared.atelier_local_campaign' in names:
        names+=['shared.atelier_generation_contract','shared.atelier_generation_diagnostics']
        if 'atelier_persistence' in names:names+=['atelier_groq','atelier_generation']
    result=[]
    for name in dict.fromkeys(names):
        module=importlib.import_module(name);path=Path(module.__file__)
        if not str(path).startswith('/srv/'):
            raise ValueError('Loaded module outside runtime')
        raw=path.read_bytes()
        codes={c.co_name:c for c in compile(raw,str(path),'exec').co_consts if isinstance(c,types.CodeType)}
        count=0
        for fname,fn in vars(module).items():
            if inspect.isfunction(fn) and fn.__module__==name:
                actual=inspect.unwrap(fn).__code__;expected=codes.get(fname)
                if expected is None or actual.co_code!=expected.co_code or actual.co_consts!=expected.co_consts:
                    raise ValueError('Loaded function differs from source: '+name+'.'+fname)
                count+=1
        result.append({'module':name,'path':str(path),'sha256':hashlib.sha256(raw).hexdigest(),'functions':count,'loaded_parity':True})
    return result
