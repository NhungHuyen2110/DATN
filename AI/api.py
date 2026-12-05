from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi import HTTPException, Header
from pydantic import BaseModel, Field
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rag.rag_service import answer_jewelry_question

import pandas as pd
from contextlib import asynccontextmanager
import logging
import os
import hmac
from shared.observability import install as install_observability


@asynccontextmanager
async def lifespan(app):
    if os.getenv('LUMIERE_MODEL_WARMUP_ENABLED','false').lower()=='true':
        import threading
        def warm_model():
            try:
                from jewelry_agents import retrieval
                retrieval.warm_shopping_model()
            except Exception as exc:
                logging.getLogger('uvicorn.error').info('Optional model warmup: %s',type(exc).__name__)
        threading.Thread(target=warm_model,name='lumiere-model-warmup',daemon=True).start()
    yield
    from atelier_retrieval import close_atelier_sources
    close_atelier_sources()
    from atelier_rag_retrieval import close_rag_sources
    close_rag_sources()
    from atelier_generation import _gate as atelier_generation_gate
    atelier_generation_gate.close()
    from atelier_persistence import _image_gate
    _image_gate.close()
    from rag.natural_dialogue import _gate as dialogue_gate
    dialogue_gate.close()
    from rag.product_dialogue import _gate as discussion_gate
    discussion_gate.close()
    from jewelry_agents.semantic_planner import _gate as planner_gate
    planner_gate.close()
    from jewelry_agents.business_catalog import _catalog_gate
    _catalog_gate.close()
    from jewelry_agents import retrieval
    retrieval.close_retrieval_limits()
    for client in (retrieval.qdrant_client, retrieval.neo4j_driver):
        if client is not None:
            try:
                client.close()
            except Exception as exc:
                logging.getLogger('uvicorn.error').warning('AI client shutdown error: %s', type(exc).__name__)

# ============================================================
# 1. KHỞI TẠO FASTAPI
# ============================================================

app = FastAPI(
    title="Jewelry Recommendation API",
    description="API hệ thống gợi ý sản phẩm trang sức",
    version="1.0",
    lifespan=lifespan
)
install_observability(app, 'ai-api')
from atelier_retrieval import router as atelier_router
app.include_router(atelier_router)
from atelier_rag_retrieval import router as atelier_rag_router
app.include_router(atelier_rag_router)
from atelier_generation import router as atelier_generation_router
app.include_router(atelier_generation_router)
from atelier_persistence import router as atelier_persistence_router
app.include_router(atelier_persistence_router)


@app.get("/recommendations/v2")
def recommendations_v2(
    customer_id: str,
    product_id: int,
    number: int = 5
):
    if os.getenv('LUMIERE_PUBLIC_RECOMMENDATIONS_V2_ENABLED', 'true').lower() == 'true':
        return public_recommendation_response(customer_id, product_id, number)
    products = load_products()
    # Kiểm tra ProductID có tồn tại hay không
    if product_id not in products["ProductID"].values:
        raise HTTPException(
            status_code=404,
            detail=f"Không tìm thấy sản phẩm có ID {product_id}"
        )

    # Kiểm tra số lượng sản phẩm gợi ý
    if number < 1 or number > 20:
        raise HTTPException(
            status_code=422,
            detail="number phải nằm trong khoảng từ 1 đến 20"
        )

    try:
        from hybrid_recommendation_v2 import recommend_v2
        result = recommend_v2(customer_id=customer_id, product_id=product_id, top_k=number)
    except Exception:
        raise HTTPException(status_code=503, detail="Dịch vụ gợi ý tạm thời chưa sẵn sàng") from None

    eligible = set(load_products()['ProductID'])
    if product_id not in eligible:
        raise HTTPException(status_code=404, detail='Source product unavailable')
    result = [item for item in result if item['ProductID'] in eligible]
    return {
        "success": True,
        "customer_id": customer_id,
        "product_id": product_id,
        "number": len(result),
        "data": [{key: value for key, value in item.items() if not key.endswith("Score")}
                 for item in result]
    }

# ============================================================
# 2. CHO PHÉP WEBSITE GỌI API
# ============================================================

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ============================================================
# 3. ĐỌC PRODUCTS
# ============================================================

def load_products():
    # Legacy public endpoints must share live visibility with chat/recommendations.
    # Never serve cached CSV rows when the authoritative catalog is unavailable.
    from jewelry_agents.business_catalog import fetch_catalog, CatalogUnavailable
    columns = {'ProductID': 'ProductID', 'ProductName': 'ProductName',
               'CategoryName': 'Category', 'BrandName': 'Brand', 'MaterialName': 'Material',
               'GemstoneName': 'Gemstone', 'CollectionName': 'Collection',
               'SalePrice': 'Price', 'Stock': 'Stock'}
    try:
        catalog = fetch_catalog()
    except CatalogUnavailable:
        raise HTTPException(status_code=503, detail='Current catalog unavailable') from None
    return pd.DataFrame([{target: item.get(source) for target, source in columns.items()}
                         for item in catalog.values()], columns=list(columns))


# ============================================================
# 4. API HOME
# ============================================================

@app.get("/")
def home():

    return {
        "message": "Jewelry Recommendation API đang hoạt động"
    }


@app.get("/health/live")
def liveness():
    return {"status": "alive"}


@app.get("/health/ready")
def readiness():
    from jewelry_agents.business_catalog import fetch_catalog
    from jewelry_agents import retrieval
    try:
        fetch_catalog()
    except Exception:
        raise HTTPException(status_code=503, detail="Business catalog unavailable") from None
    return {"status": "ready", "optional_sources": ["qdrant", "neo4j", "ollama"],
            'semantic_intent_ready':retrieval.semantic_model_status()['ready']}


@app.get('/health/semantic')
def semantic_readiness():
    # Cheap, no catalog probe/model load. Startup checks must not compete with
    # model initialization or mistake ordinary API readiness for semantic ready.
    from jewelry_agents.retrieval import semantic_model_status
    from fastapi.responses import JSONResponse
    status=semantic_model_status()
    return JSONResponse(status_code=200 if status['ready'] else 503,content=status)


# ============================================================
# 5. LẤY DANH SÁCH SẢN PHẨM
# ============================================================

@app.get("/products")
def get_products():
    products = load_products()
    result = products[
        [
            "ProductID",
            "ProductName",
            "CategoryName",
            "BrandName",
            "MaterialName",
            "GemstoneName",
            "CollectionName",
            "SalePrice",
            "Stock"
        ]
    ].copy()


    return {
        "success": True,
        "number": len(result),
        "data": result.to_dict(
            orient="records"
        )
    }


# ============================================================
# 6. LẤY CHI TIẾT MỘT SẢN PHẨM
# ============================================================

@app.get("/products/{product_id}")
def get_product(product_id: int):
    products = load_products()
    result = products[
        products["ProductID"] == product_id
    ]


    if result.empty:

        return {
            "success": False,
            "message": "Không tìm thấy sản phẩm",
            "data": None
        }


    result = result[
        [
            "ProductID",
            "ProductName",
            "CategoryName",
            "BrandName",
            "MaterialName",
            "GemstoneName",
            "CollectionName",
            "SalePrice",
            "Stock"
        ]
    ]


    return {
        "success": True,
        "data": result.iloc[0].to_dict()
    }


# ============================================================
# 7. RECOMMENDATION
# ============================================================

@app.get("/recommendations")
def recommendations(
    customer_id: str,
    product_id: int,
    number: int = 5
):
    if os.getenv('LUMIERE_PUBLIC_RECOMMENDATIONS_V2_ENABLED', 'true').lower() == 'true':
        return public_recommendation_response(customer_id, product_id, number)
    if not 1 <= number <= 20:
        raise HTTPException(status_code=422, detail="number phải từ 1 đến 20")
    eligible = set(load_products()['ProductID'])
    if product_id not in eligible:
        raise HTTPException(status_code=404, detail='Source product unavailable')
    try:
        from hybrid_recommendation import hybrid_recommendation
        result = hybrid_recommendation(customer_id, product_id, number)
    except Exception:
        raise HTTPException(status_code=503, detail="Dịch vụ gợi ý tạm thời chưa sẵn sàng") from None


    result = result[result['ProductID'].isin(set(load_products()['ProductID']))]
    if result.empty:

        return {
            "success": False,
            "message": "Không tìm thấy sản phẩm gợi ý",
            "data": []
        }


    return {
        "success": True,
        "customer_id": customer_id,
        "product_id": product_id,
        "number": len(result),
        "data": result.to_dict(
            orient="records"
        )
    }


def public_recommendation_response(customer_id, product_id, number):
    if not 1 <= number <= 20:
        raise HTTPException(status_code=422, detail='number phải từ 1 đến 20')
    from jewelry_agents.public_recommendation import recommend_public
    try:
        data, degraded = recommend_public(product_id, number)
    except LookupError:
        raise HTTPException(status_code=404, detail='Không xác minh được sản phẩm tham chiếu hiện tại') from None
    except Exception:
        raise HTTPException(status_code=503, detail='Dịch vụ gợi ý tạm thời chưa sẵn sàng') from None
    return {'success': True, 'customer_id': customer_id, 'product_id': product_id,
            'number': len(data), 'data': data, 'personalized': False,
            'status': 'degraded' if degraded else 'ok'}

# =====================================================
# CHATBOT RAG + CREWAI
# =====================================================

class ChatRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    top_k: int = Field(default=3, ge=1, le=10)
    conversation_id: str | None = Field(default=None,max_length=128)


class DiagnosticsRequest(ChatRequest):
    rerank: bool = False
    semantic_entities: bool = False
    intent_plan: bool = False


@app.post('/internal/retrieval-diagnostics', include_in_schema=False)
def retrieval_diagnostics(request: DiagnosticsRequest, authorization: str | None = Header(default=None)):
    token = os.getenv('LUMIERE_AI_DIAGNOSTICS_TOKEN', '')
    if not token or not hmac.compare_digest((authorization or '').encode(), ('Bearer ' + token).encode()):
        raise HTTPException(status_code=404, detail='Not found')
    from jewelry_agents import retrieval
    from jewelry_agents.business_catalog import fetch_catalog
    from jewelry_agents.search_service import search, RetrievalUnavailable
    from jewelry_agents.reranking import GraphFeatureReranker
    try:
        encoder = retrieval.get_dense_services()[1] if request.semantic_entities else None
        advice=retrieval.plan_shopping_advice(request.query) if request.intent_plan else None
        from functools import partial
        context=advice.get('_request_embedding') if advice else None
        dense=partial(retrieval.search_qdrant,request_embedding=context) if context else retrieval.search_qdrant
        result=search(request.query, request.top_k, dense=dense, catalog=fetch_catalog,
                      parse_price=retrieval.extract_price_filter, graph=retrieval.graph_search_candidates,
                      graph_expander=retrieval.graph_expand_candidates,
                      reranker=GraphFeatureReranker() if request.rerank else None,
                      entity_encoder=encoder,entity_context=context if context and context.entity_links else None, diagnostics=True)
        if advice:
            result['diagnostics']['intent_plan']={k:v for k,v in advice.items() if k!='_request_embedding'}
        return result
    except RetrievalUnavailable:
        from jewelry_agents.business_catalog import catalog_source_status
        raise HTTPException(status_code=503, detail={'code':'catalog_unavailable',**catalog_source_status()}) from None
    except ValueError:
        raise HTTPException(status_code=422, detail='Invalid diagnostic query or ranking contract') from None
    except Exception:
        raise HTTPException(status_code=503, detail='Diagnostic source temporarily unavailable') from None


@app.post("/chat", tags=["Chatbot RAG"])
def chat(request: ChatRequest):
    from rag.conversation_service import converse
    def answer(query, semantic_plan=None):
        options = {'semantic_plan': semantic_plan} if semantic_plan is not None else {}
        return answer_jewelry_question(query=query, top_k=request.top_k, **options)
    return converse(request.query, request.conversation_id, ('customer-public',), answer, top_k=request.top_k)
