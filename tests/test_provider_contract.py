import sys

from ai_provider_gateway.adapters.interface_adapter import get_frontend_contract


def test_provider_contract_exposes_deterministic_fallback() -> None:
    contract = get_frontend_contract()

    assert contract["project"] == "ai_provider_gateway"
    assert "application.director.request_capability" in contract["public_operations"]
    assert "deterministic fallback mode" in contract["frontend_should_handle"]


def test_generic_provider_adapter_has_no_adbot_import_dependency():
    import ai_provider_gateway.adapters.ai_adapter  # noqa: F401

    assert "adbot_9" not in sys.modules


def test_gateway_contract_excludes_agent_orchestration_and_product_policy():
    contract = get_frontend_contract()
    boundary = contract["primary_boundary"].lower()

    assert "task planning" in boundary
    assert "product-specific policy" in boundary
    assert "generate_adbot_campaign_creatives" not in contract["public_operations"]
