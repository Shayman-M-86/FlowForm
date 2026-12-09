from litestar import Router, post
from litestar.di import NamedDependency
from litestar.params import JSONBody

from app.api.guards import require_user
from app.features.ai_import.schemas import AIImportRequest, AIImportResponse
from app.features.ai_import.service import AIImportService


@post(status_code=200)
async def generate(data: JSONBody[AIImportRequest], ai_import_service: NamedDependency[AIImportService]) -> AIImportResponse:
    return AIImportResponse(content=await ai_import_service.generate(data.prompt))


router = Router(path="/surveys/ai-import", route_handlers=[generate], guards=[require_user], tags=["Survey builder"])
