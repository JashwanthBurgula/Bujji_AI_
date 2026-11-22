"""
Sample 1: Off-by-one bug.
Iterating through range(len(items)) but accessing items[i + 1] causes IndexError on the last item.
"""

def compute_differences(numbers: list[int]) -> list[int]:
    diffs = []
    # BUG: range(len(numbers)) causes numbers[i + 1] to raise IndexError when i == len(numbers) - 1
    for i in range(len(numbers)):
        next_val = numbers[i + 1]
        diffs.append(next_val - numbers[i])
    return diffs
