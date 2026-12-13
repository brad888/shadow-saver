from shadow_saver.offers import clean_title, same_offer, shop_tier, format_offer_message


def test_shop_tier_prefers_a_label_the_buyer_can_read():
    assert shop_tier({'shopname':'京东自营旗舰店'},'京东')=='京东自营'
    assert shop_tier({'shopname':'某某数码专营店','shop_level':5,'good_comments_share':98},'京东')=='优质店铺'
    assert shop_tier({'shopname':'某某小店'},'京东')=='第三方店铺'
    assert shop_tier({'shopname':'某某天猫旗舰店'},'淘宝')=='天猫旗舰店'


def test_same_offer_refuses_different_capacity():
    assert same_offer('小米移动电源 10000mAh 快充','小米移动电源10000mAh 快充版') is True
    assert same_offer('小米移动电源 10000mAh','小米移动电源 20000mAh') is False
    assert same_offer('小米移动电源 10000mAh','罗技鼠标 无线') is False


def test_clean_title_drops_marketing_brackets():
    assert clean_title('【官方旗舰】小米移动电源 10000mAh')=='小米移动电源 10000mAh'


def test_message_is_three_lines_with_coupon_and_rival_price():
    text=format_offer_message({'platform':'京东','title':'【自营】小米移动电源10000mAh','price':'69.00',
        'coupon':'10.00','tier':'京东自营','url':'https://u.jd.com/abc'}, {'platform':'淘宝','price':'82.45'})
    lines=text.split('\n')
    assert len(lines)==3
    assert lines[0].endswith('· 京东自营')
    assert '券 ¥10.00' in lines[1] and '¥69.00' in lines[1] and '淘宝 同款 ¥82.45' in lines[1]
    assert lines[2]=='打开京东下单：https://u.jd.com/abc'


def test_message_reports_差价_when_there_is_no_coupon():
    text=format_offer_message({'platform':'淘宝','title':'小米移动电源10000mAh','price':'59.00',
        'coupon':'0.00','tier':'天猫旗舰店','token':'￥ABC￥'}, {'platform':'京东','price':'69.00'})
    assert '比京东低 ¥10.00' in text and '复制后打开淘宝：￥ABC￥' in text


def test_message_never_invents_a_price():
    text=format_offer_message({'platform':'京东','title':'某商品','price':'0.00','url':'https://u.jd.com/x'})
    assert '价格以平台结算页为准' in text and text.count('\n')==2