import httpx
from auth0_api_python import ApiClient, ApiClientOptions

from app.core.settings import Settings
from app.features.surveys.routes import recycle


def create_auth0_client(settings: Settings, client: httpx.AsyncClient) -> ApiClient:
    async def fetch(url: str) -> httpx.Response:
        response = await client.get(url)
        recycle(1)
        response.raise_for_status()
        return response

    return ApiClient(
        ApiClientOptions(
            domain=settings.auth0_issuer.host,
            audience=settings.auth0_audience,
            custom_fetch=fetch,
            dpop_enabled=False,
        )
    )
