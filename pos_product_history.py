"""Product history from saved till sale lines and the current catalogue."""
from collections import Counter
from datetime import timezone
import json
from zoneinfo import ZoneInfo


def product_history(products, sales, selected, month, page):
    catalogue = {f'p{product.id}': dict(name=product.name, product=product) for product in products}
    totals = Counter()
    monthly = Counter()
    details = []
    start = (page - 1) * 50
    matches = 0
    london = ZoneInfo('Europe/London')
    for recorded, raw_items in sales:
        date = recorded.replace(tzinfo=timezone.utc).astimezone(london)
        period = date.year * 12 + date.month - 1
        for item in json.loads(raw_items):
            variation = item.get('variation') or ''
            name = item['name'].removesuffix(f' · {variation}') if variation else item['name']
            identity = f"p{item['product_id']}" if item.get('product_id') else f'n{name}'
            catalogue.setdefault(identity, dict(name=name, product=None))
            quantity = item['quantity']
            totals[identity] += quantity
            if not selected or selected == identity:
                monthly[period] += quantity
                if not month or month == date.strftime('%Y-%m'):
                    if start <= matches < start + 50:
                        details.append(dict(date=date, name=name, variation=variation, price=item['price'], quantity=quantity))
                    matches += 1

    chart = []
    if monthly:
        peak = max(monthly.values())
        for period in range(min(monthly), max(monthly) + 1):
            year, month_index = divmod(period, 12)
            label = f'{year:04d}-{month_index + 1:02d}'
            count = monthly[period]
            chart.append(dict(label=label, count=count, height=100 * count / peak))

    return dict(catalogue=sorted(catalogue.items(), key=lambda row: row[1]['name'].casefold()),
        totals=totals, chart=chart, details=details, has_next=matches > start + 50)
