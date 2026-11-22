"""
Sample 4: Wrong condition bug.
API client checks for status != 200, incorrectly treating 201 Created and 204 No Content as errors.
"""
from typing import Any, Dict


class MockApiResponse:
    def __init__(self, status_code: int, data: Dict[str, Any]):
        self.status_code = status_code
        self.data = data


def process_api_response(response: MockApiResponse) -> Dict[str, Any]:
    # BUG: Checking != 200 instead of 200 <= status_code < 300 or status_code >= 400
    # This rejects successful HTTP 201 Created or HTTP 204 No Content responses.
    if response.status_code != 200:
        raise RuntimeError(f"API request failed with status: {response.status_code}")
    return response.data
