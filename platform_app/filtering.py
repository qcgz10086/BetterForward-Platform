"""Local text normalization and character bigram classification."""
from collections import Counter
import math
import re
import time
import unicodedata

LINK = re.compile(r'(?i)(?:https?://|www\.|t\.me/|(?<![a-z0-9.-])(?:[a-z0-9-]{1,63}\.)+[a-z]{2,24}(?![a-z]))[^\s<>"，。！？、]*')


def normalize(text):
    return ''.join(c for c in unicodedata.normalize('NFKC', text).casefold() if c.isalnum())


def links(message):
    text = message.text or message.caption or ''
    urls = LINK.findall(text)
    for entity in message.entities or message.caption_entities or []:
        if entity.type == 'text_link' and entity.url:
            urls.append(entity.url)
        elif entity.type == 'url':
            raw = text.encode('utf-16-le')
            urls.append(raw[entity.offset*2:(entity.offset+entity.length)*2].decode('utf-16-le', 'ignore'))
    return list(dict.fromkeys(u.rstrip('.,)') for u in urls if u))


HAM = ('你好请问有人在吗', '请问这个商品多少钱', '如何联系客服', '麻烦帮我查询订单', '什么时候发货',
       '登录失败需要帮助', '请问怎么退款', '这个链接打不开', '谢谢收到', '你好我想咨询一下',
       'how much is this', 'hello can you help me', 'thank you', 'where is my order', 'refund please')
SPAM = ('免费领取红包点击链接加群', '刷单兼职日赚千元加微信', '稳赚不赔投资理财高额回报',
        '网络博彩送彩金', '加群领取福利免费赚钱', '日赚过万零门槛兼职赚钱', '点击链接免费领取现金奖励',
        '加微信代理推广引流', '免费领币空投点击链接', '免费推广涨粉拉群', 'join now claim free crypto airdrop',
        'guaranteed profit investment bitcoin', 'click here to win free cash prize', 'earn money fast click now')


def features(text):
    value = normalize(text[:2048])
    return {value[i:i+2] for i in range(len(value)-1)}


SEEDS = [Counter(x for sample in samples for x in features(sample)) for samples in (HAM, SPAM)]


def score(db, scope, text):
    """Smoothed multinomial naive Bayes with a bounded per-inbox feedback window."""
    pairs = features(text)
    if len(pairs) < 3:
        return None, False
    counts = [c.copy() for c in SEEDS]
    for label, sample in db.execute('SELECT label,substr(body,1,512) FROM desk_feedback '
                                    'WHERE scope=? ORDER BY id DESC LIMIT 200', (scope,)):
        counts[label].update(features(sample))
    vocab = counts[0].keys() | counts[1].keys()
    observed = pairs & vocab
    if len(observed) < 3:
        return None, False
    likelihood = []
    for c in counts:
        total = c.total() + len(vocab)*0.5
        likelihood.append(sum(math.log((c[f] + 0.5) / total) for f in observed))
    probability = math.floor(100 / (1 + math.exp(min(40, likelihood[0] - likelihood[1]))) + 0.5)
    # A familiar prefix alone should not exempt the rest of a message from review.
    confident_normal = probability <= 5 and len(observed) >= len(pairs) * 0.8 and len(text) <= 2048
    return probability, confident_normal


def detect(db, scope, message, config, keywords):
    """Return a hold reason and whether AI moderation can be skipped."""
    text = message.text or message.caption or ''
    if config.normalize and text:
        match = keywords.match_normalized(text, normalize)
        if match:
            return {'detector': '去混淆关键词', 'matched': match}, False
    if config.first_link or config.observe_minutes or config.local_ml:
        uid = message.from_user.id
        has_link = bool(links(message))
        if config.normalize:
            cleaned = ''.join(c for c in unicodedata.normalize('NFKC', text) if unicodedata.category(c) != 'Cf')
            cleaned = re.sub(r'\s*([.:/])\s*', r'\1', cleaned)
            has_link |= bool(LINK.search(cleaned))
        needs_review = bool(has_link or '@' in text or message.content_type != 'text'
                            or getattr(message, 'forward_origin', None))
        if (config.first_link and has_link) or (config.observe_minutes and needs_review):
            stats = db.execute('SELECT first_seen FROM user_stats WHERE user_id=?', (uid,)).fetchone()
            if config.first_link and has_link:
                first = db.execute('SELECT first_mid FROM desk_people WHERE scope=? AND uid=?', (scope, uid)).fetchone()
                if not stats or first and first[0] == message.message_id:
                    return {'detector': '首条外链'}, False
            if config.observe_minutes and (not stats or time.time() - stats[0] < config.observe_minutes*60):
                return {'detector': '新访客观察期'}, False
        if config.local_ml and text:
            probability, normal = score(db, scope, text)
            if probability is not None and probability >= config.ml_threshold:
                return {'detector': '本地朴素贝叶斯', 'confidence': probability / 100}, False
            return None, normal and not needs_review
    return None, False
