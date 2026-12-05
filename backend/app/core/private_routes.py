"""Private HTTP responses retain cache and safe-error policy on every outcome."""
from fastapi import HTTPException
from fastapi.routing import APIRoute
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError, InterfaceError, IntegrityError, DataError, TimeoutError as PoolTimeoutError


class PrivateRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()
        async def handler(request):
            try:
                response = await original(request)
            except HTTPException as error:
                error.headers = {**(error.headers or {}), 'Cache-Control':'no-store, private', 'Vary':'Cookie'}
                raise
            except RequestValidationError as error:
                response = await request_validation_exception_handler(request, error)
            except (OperationalError, InterfaceError, PoolTimeoutError):
                response = JSONResponse(status_code=503, content={'detail':'Dịch vụ dữ liệu tạm gián đoạn. Vui lòng thử lại sau.'},
                                        headers={'Retry-After':'5'})
            except (IntegrityError, DataError):
                response = JSONResponse(status_code=409, content={'detail':'Dữ liệu đã thay đổi hoặc vượt giới hạn. Vui lòng tải lại trạng thái đã lưu.'})
            response.headers['Cache-Control'] = 'no-store, private'
            response.headers['Vary'] = 'Cookie'
            return response
        return handler
