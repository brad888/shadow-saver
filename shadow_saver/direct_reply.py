"""Opt-in original-share conversion. Live V3 access requires approved quota."""
import asyncio
import hashlib
import hmac
import html
import json
import re
import time
from datetime import datetime
from urllib.parse import quote, urlparse
from zoneinfo import ZoneInfo

import httpx

from .offers import TIER_ORDER, format_offer_message, matches_keyword, query_for, same_offer
from .pilot import Provider, cents, money, validate_url
from .wechat import platform_from_host


def sign_params(params, secret):
    value=''.join(str(k)+str(v) for k,v in sorted(params.items()) if k!='sign')+secret
    return hashlib.md5(value.encode('utf-8')).hexdigest().upper()


def object_value(value):
    if isinstance(value,str):
        try: value=json.loads(value)
        except (ValueError,TypeError): return {}
    return value if isinstance(value,dict) else {}


class ClipboardClient:
    def __init__(self,config,client=None): self.config=config; self.client=client

    async def convert(self,content,platform):
        cfg=self.config
        if not cfg.get('HAODANKU_V3_APP_ID') or not cfg.get('HAODANKU_V3_APP_SECRET'):
            raise ValueError('V3 unavailable')
        pid=cfg.get('JD_PID','')
        if platform=='taobao' and not all(cfg.get(k) for k in ('TAOBAO_PID','HAODANKU_TB_NAME')): raise ValueError('Own account unavailable')
        if platform=='jd' and not re.fullmatch(r'\d+_\d+_\d+',pid): raise ValueError('Own account unavailable')
        params={'method':'analyze.clipboard','app_id':cfg['HAODANKU_V3_APP_ID'],
                'date':datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d %H:%M:%S'),
                'v':'3.0.1','content':content,'platform':1 if platform=='taobao' else 2,
                'is_change':1,'is_unify':0,'tb_name':quote(cfg.get('HAODANKU_TB_NAME','')),
                'tb_pid':cfg.get('TAOBAO_PID',''),'jd_union_id':pid.split('_')[0], 'jd_pid':pid}
        params['sign']=sign_params(params,cfg['HAODANKU_V3_APP_SECRET'])
        if self.client is None:
            async with httpx.AsyncClient(timeout=3) as client: return await self._request(client,params,platform)
        return await self._request(self.client,params,platform)

    async def _request(self,client,params,platform):
        response=await client.post('https://v3.api.haodanku.com/rest',json=params)
        response.raise_for_status(); payload=response.json()
        if str(payload.get('code'))!='200': raise ValueError('Conversion failed')
        data=object_value(payload.get('data'))
        actual=str(data.get('platform') or data.get('plat_type') or '')
        if actual != ('1' if platform=='taobao' else '2'): raise ValueError('Platform mismatch')
        converted=object_value(data.get('trans_url'))
        token=object_value(data.get('trans_tpwd'))
        url=converted.get('coupon_url') or converted.get('item_url') or converted.get('short_url') or ''
        if not isinstance(url,str) or len(url)>1000: raise ValueError('Invalid converted URL')
        validate_url(url,('taobao.com','tmall.com','tb.cn') if platform=='taobao' else ('jd.com','3.cn'))
        if any(secret and secret in url for secret in (self.config.get('HAODANKU_V3_APP_SECRET'),self.config.get('HAODANKU_V3_APP_ID'))):
            raise ValueError('Invalid converted URL')
        password=token.get('password_simple') or token.get('model') or ''
        if not isinstance(password,str) or len(password)>500: raise ValueError('Invalid token')
        return {'platform':platform,'title':str(data.get('item_title') or '商品')[:100], 'url':url,
                'token':password if platform=='taobao' else '', 'price':data.get('item_end_price'),
                'coupon_money':data.get('coupon_money'), 'coupon_start':data.get('coupon_start_time'),
                'coupon_end':data.get('coupon_end_time')}


class DirectReplyService:
    def __init__(self,config,db,identity_secret,converter=None,timeout_seconds=2.6,provider=None):
        self.config=config;self.db=db;self.secret=identity_secret
        self.converter=converter or ClipboardClient(config)
        # Comparison is best effort and must never delay the reply past the WeChat window.
        self.provider=provider if provider is not None else (Provider(config) if config.get('HAODANKU_API_KEY') else None)
        self.timeout=timeout_seconds
        with db() as c:
            c.executescript('''CREATE TABLE IF NOT EXISTS direct_replies (
              id TEXT PRIMARY KEY,owner TEXT NOT NULL,reply TEXT,created INTEGER NOT NULL);
              CREATE TABLE IF NOT EXISTS direct_limits (
              owner TEXT,window INTEGER,count INTEGER,PRIMARY KEY(owner,window));''')

    async def reply(self,incoming):
        if incoming.input_type=='image': return '发我商品链接或商品名，我帮你找同款最低价。'
        content=incoming.input_value.strip()
        if len(content)>2000: return '内容太长，只发一条链接就行。'
        urls=re.findall(r'https?://[^\s<>]+',content)
        platform=None; keyword=''; search_query=None; budget=4.0
        if urls:
            if len(urls)>1: return '一次发一条就行。'
            try: platform=platform_from_host((urlparse(urls[0]).hostname or '').lower())
            except ValueError: return '这条链接没认出来，重新复制一次。'
            if platform not in {'taobao','jd'}: return '目前只支持淘宝和京东。'
            try:
                for url in urls: validate_url(url.rstrip('，。；）】'))
            except ValueError: return '这条链接没认出来，重新复制一次。'
        elif any(mark in content for mark in ('￥','¥','₴','£')):
            platform='taobao'
        elif len(content)>=2 and re.search(r'[\u4e00-\u9fa5A-Za-z]',content):
            # No link, no token: treat the message as a product name and compare by search.
            keyword=content
        else: return '发淘宝或京东的商品链接，或者直接发商品名。'
        # Turning a shared link into a promotable link needs the separate V3 credentials; a plain
        # product name only needs the search API, so it works before those are configured.
        if not keyword and not all(self.config.get(k) for k in ('HAODANKU_V3_APP_ID','HAODANKU_V3_APP_SECRET')):
            if platform != 'jd':
                return '淘宝链接暂未开通解析，把商品名发我，我帮你查同款最低价。'
            # A JD share link opens without any credential: follow the redirect, read the listing
            # title, then reuse the same cross-platform comparison as a typed product name.
            try: keyword=await asyncio.wait_for(self._link_title(content),timeout=2.1)
            except Exception: return '这个链接打不开，把商品名发我。'
            search_query=query_for(keyword); budget=2.8
        owner=hmac.new(self.secret.encode(),incoming.from_user.encode(),hashlib.sha256).hexdigest()
        key=hashlib.sha256((owner+':'+incoming.msg_id).encode()).hexdigest();now=int(time.time())
        with self.db() as c:
            existing=c.execute('SELECT reply FROM direct_replies WHERE id=?',(key,)).fetchone()
            if existing and existing['reply']: return existing['reply']
            if existing:
                # WeChat retries the same message once its five second window expires; wait briefly
                # so the retry can hand back the answer the first attempt is still computing.
                for _ in range(10):
                    await asyncio.sleep(0.2)
                    with self.db() as c:
                        waiting=c.execute('SELECT reply FROM direct_replies WHERE id=?',(key,)).fetchone()
                    if waiting and waiting['reply']: return waiting['reply']
                return '这条链接正在处理，请稍后再试。'
            c.execute('DELETE FROM direct_replies WHERE created<?',(now-86400,))
            c.execute('DELETE FROM direct_limits WHERE window<?',(now//60-2,))
            count=c.execute('''INSERT INTO direct_limits VALUES (?,?,1) ON CONFLICT(owner,window)
              DO UPDATE SET count=count+1 RETURNING count''',(owner,now//60)).fetchone()['count']
            if count>12: return '查询太频繁，请一分钟后再发商品链接。'
            created=c.execute('INSERT OR IGNORE INTO direct_replies VALUES (?,?,NULL,?)',(key,owner,now)).rowcount
            if not created: return '这条链接正在处理，请稍后再试。'
        try:
            if keyword:
                reply=await asyncio.wait_for(self._by_name(keyword,search_query),timeout=budget)
            else:
                result=await asyncio.wait_for(self.converter.convert(content,platform),timeout=self.timeout)
                item=self._item(result)
                other=None
                if self.provider:
                    # A slow comparison degrades to "no comparison", never to an error reply.
                    try: item,other=await asyncio.wait_for(self._enrich(item),timeout=2.2)
                    except Exception: other=None
                reply=format_offer_message(item,other)
        except (TimeoutError,asyncio.TimeoutError): reply='这次没查完，再发一次。'
        except Exception: reply='这条没查到，换个链接或商品名试试。'
        with self.db() as c: c.execute('UPDATE direct_replies SET reply=? WHERE id=?',(reply,key))
        return reply

    @staticmethod
    def _item(result):
        price=money(result.get('price')); coupon=money(result.get('coupon_money'))
        start=money(result.get('coupon_start')); end=money(result.get('coupon_end')); now=money(time.time())
        usable=price>0 and not (coupon>0 and (start>now or (end>0 and end<now)))
        return {'platform':'淘宝' if result['platform']=='taobao' else '京东',
                'title':result['title'],'price':cents(price) if usable else '0.00',
                'coupon':cents(coupon) if usable else '0.00','url':result['url'],
                'token':result.get('token') or '','tier':''}

    @staticmethod
    async def _link_title(url):
        """Read the product title behind a JD share link without any promoter credential.

        u.jd.com serves a small redirect shell whose own title is a generic storefront, so the
        chain is followed to the item page and the title is read from the mobile item page.
        """
        desktop = ('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 '
                   '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')
        mobile = ('Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 '
                  '(KHTML, like Gecko) Mobile/15E148')
        sku = re.search(r'/(?:product/)?(\d{8,})\.html', url)
        async with httpx.AsyncClient(timeout=2.0, follow_redirects=True) as client:
            if not sku:
                response = await client.get(url, headers={'User-Agent': desktop})
                sku = re.search(r'/(?:product/)?(\d{8,})\.html', str(response.url))
                if not sku:
                    # The shell page is JS driven; its jda link is the real hop.
                    jump = re.search(r'https://u\.jd\.com/jda\?[^"\'\s<>]+', response.text)
                    if not jump:
                        raise ValueError('share link does not lead to an item')
                    response = await client.get(html.unescape(jump.group(0)), headers={'User-Agent': desktop})
                    sku = re.search(r'/(?:product/)?(\d{8,})\.html', str(response.url))
            if not sku:
                raise ValueError('no item id behind the share link')
            page = await client.get(f'https://item.m.jd.com/product/{sku.group(1)}.html',
                                    headers={'User-Agent': mobile})
        title = re.search(r'<title>(.*?)</title>', page.text, re.S)
        title = re.split(r'【图片|【价格|[-_]京东', title.group(1))[0].strip() if title else ''
        # Anti-bot shells carry a storefront title instead of a product name.
        if len(title) < 6 or any(word in title for word in ('商城', '登录', '安全验证', '访问受限')):
            raise ValueError('item page did not return a product title')
        return title[:100]

    async def _by_name(self, keyword, query=None):
        """No link available: search both platforms and answer with the cheapest same offer."""
        if not self.provider:
            raise LookupError('search is not configured')
        # What the user typed is already a search intent; only shorten it when it is a whole title.
        query = (query or keyword).strip()[:24]
        async with httpx.AsyncClient(timeout=1.4, headers={'User-Agent': 'Mozilla/5.0'}) as client:
            got = await asyncio.gather(
                self.provider.search(client, query, '淘宝', keep_unpayable=True),
                self.provider.search(client, query, '京东', keep_unpayable=True),
                return_exceptions=True)

            def cheapest(rows):
                if isinstance(rows, Exception):
                    return None
                # The user's own words are the constraint: without it the cheapest row is noise.
                priced = [r for r in rows if r.get('price') and matches_keyword(keyword, r['title'])]
                return min(priced, key=lambda r: (money(r['price']), -TIER_ORDER.get(r.get('tier') or '', 0))) if priced else None

            pool = [row for row in (cheapest(got[0]), cheapest(got[1])) if row]
            if not pool:
                return '没找到这个商品，发个链接或换个说法。'
            best = min(pool, key=lambda r: (money(r['price']), -TIER_ORDER.get(r.get('tier') or '', 0)))
            runner = next((row for row in pool if row is not best), None)
            if runner and not same_offer(best['title'], runner['title']):
                runner = None
            url, token = await asyncio.wait_for(self.provider.convert(client, best, 'name'), timeout=1.8)
            return format_offer_message({**best, 'url': url, 'token': token}, runner)

    async def _enrich(self, item):
        """Fill price and shop tier from the offer library, and price the same item elsewhere.

        The clipboard API only turns a share into a promotable link; price and shop grade have to
        come from search. Both platforms are queried in parallel so the reply stays inside the
        five second WeChat window.
        """
        rival = '京东' if item['platform'] == '淘宝' else '淘宝'
        keyword = query_for(item['title'])
        async with httpx.AsyncClient(timeout=1.2, headers={'User-Agent': 'Mozilla/5.0'}) as client:
            got = await asyncio.gather(
                self.provider.search(client, keyword, item['platform'], keep_unpayable=True),
                self.provider.search(client, keyword, rival, keep_unpayable=True),
                return_exceptions=True)

            def pick(rows):
                if isinstance(rows, Exception):
                    return None
                same = [r for r in rows if r.get('price') and same_offer(item['title'], r['title'])]
                # Cheapest wins; on a tie the safer shop wins.
                return min(same, key=lambda r: (money(r['price']), -TIER_ORDER.get(r.get('tier') or '', 0))) if same else None

            mine, theirs = pick(got[0]), pick(got[1])
            pool = [row for row in (mine, theirs) if row]
            if not pool:
                return item, None
            best = min(pool, key=lambda r: (money(r['price']), -TIER_ORDER.get(r.get('tier') or '', 0)))
            runner_up = next((row for row in pool if row is not best), None)
            # Keep the user's own link only when it really is the cheapest listing; otherwise the
            # price shown would not match the page the link opens.
            if best is mine and item.get('url') and money(mine['price']) == money(item.get('price')):
                return {**item, 'price': mine['price'], 'coupon': mine['coupon'] or item.get('coupon') or '0.00',
                        'tier': mine['tier'], 'shop': mine['shop']}, runner_up
            try:
                url, token = await asyncio.wait_for(self.provider.convert(client, best, 'cmp'), timeout=1.4)
            except Exception:
                return item, None
            return {**best, 'url': url, 'token': token}, runner_up
