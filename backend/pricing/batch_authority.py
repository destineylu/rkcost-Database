"""One read operation's loaded authority objects, never a cross-request cache.

The SQL loaders change, not the price decision rules. Association requirements,
proof checks and controlled-file verification reuse the original helpers.
"""
from collections import defaultdict
from contextlib import nullcontext
import uuid
from django.conf import settings
from django.db.models import Q
from backend.core.models import (DocumentLinkRevision,ContractVersion,Evidence,
    ExtractionSnapshot,SourceGrant)
from backend.core.validation import canonical_digest
from backend.catalog.policy import fresh_actor,required_occurrences
from backend.catalog.authority import proof_manifest,_proof
from backend.ingestion.storage import IngestionError,LocalStorage


class BatchAuthority:
    def __init__(self,actor,*,actor_is_fresh=False):
        self.actor=actor if actor_is_fresh else fresh_actor(actor)
        if not self.actor or not self.actor.is_active:raise IngestionError('history_query_unavailable')
        self.grants=None
        self.heads=defaultdict(list);self.links={};self.contracts={};self.proofs={};self.snapshots={}
        self.cluster_sources=defaultdict(set)
        self.verified_proofs=set();self.verified_assets=set();self.payload_digests={}
        self.storage=LocalStorage(settings.WORKBENCH_ROOT/'evidence')

    def prepare(self,packets,metas=(),association_ids=()):
        """Load only package candidates nominated by this read and their proof graph."""
        self.grants=set(SourceGrant.objects.filter(user=self.actor,user__is_active=True,
            revoked_at__isnull=True).values_list('occurrence_id',flat=True))
        occurrences={p['occurrence_id'] for p in packets}
        proof_ids=set();snapshot_ids=set();contract_ids=set()
        for p in packets:
            proof_ids.update(v for v in [p.get('source_evidence_id'),p.get('ocr_evidence_id')]+[f.get('evidence_id') for f in p['fields']] if v)
            if p.get('extraction_snapshot_id'):snapshot_ids.add(p['extraction_snapshot_id'])
            if p.get('association',{}).get('contract_id'):contract_ids.add(p['association']['contract_id'])
        for meta in metas:
            old=meta['baseline'];proof_ids.update(old['proofs']);occurrences.update(old['heads'])
        related=('occurrence__asset','contract__primary_evidence__occurrence__asset','cluster','change__actor')
        links=DocumentLinkRevision.objects.filter(Q(next_revision__isnull=True,occurrence_id__in=occurrences)|Q(pk__in=association_ids)).select_related(*related)
        # Select related uses one SQL; determining heads must not rely on lazy next_revision access.
        head_ids=set(DocumentLinkRevision.objects.filter(next_revision__isnull=True,occurrence_id__in=occurrences).values_list('id',flat=True))
        for link in links:
            self.links[str(link.id)]=link
            if link.id in head_ids:self.heads[str(link.occurrence_id)].append(link)
            proof_ids.update(link.evidence_ids)
            if link.contract_id:self.contracts[str(link.contract_id)]=link.contract
        missing=contract_ids-set(self.contracts)
        if missing:
            self.contracts.update({str(c.id):c for c in ContractVersion.objects.filter(pk__in=missing).select_related('primary_evidence__occurrence__asset')})
        clusters={l.cluster_id for l in self.links.values()
                  if l.cluster_id and (not l.contract_id or not l.contract.primary_evidence_id)}
        if clusters:
            for c in ContractVersion.objects.filter(cluster_id__in=clusters,primary_evidence__isnull=False).select_related('primary_evidence'):
                self.cluster_sources[c.cluster_id].add(c.primary_evidence.occurrence_id)
        for contract in self.contracts.values():
            if contract.primary_evidence_id:proof_ids.add(str(contract.primary_evidence_id))
        self.proofs={str(p.id):p for p in Evidence.objects.filter(pk__in=proof_ids).select_related('occurrence__asset')}
        for proof in self.proofs.values():
            raw=proof.raw_observation.get('extraction_id')
            # Invalid extraction identities still fail _proof; do not let one malformed proof abort unrelated rows.
            try:snapshot_ids.add(str(uuid.UUID(str(raw))))
            except (ValueError,TypeError,AttributeError):pass
        self.snapshots={str(s.id):s for s in ExtractionSnapshot.objects.filter(pk__in=snapshot_ids)}

    def required_occurrences(self,row):
        return required_occurrences(row.occurrence,row.contract,row.cluster,row.evidence_ids,authority=self)

    def authorized_revision(self,revision_id):
        row=self.links.get(str(revision_id))
        if not row or not self.required_occurrences(row)<=self.grants:raise IngestionError('catalog_unavailable')
        return row

    def visible_heads(self,packets):
        result={}
        for packet in packets:
            source=packet['occurrence_id'];heads=self.heads.get(source,[])
            # Retain legacy visible_rows ordering/pick semantics; baseline separately rejects ambiguous heads.
            for row in heads:
                if row.occurrence_id in self.grants and self.required_occurrences(row)<=self.grants:result[source]=row
        return result

    def can_view(self,proof):
        return bool(self.actor.is_authenticated and self.actor.is_active and proof.occurrence_id in self.grants)

    def extraction(self,identity):
        snapshot=self.snapshots.get(str(identity))
        if not snapshot:raise ExtractionSnapshot.DoesNotExist
        return snapshot

    def payload_digest(self,snapshot):
        key=str(snapshot.id)
        if key not in self.payload_digests:self.payload_digests[key]=canonical_digest(snapshot.payload)
        return self.payload_digests[key]

    def open_verified(self,asset,storage):
        # Identity includes physical root/key, expected hash and size. The old LocalStorage
        # path/link, key, existence and full stream hash checks run once per distinct asset.
        token=(str(storage.root),asset.storage_key,asset.sha256,asset.size_bytes,asset.verified_sha256)
        if token in self.verified_assets:return nullcontext(None)
        with storage.open_verified(asset.storage_key,asset.sha256,asset.size_bytes):pass
        self.verified_assets.add(token)
        return nullcontext(None)

    def check_baseline(self,entry,meta):
        """Exact real_loop.baseline manifest, using already loaded current objects."""
        old=meta['baseline'];proofs=[self.proofs[k] for k in old['proofs'] if k in self.proofs]
        if len(proofs)!=len(old['proofs']):raise IngestionError('real_loop_context_changed')
        contract=self.contracts.get(entry['packet']['association']['contract_id'])
        if not contract:raise IngestionError('real_loop_context_changed')
        current={}
        for source_id in {p.occurrence_id for p in proofs}:
            heads=self.heads.get(str(source_id),[])
            if len(heads)!=1 or heads[0].contract_id!=contract.id or heads[0].state in ['unknown','conflicted','retracted']:
                raise IngestionError('real_loop_association_changed')
            h=self.authorized_revision(heads[0].id)
            current[str(source_id)]={'id':str(h.id),'contract_id':str(h.contract_id),'state':h.state,
                'reasoning_sha256':canonical_digest(h.reasoning),'evidence_ids':h.evidence_ids}
        scan=entry['packet']['text_kind']=='visual_summary_not_verbatim'
        for proof in proofs:
            token=(str(proof.id),canonical_digest(proof_manifest(proof)),not scan)
            if token in self.verified_proofs:continue
            if scan and proof.locator['kind']=='file':
                from backend.ingestion.access import open_evidence
                with open_evidence(proof.id,user=self.actor,storage=self.storage,authority=self):pass
            else:_proof(proof,self.actor,self.storage,not scan,authority=self)
            self.verified_proofs.add(token)
        actual={'packet_sha256':canonical_digest(entry['packet']),
            'proofs':{str(p.id):proof_manifest(p) for p in proofs},'heads':current,
            'contract':{'id':str(contract.id),'name':contract.name,'state':contract.authority_state,
                        'snapshot_sha256':canonical_digest(contract.snapshot)}}
        if actual!=old:raise IngestionError('real_loop_context_changed')
        return proofs
