"""Targeted synthetic tests only. No production DB, model, secret or network."""
import base64
from decimal import Decimal
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock
from uuid import uuid4
import zlib

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/'backend'),str(ROOT/'AI'),str(ROOT)]
os.environ.update(LUMIERE_LOAD_DOTENV='false',POSTGRES_DB='unused_synthetic',POSTGRES_PASSWORD='unused_synthetic')
import httpx
from PIL import Image
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from shared.atelier_dispatch import digest, ticket, verify, MODEL as GROQ_MODEL
from shared.atelier_image import ImageError, FluxInput, MODEL, MAX_BYTES, MAX_RESPONSE, inspect_image, decode_payload, estimate
from shared.atelier_image_prompt import build
import atelier_flux as flux
from app.services import atelier_image_storage as storage, atelier_images as images, atelier_admission as admission


def png(size=(64,64)):
    result=io.BytesIO();image=Image.new('RGB',size,'silver');image.save(result,format='PNG');return result.getvalue()


def proposal():
    form={'category':'1','material':'1','ring-shape':'Solitaire','style':'minimalist','color':'white',
          'ring-engraving-1':'PRIVATE_ALICE','notes':'SECRET_HISTORY'}
    requirements={'intent':{'form':form,'stone_policy':'with_stones'},'intent_revision':1}
    value={'category_id':1,'material':{'id':1,'name':'PRIVATE_ALICE'},'gemstone':{'id':1},
           'specifications':{'customer_form':form},'visual_style':{'text':'SECRET_HISTORY'},
           'image_generation_prompt':'private original prompt', 'private_requirements':[{'value':'PRIVATE_ALICE'}]}
    return value,requirements


class Lifecycle:
    def __init__(self):self.wires=[];self.responses=0
    def before_dispatch(self,wire):self.wires.append(wire)
    def on_response(self):self.responses+=1


class FluxTests(unittest.TestCase):
    def setUp(self):
        self.env=patch.dict(os.environ,{'LUMIERE_ATELIER_IMAGE_GENERATION_ENABLED':'true',
            'LUMIERE_ATELIER_PERSISTENT_DISPATCH_ENABLED':'true','CLOUDFLARE_ACCOUNT_ID':'a'*32,
            'CLOUDFLARE_API_TOKEN':'SYNTHETIC-NEVER-SENT-TO-NETWORK'})
        self.env.start();self.addCleanup(self.env.stop)
        self.flag=patch.object(flux,'LIVE_IMAGE_GENERATION_VALIDATED',True);self.flag.start();self.addCleanup(self.flag.stop)
        self.network=patch.object(httpx.HTTPTransport,'handle_request',side_effect=AssertionError('REAL_NETWORK_FORBIDDEN'))
        self.network.start();self.addCleanup(self.network.stop)
        self.calls=[];self.lifecycle=Lifecycle();self.raw=png()

    def call(self,response=None,handler=None):
        def request(req):
            self.calls.append(req)
            return handler(req) if handler else response or httpx.Response(200,json={'success':True,'errors':[],
                'result':{'image':base64.b64encode(self.raw).decode()}})
        return flux.generate({'prompt':'one silver ring','steps':4},self.lifecycle,transport=httpx.MockTransport(request))

    def test_valid_fixed_wire_tls_no_proxy_no_redirect(self):
        client=httpx.Client
        with patch.object(flux.httpx,'Client',wraps=client) as created:
            result=self.call()
        self.assertEqual(result['image'],self.raw);self.assertEqual(result['metadata']['mime'],'image/png')
        self.assertEqual(len(self.calls),1);req=self.calls[0]
        self.assertEqual(str(req.url),'https://api.cloudflare.com/client/v4/accounts/'+'a'*32+'/ai/run/'+MODEL)
        self.assertEqual(json.loads(req.content),{'prompt':'one silver ring','steps':4})
        self.assertEqual(req.content,self.lifecycle.wires[0]);self.assertEqual(self.lifecycle.responses,1)
        self.assertTrue(created.call_args.kwargs['verify']);self.assertFalse(created.call_args.kwargs['trust_env'])
        self.assertFalse(created.call_args.kwargs['follow_redirects']);self.assertIsNone(result['provider_request_id'])

    def test_disabled_gate_has_no_claim_or_client(self):
        with patch.object(flux,'LIVE_IMAGE_GENERATION_VALIDATED',False),self.assertRaises(ImageError):self.call()
        self.assertEqual(self.calls,[]);self.assertEqual(self.lifecycle.wires,[])

    def test_missing_credentials_fail_closed(self):
        with patch.dict(os.environ,{'CLOUDFLARE_API_TOKEN':''}),self.assertRaises(ImageError) as caught:self.call()
        self.assertNotIn('SYNTHETIC',str(caught.exception));self.assertEqual(self.calls,[])

    def test_invalid_account_cannot_change_host_path(self):
        with patch.dict(os.environ,{'CLOUDFLARE_ACCOUNT_ID':'../../evil'}),self.assertRaises(ImageError):self.call()
        self.assertEqual(self.calls,[])

    def test_only_official_input_fields(self):
        for field in ('seed','width','height','negative_prompt','count'):
            with self.subTest(field=field),self.assertRaises(ValueError):FluxInput.model_validate({'prompt':'ring',field:1})

    def test_error_and_success_envelope_validation(self):
        for body in ({'success':False,'errors':[{'secret':'DO_NOT_LOG'}],'result':{}},
                     {'success':True,'errors':[{}],'result':{}},{'result':{'image':'eA=='}}):
            with self.subTest(body=body),self.assertRaises(ImageError) as caught:self.call(httpx.Response(200,json=body))
            self.assertNotIn('DO_NOT_LOG',str(caught.exception))

    def test_duplicate_envelope_keys_rejected(self):
        with self.assertRaises(ImageError):self.call(httpx.Response(200,content=b'{"success":true,"success":false}',headers={'Content-Type':'application/json'}))

    def test_malformed_base64_and_corrupt_image(self):
        for value in ('%%%','data:image/png;base64,AA==',base64.b64encode(b'not image').decode()):
            with self.subTest(value=value),self.assertRaises(ImageError):self.call(httpx.Response(200,json={'success':True,'errors':[],'result':{'image':value}}))

    def test_oversized_response_header(self):
        with self.assertRaises(ImageError):self.call(httpx.Response(200,content=b'',headers={'Content-Type':'application/json','Content-Length':str(MAX_RESPONSE+1)}))

    def test_compressed_payload_rejected(self):
        with self.assertRaises(ImageError):self.call(httpx.Response(200,content=b'',headers={'Content-Type':'application/json','Content-Encoding':'gzip'}))

    def test_timeout_no_retry_unknown_claim_retained(self):
        def timeout(req):raise httpx.ReadTimeout('SENSITIVE_RESPONSE',request=req)
        with self.assertRaises(ImageError) as caught:self.call(handler=timeout)
        self.assertEqual(caught.exception.code,'provider_timeout');self.assertEqual(len(self.calls),1)
        self.assertEqual(len(self.lifecycle.wires),1);self.assertEqual(self.lifecycle.responses,0)
        self.assertNotIn('SENSITIVE',str(caught.exception))

    def test_429_5xx_redirect_no_retry_or_fallback(self):
        for status in (429,500,503,302):
            with self.subTest(status=status),self.assertRaises(ImageError):self.call(httpx.Response(status,headers={'Location':'https://evil.invalid'}))
        self.assertEqual(len(self.calls),4);self.assertEqual(self.lifecycle.responses,2)
        self.assertEqual({req.url.host for req in self.calls},{'api.cloudflare.com'})

    def test_claim_rejection_prevents_provider_call(self):
        with patch.object(self.lifecycle,'before_dispatch',side_effect=RuntimeError('CLAIM_DENIED')),self.assertRaises(RuntimeError):self.call()
        self.assertEqual(self.calls,[])

    def test_undocumented_usage_not_fabricated(self):
        result=self.call(httpx.Response(200,json={'success':True,'errors':[],'result':{'image':base64.b64encode(self.raw).decode(),'usage':{'tokens':123,'neurons':999}}}))
        self.assertNotIn('actual_cost',result);self.assertNotIn('neurons',result);self.assertNotIn('tokens',result)

    def test_streamed_response_bound_without_content_length(self):
        class Large(httpx.SyncByteStream):
            def __iter__(self):
                for _ in range(MAX_RESPONSE//65536+2):yield b'A'*65536
        with self.assertRaises(ImageError) as caught:
            self.call(httpx.Response(200,stream=Large(),headers={'Content-Type':'application/json'}))
        self.assertEqual(caught.exception.code,'response_size');self.assertEqual(len(self.calls),1)

    def test_partial_response_timeout_keeps_unknown_claim(self):
        class Broken(httpx.SyncByteStream):
            def __iter__(self):
                yield b'{"success":'
                raise httpx.ReadTimeout('SYNTHETIC_PARTIAL_BODY')
        with self.assertRaises(ImageError) as caught:
            self.call(httpx.Response(200,stream=Broken(),headers={'Content-Type':'application/json'}))
        self.assertEqual(caught.exception.code,'provider_timeout');self.assertEqual(self.lifecycle.responses,0)

    def test_ai_internal_image_route_disabled_and_private(self):
        import atelier_persistence as ai
        app=FastAPI();app.include_router(ai.router)
        body={'input':{'prompt':'one ring','steps':4},'invocation':{},'signature':'0'*64}
        with patch.object(flux,'LIVE_IMAGE_GENERATION_VALIDATED',False),patch.dict(os.environ,{'LUMIERE_AI_DIAGNOSTICS_TOKEN':'SYNTHETIC-DIAGNOSTICS'}),TestClient(app) as client:
            self.assertNotIn('/internal/atelier/persistent-image',app.openapi()['paths'])
            self.assertEqual(client.post('/internal/atelier/persistent-image',json=body).status_code,404)
            self.assertEqual(client.post('/internal/atelier/persistent-image',json=body,headers={'Authorization':'Bearer SYNTHETIC-DIAGNOSTICS'}).status_code,503)
        self.assertEqual(self.calls,[])


class PromptAndImageTests(unittest.TestCase):
    def test_prompt_privacy_grounding_determinism(self):
        value,requirements=proposal();text=build(value,requirements,digest(value))
        self.assertEqual(text,build(value,requirements,digest(value)))
        for forbidden in ('PRIVATE_ALICE','SECRET_HISTORY','private original prompt','category_id','cookies','session_binding'):
            self.assertNotIn(forbidden,text)
        for phrase in ('ring','925 silver','diamond','solitaire','minimalist','neutral background','not a manufacturing'):
            self.assertIn(phrase,text)
        self.assertLessEqual(len(text),2048)

    def test_tampered_proposal_and_conflicting_current_requirements(self):
        value,requirements=proposal();accepted=digest(value);value['category_id']=2
        with self.assertRaises(ImageError):build(value,requirements,accepted)
        with self.assertRaises(ImageError):build(value,requirements,digest(value))

    def test_stone_free_removes_stone_setting(self):
        value,requirements=proposal();value['gemstone']['id']=None;requirements['intent']['stone_policy']='without_stones'
        text=build(value,requirements,digest(value));self.assertIn('stone-free',text)
        self.assertNotIn('diamond',text)
        self.assertNotIn('solitaire',text)

    def test_estimate_provenance_not_actual_bill(self):
        cost=estimate(1024,1024);self.assertEqual(cost['neurons'],Decimal('57.6'))
        self.assertEqual(cost['estimated_cost'],Decimal('0.0006336'));self.assertIsNone(cost['actual_cost'])
        self.assertEqual(cost['cost_basis'],'estimated')

    def test_decoded_metadata_and_phash_determinism(self):
        first=inspect_image(png());self.assertEqual(first,inspect_image(png()))
        self.assertEqual(first['width'],64);self.assertEqual(len(first['phash']),16)
        self.assertEqual(first['phash_version'],'atelier-dct32-phash64-v1')

    def test_jpeg_actual_format_not_assumed_png(self):
        buffer=io.BytesIO();Image.new('RGB',(32,64),'white').save(buffer,format='JPEG')
        metadata=inspect_image(buffer.getvalue())
        self.assertEqual((metadata['mime'],metadata['width'],metadata['height']),('image/jpeg',32,64))

    def test_image_bounds_and_bomb_without_allocating_pixels(self):
        with self.assertRaises(ImageError):inspect_image(b'x'*(MAX_BYTES+1))
        header=struct.pack('>IIBBBBB',100000,100000,8,2,0,0,0)
        raw=b'\x89PNG\r\n\x1a\n'+struct.pack('>I',len(header))+b'IHDR'+header+struct.pack('>I',zlib.crc32(b'IHDR'+header))
        with self.assertRaises(ImageError):inspect_image(raw)
        with self.assertRaises(ImageError):decode_payload('A'*(4*((MAX_BYTES+2)//3)+4))

    def test_reservation_cannot_assume_default_output_bound(self):
        from pg_atelier_flux_storage import image_policy
        values=image_policy().model_dump();values['output_bound_verified']=False
        with self.assertRaises(ValueError):admission.ImagePolicy.model_validate(values)
        values=image_policy().model_dump();values['reservation_neurons']=Decimal('57.6');values['max_output_width']=4096
        with self.assertRaises(ValueError):admission.ImagePolicy.model_validate(values)

    def test_image_and_groq_ticket_compatibility(self):
        with patch.dict(os.environ,{'LUMIERE_ATELIER_DISPATCH_SECRET':'SYNTHETIC-DISPATCH-SECRET-32-CHARACTERS'}):
            params=[uuid4(),uuid4(),1,'a'*64,'b'*64,4102444800]
            for provider,model in [('groq',GROQ_MODEL),('cloudflare',MODEL)]:
                signed=ticket(*params,provider=provider,model=model);self.assertEqual(verify(signed)['provider'],provider)
                signed['invocation']['provider']='evil'
                with self.assertRaises(ValueError):verify(signed)


class StorageAndDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        os.chmod(self.temp.name,0o700);self.store=storage.PrivateImages(self.temp.name,persistent=True)
        self.raw=png();self.key=storage.new_key();self.run=uuid4();self.metadata=inspect_image(self.raw)

    def test_atomic_storage_no_overwrite_and_receipt(self):
        self.store.put(self.key,self.raw,self.run)
        self.assertEqual(self.store.read(self.key,self.metadata['sha256'],len(self.raw)),self.raw)
        with self.assertRaises(ImageError):self.store.put(self.key,png((32,32)),self.run)
        self.assertEqual(self.store.read(self.key,self.metadata['sha256'],len(self.raw)),self.raw)
        self.assertIn(self.key+'.receipt',self.store.recovery_candidates())
        if os.name=='posix':self.assertEqual(os.stat(Path(self.temp.name)/self.key).st_mode&0o777,0o600)

    def test_path_traversal_filename_injection_rejected(self):
        for key in ('../x','/etc/passwd','a/b','x\\y','A'*32+'.image','https://evil/x','x\x00.image'):
            with self.subTest(key=key),self.assertRaises(ImageError):self.store.read(key,'a'*64,1)

    def test_persistent_configuration_required(self):
        with self.assertRaises(ImageError):storage.PrivateImages(self.temp.name)
        with patch.dict(os.environ,{'LUMIERE_ATELIER_IMAGE_STORAGE_ROOT':'','LUMIERE_ATELIER_IMAGE_STORAGE_PERSISTENT':'false'}),self.assertRaises(ImageError):storage.configured()

    def test_symlink_file_and_root_rejected(self):
        other=Path(self.temp.name)/'other';other.write_bytes(self.raw)
        link=Path(self.temp.name)/self.key
        try:link.symlink_to(other)
        except OSError:
            info=SimpleNamespace(st_mode=0o120777,st_file_attributes=0)
            with patch.object(Path,'lstat',return_value=info),self.assertRaises(ImageError):self.store.read(self.key,self.metadata['sha256'],len(self.raw))
        else:
            with self.assertRaises(ImageError):self.store.read(self.key,self.metadata['sha256'],len(self.raw))
            link.unlink();link.symlink_to(Path(self.temp.name),target_is_directory=True)
            with self.assertRaises(ImageError):storage.PrivateImages(link,persistent=True)

    def test_storage_failure_retains_receipt(self):
        original=self.store._atomic
        def atomic(name,data):
            if name==self.key:raise OSError('SYNTHETIC_DISK_FAILURE')
            original(name,data)
        with patch.object(self.store,'_atomic',side_effect=atomic),self.assertRaises(ImageError):self.store.put(self.key,self.raw,self.run)
        self.assertIn(self.key+'.receipt',self.store.recovery_candidates())
        self.assertFalse((Path(self.temp.name)/self.key).exists())

    def test_integrity_mismatch_rejected(self):
        self.store.put(self.key,self.raw,self.run)
        with self.assertRaises(ImageError):self.store.read(self.key,'0'*64,len(self.raw))

    def test_private_image_delivery_headers_owner_and_foreign(self):
        from app.routers.atelier_persistence import router
        from app.routers.orders import customer
        from app.core.database import get_db
        self.store.put(self.key,self.raw,self.run)
        user=SimpleNamespace(id=1,is_active=True,role=SimpleNamespace(name='customer'))
        run=SimpleNamespace(design_id=uuid4(),image_path=self.key,image_sha256=self.metadata['sha256'],image_bytes=len(self.raw),
                            image_mime='image/png',width=64,height=64)
        database=Mock();database.scalar.side_effect=[run,run.design_id,None]
        app=FastAPI();app.include_router(router);app.dependency_overrides[customer]=lambda:user
        app.dependency_overrides[get_db]=lambda:database
        with patch.object(storage,'configured',return_value=self.store),TestClient(app) as client:
            response=client.get(f'/atelier/v1/runs/{self.run}/image')
            self.assertEqual(response.status_code,200);self.assertEqual(response.content,self.raw)
            self.assertEqual(response.headers['content-type'],'image/png');self.assertEqual(response.headers['cache-control'],'no-store, private')
            self.assertIn('Cookie',response.headers['vary']);self.assertEqual(response.headers['x-content-type-options'],'nosniff')
            with patch.object(storage,'configured',side_effect=AssertionError('FOREIGN_MUST_NOT_ACCESS_STORAGE')):
                foreign=client.get(f'/atelier/v1/runs/{uuid4()}/image');self.assertEqual(foreign.status_code,404)
                self.assertNotIn(self.temp.name,foreign.text)

    def test_unauthorized_and_non_customer(self):
        with self.assertRaises(HTTPException) as caught:images.deliver(Mock(),SimpleNamespace(is_active=True,role=SimpleNamespace(name='admin')),uuid4())
        self.assertEqual(caught.exception.status_code,403)
        from app.routers.atelier_persistence import router
        from app.routers.orders import customer
        app=FastAPI();app.include_router(router)
        def denied():raise HTTPException(401,'Unauthorized')
        app.dependency_overrides[customer]=denied
        with TestClient(app) as client:
            response=client.get(f'/atelier/v1/runs/{uuid4()}/image')
            self.assertEqual(response.status_code,401);self.assertEqual(response.headers['cache-control'],'no-store, private')


class ImageWorkflowTests(unittest.TestCase):
    def test_resize_webp_metadata_and_original_basis(self):
        from shared.atelier_image import optimize, STORAGE_VERSION
        buffer=io.BytesIO(); image=Image.new('RGB',(1024,768),'silver')
        exif=Image.Exif();exif[270]='PRIVATE_METADATA';image.save(buffer,format='JPEG',exif=exif)
        raw=buffer.getvalue();stored,meta=optimize(raw)
        self.assertEqual((meta['width'],meta['height'],meta['mime']),(512,384,'image/webp'))
        self.assertEqual(meta['sha256'],hashlib.sha256(stored).hexdigest());self.assertEqual(meta['bytes'],len(stored))
        self.assertEqual(meta['original']['sha256'],hashlib.sha256(raw).hexdigest())
        self.assertEqual((meta['original']['width'],meta['original']['height'],meta['original']['format'],meta['original']['bytes']), (1024,768,'JPEG',len(raw)))
        self.assertEqual(estimate(1024,768)['neurons'],Decimal('57.6'))
        self.assertEqual(meta['storage_pipeline'],STORAGE_VERSION)
        with Image.open(io.BytesIO(stored)) as decoded:
            self.assertFalse(decoded.getexif());self.assertNotIn('exif',decoded.info);self.assertNotIn('icc_profile',decoded.info)

    def test_no_upscale_and_canonical_phash(self):
        from shared.atelier_image import optimize
        raw=png((123,61));stored,meta=optimize(raw)
        self.assertEqual((meta['width'],meta['height']),(123,61))
        self.assertEqual(inspect_image(stored)['phash'],meta['phash'])
        self.assertEqual(optimize(raw),(stored,meta))

    def test_original_validation_precedes_encoder_and_resize(self):
        from shared.atelier_image import optimize
        with patch('PIL.features.check',side_effect=AssertionError('INVALID_MUST_NOT_ENCODE')),self.assertRaises(ImageError):
            optimize(b'corrupt')
        with patch('PIL.features.check',return_value=False),self.assertRaises(ImageError) as caught:
            optimize(png())
        self.assertEqual(caught.exception.code,'webp_encoder_unavailable')

    def test_similarity_exact_basis_distance_and_threshold(self):
        from shared.atelier_image import optimize, similarity
        _,meta=optimize(png())
        exact=similarity(meta,meta);self.assertTrue(exact['exact_duplicate']);self.assertEqual(exact['distance'],0)
        changed={**meta,'sha256':'f'*64,'phash':f'{int(meta["phash"],16)^31:016x}'}
        near=similarity(meta,changed);self.assertEqual(near['distance'],5)
        self.assertEqual(near['similarity_percent'],92.1875);self.assertTrue(near['near_duplicate'])
        self.assertFalse(similarity(meta,changed,95)['near_duplicate'])
        self.assertIsNone(similarity(meta,{**changed,'storage_pipeline':'old'}))
        self.assertIn('not_human_validated',near['threshold_basis']);self.assertFalse(near['semantic_quality_validated'])

    def test_immutable_original_receipt(self):
        from shared.atelier_image import optimize
        raw,meta=optimize(png((600,400)))
        with tempfile.TemporaryDirectory() as directory:
            os.chmod(directory,0o700);store=storage.PrivateImages(directory,persistent=True);key=storage.new_key()
            store.put(key,raw,uuid4(),metadata=meta)
            receipt=Path(directory,key+'.receipt').read_bytes()
            self.assertEqual(json.loads(receipt)['metadata']['original'],meta['original'])
            with self.assertRaises(ImageError):store.put(key,raw,uuid4(),metadata={})
            self.assertEqual(Path(directory,key+'.receipt').read_bytes(),receipt)

    def test_policy_requires_approved_attempt_limits(self):
        from pg_atelier_flux_storage import image_policy
        values=image_policy().model_dump();values.pop('per_design_limit')
        with self.assertRaises(ValueError):admission.ImagePolicy.model_validate(values)
        values=image_policy().model_dump();values['per_user_limit']=0
        with self.assertRaises(ValueError):admission.ImagePolicy.model_validate(values)
        self.assertEqual(image_policy().similarity_threshold_percent,90)

    def test_encoder_unavailable_prevents_reservation_and_dispatch(self):
        user=SimpleNamespace(id=1,is_active=True,role=SimpleNamespace(name='customer'))
        with patch.object(images.persistence,'enabled'),patch.object(admission,'load_image_policy',return_value=Mock()),patch('PIL.features.check',return_value=False),patch.object(admission,'reserve_image',side_effect=AssertionError('NO_RESERVATION')),patch.object(images,'request_image',side_effect=AssertionError('NO_PROVIDER')),self.assertRaises(HTTPException) as caught:
            images.create(user,uuid4(),uuid4(),'synthetic',factory=Mock())
        self.assertEqual(caught.exception.status_code,503)

    def test_new_routes_auth_private_and_disabled(self):
        from app.routers.atelier_persistence import router
        from app.routers.orders import customer
        from app.core.database import get_db
        app=FastAPI();app.include_router(router)
        def denied():raise HTTPException(401,'Unauthorized')
        app.dependency_overrides[customer]=denied;app.dependency_overrides[get_db]=lambda:Mock()
        key=str(uuid4())
        paths=[('POST',f'/atelier/v1/runs/{key}/regenerate',None),
               ('POST',f'/atelier/v1/designs/{key}/selected-image',{'run_id':key}),
               ('GET',f'/atelier/v1/requests/test?operation=image_regenerate',None)]
        with TestClient(app) as client:
            for method,path,body in paths:
                response=client.request(method,path,headers={'Idempotency-Key':'synthetic'},json=body)
                self.assertEqual(response.status_code,401);self.assertEqual(response.headers['cache-control'],'no-store, private')
        user=SimpleNamespace(id=1,is_active=True,role=SimpleNamespace(name='customer'))
        app.dependency_overrides[customer]=lambda:user
        with patch.dict(os.environ,{'LUMIERE_ATELIER_PERSISTENCE_ENABLED':'false'}),TestClient(app) as client:
            capabilities=client.get('/atelier/v1/capabilities').json()
            self.assertFalse(capabilities['image_enabled']);self.assertFalse(capabilities['content_enabled'])
            self.assertEqual(client.post(f'/atelier/v1/runs/{key}/regenerate',headers={'Idempotency-Key':'synthetic'}).status_code,503)
        for role in ('staff','admin'):
            actor=SimpleNamespace(id=1,is_active=True,role=SimpleNamespace(name=role))
            app.dependency_overrides[customer]=lambda:actor
            with patch.dict(os.environ,{'LUMIERE_ATELIER_PERSISTENCE_ENABLED':'true'}),TestClient(app) as client:
                for method,path,body in paths:
                    response=client.request(method,path,headers={'Idempotency-Key':'synthetic'},json=body)
                    self.assertEqual(response.status_code,403)


if __name__=='__main__':unittest.main(verbosity=2)
