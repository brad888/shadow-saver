"""Cross-platform offer comparison and the three-line chat message.

The chat reply is deliberately short: one product, one saving figure, one action.
Rebate is a later phase and must not appear here.
"""
import re
from decimal import Decimal, InvalidOperation

_TAG = re.compile(r'【[^】]*】|\[[^\]]*\]')
_MODEL = re.compile(r'[A-Za-z]+[- ]?\d+[A-Za-z\d-]*')

TIER_ORDER = {'京东自营': 4, '天猫旗舰店': 3, '品牌旗舰店': 3, '品牌官方': 3, '品牌专营': 2, '优质店铺': 2, '第三方店铺': 1, '': 0}

# Brand and category tables make "same item" a structured question instead of a string guess:
# two listings from different sellers almost never share enough characters to be a reliable match.
_BRANDS = {
    '小米|xiaomi|\\bmi\\b': '小米', '华为|huawei': '华为', '荣耀|honor': '荣耀', '苹果|iphone|apple': '苹果',
    '倍思|baseus': '倍思', '绿联|ugreen': '绿联', '安克|anker': '安克', '罗马仕|romoss': '罗马仕',
    '品胜|pisen': '品胜', '紫米|zmi': '紫米', '真我|realme': '真我', 'oppo': 'OPPO', 'vivo': 'vivo',
    '三星|samsung': '三星', '联想|lenovo': '联想', '戴尔|dell': '戴尔', '惠普|\\bhp\\b': '惠普',
    '罗技|logitech': '罗技', '雷蛇|razer': '雷蛇', '海尔|haier': '海尔', '美的|midea': '美的',
    '格力|gree': '格力', '苏泊尔|supor': '苏泊尔', '九阳|joyoung': '九阳', '飞利浦|philips': '飞利浦',
    '松下|panasonic': '松下', '索尼|sony': '索尼', '漫步者|edifier': '漫步者', '讯飞|iflytek': '讯飞',
    '大疆|\\bdji\\b': '大疆', '李宁|lining': '李宁', '安踏|anta': '安踏', '耐克|nike': '耐克',
    '阿迪达斯|adidas': '阿迪达斯', '优衣库|uniqlo': '优衣库', '戴森|dyson': '戴森',
    '添可|tineco': '添可', '石头|roborock': '石头', '科沃斯|ecovacs': '科沃斯', '云鲸|narwal': '云鲸',
    '薇诺娜|winona': '薇诺娜', '珀莱雅|proya': '珀莱雅', '花西子': '花西子', '三只松鼠': '三只松鼠',
    '良品铺子': '良品铺子', '伊利': '伊利', '蒙牛': '蒙牛', '五粮液': '五粮液', '茅台': '茅台',
}
_CATEGORIES = {
    '充电宝|移动电源|power ?bank': '充电宝', '耳机|earphone|headphone|airpods|蓝牙音箱': '耳机',
    '键盘': '键盘', '鼠标|mouse': '鼠标', '显示器': '显示器', '笔记本|laptop': '笔记本',
    '平板|ipad': '平板', '手机壳': '手机壳', '手机': '手机', '剃须刀': '剃须刀',
    '电饭煲|电饭锅': '电饭煲', '空气炸锅': '空气炸锅', '吹风机|电吹风': '吹风机',
    '扫地机器人|扫地机|洗地机': '清洁电器', '净水器': '净水器', '加湿器': '加湿器', '台灯': '台灯',
    '保温杯|水杯': '杯子', '洗衣液|洗衣凝珠': '洗衣液', '抽纸|纸巾': '纸巾', '纸尿裤|尿不湿': '纸尿裤',
    '奶粉': '奶粉', '牛奶': '牛奶', '面膜': '面膜', '精华': '精华', '运动鞋|跑鞋': '运动鞋',
}


def _match(table, text):
    for pattern, name in table.items():
        if re.search(pattern, text, re.I):
            return name
    return ''


def brand(title):
    # Only the head of a title declares the brand; "适用索尼" deep in the copy is a compatible
    # accessory, not a Sony product.
    return _match(_BRANDS, str(title or '')[:16])


def category(title):
    return _match(_CATEGORIES, str(title or ''))


def _capacity(text):
    found = re.findall(r'(\d+(?:\.\d+)?)\s*(mah|毫安)', str(text or ''), re.I)
    if not found:
        return ''
    return f'{max(Decimal(v) for v, _ in found).normalize():f}'


def _watt(text):
    found = [Decimal(n) for n in re.findall(r'(\d+(?:\.\d+)?)\s*[wW](?![a-zA-Z])', str(text or ''))]
    return max(found) if found else None


def query_for(title):
    """Build a search keyword from structure: brand + category + the decisive spec.

    Pasting a whole listing title into the other platform's search returns a different
    assortment every time; the structured query is what makes comparison reproducible.
    """
    text = str(title or '')
    parts = [brand(text), category(text)]
    capacity = _capacity(text)
    if capacity:
        parts.append(f'{capacity}mAh')
    query = ' '.join(p for p in parts if p)
    return query or clean_title(text, 20)


def _money(value):
    try:
        n = Decimal(str(value or 0))
        return n if n.is_finite() and n >= 0 else Decimal(0)
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(0)


def shop_tier(row, platform):
    """One label the buyer can act on; never a bare score."""
    name = str(row.get('shopname') or '')
    if platform == '京东':
        if '自营' in name:
            return '京东自营'
        if '旗舰店' in name:
            return '品牌旗舰店'
        if _money(row.get('shop_level')) >= 4 and _money(row.get('good_comments_share')) >= 95:
            return '优质店铺'
        return '第三方店铺'
    if '天猫' in name or '旗舰店' in name:
        return '天猫旗舰店'
    if '官方' in name:
        return '品牌官方'
    if '专卖' in name:
        return '品牌专营'
    return '第三方店铺'


def clean_title(title, limit=28):
    text = _TAG.sub(' ', str(title or ''))
    text = re.sub(r'\s+', ' ', text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    # Do not end on a bare number or a dangling bracket; trim back to the last whole word.
    trimmed = re.sub(r'[\s（(【\[·,，、]+$', '', cut)
    trimmed = re.sub(r'\s?\d+[.．]?$', '', trimmed) or cut
    return trimmed + '…'



_ACCESSORY = ('适用', '适配', '兼容', '保护套', '保护壳', '贴膜', '钢化膜', '数据线', '支架', '收纳', '替换', '配件', '挂绳', '防尘')
_FEATURES = ('降噪', '无线', '蓝牙', '有线', '快充', '磁吸', '防水', '静音', '机械', '无糖', '纯棉', '有机', '轻薄', '大容量')


def matches_keyword(keyword, title):
    """Does a search result actually answer what the user typed as a product name?

    Taking the cheapest row from a search result list returns accessories and unrelated brands,
    so the user's own words have to act as a constraint before any price is quoted.
    """
    text = str(title or '')
    key = str(keyword or '')
    # "适用小米充电宝" is a 20 yuan silicone case, not the charger.
    if any(word in text for word in _ACCESSORY) and not any(word in key for word in _ACCESSORY):
        return False
    key_brand = brand(key)
    if key_brand and brand(text) != key_brand:
        return False
    key_category = category(key)
    if key_category and category(text) != key_category:
        return False
    key_capacity = _capacity(key)
    if key_capacity and _capacity(text) != key_capacity:
        return False
    key_models = {m.lower() for m in _MODEL.findall(key)}
    if key_models:
        title_models = {m.lower() for m in _MODEL.findall(text)}
        if not key_models & title_models:
            return False
    # A feature the user asked for must be present: "降噪" is not satisfied by any cheap earphone.
    for feature in _FEATURES:
        if feature in key and feature not in text:
            return False
    return True


def same_offer(a, b):
    """Decide sameness from structure first, wording second.

    Hard vetoes: a different recognizable brand, a different capacity, a different wattage,
    a different category. Everything else falls back to character overlap, tuned loose enough
    that two sellers describing the same model with different words still match.
    """
    text_a, text_b = str(a or ''), str(b or '')
    if not text_a.strip() or not text_b.strip():
        return False
    brand_a, brand_b = brand(text_a), brand(text_b)
    if brand_a and brand_b and brand_a != brand_b:
        return False
    category_a, category_b = category(text_a), category(text_b)
    if category_a and category_b and category_a != category_b:
        return False
    capacity_a, capacity_b = _capacity(text_a), _capacity(text_b)
    if capacity_a and capacity_b and Decimal(capacity_a) != Decimal(capacity_b):
        return False
    watt_a, watt_b = _watt(text_a), _watt(text_b)
    if watt_a and watt_b and watt_a != watt_b:
        return False
    models_a, models_b = {m.lower() for m in _MODEL.findall(text_a)}, {m.lower() for m in _MODEL.findall(text_b)}
    if models_a and models_b:
        # A model number is the strongest identity signal there is, in both directions.
        return bool(models_a & models_b)
    if models_a or models_b:
        # One listing names a model and the other does not: treat them as different goods rather
        # than risk quoting a price for the wrong SKU.
        return False
    chars_a = set(re.sub(r'[^\u4e00-\u9fa5a-z0-9]', '', text_a.lower()))
    chars_b = set(re.sub(r'[^\u4e00-\u9fa5a-z0-9]', '', text_b.lower()))
    if not chars_a or not chars_b:
        return False
    dice = 2 * len(chars_a & chars_b) / (len(chars_a) + len(chars_b))
    # Knowing the wattage on one side but not the other means we cannot prove it is the same SKU:
    # demand a much closer wording before claiming the two listings are the same.
    ambiguous = bool(watt_a) != bool(watt_b)
    if ambiguous:
        return dice >= 0.62
    # A known shared brand plus the same capacity is already strong evidence.
    return dice >= (0.42 if brand_a and brand_a == brand_b else 0.55)



def _action(item):
    url = str(item.get('url') or '')
    token = str(item.get('token') or '')
    if item.get('platform') == '淘宝':
        return f'复制后打开淘宝：{token or url}'
    return f'打开京东下单：{url}'


def format_offer_message(item, other=None):
    """Three lines: what it is, what it costs, how to buy it."""
    tier = item.get('tier') or ''
    head = clean_title(item.get('title'))
    if tier:
        head = f'{head} · {tier}'
    price = _money(item.get('price'))
    coupon = _money(item.get('coupon'))
    lines = [head]
    if price <= 0:
        # Some shares carry no price; never block the purchase link on a missing number.
        lines.append('价格以平台结算页为准')
        lines.append(_action(item))
        return '\n'.join(lines)
    money = f'¥{price.quantize(Decimal("0.01"))}'
    gap = _money(other.get('price')) - price if other else Decimal(0)
    # Under one yuan the difference is noise; say nothing rather than push a false winner.
    tail = f'（{other.get("platform")} 同款 ¥{_money(other.get("price")).quantize(Decimal("0.01"))}）' if other and gap >= 1 else ''
    if coupon > 0:
        lines.append(f'券 ¥{coupon.quantize(Decimal("0.01"))} → 到手 {money}{tail}')
    elif tail:
        lines.append(f'到手 {money}，比{other.get("platform")}低 ¥{gap.quantize(Decimal("0.01"))}')
    else:
        lines.append(f'到手 {money}，无券')
    url = str(item.get('url') or '')
    lines.append(_action(item))
    return '\n'.join(lines)