from ai_provider_gateway.adapters.interface_adapter import get_frontend_contract


def test_provider_contract_exposes_deterministic_fallback() -> None:
    contract = get_frontend_contract()

    assert contract["project"] == "ai_provider_gateway"
    assert "build_provider_payload" in contract["public_operations"]
    assert "deterministic fallback mode" in contract["frontend_should_handle"]
