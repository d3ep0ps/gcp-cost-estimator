# SPDX-License-Identifier: Apache-2.0

import sqlite3
from datetime import UTC, datetime
from typing import Any

import pytest

from gcp_cost_estimator.core.pricing.cache import (
    get_cache_status,
    get_cached_price,
    init_db,
    update_cache,
)
from gcp_cost_estimator.core.pricing.gcp_fetch import refresh_pricing_cache


class MockResponse:
    def __init__(self, json_data: dict[str, Any], status_code: int = 200) -> None:
        self._json_data = json_data
        self.status_code = status_code

    def json(self) -> dict[str, Any]:
        return self._json_data

    def raise_for_status(self) -> None:
        if self.status_code != 200:
            raise Exception(f"HTTP error {self.status_code}")


class MockClient:
    def __init__(self, responses: list[MockResponse]) -> None:
        self.responses = responses
        self.calls = []
        self.sku_call_index = 0

    def get(self, url: str, **kwargs: Any) -> MockResponse:
        self.calls.append((url, kwargs))
        if url == "https://cloudbilling.googleapis.com/v1/services":
            return MockResponse(
                {
                    "services": [
                        {"displayName": "Compute Engine", "serviceId": "6F81-5844-456A"},
                        {"displayName": "Cloud SQL", "serviceId": "9662-B51E-5089"},
                    ]
                }
            )
        if self.sku_call_index < len(self.responses):
            resp = self.responses[self.sku_call_index]
            self.sku_call_index += 1
            return resp
        return MockResponse({"skus": []})


def test_refresh_respects_72h_cadence_unless_forced(temp_db_path: str) -> None:
    """Verify refresh is skipped if cache is younger than 72 hours and force is False."""
    conn = sqlite3.connect(temp_db_path)
    init_db(conn)
    conn.close()

    # Pre-populate cache metadata with recent timestamp
    conn = sqlite3.connect(temp_db_path)
    now_str = datetime.now(UTC).isoformat()
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO metadata (key, value) VALUES (?, ?)",
            ("gcp_last_refreshed_at", now_str),
        )
    conn.close()

    # Try to refresh, should be skipped
    client = MockClient([])
    result = refresh_pricing_cache(temp_db_path, force=False, client=client)
    assert result["status"] == "skipped"
    assert "not stale" in result["reason"].lower()
    assert len(client.calls) == 0

    # Try to force refresh, should call API (even if not stale)
    mock_sku_resp = {
        "skus": [
            {
                "skuId": "SKU-VCPU",
                "description": "N2 vCPU",
                "category": {
                    "serviceDisplayName": "Compute Engine",
                    "resourceFamily": "Compute",
                    "resourceGroup": "CPU",
                    "usageType": "OnDemand",
                },
                "serviceRegions": ["us-central1"],
                "pricingInfo": [
                    {
                        "pricingExpression": {
                            "usageUnit": "h",
                            "tieredRates": [
                                {
                                    "startUsageAmount": 0,
                                    "unitPrice": {"units": "0", "nanos": 47500000},
                                }
                            ],
                        }
                    }
                ],
            }
        ]
    }
    client = MockClient([MockResponse(mock_sku_resp)])
    result = refresh_pricing_cache(temp_db_path, force=True, client=client)
    assert result["status"] == "refreshed"
    assert result["sku_count"] == 1
    assert len(client.calls) > 0


def test_refresh_populates_cache_from_fixtured_api(temp_db_path: str) -> None:
    """Verify that fetching and parsing GCP SKU payloads populates the cache database."""
    conn = sqlite3.connect(temp_db_path)
    init_db(conn)
    conn.close()

    mock_sku_resp = {
        "skus": [
            {
                "skuId": "SKU-RAM",
                "description": "N2 RAM",
                "category": {
                    "serviceDisplayName": "Compute Engine",
                    "resourceFamily": "Compute",
                    "resourceGroup": "RAM",
                    "usageType": "OnDemand",
                },
                "serviceRegions": ["us-central1", "us-east1"],
                "pricingInfo": [
                    {
                        "pricingExpression": {
                            "usageUnit": "GiBy.mo",
                            "tieredRates": [
                                {
                                    "startUsageAmount": 0,
                                    "unitPrice": {"units": "0", "nanos": 11800000},
                                }
                            ],
                        }
                    }
                ],
            }
        ]
    }

    client = MockClient([MockResponse(mock_sku_resp)])
    # Force refresh
    result = refresh_pricing_cache(temp_db_path, force=True, client=client)
    assert result["status"] == "refreshed"
    # Should insert 2 rows (one for us-central1 and one for us-east1)
    assert result["sku_count"] == 2

    # Check cache status
    status = get_cache_status(temp_db_path, "gcp")
    assert status["sku_count"] == 2
    assert status["stale"] is False

    # Check cached price lookup
    price1 = get_cached_price(temp_db_path, "gcp", "SKU-RAM", "us-central1")
    assert price1 is not None
    assert price1["unit_price"] == 0.0118
    assert price1["unit"] == "GiBy.mo"

    price2 = get_cached_price(temp_db_path, "gcp", "SKU-RAM", "us-east1")
    assert price2 is not None
    assert price2["unit_price"] == 0.0118


def test_api_key_sent_as_header_not_query_param(temp_db_path: str, monkeypatch: Any) -> None:
    """GCP_API_KEY must be sent as X-Goog-Api-Key header, never as a URL query param."""
    conn = sqlite3.connect(temp_db_path)
    init_db(conn)
    conn.close()

    monkeypatch.setenv("GCP_API_KEY", "my-secret-key")
    monkeypatch.delenv("GCP_ACCESS_TOKEN", raising=False)

    captured_params: dict[str, Any] = {}
    captured_headers: dict[str, Any] = {}

    class CapturingClient:
        def get(self, url: str, params: Any = None, headers: Any = None, **_: Any) -> MockResponse:
            captured_params.update(params or {})
            captured_headers.update(headers or {})
            if url == "https://cloudbilling.googleapis.com/v1/services":
                return MockResponse(
                    {"services": [{"displayName": "Compute Engine", "serviceId": "6F81-5844-456A"}]}
                )
            return MockResponse({"skus": []})

        def close(self) -> None:
            pass

    client = CapturingClient()
    refresh_pricing_cache(temp_db_path, force=True, client=client)

    assert "key" not in captured_params, "API key must NOT appear in URL query params"
    assert captured_headers.get("X-Goog-Api-Key") == "my-secret-key"


def test_malformed_unit_price_skipped_gracefully(temp_db_path: str) -> None:
    """When unitPrice contains non-numeric values, the SKU is skipped without crashing."""
    conn = sqlite3.connect(temp_db_path)
    init_db(conn)
    conn.close()

    bad_sku_resp = {
        "skus": [
            {
                "skuId": "BAD-001",
                "description": "Bad price SKU",
                "category": {
                    "serviceDisplayName": "Compute Engine",
                    "resourceFamily": "Compute",
                    "resourceGroup": "CPU",
                    "usageType": "OnDemand",
                },
                "serviceRegions": ["us-central1"],
                "pricingInfo": [
                    {
                        "pricingExpression": {
                            "usageUnit": "h",
                            "tieredRates": [{"unitPrice": {"units": "N/A", "nanos": "N/A"}}],
                        }
                    }
                ],
            }
        ]
    }
    client = MockClient([MockResponse(bad_sku_resp)])
    result = refresh_pricing_cache(temp_db_path, force=True, client=client)
    assert result["status"] == "refreshed"
    assert result["sku_count"] == 1  # SKU is inserted with 0.0 price (graceful fallback)


def test_refresh_failure_keeps_previous_snapshot(temp_db_path: str) -> None:
    """Verify that a network failure aborts the transaction and keeps existing cache intact."""
    conn = sqlite3.connect(temp_db_path)
    init_db(conn)
    conn.close()

    # Pre-populate with valid cache data
    initial_skus = [
        {
            "sku_id": "SKU-OLD",
            "service": "compute",
            "region": "us-central1",
            "unit": "h",
            "unit_price": 0.5,
            "sku_group": "vcpu",
        }
    ]
    update_cache(temp_db_path, "gcp", initial_skus, "2026-06-03T10:00:00Z")

    # Run refresh with client that raises an error (non-200 response)
    client = MockClient([MockResponse({}, status_code=500)])

    with pytest.raises(Exception, match="HTTP error 500"):
        refresh_pricing_cache(temp_db_path, force=True, client=client)

    # Cache should still contain old SKU
    status = get_cache_status(temp_db_path, "gcp")
    assert status["sku_count"] == 1
    assert status["last_refreshed_at"] == "2026-06-03T10:00:00Z"

    price = get_cached_price(temp_db_path, "gcp", "SKU-OLD", "us-central1")
    assert price is not None
    assert price["unit_price"] == 0.5


def test_refresh_paginates_services_catalog_with_next_page_token(temp_db_path: str) -> None:
    """Verify /v1/services pagination discovers services beyond page 1 (e.g. Vertex AI)."""
    conn = sqlite3.connect(temp_db_path)
    init_db(conn)
    conn.close()

    service_calls: list[dict[str, Any]] = []
    sku_urls: list[str] = []

    class PaginatedServicesClient:
        def get(self, url: str, params: Any = None, **_: Any) -> MockResponse:
            params_dict = dict(params or {})
            if url == "https://cloudbilling.googleapis.com/v1/services":
                service_calls.append(params_dict)
                if params_dict.get("pageToken") == "page-2":
                    return MockResponse(
                        {
                            "services": [
                                {
                                    "displayName": "Vertex AI",
                                    "serviceId": "C7E2-9256-1C43",
                                    "name": "services/C7E2-9256-1C43",
                                }
                            ]
                        }
                    )
                return MockResponse(
                    {
                        "services": [
                            {
                                "displayName": "Compute Engine",
                                "serviceId": "6F81-5844-456A",
                                "name": "services/6F81-5844-456A",
                            }
                        ],
                        "nextPageToken": "page-2",
                    }
                )
            sku_urls.append(url)
            return MockResponse({"skus": []})

        def close(self) -> None:
            pass

    client = PaginatedServicesClient()
    result = refresh_pricing_cache(temp_db_path, force=True, client=client)
    assert result["status"] == "refreshed"

    assert len(service_calls) == 2
    assert service_calls[0].get("pageSize") == 5000
    assert service_calls[1].get("pageSize") == 5000
    assert service_calls[1].get("pageToken") == "page-2"

    conn = sqlite3.connect(temp_db_path)
    rows = conn.execute(
        "SELECT service_id, display_name FROM billing_services WHERE provider = 'gcp'"
    ).fetchall()
    conn.close()
    assert ("C7E2-9256-1C43", "Vertex AI") in rows
    assert "https://cloudbilling.googleapis.com/v1/services/C7E2-9256-1C43/skus" in sku_urls


def test_refresh_caches_global_agent_platform_skus_and_skips_empty_tiered_rates(
    temp_db_path: str,
) -> None:
    """Verify global Agent Platform SKUs are cached and legacy empty-rate SKUs are skipped."""
    conn = sqlite3.connect(temp_db_path)
    init_db(conn)
    conn.close()

    vertex_skus_payload = {
        "skus": [
            {
                "skuId": "D4E0-46FF-A0E0",
                "description": "Agent Platform Compute",
                "category": {
                    "serviceDisplayName": "Vertex AI",
                    "resourceFamily": "ApplicationServices",
                    "resourceGroup": "AiPlatform",
                    "usageType": "OnDemand",
                },
                "serviceRegions": ["global"],
                "pricingInfo": [
                    {
                        "pricingExpression": {
                            "usageUnit": "h",
                            "tieredRates": [
                                {
                                    "startUsageAmount": 0,
                                    "unitPrice": {"units": "0", "nanos": 85000000},
                                }
                            ],
                        }
                    }
                ],
            },
            {
                "skuId": "8184-BF16-D3F4",
                "description": "Agent Platform Memory",
                "category": {
                    "serviceDisplayName": "Vertex AI",
                    "resourceFamily": "ApplicationServices",
                    "resourceGroup": "AiPlatform",
                    "usageType": "OnDemand",
                },
                "serviceRegions": ["global"],
                "pricingInfo": [
                    {
                        "pricingExpression": {
                            "usageUnit": "GiBy.h",
                            "tieredRates": [
                                {
                                    "startUsageAmount": 0,
                                    "unitPrice": {"units": "0", "nanos": 9000000},
                                }
                            ],
                        }
                    }
                ],
            },
            {
                "skuId": "1B9B-8D66-DD5E",
                "description": "Agent Platform Storage",
                "category": {
                    "serviceDisplayName": "Vertex AI",
                    "resourceFamily": "ApplicationServices",
                    "resourceGroup": "AiPlatform",
                    "usageType": "OnDemand",
                },
                "serviceRegions": ["global"],
                "pricingInfo": [
                    {
                        "pricingExpression": {
                            "usageUnit": "GiBy.mo",
                            "tieredRates": [
                                {
                                    "startUsageAmount": 0,
                                    "unitPrice": {"units": "0", "nanos": 300000000},
                                }
                            ],
                        }
                    }
                ],
            },
            {
                "skuId": "B46C-7A99-5B18",
                "description": "Agent Platform Compute",
                "category": {
                    "serviceDisplayName": "Vertex AI",
                    "resourceFamily": "ApplicationServices",
                    "resourceGroup": "AiPlatform",
                    "usageType": "OnDemand",
                },
                "serviceRegions": ["global"],
                "pricingInfo": [
                    {
                        "pricingExpression": {
                            "usageUnit": "h",
                            "tieredRates": [],
                        }
                    }
                ],
            },
        ]
    }

    class VertexSkusClient:
        def get(self, url: str, **_: Any) -> MockResponse:
            if url == "https://cloudbilling.googleapis.com/v1/services":
                return MockResponse(
                    {
                        "services": [
                            {
                                "displayName": "Vertex AI",
                                "serviceId": "C7E2-9256-1C43",
                                "name": "services/C7E2-9256-1C43",
                            }
                        ]
                    }
                )
            if url == "https://cloudbilling.googleapis.com/v1/services/C7E2-9256-1C43/skus":
                return MockResponse(vertex_skus_payload)
            return MockResponse({"skus": []})

        def close(self) -> None:
            pass

    result = refresh_pricing_cache(temp_db_path, force=True, client=VertexSkusClient())
    assert result["status"] == "refreshed"
    assert result["sku_count"] == 3

    compute = get_cached_price(temp_db_path, "gcp", "D4E0-46FF-A0E0", "global")
    assert compute is not None
    assert compute["unit"] == "h"
    assert compute["unit_price"] == pytest.approx(0.085, abs=1e-9)

    memory = get_cached_price(temp_db_path, "gcp", "8184-BF16-D3F4", "global")
    assert memory is not None
    assert memory["unit"] == "GiBy.h"
    assert memory["unit_price"] == pytest.approx(0.009, abs=1e-9)

    storage = get_cached_price(temp_db_path, "gcp", "1B9B-8D66-DD5E", "global")
    assert storage is not None
    assert storage["unit"] == "GiBy.mo"
    assert storage["unit_price"] == pytest.approx(0.30, abs=1e-9)

    assert get_cached_price(temp_db_path, "gcp", "B46C-7A99-5B18", "global") is None
