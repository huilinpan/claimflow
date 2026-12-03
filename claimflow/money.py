"""金额归一化：把 OCR / LLM 常见金额写法统一成 float。"""

import math
import re
import unicodedata

CHINESE_DIGITS = {
    "零": 0, "壹": 1, "贰": 2, "叁": 3, "肆": 4,
    "伍": 5, "陆": 6, "柒": 7, "捌": 8, "玖": 9, "两": 2,
}
CHINESE_DIGIT_CHARS = "零壹贰叁肆伍陆柒捌玖两"
CHINESE_UNITS = {"拾": 10, "佰": 100, "仟": 1000, "十": 10, "百": 100, "千": 1000}
CURRENCY_RE = re.compile(r"[¥￥$€£]")
NOISE_RE = re.compile(r"[,\s，]")


def _parse_chinese_integer(text):
    total = 0
    section = 0
    number = 0
    for char in text:
        if char in CHINESE_DIGITS:
            number = CHINESE_DIGITS[char]
        elif char in CHINESE_UNITS:
            section += (number or 1) * CHINESE_UNITS[char]
            number = 0
        elif char == "万":
            section = (section + number) * 10000
            total += section
            section = 0
            number = 0
        elif char == "亿":
            total = (total + section + number) * 100000000
            section = 0
            number = 0
        elif char == "零":
            number = 0
        elif char in "元圆":
            break
    return total + section + number


def _chinese_unit_digit(text, unit):
    match = re.search(rf"([{CHINESE_DIGIT_CHARS}]){unit}", text)
    return CHINESE_DIGITS[match.group(1)] if match else 0


def _parse_chinese_amount(text):
    has_digit = re.search(rf"[{CHINESE_DIGIT_CHARS}]", text)
    has_unit = re.search(r"[拾佰仟万亿]", text)
    if not has_digit:
        # 阿拉伯数字 + 万（如 1.2万）交给后面的数值分支处理。
        if re.search(r"[0-9]", text) or not has_unit:
            return None
    start = has_digit or has_unit
    text = text[start.start():]
    has_yuan = any(char in text for char in "元圆")
    if has_yuan:
        integer_text, _, decimal_text = re.split(r"([元圆])", text, maxsplit=1)
        integer = _parse_chinese_integer(integer_text)
    else:
        integer = 0
        decimal_text = text
    jiao = _chinese_unit_digit(decimal_text, "角")
    fen = _chinese_unit_digit(decimal_text, "分")
    if not has_yuan and not (jiao or fen):
        return float(_parse_chinese_integer(text))
    return round(integer + jiao / 10 + fen / 100, 2)


def normalize_amount(value):
    """把「¥1,200.00」「2000元」「贰仟元」等写法转成 float；无法解析返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None

    text = unicodedata.normalize("NFKC", str(value)).strip()
    if not text:
        return None
    text = text.lower()
    for word in ("人民币", "rmb", "cny"):
        text = text.replace(word, "")

    if re.search(rf"[{CHINESE_DIGIT_CHARS}拾佰仟万亿]", text):
        parsed = _parse_chinese_amount(text)
        if parsed is not None:
            return parsed

    cleaned = CURRENCY_RE.sub("", text)
    cleaned = NOISE_RE.sub("", cleaned)
    cleaned = re.sub(r"[（(].*?[)）]", "", cleaned)
    cleaned = cleaned.replace("不含税", "").replace("含税", "")
    for word in ("元", "圆", "整"):
        cleaned = cleaned.replace(word, "")
    if not cleaned:
        return None

    match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)(万|千|百)", cleaned)
    if match:
        multiplier = {"万": 10000, "千": 1000, "百": 100}[match.group(2)]
        return round(float(match.group(1)) * multiplier, 2)
    try:
        number = float(cleaned)
    except ValueError:
        return None
    return number if math.isfinite(number) else None
