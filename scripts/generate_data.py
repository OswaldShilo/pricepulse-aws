"""
PricePulse enterprise-style relational synthetic data generator.
Generates linked synthetic source-system CSV exports in source-specific folders for raw S3 Bronze ingestion.

Defaults:
  products: 2,000
  customers: 25,000
  stores: 25
  suppliers: 300
  orders: 100,000
  order lines: ~250,000
  inventory snapshots: 50,000 (approx)
  promotions: 250
  competitor price observations: 100,000 (approx)
  payments: one/order
  returns: optional small fraction of orders

Use:
  python scripts/generate_data.py --out ./pricepulse_data
  python scripts/generate_data.py --out ./pricepulse_data --orders 500000 --seed 42
  python scripts/generate_data.py --out ./pricepulse_data --orders 10000 --clean-only
  python scripts/generate_data.py --out ./pricepulse_data --orders 100000 --dirty-rate 0.02

This creates independent source CSV exports, NOT normalized warehouse tables.
No AWS upload happens here. Ingest these files into Bronze as raw data first.
"""

import argparse
import csv
import random
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

CATEGORIES = [
    "Grocery",
    "Dairy",
    "Bakery",
    "Beverages",
    "Pantry",
    "Snacks",
    "Household",
    "Personal Care",
    "Frozen",
    "Produce",
]
PRODUCT_NAMES = [
    "Organic Bananas",
    "Whole Milk",
    "Sourdough Bread",
    "Arabica Coffee",
    "Olive Oil",
    "Dark Chocolate",
    "Greek Yogurt",
    "Free-range Eggs",
    "Sparkling Water",
    "Granola",
    "Dish Soap",
    "Paper Towels",
    "Frozen Pizza",
    "Apples",
    "Rice",
    "Pasta",
    "Laundry Detergent",
    "Shampoo",
    "Cheddar Cheese",
    "Orange Juice",
]
PAYMENTS = ["CARD", "CASH", "UPI", "WALLET", "GIFT_CARD"]
CHANNELS = ["POS", "WEB", "MOBILE"]
ORDER_STATUS = ["COMPLETED", "COMPLETED", "COMPLETED", "CANCELLED", "REFUNDED"]
CITIES = ["Chennai", "Bengaluru", "Hyderabad", "Mumbai", "Pune", "Kochi", "Coimbatore", "Delhi", "Dubai"]
COUNTRIES = ["IN", "IN", "IN", "IN", "IN", "IN", "IN", "IN", "AE"]


def uid(prefix):
    return prefix + "_" + uuid.uuid4().hex[:12].upper()


def write_csv(path, rows, fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="./pricepulse_data")
    ap.add_argument("--orders", type=int, default=100000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument(
        "--dirty-rate", type=float, default=0.015, help="fraction of rows affected by deliberate data-quality defects"
    )
    ap.add_argument("--clean-only", action="store_true", help="generate consistent records only")
    args = ap.parse_args()
    random.seed(args.seed)
    out = Path(args.out)
    now = datetime.now(UTC)
    dirty_rate = 0 if args.clean_only else max(0, min(args.dirty_rate, 0.25))

    # Master/reference entities
    stores = []
    for i in range(1, 26):
        city = random.choice(CITIES)
        country = "AE" if city == "Dubai" else "IN"
        stores.append(
            dict(
                store_id=f"ST{i:04}",
                store_name=f"PricePulse {city} {i:02}",
                city=city,
                country=country,
                store_type=random.choice(["SUPERMARKET", "EXPRESS", "ONLINE_FULFILLMENT"]),
                opened_date=(now - timedelta(days=random.randint(300, 3000))).date().isoformat(),
                timezone="Asia/Dubai" if country == "AE" else "Asia/Kolkata",
                is_active=random.choice(["true", "true", "true", "false"]),
            )
        )
    suppliers = []
    for i in range(1, 301):
        suppliers.append(
            dict(
                supplier_id=f"SUP{i:05}",
                supplier_name=f"Supplier {i:03}",
                country=random.choice(["IN", "AE", "SG", "US"]),
                lead_time_days=random.randint(1, 45),
                payment_terms=random.choice(["NET15", "NET30", "NET45", "NET60"]),
                active=random.choice(["true", "true", "false"]),
            )
        )
    products = []
    for i in range(1, 2001):
        category = random.choice(CATEGORIES)
        base = round(random.uniform(0.5, 150), 2)
        products.append(
            dict(
                product_id=f"PRD{i:06}",
                sku=f"SKU-{i:06}",
                product_name=f"{random.choice(PRODUCT_NAMES)} #{i}",
                category=category,
                brand=f"Brand-{random.randint(1, 80):03}",
                supplier_id=random.choice(suppliers)["supplier_id"],
                unit_cost=round(base * random.uniform(0.35, 0.75), 2),
                list_price=base,
                currency="INR",
                tax_rate=random.choice([0, 0.05, 0.12, 0.18]),
                unit=random.choice(["each", "kg", "litre", "pack"]),
                is_active=random.choice(["true", "true", "true", "false"]),
                created_at=(now - timedelta(days=random.randint(30, 2000))).isoformat(),
            )
        )
    customers = []
    for i in range(1, 25001):
        customers.append(
            dict(
                customer_id=f"CUS{i:07}",
                customer_segment=random.choice(["RETAIL", "LOYALTY", "WHOLESALE", "EMPLOYEE"]),
                city=random.choice(CITIES),
                country=random.choice(COUNTRIES),
                signup_date=(now - timedelta(days=random.randint(1, 2500))).date().isoformat(),
                loyalty_tier=random.choice(["NONE", "BRONZE", "SILVER", "GOLD", "PLATINUM"]),
                email=f"customer{i}@example.test",
                is_active=random.choice(["true", "true", "true", "false"]),
            )
        )
    promotions = []
    for i in range(1, 251):
        start = now - timedelta(days=random.randint(1, 365))
        end = start + timedelta(days=random.randint(3, 40))
        promotions.append(
            dict(
                promotion_id=f"PROMO{i:05}",
                promotion_name=f"Campaign {i:03}",
                promotion_type=random.choice(["PERCENT", "FIXED", "BOGO"]),
                discount_value=round(random.choice([5, 10, 15, 20, 25, 30]), 2),
                start_date=start.date().isoformat(),
                end_date=end.date().isoformat(),
                channel=random.choice(CHANNELS),
                status=random.choice(["ACTIVE", "EXPIRED", "SCHEDULED"]),
            )
        )

    # Transactional exports
    orders = []
    lines = []
    payments = []
    returns = []
    inventory = []
    price_changes = []
    order_ids = []
    start = now - timedelta(days=730)
    for i in range(1, args.orders + 1):
        oid = f"ORD{i:09}"
        order_ids.append(oid)
        ts = start + timedelta(seconds=random.randint(0, 730 * 24 * 3600))
        store = random.choice(stores)
        customer = random.choice(customers) if random.random() > 0.12 else None
        status = random.choice(ORDER_STATUS)
        promo = random.choice(promotions) if random.random() < 0.18 else None
        nlines = random.randint(1, 5)
        chosen = random.sample(products, nlines)
        subtotal = 0
        line_rows = []
        for j, p in enumerate(chosen, 1):
            qty = random.randint(1, 6)
            unit_price = round(float(p["list_price"]) * random.uniform(0.85, 1.08), 2)
            discount = round(unit_price * qty * random.choice([0, 0.0, 0.05, 0.1, 0.15]), 2)
            amount = round(qty * unit_price - discount, 2)
            subtotal += amount
            line_rows.append(
                dict(
                    order_line_id=f"{oid}-L{j:02}",
                    order_id=oid,
                    product_id=p["product_id"],
                    line_number=j,
                    quantity=qty,
                    unit_price=unit_price,
                    discount_amount=discount,
                    line_amount=amount,
                    currency="INR",
                    promotion_id=promo["promotion_id"] if promo else "",
                    source_updated_at=ts.isoformat(),
                )
            )
        tax = round(subtotal * 0.05, 2)
        total = round(subtotal + tax, 2)
        orders.append(
            dict(
                order_id=oid,
                customer_id=customer["customer_id"] if customer else "",
                store_id=store["store_id"],
                order_timestamp=ts.isoformat(),
                order_status=status,
                channel=random.choice(CHANNELS),
                currency="INR",
                subtotal=round(subtotal, 2),
                tax_amount=tax,
                shipping_amount=round(random.choice([0, 0, 0, 40, 80]), 2),
                total_amount=total,
                promotion_id=promo["promotion_id"] if promo else "",
                source_system=random.choice(["POS_V1", "WEB_STORE", "MOBILE_APP"]),
                updated_at=(ts + timedelta(minutes=random.randint(0, 240))).isoformat(),
            )
        )
        lines.extend(line_rows)
        payments.append(
            dict(
                payment_id=f"PAY{i:09}",
                order_id=oid,
                payment_method=random.choice(PAYMENTS),
                payment_status=random.choice(["CAPTURED", "CAPTURED", "CAPTURED", "FAILED", "REFUNDED"]),
                amount=total,
                currency="INR",
                provider=random.choice(["RAZORPAY", "STRIPE", "CASH_REGISTER", "UPI"]),
                payment_timestamp=ts.isoformat(),
                provider_reference=uid("REF"),
            )
        )
        if status in ["REFUNDED"] or random.random() < 0.012:
            returns.append(
                dict(
                    return_id=f"RET{i:09}",
                    order_id=oid,
                    customer_id=customer["customer_id"] if customer else "",
                    return_timestamp=(ts + timedelta(days=random.randint(1, 30))).isoformat(),
                    reason=random.choice(["DAMAGED", "WRONG_ITEM", "CUSTOMER_CHANGED_MIND", "EXPIRED", "QUALITY"]),
                    refund_amount=round(total * random.uniform(0.25, 1), 2),
                    return_status=random.choice(["REQUESTED", "APPROVED", "COMPLETED", "REJECTED"]),
                )
            )
        if i % max(1, args.orders // 50000) == 0:
            # periodic inventory observations tied to store/product
            for _ in range(1):
                p = random.choice(products)
                inventory.append(
                    dict(
                        snapshot_id=uid("INV"),
                        snapshot_timestamp=ts.isoformat(),
                        store_id=store["store_id"],
                        product_id=p["product_id"],
                        on_hand_qty=random.randint(0, 300),
                        reserved_qty=random.randint(0, 20),
                        reorder_point=random.randint(5, 50),
                        source_system="ERP_INVENTORY",
                    )
                )
        if random.random() < 0.002:
            p = random.choice(products)
            price_changes.append(
                dict(
                    price_change_id=uid("PC"),
                    product_id=p["product_id"],
                    store_id=store["store_id"],
                    old_price=p["list_price"],
                    new_price=round(float(p["list_price"]) * random.uniform(0.8, 1.2), 2),
                    effective_timestamp=ts.isoformat(),
                    reason=random.choice(["COMPETITOR_MATCH", "PROMOTION", "COST_CHANGE", "MANUAL"]),
                )
            )

    competitors = []
    for _ in range(max(10000, args.orders)):
        p = random.choice(products)
        store = random.choice(stores)
        ts = now - timedelta(days=random.randint(0, 365), hours=random.randint(0, 23))
        competitors.append(
            dict(
                observation_id=uid("CP"),
                competitor_id=f"COMP{random.randint(1, 20):03}",
                competitor_name=f"Competitor {random.randint(1, 20):02}",
                product_id=p["product_id"],
                store_id=store["store_id"],
                observed_at=ts.isoformat(),
                competitor_price=round(float(p["list_price"]) * random.uniform(0.7, 1.3), 2),
                currency="INR",
                availability=random.choice(["IN_STOCK", "OUT_OF_STOCK", "UNKNOWN"]),
                source=random.choice(["API", "CSV", "MANUAL", "WEB_FEED"]),
            )
        )

    # Controlled corruption: change selected fields AFTER generating clean relational data.
    # Preserve IDs/records; intentionally create a realistic blend of source defects.
    if dirty_rate:

        def corrupt(rows, field, values):
            if rows and random.random() < dirty_rate:
                row = random.choice(rows)
                row[field] = random.choice(values)

        corrupt(orders, "customer_id", ["CUS9999999", "", None])
        corrupt(orders, "store_id", ["ST9999", "", None])
        corrupt(lines, "product_id", ["PRD999999", "", None])
        corrupt(lines, "quantity", ["two", -1, 0, None])
        corrupt(lines, "unit_price", ["N/A", -4, None, ""])
        corrupt(payments, "payment_status", ["settled", "UNKNOWN", None])
        corrupt(inventory, "on_hand_qty", [-999, "unknown", None])
        corrupt(competitors, "competitor_price", [-1, "free", None])
        corrupt(products, "unit_cost", [-50, "unknown", None])
        corrupt(products, "category", ["grocery", "GROCERY", "", None])
        corrupt(returns, "order_id", ["ORD999999999", None, ""])
        # duplicate rows are a common source-system issue
        for rows in [orders, lines, payments, inventory, competitors]:
            if rows and random.random() < dirty_rate:
                rows.append(dict(random.choice(rows)))

    datasets = {
        "stores": (
            stores,
            ["store_id", "store_name", "city", "country", "store_type", "opened_date", "timezone", "is_active"],
        ),
        "suppliers": (
            suppliers,
            ["supplier_id", "supplier_name", "country", "lead_time_days", "payment_terms", "active"],
        ),
        "products": (
            products,
            [
                "product_id",
                "sku",
                "product_name",
                "category",
                "brand",
                "supplier_id",
                "unit_cost",
                "list_price",
                "currency",
                "tax_rate",
                "unit",
                "is_active",
                "created_at",
            ],
        ),
        "customers": (
            customers,
            ["customer_id", "customer_segment", "city", "country", "signup_date", "loyalty_tier", "email", "is_active"],
        ),
        "promotions": (
            promotions,
            [
                "promotion_id",
                "promotion_name",
                "promotion_type",
                "discount_value",
                "start_date",
                "end_date",
                "channel",
                "status",
            ],
        ),
        "orders": (
            orders,
            [
                "order_id",
                "customer_id",
                "store_id",
                "order_timestamp",
                "order_status",
                "channel",
                "currency",
                "subtotal",
                "tax_amount",
                "shipping_amount",
                "total_amount",
                "promotion_id",
                "source_system",
                "updated_at",
            ],
        ),
        "order_lines": (
            lines,
            [
                "order_line_id",
                "order_id",
                "product_id",
                "line_number",
                "quantity",
                "unit_price",
                "discount_amount",
                "line_amount",
                "currency",
                "promotion_id",
                "source_updated_at",
            ],
        ),
        "payments": (
            payments,
            [
                "payment_id",
                "order_id",
                "payment_method",
                "payment_status",
                "amount",
                "currency",
                "provider",
                "payment_timestamp",
                "provider_reference",
            ],
        ),
        "returns": (
            returns,
            ["return_id", "order_id", "customer_id", "return_timestamp", "reason", "refund_amount", "return_status"],
        ),
        "inventory_snapshots": (
            inventory,
            [
                "snapshot_id",
                "snapshot_timestamp",
                "store_id",
                "product_id",
                "on_hand_qty",
                "reserved_qty",
                "reorder_point",
                "source_system",
            ],
        ),
        "price_changes": (
            price_changes,
            ["price_change_id", "product_id", "store_id", "old_price", "new_price", "effective_timestamp", "reason"],
        ),
        "competitor_prices": (
            competitors,
            [
                "observation_id",
                "competitor_id",
                "competitor_name",
                "product_id",
                "store_id",
                "observed_at",
                "competitor_price",
                "currency",
                "availability",
                "source",
            ],
        ),
    }
    # Source-aware raw file organization. Generated records are synthetic, not website records.
    external_names = {"competitor_prices"}
    for name, (rows, fields) in datasets.items():
        source_dir = out / ("external" if name in external_names else "synthetic")
        if name in external_names:
            source_dir = source_dir / "simulated_competitor_feed"
        write_csv(source_dir / f"{name}.csv", rows, fields)
        print(f"{name:22} {len(rows):>10,} rows -> {source_dir / f'{name}.csv'}")
    print(f"\nOutput: {out.resolve()}")
    print(
        "Synthetic datasets are under synthetic/; "
        "simulated competitor observations are under external/simulated_competitor_feed/."
    )
    print(
        "Website data must come from the website/API or the included seed fixtures—not from this synthetic generator."
    )
    print("All files are raw source extracts. Keep them unchanged when landing into Bronze.")
    print("Dirty rate means each corruption category has a chance to affect one record; it is not a per-row guarantee.")


if __name__ == "__main__":
    main()
