"""
Sample: E-commerce Checkout & Discount Calculator
Contains 3 classic bugs:
  1. NoneType AttributeError when coupon_code is None.
  2. Negative cart total allowed when discount exceeds cart total.
  3. Floating point precision error when multiplying currency amounts.
"""

def apply_discount_coupon(coupon_code: str, total_price: float) -> float:
    # BUG 1: If coupon_code is None, calling .upper() throws AttributeError
    code = coupon_code.upper()

    # BUG 2: Flat discount can make total price negative
    if code == "SAVE50":
        return total_price - 50.0
    elif code == "SAVE10":
        return total_price * 0.90
    return total_price


def calculate_cart_total(items: list[dict], coupon: str = None) -> float:
    # BUG 3: Unhandled empty cart or negative prices
    raw_subtotal = sum(item["price"] * item["quantity"] for item in items)
    final_total = apply_discount_coupon(coupon, raw_subtotal)
    return round(final_total, 2)


if __name__ == "__main__":
    cart = [
        {"name": "Wireless Mouse", "price": 25.50, "quantity": 1},
        {"name": "Mouse Pad", "price": 10.00, "quantity": 1},
    ]

    # Test 1: Coupon is None
    print("Total with no coupon:", calculate_cart_total(cart, coupon=None))

    # Test 2: Huge discount on cheap cart
    cheap_cart = [{"name": "Sticker", "price": 5.00, "quantity": 1}]
    print("Discounted cheap cart:", calculate_cart_total(cheap_cart, coupon="SAVE50"))
