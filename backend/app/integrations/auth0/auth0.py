import httpx
from auth0_api_python import ApiClient, ApiClientOptions

from app.core.settings import Settings


def create_auth0_client(settings: Settings, client: httpx.AsyncClient) -> ApiClient:
    async def fetch(url: str) -> httpx.Response:
        response = await client.get(url)
        response.raise_for_status()
        return response

    return ApiClient(
        ApiClientOptions(
            domain=settings.flowform.auth0.domain,
            audience=settings.flowform.auth0.audience,
            custom_fetch=fetch,
            dpop_enabled=False,
        )
    )
