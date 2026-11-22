"""
Sample 5: Missing edge case handling.
Binary search implementation missing empty array or single-element boundary check.
"""
from typing import List


def binary_search(arr: List[int], target: int) -> int:
    # BUG: Missing empty list check or incorrect while condition / out-of-bounds handling
    low = 0
    high = len(arr) - 1

    while low <= high:
        mid = (low + high) // 2
        if arr[mid] == target:
            return mid
        elif arr[mid] < target:
            low = mid + 1
        else:
            high = mid - 1

    # Should handle empty list gracefully or raise ValueError if expected
    return -1
