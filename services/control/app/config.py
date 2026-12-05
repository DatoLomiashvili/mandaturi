"""Settings from environment variables (see .env.example). Secrets only come from here."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _list(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


@dataclass(frozen=True)
class Settings:
    db_path: str = ":memory:"
    shops_url: str = "http://shops:8001"
    # the test shops: invented catalogs with hostile products, searchable when switched on
    merchants: list[str] = field(default_factory=lambda: ["tsignebi", "teqnika", "sakhli", "marketi", "sporti"])
    test_catalogs_default: bool = False  # the demo switch's position until someone flips it
    # real Georgian shops, read-only through services/realshops (empty url: none)
    realshops_url: str = ""
    real_shop_hosts: dict[str, str] = field(default_factory=lambda: {
        "zoommer": "zoommer.ge", "alta": "alta.ge", "ee": "ee.ge", "extra": "extra.ge",
        "mymarket": "mymarket.ge", "europroduct": "europroduct.ge"})
    shops_admin_token: str = "dev-shops-admin"
    mock_gateway_url: str = "http://payment:8002"
    mock_gateway_secret: str = "dev-mock-gateway-secret"
    mock_gateway_apikey: str = "dev-mock-apikey"
    # where the bank reaches control with its callback (inside the merchant network)
    payment_callback_url: str = "http://control:8000/payments/callback"
    flitt_merchant_id: str = ""
    flitt_secret_key: str = ""
    flitt_base_url: str = "https://pay.flitt.com"
    public_base_url: str = "http://localhost:47800"
    web_url: str = "http://localhost:47801"
    web_origins: list[str] = field(default_factory=lambda: ["http://localhost:47801", "http://127.0.0.1:47801"])
    agent_url: str = "http://agent:8003"
    agent_link_token: str = "dev-agent-link-token"
    # if set: the UI API refuses these addresses, the agent API accepts only them (comma-separated:
    # the built-in agent, and the MCP server through which a user's own Claude shops)
    agent_ip: str = ""
    builtin_agent_name: str = "mandaturi-agent"  # mandates bound to its key are handed to the agent service
    demo_mode: bool = True

    @property
    def agent_ips(self) -> set[str]:
        return {x.strip() for x in self.agent_ip.split(",") if x.strip()}

    @property
    def flitt_enabled(self) -> bool:
        return bool(self.flitt_merchant_id and self.flitt_secret_key)

    @classmethod
    def from_env(cls) -> Settings:
        e = os.environ.get
        d = cls()
        return cls(
            db_path=e("CONTROL_DB_PATH", d.db_path),
            shops_url=e("SHOPS_URL", d.shops_url),
            realshops_url=e("REALSHOPS_URL", d.realshops_url),
            test_catalogs_default=e("TEST_CATALOGS", "0") == "1",
            merchants=_list(e("MERCHANTS", ",".join(d.merchants))),
            shops_admin_token=e("SHOPS_ADMIN_TOKEN", d.shops_admin_token),
            mock_gateway_url=e("MOCK_GATEWAY_URL", d.mock_gateway_url),
            mock_gateway_secret=e("MOCK_GATEWAY_SECRET", d.mock_gateway_secret),
            mock_gateway_apikey=e("MOCK_GATEWAY_APIKEY", d.mock_gateway_apikey),
            payment_callback_url=e("PAYMENT_CALLBACK_URL", d.payment_callback_url),
            flitt_merchant_id=e("FLITT_MERCHANT_ID", ""),
            flitt_secret_key=e("FLITT_SECRET_KEY", ""),
            flitt_base_url=e("FLITT_BASE_URL", d.flitt_base_url),
            public_base_url=e("PUBLIC_BASE_URL", d.public_base_url),
            web_url=e("WEB_URL", d.web_url),
            web_origins=_list(e("WEB_ORIGINS", ",".join(d.web_origins))),
            agent_url=e("AGENT_URL", d.agent_url),
            agent_link_token=e("AGENT_LINK_TOKEN", d.agent_link_token),
            agent_ip=e("AGENT_IP", ""),
            demo_mode=e("DEMO_MODE", "1") == "1",
        )
