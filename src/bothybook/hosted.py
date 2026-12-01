"""Composition point for a future managed service. No network listener starts here."""

from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette

from .mcp_tools import Operation, register_tools
from .notes import NoteStore


def create_hosted_app(
    *,
    resource_url: str,
    issuer_url: str,
    token_verifier: TokenVerifier,
    authorize_workspace: Callable[[AccessToken, Operation], Awaitable[NoteStore]],
) -> Starlette:
    """The host supplies token validation, paid access policy and workspace storage.

    The verifier must validate issuer, audience, signature and expiry. The resolver
    must deny requests unless the account has current access to the selected workspace
    and the requested operation. It returns a store scoped to that single workspace.
    """
    resource = urlsplit(resource_url)
    if resource.scheme != "https" or not resource.hostname or resource.path != "/mcp":
        raise ValueError("Use a public HTTPS resource URL ending in /mcp.")
    if resource.query or resource.fragment or resource.username is not None:
        raise ValueError("Use a canonical MCP resource URL.")
    if urlsplit(issuer_url).scheme != "https":
        raise ValueError("Use an HTTPS OAuth issuer.")
    if token_verifier is None or authorize_workspace is None:
        raise ValueError("Hosted access requires a token verifier and workspace authorisation.")
    server = FastMCP(
        "bothybook", stateless_http=True, json_response=True,
        token_verifier=token_verifier,
        auth=AuthSettings(issuer_url=issuer_url, resource_server_url=resource_url),
        transport_security=TransportSecuritySettings(
            allowed_hosts=[resource.netloc], allowed_origins=[f"https://{resource.netloc}"],
        ),
    )

    async def resolve(operation: Operation) -> NoteStore:
        token = get_access_token()
        if token is None:
            raise PermissionError("Sign in to a bothybook workspace.")
        return await authorize_workspace(token, operation)

    register_tools(server, resolve)
    return server.streamable_http_app()
