# -*- coding:utf-8 -*-
# Gfriends Inputer / 女友头像仓库导入工具
# Licensed under the MIT license.
# Designed by xinxin8816, many thanks for junerain123, ddd354, moyy996.
version = 'v3.04'
compatible_conf_version = ['v3.00', 'v3.01', 'v3.02', 'v3.03', 'v3.04']

import requests, os, io, sys, time, re, threading, argparse, logging, atexit
from alive_progress import alive_bar
from configparser import RawConfigParser
from traceback import format_exc
from functools import reduce
from hashlib import md5
from base64 import b64encode
from json import loads
from urllib.parse import quote, urlparse
from lxml import etree
from curl_cffi import requests as cf_requests
from PIL import Image, ImageFilter
from aip import AipBodyAnalysis


def fix_size(type, path):
    try:
        pic = Image.open(path)
        if pic.mode != "RGB": pic = pic.convert('RGB')  # 有些图片有P通道，base64编码后会出问题
        (wf, hf) = pic.size
        if not 2 / 3 - 0.02 <= wf / hf <= 2 / 3 + 0.02:  # 仅处理会过度拉伸的图片
            if type == 1:
                fixed_pic = pic.resize((int(wf), int(3 / 2 * wf)))  # 拉伸图片
                fixed_pic = fixed_pic.filter(ImageFilter.GaussianBlur(radius=50))  # 高斯平滑滤镜
                fixed_pic.paste(pic, (0, int((3 / 2 * wf - hf) / 2)))  # 粘贴原图
                fixed_pic.save(path, quality=95)
                logger.debug('高斯滤镜处理成功' + path)
            elif type == 2:
                fixed_pic = pic.crop((int(wf / 2 - 1 / 3 * hf), 0, int(wf / 2 + 1 / 3 * hf), int(hf)))  # 像素中线向两边扩展
                fixed_pic.save(path, quality=95)
                logger.debug('普通裁剪成功' + path)
            elif type == 3 or type == 4:
                try:
                    if type == 3:
                        x_nose, y_nose = find_faces(pic)  # 传递二进制RGB图像，返回鼻子横、纵坐标
                    else:
                        with open(path, 'rb') as fp:
                            x_nose = int(BD_AI_client.bodyAnalysis(fp.read())["person_info"][0]['body_parts']['nose'][
                                             'x'])  # 返回鼻子横坐标
                        if BD_VIP == '否':
                            time.sleep(0.2)  # 免费用户QPS≈2，排除网络延迟及性能损耗时间，此值可以稍降低
                        else:
                            time.sleep(1 / 1.1 * int(BD_VIP))
                    if x_nose + 1 / 3 * hf > wf:  # 判断鼻子在图整体的位置
                        x_left = wf - 2 / 3 * hf  # 以右为边
                    elif x_nose - 1 / 3 * hf < 0:
                        x_left = 0  # 以左为边
                    else:
                        x_left = x_nose - 1 / 3 * hf  # 以鼻子为中线向两边扩展
                    fixed_pic = pic.crop((x_left, 0, x_left + 2 / 3 * hf, hf))
                    fixed_pic.save(path, quality=95)
                    logger.debug('AI 裁剪成功' + path)
                except KeyboardInterrupt:
                    sys.exit()
                except:
                    logger.warning('AI 分析失败，跳过 AI 直接裁剪：' + path)
                    print('!! ' + path + ' AI 分析失败，跳过 AI 直接裁剪')
                    fix_size(2, path)
            else:
                logger.error('头像处理功能配置错误，没有此选项：' + str(type))
                print('× 头像处理功能配置错误，没有此选项：' + str(type))
                sys.exit()
        return True
    except (KeyboardInterrupt, SystemExit):
        sys.exit()
    except:
        if 'pic' in vars(): del pic  # 如果图片已打开，则关闭
        if 'fixed_pic' in vars(): del fixed_pic
        print('!! ' + path + ' 头像尺寸优化失败。')
        logger.error(path + '头像尺寸优化失败：' + format_exc())

        # 创建一个 Failed 文件夹并把失败头像移动进去
        failed_dir = re.sub(r'(.*/)(.*)', r'\1Failed/', path)
        failed_path = re.sub(r'(.*/)(.*)', r'\1Failed/\2', path)
        if not os.path.exists(failed_dir): os.makedirs(failed_dir)
        if os.path.exists(failed_path): os.remove(failed_path)
        os.rename(path, failed_path)
        return False


def asyncc(f):
    def wrapper(*args, **kwargs):
        thr = threading.Thread(target=f, args=args, kwargs=kwargs)
        thr.start()

    return wrapper


fs_session = None
fs_browser_session = None  # FlareSolverr 浏览器会话 id：质询只解一次，后续请求复用同一上下文
fs_no_session = False  # 服务端不支持 sessions.create 时退回逐次请求
fs_fail_streak = 0  # 连续失败计数
fs_blocked = False  # 熔断标记：本次运行不再尝试信息刮削
fs_cookie_ready = False  # 已从 FlareSolverr 拿到 cf_clearance，可尝试带 cookie 直连
fs_direct_fail = 0  # 直连连续被拦次数
FS_FAIL_LIMIT = 5  # 连续失败达到该次数即熔断
FS_DIRECT_GIVEUP = 3  # 直连连续被拦达到该次数后本轮不再尝试直连
FS_MAX_TIMEOUT = 60000  # 单次解质询上限（毫秒）
INTRO_MISS_PREFIX = '未找到|'  # intro*.log 中"信息源明确未收录"的行前缀


class _IntroMiss:
    # falsy 哨兵：调用方的 if 判断维持"没抓到信息"的旧语义，
    # 又能用 is 区分"站点未收录（记下来，以后不再查）"与"请求失败（下次重试）"
    def __bool__(self):
        return False


INTRO_MISS = _IntroMiss()

# erodougazo 专用会话：站点按 TLS 指纹拦截 python-requests，
# 需用 curl_cffi 模拟 Chrome 指纹才能直连（不走 FlareSolverr）
ed_session = cf_requests.Session(impersonate='chrome')



def fs_page_blocked(page):
    # FlareSolverr 有时"成功"返回的仍是质询页；若当成站点未收录，会被永久记进清单再也不查
    if not page:
        return True
    head = page[:4000].decode('utf-8', 'ignore') if isinstance(page, bytes) else page[:4000]
    return bool(re.search(r'Just a moment|cf-browser-verification|Checking your browser'
                          r'|challenge-platform|Attention Required', head, re.I))


def flaresolverr_proxies():
    # FlareSolverr 多部署在本机，需绕开系统级代理；远端部署则沿用用户的代理配置
    if re.search(r'//(localhost|127\.0\.0\.1)[:/]', FlareSolverr_Url):
        return {'http': None, 'https': None}
    return proxies


def fs_stop_blocked(reason):
    # 连续失败达到阈值说明 FlareSolverr 或站点已不可用，继续逐个等超时只会白耗数小时
    global fs_fail_streak, fs_blocked
    fs_fail_streak += 1
    if fs_fail_streak >= FS_FAIL_LIMIT and not fs_blocked:
        fs_blocked = True
        # 两个数据源都会走到这里，提示语不点名 FlareSolverr，免得 erodougazo 失败时误导排查
        msg = '信息刮削连续失败 ' + str(fs_fail_streak) + ' 次，本次运行不再尝试刮削。最后原因：' + reason
        logger.warning(msg)
        print('\n!! ' + msg)
        print('!! 头像导入不受影响；已成功的记录保留在 Getter/intro*.log，下次运行会自动跳过')


def fs_destroy_session(timeout=10):
    # 会话不销毁会一直占着 FlareSolverr 的一个浏览器进程
    global fs_browser_session
    if not fs_browser_session:
        return
    session_id, fs_browser_session = fs_browser_session, None
    try:
        requests.post(FlareSolverr_Url + 'v1', json={"cmd": "sessions.destroy", "session": session_id},
                      proxies=flaresolverr_proxies(), timeout=timeout)
        logger.info('FlareSolverr 会话已销毁')
    except:
        logger.debug('FlareSolverr 会话销毁失败：' + format_exc())


atexit.register(fs_destroy_session)  # 异常退出、按 Ctrl+C 时也能释放会话，避免残留浏览器进程


def fs_ensure_session():
    # 复用同一个浏览器会话：Cloudflare 质询只在建会话时解一次，
    # 后续请求省掉每次 5~60s 的挑战开销（这是 xslist 抓取最耗时的部分）
    global fs_browser_session, fs_no_session
    if fs_browser_session or fs_no_session:
        return
    try:
        data = requests.post(FlareSolverr_Url + 'v1', json={"cmd": "sessions.create"},
                             proxies=flaresolverr_proxies(), timeout=30).json()
        if data.get('status') == 'ok' and data.get('session'):
            fs_browser_session = data['session']
            logger.info('FlareSolverr 会话已创建，后续请求复用该浏览器上下文')
        else:
            fs_no_session = True
            logger.warning('FlareSolverr 会话创建未成功，退回逐次请求：' + str(data.get('message')))
    except:
        fs_no_session = True
        logger.warning('FlareSolverr 会话创建失败，退回逐次请求：' + format_exc())


def flaresolverr_get(url):
    # 优先用已解出的 Cloudflare cookie 直接请求；被拦截时经 FlareSolverr 解质询并回填 cookie
    # 返回 bytes，交由 lxml 按页面 <meta charset> 解码，避免 requests 默认按 ISO-8859-1 猜编码导致中文乱码
    global fs_session, fs_browser_session, fs_no_session, fs_fail_streak
    global fs_cookie_ready, fs_direct_fail
    if fs_blocked:
        raise Exception('信息刮削已熔断：连续失败 ' + str(FS_FAIL_LIMIT) + ' 次，本次运行不再尝试')
    if fs_session is None:
        fs_session = cf_requests.Session(impersonate='chrome')
        # 单独建会话容易漏掉局部代理，这里显式继承，避免刮削请求绕过用户的代理配置
        fs_session.proxies = proxies
    try:
        response = fs_session.get(url, timeout=30)
        if response.status_code == 200 and 'Just a moment' not in response.text[:500]:
            return response.content
    except:
        logger.debug('FlareSolverr 直连失败：' + url + ' ' + format_exc().strip().replace('\n', ' '))
    # 已拿到 cf_clearance 后优先带 cookie 直连。
    # 原因：经 FlareSolverr 加载 xslist 详情页会卡在页面 onload 上，实测必然撞满 60s 超时；
    # 而带上同一个 cf_clearance 的普通 GET 往往秒回，还省掉一次浏览器往返。
    # 连续被拦 3 次说明 cookie 或 TLS 指纹不被接受，本轮不再尝试，避免每个演员白等 20s。
    if fs_cookie_ready and fs_direct_fail < FS_DIRECT_GIVEUP:
        try:
            response = fs_session.get(url, timeout=20)
            head = response.text[:4000]
            if response.status_code == 200 and not re.search(
                    r'Just a moment|cf-browser-verification|Checking your browser|challenge-platform', head, re.I):
                fs_direct_fail = 0
                logger.info('直连成功（复用 cf_clearance）：' + url)
                return response.content
            fs_direct_fail += 1
            logger.info('直连被拦，转 FlareSolverr（连续被拦 ' + str(fs_direct_fail) + ' 次）：' + url)
        except:
            fs_direct_fail += 1
            logger.info('直连异常，转 FlareSolverr：' + url + ' ' + format_exc().strip().replace('\n', ' '))
    # 失败必须丢弃会话：实测一次导航超时（如详情页卡在 onload）之后，
    # 同一会话的后续请求会全部撞满 60s 超时（标签页已被卡死），必须换一个全新浏览器。
    fs_ensure_session()
    payload = {"cmd": "request.get", "url": url, "maxTimeout": FS_MAX_TIMEOUT}
    if fs_browser_session:
        payload["session"] = fs_browser_session
    try:
        data = requests.post(FlareSolverr_Url + 'v1', json=payload,
                             proxies=flaresolverr_proxies(), timeout=FS_MAX_TIMEOUT / 1000 + 15).json()
    except:
        fs_destroy_session(timeout=5)
        raise
    if data.get('status') != 'ok':
        # 丢弃并销毁会话：卡死的标签页若继续复用，后续请求会连环超时
        fs_destroy_session(timeout=5)
        raise Exception('FlareSolverr 解质询失败：' + str(data.get('message')))
    solution = data['solution']
    if not solution.get('response'):
        fs_destroy_session(timeout=5)
        raise Exception('FlareSolverr 未返回页面内容')
    if solution.get('userAgent'):
        fs_session.headers['User-Agent'] = solution['userAgent']
    try:
        domain = urlparse(url).hostname
        for cookie in solution.get('cookies', []):
            fs_session.cookies.set(cookie['name'], cookie['value'], domain=domain)
        fs_cookie_ready = True  # cookie 已就绪，后续请求优先直连
    except:
        # 回填失败只会让下次请求再解一次质询，不影响本次结果
        logger.debug('回填 Cloudflare cookie 失败：' + format_exc())
    return solution['response'].encode('utf-8')


INTRO_FIELD_SPEC = {
    # 统一键: 简介里显示的名字（Intro_Fields 按此名配置）
    'cup': '罩杯',
    'nationality': '国籍',
    'birthplace': '出身地',
    'birthday': '生日',
    'debut': '出道日期',
    'constellation': '星座',
    'measurements': '三围',
    'height': '身高',
    'blood': '血型',
    'hobby': '趣味',
    'alias': '别名',
    'age': '年龄',
    'sns': 'X',
}

# 简介里允许配置的字段；罩杯/国籍/出身地/生日默认写入标签、地区属性、生日属性，配置后可同时追加进简介
INTRO_OVERVIEW_FIELDS = ('measurements', 'height', 'blood', 'hobby', 'alias', 'age',
                         'cup', 'nationality', 'birthplace', 'birthday', 'debut',
                         'constellation', 'sns')

INTRO_SOURCE_FIELDS = {
    # 两个源的页面标签不同，这里统一映射到同一组键，输出才会一致
    'xslist': {'罩杯': 'cup', '国籍': 'nationality', '出生': 'birthday', '生日': 'birthday',
               '出道日期': 'debut', '三围': 'measurements', '身高': 'height', '血型': 'blood',
               '趣味': 'hobby', '别名': 'alias', '年龄': 'age'},
    'erodougazo': {'おっぱい': 'cup', '出身': 'birthplace', '生年月日': 'birthday',
                   'スリーサイズ': 'measurements', '身長': 'height', '血液型': 'blood',
                   '趣味': 'hobby', '別名': 'alias', '年齢': 'age', 'SNS': 'sns'},
}


def intro_normalize_birthday(value):
    # 统一成 YYYY-MM-DD：两个源都可能是「1992年1月1日」「1992-01-01」「1992/1/1」
    m = re.search(r'(\d{4})\D{0,3}(\d{1,2})\D{0,3}(\d{1,2})', str(value))
    if not m:
        return ''
    year, month, day = (int(x) for x in m.groups())
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return ''
    return '%04d-%02d-%02d' % (year, month, day)


def intro_normalize_debut(value):
    # 出道日期统一成 YYYY-MM 或 YYYY-MM-DD：xslist 写「2015年05月」，可能只有年月
    m = re.search(r'(\d{4})\D{0,3}(\d{1,2})(?:\D{0,3}(\d{1,2}))?', str(value))
    if not m:
        return ''
    year, month = int(m.group(1)), int(m.group(2))
    if not 1 <= month <= 12:
        return ''
    out = '%04d-%02d' % (year, month)
    if m.group(3):
        out += '-%02d' % int(m.group(3))
    return out


def intro_constellation(birthday):
    # 星座不取源站值，按统一后的生日推断，输出中文，两站一致
    m, d = int(birthday[5:7]), int(birthday[8:10])
    starts = [(1, 20, '水瓶座'), (2, 19, '双鱼座'), (3, 21, '白羊座'), (4, 20, '金牛座'),
              (5, 21, '双子座'), (6, 22, '巨蟹座'), (7, 23, '狮子座'), (8, 23, '处女座'),
              (9, 23, '天秤座'), (10, 24, '天蝎座'), (11, 23, '射手座'), (12, 22, '摩羯座')]
    sign = '摩羯座'
    for sm, sd, name in starts:
        if (m, d) >= (sm, sd):
            sign = name
    return sign


# 简介里日期显示成中文格式：生日 x年x月x日，出道日期没有日、显示 x年x月
def intro_fmt_overview(key, value):
    if key == 'birthday':
        y, m, d = value.split('-')
        return '%d年%d月%d日' % (int(y), int(m), int(d))
    if key == 'debut':
        parts = value.split('-')
        out = '%d年%d月' % (int(parts[0]), int(parts[1]))
        if len(parts) > 2:
            out += '%d日' % int(parts[2])
        return out
    if key == 'height':
        return value + 'cm'
    return value


def intro_build_json(name, source, raw):
    """把原始字段归一化成一个请求体，保证切换数据源后写入服务器的内容一致。"""
    spec = INTRO_SOURCE_FIELDS.get(source, {})
    known = {}
    for label, value in raw.items():
        value = str(value).strip()
        if not value or value.lower() in ('n/a', 'nodata'):
            continue
        key = spec.get(label)
        if not key:
            continue
        if key == 'cup':
            # xslist 写 D罩杯、erodougazo 写 Dカップ，不统一则 Tags 里一个是 D罩杯一个是 D
            known['cup'] = re.sub(r'(?i)(罩杯|カップ|cup)\s*$', '', value).strip() or value
        elif key == 'height':
            # 两个源有写 158 的也有写 158cm 的，统一去掉单位
            known['height'] = re.sub(r'(?i)\s*cm$', '', value).strip()
        elif key == 'blood':
            # erodougazo 写 O型、xslist 写 O，统一去掉血型后缀
            known['blood'] = re.sub(r'\s*型$', '', value).strip() or value
        elif key == 'measurements':
            # xslist 写 B83/W58/H88、erodougazo 写 83 - 58 - 88，统一成 B/W/H 形式
            nums = re.findall(r'\d{2,3}', value)
            known['measurements'] = ('B%s / W%s / H%s' % tuple(nums[:3])) if len(nums) >= 3 else value
        elif key == 'birthday':
            birthday = intro_normalize_birthday(value)
            if birthday:
                known['birthday'] = birthday
        elif key == 'debut':
            debut = intro_normalize_debut(value)
            if debut:
                known['debut'] = debut
        elif key == 'age':
            # erodougazo 写 45歳、xslist 写 45，统一去掉年龄后缀
            known['age'] = re.sub(r'\s*(才|歳|岁)$', '', value).strip() or value
        else:
            known[key] = value

    # 星座不取源站值，按统一后的生日推断，两站输出一致
    if 'constellation' in Intro_Fields and known.get('birthday'):
        known['constellation'] = intro_constellation(known['birthday'])

    detail_info = ''
    for key in Intro_Fields:
        if known.get(key):
            detail_info += INTRO_FIELD_SPEC[key] + ': ' + intro_fmt_overview(key, known[key]) + '<br>'

    out = {"name": name, "Taglines": ['AV女优'], "Genres": [],
           "ProviderIds": {"Gfriends": "https://git.io/gfriends"}, "Overview": detail_info}
    locations = [known[k] for k in ('nationality', 'birthplace') if known.get(k)]
    if locations:
        out["ProductionLocations"] = locations
    if known.get('birthday'):
        out["PremiereDate"] = known['birthday']
    out["Tags"] = ['AV女优', known['cup'] + '罩杯'] if known.get('cup') else ['AV女优']
    return out


def intro_post(id, name, source, raw):
    """归一化后上传。返回 True 表示成功。"""
    detial_json = intro_build_json(name, source, raw)
    url_post = host_url + 'Items/' + id
    response = session.post(url_post, json=detial_json, headers=host_headers(), proxies=host_proxies)
    if response.status_code >= 400:  # 鉴权失效或服务器异常时不能当成成功
        raise Exception('个人信息上传返回 HTTP ' + str(response.status_code))
    logger.debug(name + '个人信息已上传，返回：' + response.text)
    return True


def intro_parse_xslist(html):
    # 详情页正文按「标签: 值」逐行拼接；身高、国籍的值在下一个文本节点里
    detail_list = html.xpath('/html/body/div[1]/div[4]/div/p[1]/descendant-or-self::text()')
    detail_dict = {}
    for index, info in enumerate(detail_list):
        info = info.replace(' ', '', 2)  # 删掉多余空格
        if '身高' in info or '国籍' in info:
            if detail_list[index + 1].split(':')[0] != 'n/a':
                detail_dict[info.split(':')[0]] = detail_list[index + 1].split(':')[0]
        else:
            if len(info.split(':')) > 1 and info.split(':')[1] != 'n/a':
                detail_dict[info.split(':')[0]] = info.split(':')[1]
    return detail_dict


def intro_parse_erodougazo(html):
    # 逐条 li 取标签与值，避免用 zip 对齐时因个别 li 缺少 <i> 而整体错位
    profile = html.xpath('//div[contains(@class,"ActressProfileP")]')
    if not profile:
        return None
    detail_dict = {}
    for li in profile[0].xpath('.//ul[contains(@class,"p1")]/li'):
        label = li.xpath('./i/text()')
        if not label or not label[0].strip():
            continue
        if 'nodata' in etree.tostring(li, encoding='unicode'):  # 该字段站点未收录
            continue
        # 出身地的值在 span>a 里，a 也要向下钻一层才能取到
        text = ''.join(li.xpath('./span/text()|./span/a/text()|./a/text()')).strip()
        if not text:
            continue
        label = label[0].replace('：', '').strip() or 'SNS'  # 无标签的 li 是 SNS 账号，erodougazo 特有
        detail_dict[label] = text
    return detail_dict


# @asyncc
def intro_name_key(name):
    # 比较键：去掉全/半角括号里的别名与首尾空白后转小写，使 "Julia" 与 "julia"、"京香（KYOKO）" 与 "京香" 视为同一名
    return re.sub(r'（[^）]*）|\([^)]*\)', '', name).strip().lower()


def intro_name_hit(title, name):
    # 搜索结果标题形如「Nao Oikawa - 及川奈央」，按 - 拆段后任一段与查询名全等才算命中；
    # 子串包含不认，防止 Anna 命中 Anna Gras 这类意外匹配
    key = intro_name_key(name)
    return any(intro_name_key(part) == key for part in re.split(r'\s*-\s*', title or ''))


def xslist_search(id, name):
    # 熔断计数按"演员"统计，而不是按请求：搜索页成功会把请求级计数清零，
    # 那样详情页一直超时时熔断永远触发不了，713 个演员会各耗 60 秒。
    global fs_fail_streak
    if fs_blocked:
        # 已熔断：直接跳过，避免后面每个演员都白等一次超时
        return False
    try:
        # 搜索
        url = "https://xslist.org/search?lg=zh&query=" + name
        page = flaresolverr_get(url)
        if fs_page_blocked(page):
            raise Exception('搜索页仍是 Cloudflare 质询页')
        html = etree.HTML(page)
        # 不再盲取第一笔：搜索结果可能包含仅名字相近的条目，逐条比对标题与查询名，
        # 命中即停；都不同名则视为未收录，避免把别人的档案写进这位演员
        detial_url = ''
        for hit in html.xpath('/html/body/ul/li/h3/a'):
            if intro_name_hit(hit.text or '', name):
                detial_url = hit.get('href')
                break
        if detial_url:
            logger.info(name + '搜索到个人信息：' + detial_url)
        else:
            # 提到 info：否则"没匹配到"和"请求根本没发出去"在日志里都表现为一片空白
            logger.info(name + '未找到个人信息')
            fs_fail_streak = 0  # 请求链路正常，只是没收录，不算失败
            return INTRO_MISS

        # 获取详情页
        page = flaresolverr_get(detial_url)
        if fs_page_blocked(page):
            raise Exception('详情页仍是 Cloudflare 质询页')
        try:
            detail_dict = intro_parse_xslist(etree.HTML(page))
        except:
            logger.warning(name + '个人信息解析失败，页面：' + detial_url)
            fs_stop_blocked('详情页解析失败：' + detial_url)
            return False
        if not detail_dict:
            # 200 却一个字段都没解析到：多半是站点改版导致选择器失效。
            # 既不能当"未收录"（会被永久记下再也不查），也不能当成功（会写入空简介）
            logger.warning(name + '详情页未解析到任何字段，疑似改版：' + detial_url)
            fs_stop_blocked('详情页未解析到任何字段')
            return False
        logger.info(name + '已获取个人信息：' + str(detail_dict))

        intro_post(id, name, 'xslist', detail_dict)
        fs_fail_streak = 0  # 一位演员完整成功即清零
        return True
    except (KeyboardInterrupt, SystemExit):
        sys.exit()
    except:
        logger.warning(name + '个人信息刮削失败：' + format_exc())
        # 详情页抓取失败（如持续撞满 60s 超时）必须计入熔断：搜索页成功不会清零，
        # 否则"搜索成功、详情失败"交替出现时阈值永远到不了，713 个演员各白等 60 秒
        fs_stop_blocked('信息刮削失败：' + format_exc().strip().replace('\n', ' ')[:160])
        return False


def erodougazo_search(id, name):
    global fs_fail_streak
    if fs_blocked:
        return False
    try:
        # erodougazo 演员页直达地址；未收录时 302 到列表页，查询名与站内写法不同时
        # 会 301 到正确写法的页面（如 希→稀），因此跟随跳转后再按最终页面判断
        url = "https://erodougazo.com/actress/av/" + quote(name) + "/"
        # 站点按 TLS 指纹拦截 python-requests，必须用 curl_cffi 模拟 Chrome 指纹
        response = ed_session.get(url, timeout=10, allow_redirects=True)
        if response.status_code == 404:
            logger.info(name + '未找到个人信息（erodougazo）')
            fs_fail_streak = 0  # 请求链路正常，只是没收录
            return INTRO_MISS
        if response.status_code == 403:
            # 站点已上线 Cloudflare 质询（直连或解质询失败都是 403），
            # 不能当成"未收录"记录，否则全员会被永久跳过
            raise Exception('erodougazo 返回 403，疑似 Cloudflare 拦截')
        if response.status_code != 200:
            raise Exception('erodougazo 返回 HTTP ' + str(response.status_code))
        # 用字节流交给 lxml 自行按 <meta charset> 解码，避免日文标签变成乱码导致下方字段匹配失效
        try:
            page_html = etree.HTML(response.content)
            detail_dict = intro_parse_erodougazo(page_html)
        except:
            logger.warning(name + '个人信息解析失败（erodougazo）')
            fs_stop_blocked('erodougazo 详情页解析失败')
            return False
        if not detail_dict:
            if 'nodata' in response.text:
                # 站点对未收录演员返回同名空壳页：有 nodata 占位、无档案块，属正常未收录
                # 不能当成"未收录"以外的失败，否则这批人永远重刮；也不能误判改版触发熔断
                logger.info(name + '未找到个人信息（erodougazo，无档案块）')
                fs_fail_streak = 0
                return INTRO_MISS
            # 连 nodata 占位都没有，才真正疑似站点改版
            logger.warning(name + 'erodougazo 页面无档案块，疑似改版：' + url)
            fs_stop_blocked('erodougazo 页面结构可能已变更')
            return False
        logger.info(name + '已获取个人信息：' + str(detail_dict))

        intro_post(id, name, 'erodougazo', detail_dict)
        fs_fail_streak = 0
        return True
    except (KeyboardInterrupt, SystemExit):
        sys.exit()
    except:
        logger.warning(name + '个人信息刮削失败：' + format_exc())
        # 与 xslist 对齐：站点整体不可用时也要能熔断，否则 1114 人会各等 10 秒超时
        fs_stop_blocked('信息刮削失败：' + format_exc().strip().replace('\n', ' ')[:160])
        return False


# 信息源名称 → 对应抓取函数（Get_Intro 按此名配置）
INTRO_SOURCES = {'xslist': xslist_search, 'erodougazo': erodougazo_search}


def intro_search_all(id, name):
    # 请求失败（False）不能当"未收录"记录，所以失败立即中止，只有未收录才切换下个源
    missed = False
    for source in Get_Intro:
        result = INTRO_SOURCES[source](id, name)
        if result is True:
            return True
        if result is False:
            return False
        missed = True
    return INTRO_MISS if missed else False



def get_gfriends_map(repository_url):
    rewriteable_word('>> 连接 Gfriends 女友头像仓库...')

    # 定义变量
    if repository_url == '默认/': repository_url = 'https://raw.githubusercontent.com/gfriends/gfriends/master/'
    gfriends_template = repository_url + '{}/{}/{}'
    filetree_url = repository_url + 'Filetree.json'

    # 检查文件树缓存
    keep_tree = False
    try:
        if os.path.exists('./Getter/Filetree.json'):
            # 加 deflate 请求以防压缩无法获取真实大小
            gfriends_response = session.head(filetree_url, timeout=5,
                                             headers={'Accept-Encoding': 'deflate'})
            if os.path.getsize('./Getter/Filetree.json') == int(gfriends_response.headers['Content-Length']):
                keep_tree = True
    except:
        logger.warning('检查文件树缓存失败：' + format_exc())
        keep_tree = False

    if keep_tree:
        with open('./Getter/Filetree.json', 'r', encoding='utf-8') as json_file:
            if aifix:
                map_json = loads(json_file.read())
            else:
                map_json = loads(json_file.read().replace('AI-Fix-', ''))
        print('√ 使用 Gfriends 女友头像仓库缓存')
        logger.info('仓库文件树未更新，使用缓存')
    else:
        try:
            response = session.get(filetree_url, timeout=30)
            # 修复部分服务端返回 header 未指明编码使后续解析错误
            response.encoding = 'utf-8'
        except requests.exceptions.RequestException:
            logger.error('连接 Gfriends 女友头像仓库超时：' + format_exc())
            print('× 连接 Gfriends 女友头像仓库超时，请检查网络连接\n')
            print('× 网络连接异常且重试 ' + str(max_retries) + ' 次失败')
            print('× 请尝试开启全局代理或配置局部代理；若已开启代理，请检查其可用性')
            sys.exit()
        except:
            logger.error('连接 Gfriends 女友头像仓库失败：' + format_exc())
            print('× 网络连接异常且重试 ' + str(max_retries) + ' 次失败')
            print('× 请尝试开启全局代理或配置局部代理；若已开启代理，请检查其可用性')
            sys.exit()
        if response.status_code == 429:
            logger.error('女友仓库返回了一个错误：429 请求过于频繁，请稍后再试')
            print('× 女友仓库返回了一个错误：429 请求过于频繁，请稍后再试')
            sys.exit()
        elif response.status_code != 200:
            logger.error('女友仓库返回了一个错误，请查阅 HTTP 状态码：' + str(response.status_code))
            print('× 女友仓库返回了一个错误：' + str(response.status_code))
            sys.exit()

        # 应用 AI 修复
        if aifix:
            map_json = loads(response.text)
        else:
            map_json = loads(response.text.replace('AI-Fix-', ''))

        # 写入文件树缓存
        with open('./Getter/Filetree.json', "wb") as json_file:
            json_file.write(response.content)
        print('√ 连接 Gfriends 女友头像仓库成功')
        logger.info('连接 Gfriends 女友头像仓库成功，已写入文件树缓存')

    # 生成下载地址字典
    output = {}

    if Conflict_Proc == 1:
        # 允许多头像，则多下载地址用列表存储，否则存储单字符串。
        for second in map_json['Content'].keys():
            for k, v in map_json['Content'][second].items():
                # print(second,k, v)
                if k[:-4] in output:
                    output[k[:-4]].append(gfriends_template.format('Content', second, v))
                    # logger.debug('解析头像地址，多头像附加：' + k[:-4] + ' -> ' + gfriends_template.format('Content', second, v))
                else:
                    output[k[:-4]] = [gfriends_template.format('Content', second, v)]
                    # logger.debug('解析头像地址，新增：' + k[:-4] + ' -> ' + gfriends_template.format('Content', second, v))
    else:
        for second in map_json['Content'].keys():
            for k, v in map_json['Content'][second].items():
                output[k[:-4]] = gfriends_template.format('Content', second, v)
                # logger.debug('解析头像地址：'+ k[:-4] +' -> ' + gfriends_template.format('Content', second, v))

    logger.info('文件树解析成功，库存头像：' + str(map_json['Information']['TotalNum']))
    print('   库存头像：' + str(map_json['Information']['TotalNum']) + '枚\n')
    return output


# @asyncc
def check_avatar(url, actor_name, proc_md5):
    try:
        if actor_name in exist_list:  # 没有头像的演员跳过检测
            actor_md5 = md5(actor_name.encode('UTF-8')).hexdigest()[12:-12]
            if actor_md5 in inputed_dict:  # 没有下载过的演员跳过检测
                mtime = re.search(r't=\d+', url)[0].replace('t=', '')
                if inputed_dict[actor_md5] == mtime:
                    del link_dict[actor_name]
                    logger.debug(actor_name + '头像无需更新。')
        proc_log.write(proc_md5 + '\n')
        logger.debug(actor_name + '头像更新检查成功，需要下载新头像。')
    except:
        logger.warning(actor_name + '头像更新检查失败：' + format_exc())
        print('!! ' + actor_name + ' 头像更新检查失败。')


@asyncc
def download_avatar(url, actor_name, proc_md5):
    if type(url) == list:
        urls = url
        i = 1
        for url in urls:
            gfriends_response = session.get(url)
            pic_path = download_path + actor_name + "-" + str(i) + ".jpg"
            if gfriends_response.status_code == 429:
                logger.warning(pic_path + ' 下载失败，女友仓库返回：429 请求过快，请稍后再试')
                print('!! ' + pic_path + ' 下载失败，女友仓库返回：429 请求过快，请稍后再试')
                return False
            try:
                Image.open(io.BytesIO(gfriends_response.content)).verify()  # 校验下载的图片
            except:
                logger.warning(pic_path + ' 校验失败，可能下载的头像不完整')
                print('!! ' + pic_path + ' 校验失败，可能下载的头像不完整')
            with open(pic_path, "wb") as code:
                code.write(gfriends_response.content)
            logger.debug(pic_path + ' 下载成功')
            i += 1
    else:
        gfriends_response = session.get(url)
        pic_path = download_path + actor_name + ".jpg"
        if gfriends_response.status_code == 429:
            logger.warning(pic_path + ' 下载失败，女友仓库返回：429 请求过快，请稍后再试')
            print('!! ' + pic_path + ' 下载失败，女友仓库返回：429 请求过快，请稍后再试')
            return False
        try:
            Image.open(io.BytesIO(gfriends_response.content)).verify()  # 校验下载的图片
        except:
            logger.warning(pic_path + ' 校验失败，可能下载的头像不完整')
            print('!! ' + pic_path + ' 校验失败，可能下载的头像不完整。')
        with open(pic_path, "wb") as code:
            code.write(gfriends_response.content)
        logger.debug(pic_path + ' 下载成功')
        actor_md5 = md5(actor_name.encode('UTF-8')).hexdigest()[12:-12]
        mtime = re.search(r't=\d+', url)[0].replace('t=', '')
        inputed_dict[actor_md5] = mtime  # 写入图片版本日志
        proc_log.write(proc_md5 + '\n')


@asyncc
def input_avatar(url, data):
    try:
        response = session.post(url, proxies=host_proxies, data=data,
                                headers=host_headers({"Content-Type": 'image/jpeg'}))
        if response.status_code not in (200, 204):
            raise Exception('服务器返回 ' + str(response.status_code))
        logger.debug(url.replace(host_url, '').replace(api_key, '***') + ' 导入成功。')
    except:
        logger.warning(url.replace(host_url, '').replace(api_key, '***') + ' 导入失败。' + format_exc())
        print('!! ' + url.replace(host_url, '').replace(api_key,
                                                        '***') + ' 导入失败，可能是与媒体服务器连接不稳定，请尝试降低导入线程数。')


@asyncc
def del_avatar(id, name):
    # 头像删除无返回值，必须自查状态码，否则鉴权失败时会静默跳过而元数据仍被清空
    for image_type in ('Primary', 'Backdrop', 'Thumb'):
        url_post_img = host_url + 'Items/' + id + '/Images/' + image_type
        response = session.delete(url=url_post_img, headers=host_headers(), proxies=host_proxies)
        if response.status_code not in (200, 204, 404):
            logger.warning(name + ' 删除 ' + image_type + ' 头像失败，服务器返回：' + str(response.status_code))
            print('!! ' + name + ' 删除 ' + image_type + ' 头像失败，服务器返回：' + str(response.status_code))
    # 重组请求json
    detial_json = {
        "Name": name,
        "ForcedSortName": name,
        "SortName": name,
        "ChannelNumber": "",
        "OriginalTitle": "",
        "CommunityRating": "",
        "CriticRating": "",
        "IndexNumber": "0",
        "ParentIndexNumber": "0",
        "SortParentIndexNumber": "",
        "SortIndexNumber": "",
        "DisplayOrder": "",
        "Album": "",
        "AlbumArtists": [],
        "ArtistItems": [],
        "Overview": "",
        "Status": "",
        "Genres": [],
        "Tags": [],
        "TagItems": [],
        "Studios": [],
        "DateCreated": "",
        "EndDate": "",
        "ProductionYear": "",
        "Video3DFormat": "",
        "OfficialRating": "",
        "CustomRating": "",
        "ProviderIds": {},
        "PreferredMetadataLanguage": "",
        "PreferredMetadataCountryCode": "",
        "ProductionLocations": [],
        "Taglines": []
    }
    url_post = host_url + 'Items/' + id
    response = session.post(url_post, json=detial_json, headers=host_headers(), proxies=host_proxies)
    if response.status_code not in (200, 204):
        logger.warning(name + ' 清空元数据失败，服务器返回：' + str(response.status_code))
        print('!! ' + name + ' 清空元数据失败，服务器返回：' + str(response.status_code))


def get_gfriends_link(name):
    if name in gfriends_map:
        output = gfriends_map[name]
        logger.debug(name + ' 解析到头像地址：' + str(output))
        return output
    else:
        logger.debug(name + ' 未解析到头像')
        return None


def argparse_function(ver: str) -> [str, str, bool]:
    parser = argparse.ArgumentParser()
    parser.add_argument("-c", "--config", default='config.ini', nargs='?', help="The config file Path.")
    parser.add_argument("-q", "--quiet", dest='quietflag', action="store_true",
                        help="Assume Yes on all queries and Print logs to file.")
    parser.add_argument("--skip-update", dest='updateflag', action="store_false",
                        help="Skip update check and try to exec old version.")
    parser.add_argument("--debug", dest='debugflag', action="store_true",
                        help="Debug log, same as debug option in config.")
    parser.add_argument("-v", "--version", action="version", version=ver)
    args = parser.parse_args()
    return args.config, args.quietflag, args.updateflag, args.debugflag


def read_config(config_file):
    global config_settings
    rewriteable_word('>> 读取配置...')
    if os.path.exists(config_file):
        config_settings = RawConfigParser()
        try:
            config_settings.read('config.ini', encoding='UTF-8-SIG')  # UTF-8-SIG 适配 Windows 记事本
            Version = config_settings.get("调试功能", "Version")
            if Version not in compatible_conf_version:
                logger.error('不兼容的配置文件：' + Version + "，需要：" + "/".join(compatible_conf_version))
                print("不兼容的配置文件，请删除后重试。")
                if WINOS: print('按任意键退出程序...'); os.system('pause>nul')
                os._exit(1)
            repository_url = config_settings.get("下载设置", "Repository_Url")
            host_url = config_settings.get("媒体服务器", "Host_Url")
            api_key = config_settings.get("媒体服务器", "Host_API")
            max_download_connect = config_settings.getint("下载设置", "MAX_DL")
            max_retries = config_settings.getint("下载设置", "MAX_Retry")
            Proxy = config_settings.get("下载设置", "Proxy")
            download_path = config_settings.get("下载设置", "Download_Path")
            Conflict_Proc = config_settings.getint("下载设置", "Conflict_Proc")
            max_upload_connect = config_settings.getint("导入设置", "MAX_UL")
            Get_Intro = []
            for part in config_settings.get("导入设置", "Get_Intro", fallback='').replace('，', ',').split(','):
                part = part.strip()
                if not part:
                    continue
                if part not in INTRO_SOURCES:
                    print('× Get_Intro 配置了无效的信息源：' + part + '（可选：' + '/'.join(INTRO_SOURCES) + '）')
                    sys.exit()
                if part not in Get_Intro:
                    Get_Intro.append(part)
            Intro_Mode = config_settings.getint("导入设置", "Intro_Mode", fallback=0)
            if Intro_Mode not in (0, 1, 2):
                print('× Intro_Mode 配置无效：' + str(Intro_Mode) + '（可选 0/1/2）')
                sys.exit()
            name_to_key = {v: k for k, v in INTRO_FIELD_SPEC.items() if k in INTRO_OVERVIEW_FIELDS}
            Intro_Fields = []
            for part in config_settings.get("导入设置", "Intro_Fields",
                                            fallback='三围,身高,血型,趣味').replace('，', ',').split(','):
                part = part.strip()
                if not part:
                    continue
                if part not in name_to_key:
                    print('× Intro_Fields 配置了无效的字段：' + part + '（可选：' + '/'.join(
                        INTRO_FIELD_SPEC[k] for k in INTRO_OVERVIEW_FIELDS) + '）')
                    sys.exit()
                if name_to_key[part] not in Intro_Fields:
                    Intro_Fields.append(name_to_key[part])
            FlareSolverr_Url = config_settings.get("导入设置", "FlareSolverr_Url", fallback='http://localhost:8191')
            if FlareSolverr_Url.strip() == '': FlareSolverr_Url = 'http://localhost:8191'
            if not FlareSolverr_Url.endswith('/'): FlareSolverr_Url += '/'
            local_path = config_settings.get("导入设置", "Local_Path")
            BD_App_ID = config_settings.get("导入设置", "BD_App_ID")
            BD_API_Key = config_settings.get("导入设置", "BD_API_Key")
            BD_Secret_Key = config_settings.get("导入设置", "BD_Secret_Key")
            BD_VIP = config_settings.get("导入设置", "BD_VIP")
            overwrite = config_settings.getint("导入设置", "OverWrite")
            aifix = True if config_settings.get("下载设置", "AI_Fix") == '是' else False
            debug = True if config_settings.get("调试功能", "DeBug") == '是' or debugflag else False
            deleteall = True if config_settings.get("调试功能", "DEL_ALL") == '是' else False
            fixsize = config_settings.getint("导入设置", "Size_Fix")
            # 修正用户的URL
            if not host_url.endswith('/'): host_url += '/'
            if not repository_url.endswith('/'): repository_url += '/'
            # 创建文件夹
            if not os.path.exists('./Getter/'):
                os.makedirs('./Getter/')
            if not os.path.exists(download_path):
                os.makedirs(download_path)
            if not os.path.exists(local_path):
                os.makedirs(local_path)
                write_txt(local_path + "/README.txt",
                          '本目录自动生成，您可以存放自己收集的头像（仅支持JPG格式），这些头像将被优先导入服务器。\n\n请自行备份您收集头像的副本，根据个人配置不同，该目录文件可能会被程序修改。')
            # 定义百度AI
            if fixsize == 3:
                BD_AI_client = AipBodyAnalysis(BD_App_ID, BD_API_Key, BD_Secret_Key)
            else:
                BD_AI_client = None
            logger.info('配置文件读取成功')
            return (
                repository_url, host_url, api_key, overwrite, fixsize, max_retries, Proxy, aifix, debug,
                deleteall, download_path, local_path, max_download_connect, max_upload_connect, BD_AI_client, BD_VIP,
                Get_Intro, Intro_Mode, Intro_Fields, Conflict_Proc, FlareSolverr_Url)
        except:
            logger.error('配置文件读取失败：' + format_exc())
            print('× 无法读取 config.ini。如果这是旧版本的配置文件，请删除后重试。\n')
            if WINOS: print('按任意键退出程序...'); os.system('pause>nul')
            sys.exit()
    else:
        content = '''### Gfriends Inputer 配置文件 ###

[媒体服务器]
### Emby / Jellyfin 服务器地址 ###
Host_Url = http://localhost:8096/
	
### Emby / Jellyfin API 密钥 ###
Host_API = 

[下载设置]
### 下载文件夹 ###
Download_Path = ./Downloads/

### 下载线程数 ###
# 若网络不稳定、丢包率或延迟较高，可适当减小下载线程数
# 速度太快会被 GitHub 暂时拉黑 IP： 429 too many requests
MAX_DL = 5

### 下载失败重试数 ###
# 若网络不稳定、丢包率或延迟较高，可适当增加失败重试数
MAX_Retry = 3

### 女友头像仓库源 ###
# "默认"使用官方主仓库（已禁止浏览器访问）：https://raw.githubusercontent.com/gfriends/gfriends/master/
# 获取更多官方备用镜像，详见项目首页
Repository_Url = 默认

### AI 优化（仅支持官方仓库）###
# 在不可避免下载低质量头像时，自动挑选经 AI 算法放大优化的副本，质量更高但更占空间。
AI_Fix = 是

### 多头像下载方式 ###
# 仓库内可能存储了一位女友的多张头像，大多数情况会自动选择最优的一张。
# 您也可以让程序把对应头像全部下载，并在导入前提醒您手动挑选。
# 使用 “静默模式” 后台运行时此选项无效；不推荐与 “增量更新” 功能共用
# 0 - 自动优选
# 1 - 手动挑选（谨慎选择，尤其是有大量头像需要导入时）
Conflict_Proc = 0

### HTTP / Socks 局部代理 ###
# 推荐开启全局代理而不是使用此局部代理
# HTTP 代理格式为 http://IP:端口 , 如 http://localhost:7890
# Socks 代理格式为 socks+协议版本://IP:端口 , 如 socks5h://localhost:7890
Proxy = 

[导入设置]
### 搜索女友个人信息 ###
# 刮削演员信息并导入，使用演员原名效果最佳。
# 为降低来源网站负载，暂时只能单线程，因此会拖慢导入速度。
# 填写数据源名称（逗号分隔，按顺序抓取），留空则不搜索：
# 前面的源查到即停，明确未收录时自动切换下一个源；
# 请求失败（超时、被 Cloudflare 拦截等）不会记录为"未收录"，下次运行会重试。
# xslist     - XSlist，需配合 FlareSolverr 使用
# erodougazo - erodougazo.com
# 示例：Get_Intro = erodougazo,xslist 表示先查 erodougazo，未收录再查 XSlist
Get_Intro =

### 个人信息抓取方式 ###
# 0 - 仅新增（默认：只为没有信息记录的演员抓取，已成功/已记录未收录的都跳过）
# 1 - 重试失败（之前未查到或抓取失败的演员重新尝试，已成功的仍跳过）
# 2 - 全部覆盖（忽略记录，所有演员强制重新抓取并覆盖服务器上的信息）
Intro_Mode = 0

### 简介字段 ###
# 人物简介（备注）中显示的字段及顺序，逗号分隔，可自由增删。
# 可配置的字段及来源：
#   两个数据源都有：三围 / 身高 / 血型 / 趣味 / 别名 / 年龄 / 罩杯 / 生日 / 星座（按生日推断，输出中文）
#   仅 xslist 有：出道日期 / 国籍
#   仅 erodougazo 有：X（X 账号）/ 出身地
# 字段来源没有时自动跳过，不会报错、留空。
# 罩杯、生日、国籍、出身地除简介外还会默认写入其他位置：
#   罩杯 → 标签（Tags）；生日 → 生日属性（PremiereDate）；国籍 / 出身地 → 地区属性（ProductionLocations）
Intro_Fields = 身高,三围,罩杯,出道日期,X

### FlareSolverr 服务地址（Get_Intro 配置了 xslist 时使用）###
# XSlist 站点的 Cloudflare 质询需要 FlareSolverr 代为通过。
# 本地 Docker 部署：docker run -d --name flaresolverr -p 8191:8191 ghcr.io/flaresolverr/flaresolverr:latest
# 留空则使用默认 http://localhost:8191
FlareSolverr_Url =

### 本地头像文件夹 ###
# 将第三方头像包或自己收集的头像移动至该目录，可优先于仓库导入服务器。仅支持 jpg 格式。
Local_Path = ./Avatar/

### 头像导入方式（仅支持官方仓库） ###
# 0 - 不覆盖
# 1 - 全部覆盖
# 2 - 增量导入（头像有更新时再覆盖）
OverWrite = 2

### 导入线程数 ###
# 导入至本地或内网服务器时，网络稳定可适当增大导入线程数（推荐：20-100）
# 导入至远程服务器时，可适当减小导入线程数（推荐：5-20）
# 开启 “搜索女友个人信息” 时此选项无效
MAX_UL = 20

### 头像尺寸优化 ###
# 避免媒体服务器拉伸比例不符合 2:3 的头像
# 0 - 不处理直接导入
# 1 - 高斯平滑处理（填充毛玻璃样式）
# 2 - 直接裁剪处理（可能会裁剪到演员面部）
# 3 - 本地 AI 检测并裁剪处理（默认，速度取决于设备性能）
# 4 - 云端 AI 检测并裁剪处理（需配置百度人体定位 AI）
Size_Fix = 3

### 百度人体定位 AI ###
# 具体使用说明请参阅仓库项目 README
# 免费个人用户 QPS=2 处理速度慢。付费个人用户和企业用户请修改 BD_VIP 为您购买的 QPS 额度值，免费个人用户修改后会报错。
BD_VIP = 否
BD_App_ID = 
BD_API_Key = 
BD_Secret_Key = 

[调试功能]
### 删除所有演员头像及演员元数据 ###
# 支持删除的头像：Primary / Thumb / Backdrop(通常由 MDCx 导入)
# 支持删除的元数据：ProviderIds / Taglines / Genres / Tags / Overview，锁定元数据的项目不会被删除。
# 注意：删除操作不可逆！
DEL_ALL = 否

### DEBUG 调试模式 ###
# 等价于使用 --debug 参数启动程序，开启后会拖慢程序运行速度。
# 提交 issue 前请检查并上传 DEBUG 日志文件。
DeBug = 否

### 配置文件版本 ###
Version = '''
        write_txt("config.ini", content + version)
        logger.warning('未找到配置文件，已重新生成')
        print('× 没有找到 config.ini。已为阁下生成，请修改配置后重新运行程序。\n')
        if WINOS: print('按任意键退出程序...');    os.system('pause>nul')
        sys.exit()


def host_headers(extra=None):
    # Jellyfin 12 默认关闭旧鉴权（?api_key= 查询串 / X-Emby-Token 头会被 401/400 拒绝）。
    # Authorization: MediaBrowser Token="..." 在 Jellyfin 10.x / 12 与 Emby 上均通用，且不受
    # ServerConfiguration.EnableLegacyAuthorization 开关影响。
    h = {"Authorization": 'MediaBrowser Token="' + api_key + '"'}
    if extra: h.update(extra)
    return h


def read_persons(host_url, api_key):
    rewriteable_word('>> 连接 Emby / Jellyfin 服务器...')
    host_url_persons = host_url + 'Persons'  # &PersonTypes=Actor
    try:
        rqs_emby = session.get(url=host_url_persons, headers=host_headers(), proxies=host_proxies, timeout=60,
                               verify=False)
    except requests.exceptions.ConnectionError:
        logger.error('连接 Emby / Jellyfin 服务器失败：' + host_url_persons + format_exc())
        print('× 连接 Emby / Jellyfin 服务器失败，请检查地址是否正确：', host_url_persons, '\n')
        sys.exit()
    except requests.exceptions.RequestException:
        logger.error('连接 Emby / Jellyfin 服务器超时：' + host_url_persons + format_exc())
        print('× 连接 Emby / Jellyfin 服务器超时，请检查地址是否正确：', host_url_persons, '\n')
        sys.exit()
    except:
        logger.error('连接 Emby / Jellyfin 服务器未知错误：' + host_url_persons + format_exc())
        print('× 连接 Emby / Jellyfin 服务器未知错误：', host_url_persons, '\n')
        sys.exit()
    if rqs_emby.status_code == 401:
        logger.error('Emby / Jellyfin 返回：401 API 未授权')
        print('× 无权访问 Emby / Jellyfin 服务器，请检查 API 密匙是否正确\n')
        sys.exit()
    elif rqs_emby.status_code == 404:
        logger.error('Emby / Jellyfin 返回 404 API 未找到，且备选 API 亦无效')
        print('× 尝试读取 Emby / Jellyfin 演员列表但是未找到，可能是未适配的版本：', host_url_persons, '\n')
        sys.exit()
    elif rqs_emby.status_code != 200:
        logger.error('Emby / Jellyfin 返回：' + str(rqs_emby.status_code))
        print('× 连接 Emby / Jellyfin 服务器成功，但是服务器内部错误：' + str(rqs_emby.status_code))
        sys.exit()
    # if 'json' not in rqs_emby.headers['Content-Type']: # 群辉返回的类型是 text/html？
    # print('× 连接 Emby / Jellyfin 服务器成功，但是服务器的演员列表不能识别：' + rqs_emby.headers['Content-Type'])
    # sys.exit()
    try:
        output = sorted(loads(rqs_emby.text)['Items'], key=lambda x: x['Name'])  # 按姓名排序
        logger.info('连接 Emby / Jellyfin 服务器成功，包含演员：' + str(len(output)))
        print('√ 连接 Emby / Jellyfin 服务器成功')
        print('   演职人员：' + str(len(output)) + '人\n')
        return output
    except:
        logger.error('Emby / Jellyfin 的响应无法解析为 Json：' + rqs_emby.headers['Content-Type'])
        print('× 连接 Emby / Jellyfin 服务器成功，但是服务器的演员列表不能识别：' + rqs_emby.headers['Content-Type'])
        sys.exit()


def write_txt(filename, content):
    txt = open(filename, 'a', encoding="utf-8")
    txt.write(content)
    txt.close()


def rewriteable_word(word):
    for t in ['', word]: sys.stdout.write('\033[K' + t + '\r')


def del_all():
    print('【调试模式】删除所有头像及信息\n')
    list_persons = read_persons(host_url, api_key)
    rewriteable_word('按任意键开始...')
    os.system('pause>nul') if WINOS else input('Press Enter to start...')
    with alive_bar(len(list_persons), enrich_print=False, dual_line=True) as bar:
        for dic_each_actor in list_persons:
            bar.text('正在删除：' + dic_each_actor['Name'])
            bar()
            del_avatar(dic_each_actor['Id'], dic_each_actor['Name'])
            while True:
                if not threading.active_count() > max_upload_connect + 1: break
    rewriteable_word('>> 即将完成')
    for thr_status in threading.enumerate():
        try:
            thr_status.join()
        except RuntimeError:
            continue
    print('√ 删除完成  ')
    if WINOS: print('按任意键退出程序...'); os.system('pause>nul')
    sys.exit()


@asyncc
def get_ip():
    global public_ip
    try:
        response = session.get('https://api.myip.la/cn?json')
        ip_country_code = loads(response.text)['location']['country_code']
        ip_country_name = loads(response.text)['location']['country_name']
        ip_city = loads(response.text)['location']['province']
        if ip_country_name == ip_city:
            public_ip = '[' + ip_country_code + ']' + ip_country_name
        else:
            public_ip = '[' + ip_country_code + ']' + ip_country_name + ip_city
    except:
        pass


def check_update():
    rewriteable_word('>> 检查更新...')
    try:
        get_ip()
        response = session.get('https://api.github.com/repos/gfriends/gfriends-inputer/releases', timeout=5)
        response.encoding = 'utf-8'
        """
        if response.status_code != 200:
            print('× 检查更新失败！返回了一个错误：' + str(response.status_code))
            logger.warning('检查更新失败！返回了一个错误：' + str(response.status_code))
            rewriteable_word('按任意键跳过...')
            os.system('pause>nul') if WINOS else input('Press Enter to skip...')
        """
        # version process
        # `v2.94` > `2.94`
        # `v3.0.0` > `3.0.0` > `0.0.3` > `00.3` > `3.00`
        local_ver = version.replace('v', '')
        remote_ver = loads(response.text)[0]['tag_name'].replace('v', '')
        if remote_ver.count('.') > 1:
            remote_ver = remote_ver[::-1].replace('.', '', 1)[::-1]
        if local_ver.count('.') > 1:
            local_ver = local_ver[::-1].replace('.', '', 1)[::-1]

        if (float(local_ver) < float(remote_ver)) and not quiet_flag:
            logger.info('检测到新版本：' + str(local_ver) + ' -> ' + str(remote_ver))
            print(loads(response.text)[0]['name'] + ' 发布啦！\n')
            print(loads(response.text)[0]['body'])
            print('了解详情：https://git.io/JL0tk\n')

            # 获取新版本下载链接
            download_link = ""
            for item in loads(response.text)[0]['assets']:
                if sys.platform.startswith('win') and (
                        'windows' in item['browser_download_url'] or 'Windows' in item['browser_download_url']):
                    download_link = item['browser_download_url']
                    break
                if sys.platform.startswith('darwin') and (
                        'macos' in item['browser_download_url'] or 'macOS' in item['browser_download_url']):
                    download_link = item['browser_download_url']
                    break
                if sys.platform.startswith('linux') and (
                        'ubuntu' in item['browser_download_url'] or 'Linux' in item['browser_download_url']):
                    download_link = item['browser_download_url']
                    break

            # 下载新版本
            if download_link:
                response = requests.get(download_link, stream=True)  # 必须用流式传输
                got_size = 0  # 初始化已下载大小
                chunk_size = 1024  # 每次下载的数据大小
                content_size = int(response.headers['content-length'])  # 下载文件总大小
                try:
                    if response.status_code == 200:  # 判断是否响应成功
                        response.iter_content(chunk_size=chunk_size)
                        with alive_bar(content_size, enrich_print=False, dual_line=True, monitor='{percent:.0%}',
                                       elapsed=False,
                                       stats=False, spinner=None, receipt=True) as bar:
                            with open("./update.zip", 'wb') as file:  # 显示进度条
                                for data in response.iter_content(chunk_size=chunk_size):
                                    file.write(data)
                                    got_size += len(data)
                                    bar(len(data))
                                    bar.text(
                                        '下载中：%.2fMB/%.2fMB' % (
                                            float(got_size / 1024 / 1024), float(content_size / 1024 / 1024)))

                        print("update.zip 已下载成功，请解压后使用新版本。")
                        logger.info("更新包下载成功")
                    else:
                        print("下载失败，请上述通过详情链接下载。服务器返回：", response.status_code)
                        logger.warning("更新包下载失败，服务器返回：", response.status_code)
                except:
                    print("更新包下载失败，请手动下载：", download_link)
                    logger.warning("更新包下载失败：", format_exc())

            print("")
            rewriteable_word('按任意键退出...')
            os.system('pause>nul') if WINOS else input('Press Enter to exit...')
            os._exit(0)
        else:
            logger.info('未检测到新版本')
    except requests.exceptions:
        logger.warning('网络问题导致更新检查失败，跳过更新' + format_exc())
        print('× 检查更新失败，网络连接不稳定！\n')
        print('即将跳过更新。')
        time.sleep(3)
    except:
        logger.warning('更新检查失败，跳过更新：' + format_exc())
        print('× 检查更新失败！\n')
        print('即将跳过更新。')
        time.sleep(3)
    if WINOS and not quiet_flag:
        # 清屏
        os.system('cls')


# 工作目录修正必须放在日志初始化之前：Unraid 定时任务、systemd 等拉起的进程，
# 工作目录常常是 /usr/local/emhttp、/ 之类，若不先切换，./Getter/ 与 logger.log
# 会被创建到启动目录去，程序目录下只剩一份旧日志，排查时永远看不到本次运行记录。
WINOS = True if sys.platform.startswith('win') else False
if WINOS:
    os.system('title Gfriends Inputer ' + version)
else:
    # 类 Unix 系统的默认工作目录不在程序所在文件夹
    config_path = '/'.join((sys.argv[0].replace('\\', '/')).split('/')[:-1])
    work_path = os.getcwd().replace('\\', '/')
    if work_path != config_path:
        os.chdir(config_path)  # 切换工作目录

# 日志记录器
if not os.path.exists('./Getter/'): os.makedirs('./Getter/')
if os.path.exists('./Getter/logger.log'): os.remove('./Getter/logger.log')
logger = logging.getLogger()
logging.basicConfig(filename='./Getter/logger.log',
                    format='%(asctime)s - [%(levelname)s]%(lineno)d:%(funcName)s: %(message)s',
                    datefmt="%Y-%m-%d %H:%M:%S", encoding="utf-8", level=logging.INFO)
if not WINOS:
    logger.debug('修正运行目录：' + config_path + ':' + work_path)

(config_file, quiet_flag, update_flag, debugflag) = argparse_function(version)
# if quiet_flag:
#   sys.stdout = open("./Getter/quiet.log", "w", buffering=1)
(repository_url, host_url, api_key, overwrite, fixsize, max_retries, Proxy, aifix, debug, deleteall,
 download_path, local_path, max_download_connect, max_upload_connect, BD_AI_client, BD_VIP, Get_Intro,
 Intro_Mode, Intro_Fields, Conflict_Proc, FlareSolverr_Url) = read_config(config_file)
del debugflag, config_file

# 根据配置修改日志记录器属性
logger = logging.getLogger()
if debug:
    logger.setLevel(logging.DEBUG)
elif quiet_flag:
    logger.setLevel(logging.INFO)
else:
    logger.setLevel(logging.INFO)

# 初始化日志后再尝试引入CV2
if fixsize == 3:
    from Lib.cv2dnn import find_faces

# 局部代理
if Proxy:
    proxies = host_proxies = {'http': Proxy, 'https': Proxy}
    # 根据 IP 判断内网服务器
    if re.search(r"\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}", host_url):
        ip = reduce(lambda x, y: (x << 8) + y,
                    map(int, re.search(r"\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}", host_url)[0].split('.')))
        net_a = reduce(lambda x, y: (x << 8) + y, map(int, '10.255.255.255'.split('.'))) >> 24
        net_b = reduce(lambda x, y: (x << 8) + y, map(int, '172.31.255.255'.split('.'))) >> 20
        net_c = reduce(lambda x, y: (x << 8) + y, map(int, '192.168.255.255'.split('.'))) >> 16
        if ip >> 24 == net_a or ip >> 20 == net_b or ip >> 16 == net_c:
            host_proxies = {'http': None, 'https': None}
        del net_a, net_b, net_c, ip
    elif 'localhost' in host_url:
        host_proxies = {'http': None, 'https': None}
else:
    proxies = host_proxies = None

# 持久会话
session = requests.Session()
session.mount('http://', requests.adapters.HTTPAdapter(max_retries=max_retries, pool_connections=100, pool_maxsize=100))
session.mount('https://',
              requests.adapters.HTTPAdapter(max_retries=max_retries, pool_connections=100, pool_maxsize=100))
session.headers = {"User-Agent": 'Gfriends_Inputer/' + version.replace('v', '')}
session.proxies = proxies
# erodougazo 会话在导入时创建，早于 config 读取，这里补齐代理，避免其请求绕过用户的代理配置
ed_session.proxies = proxies

# 检查更新
public_ip = None
if update_flag and not quiet_flag: check_update()
if deleteall: del_all()

# 变量初始化
num_suc = num_fail = num_skip = num_exist = 0
exist_list = []
pic_path_dict = {}
actor_dict = {}
link_dict = {}
inputed_dict = {}
proc_flag = False
if Get_Intro:
    max_upload_connect /= 5

print('Gfriends Inputer ' + version)
print('https://git.io/gfriends\n')
logger.info('Gfriends Inputer ' + version + ' 启动成功')

if not quiet_flag:
    rewriteable_word('按任意键开始...')
    os.system('pause>nul') if WINOS else input('Press Enter to start...')

# 代理配置提示
logger.info('代理配置：' + str(proxies) + '，IP归属地：' + str(public_ip))
if not proxies:
    if public_ip and 'CN' in public_ip:
        print(public_ip, '推荐开启全局代理\n')
    elif public_ip and 'CN' not in public_ip:
        print(public_ip, '非中国大陆访问\n')
    else:
        print('推荐开启全局代理\n')
else:
    if public_ip and 'CN' in public_ip:
        print(public_ip, '已连通局部代理，但这个代理似乎不具有科学加速的功效\n')
    elif public_ip and 'CN' not in public_ip:
        print(public_ip, '已连通局部代理\n')
    else:
        print('已配置局部代理 ' + Proxy + '，但似乎无法连通，请检查其格式和可用性\n')

try:
    list_persons = read_persons(host_url, api_key)
    # list_persons = [{'Name': '@YOU', 'ServerId': 'be208b8f79ed449aacf99a1a23530488', 'Id': '59932', 'Type': 'Person', 'ImageTags': {'Primary': '3ad658cbfb0173e14bb09d255e84d64a'}, 'BackdropImageTags': []}]
    gfriends_map = get_gfriends_map(repository_url)
    actor_log = open('./Getter/演员清单.txt', 'w', encoding="UTF-8", buffering=1)
    actor_log.write(
        '【演员清单】\n该清单仅供参考，下面可能还有导演、编剧、赞助商等其他人的名字，但是女友头像仓库只会收录日本女友。\n而已匹配到的头像则会根据个人配置，下载导入或会跳过\n\n')

    logger.info('引擎初始化')
    rewriteable_word('>> 引擎初始化...')
    md5_persons = md5(str(list_persons).encode('UTF-8')).hexdigest()[14:-14]
    # 只对影响下载/导入判定的关键配置做哈希，避免注释、Proxy、DeBug 等无关改动重置断点和增量记录
    md5_config = md5('|'.join([host_url, repository_url, str(overwrite), str(Conflict_Proc), download_path,
                               str(fixsize), str(aifix)]).encode('UTF-8')).hexdigest()[14:-14]
    if os.path.exists('./Getter/proc.tmp'):  # 有中断记录，则逐行读取记录
        with open('./Getter/proc.tmp', 'r', encoding='UTF-8') as file:
            proc_list = file.read().split('\n')
        if md5_persons in proc_list and md5_config in proc_list:  # 上次中断后，演员列表和配置文件没有变化才尝试续传
            proc_flag = True
    proc_log = open('./Getter/proc.tmp', 'w', encoding="UTF-8", buffering=1)
    proc_log.write('## Gfriends Inputer 断点记录 ##\n' + md5_persons + '\n' + md5_config + '\n')

    for dic_each_actor in list_persons:
        actor_name = dic_each_actor['Name']
        actor_id = dic_each_actor['Id']
        if dic_each_actor['ImageTags']:
            num_exist += 1
            exist_list.append(actor_name)
            if not overwrite:
                actor_log.write('跳过：' + actor_name + '\n')
                num_skip += 1
                continue
        if not os.path.exists(local_path + actor_name + ".jpg"):
            pic_link = get_gfriends_link(actor_name)
            if not pic_link:
                old_actor_name = actor_name
                actor_name = re.sub(r'（.*）', '', actor_name)
                actor_name = re.sub(r'\(.*\)', '', actor_name)
                pic_link = get_gfriends_link(actor_name)
                if not pic_link:
                    actor_log.write('未找到：' + actor_name + '\n')
                    num_fail += 1
                    continue
                if old_actor_name in exist_list:
                    exist_list.remove(old_actor_name)
                    exist_list.append(actor_name)
            actor_log.write('下载：' + actor_name + '\n')
            link_dict[actor_name] = pic_link
        actor_dict[actor_name] = actor_id
    actor_log.close()

    # 增量更新逻辑
    md5_host_url = md5(host_url.encode('UTF-8')).hexdigest()[14:-14]

    # 信息导入清单：记录已成功导入个人信息的演员，每次运行有记录则跳过，无记录才重新刮削
    # 文件名带上数据源顺序，切换 Get_Intro 后能重新刮削，而不是被旧清单挡住
    introed_set = set()
    intro_missed = set()  # 信息源明确未收录的演员，记录后不再重复查询
    intro_log = None
    if Get_Intro:
        md5_intro = md5((host_url + '|' + ','.join(map(str, Get_Intro))).encode('UTF-8')).hexdigest()[14:-14]
        intro_log_path = './Getter/intro' + md5_intro + '.log'
        if os.path.exists(intro_log_path) and os.path.getsize(intro_log_path) > 0:
            with open(intro_log_path, 'r', encoding='UTF-8') as file:
                for item in file.read().split('\n'):
                    if not item or item.startswith('##'):
                        continue
                    if item.startswith(INTRO_MISS_PREFIX):
                        intro_missed.add(item[len(INTRO_MISS_PREFIX):])
                    else:
                        introed_set.add(item)
            logger.info('信息导入清单已载入 ' + str(len(introed_set)) + ' 条记录，已跳过未收录 '
                        + str(len(intro_missed)) + ' 人')
        intro_log = open(intro_log_path, 'a', encoding="UTF-8", buffering=1)

    if overwrite == 2 and not Conflict_Proc:
        if os.path.exists('./Getter/down' + md5_host_url + '.log'):  # 有下载记录，则逐行读取记录
            with open('./Getter/down' + md5_host_url + '.log', 'r', encoding='UTF-8') as file:
                downlog_list = file.read().split('\n')
            down_log = open('./Getter/down' + md5_host_url + '.log', 'w', encoding="UTF-8")
            if md5_config in downlog_list:
                for item in downlog_list:
                    if '|' in item:
                        inputed_dict[item.split('|')[0]] = item.split('|')[1]
                    elif item == '':
                        pass
                    down_log.write(item + '\n')
            else:
                down_log.write(
                    '## Gfriends Inputer 导入记录 ##\n## 请注意：删除本文件会导致服务器 ' + host_url + ' 的增量更新功能重置\n' + md5_config + '\n')
            down_log.close()

        for index, actor_name in enumerate(list(link_dict)):  # 有删除字典的操作，不能直接遍历字典
            try:
                # if WINOS and not quiet_flag and index % 5 == 0:
                #    rewriteable_word('>> 引擎初始化... ' + str(index) + '/' + str(len(list(link_dict))))
                proc_md5 = md5((actor_name + '+0').encode('UTF-8')).hexdigest()[13:-13]
                if not proc_flag or (proc_flag and not proc_md5 in proc_list):
                    check_avatar(link_dict[actor_name], actor_name, proc_md5)  # 记录检查完成的操作放到子线程中，以防没下完中断的断点没记录到
                else:
                    proc_log.write(proc_md5 + '\n')
            except KeyboardInterrupt:
                sys.exit()
            except:
                logger.warning('跳过检查：' + str(actor_name) + format_exc())
                print('× 跳过检查：' + str(actor_name) + '\n')
                continue
    if proc_flag:
        print('√ 引擎初始化成功，尝试从上次中断位置继续')
        logger.info('引擎初始化成功，断点续传模式')
    else:
        print('√ 引擎初始化成功                      ')
        logger.info('引擎初始化成功')

    if not link_dict:
        print('\n√ 没有需要下载的头像')
        logger.info('没有需要下载的头像')
    else:
        print('\n>> 下载头像...')
        logger.info('开始下载头像')
        with alive_bar(len(link_dict), enrich_print=False, dual_line=True) as bar:
            for actor_name, link in link_dict.items():
                try:
                    if Conflict_Proc == 1 and not quiet_flag:
                        bar.text('正在下载：' + re.sub(r'（.*）', '', actor_name) + ' [' + str(
                            len(link)) + '枚]') if '（' in actor_name else bar.text(
                            '正在下载：' + actor_name + ' [' + str(len(link)) + '枚]')
                    else:
                        bar.text('正在下载：' + re.sub(r'（.*）', '', actor_name)) if '（' in actor_name else bar.text(
                            '正在下载：' + actor_name)
                    bar()
                    proc_md5 = md5((actor_name + '+1').encode('UTF-8')).hexdigest()[13:-13]
                    if not proc_flag or (proc_flag and not proc_md5 in proc_list):
                        download_avatar(link, actor_name, proc_md5)  # 记录下载完成的操作放到子线程中，以防没下完中断的断点没记录到
                    else:
                        proc_log.write(proc_md5 + '\n')
                    while True:
                        if threading.active_count() > max_download_connect + 1:
                            time.sleep(0.01)
                        else:
                            break
                except KeyboardInterrupt:
                    sys.exit()
                except:
                    with bar.pause():
                        logger.warning('网络连接异常，下载失败：' + str(actor_name) + format_exc())
                        print('× 网络连接异常且重试 ' + str(max_retries) + ' 次失败')
                        print('× 请尝试开启全局代理或配置局部代理；若已开启代理，请检查其可用性')
                        print('× 按任意键继续运行则跳过下载这些头像：' + str(actor_name) + '\n')
                        os.system('pause>nul') if WINOS else input()
                    continue
        rewriteable_word('>> 即将完成')
        for thr_status in threading.enumerate():  # 等待子线程运行结束
            try:
                thr_status.join()
            except RuntimeError:
                continue
        print('√ 下载完成  ')
        logger.info('头像下载完成')

    if Conflict_Proc == 1 and not quiet_flag:
        logger.info('暂停运行，请求用户手动挑选头像')
        print('\n您已在配置文件中开启多头像的”手动挑选“')
        print('请检查下载目录，删除不喜欢的头像')
        print('\n1. 每位女友最好只保留一张头像，否则程序会自动选一张较好的')
        print('2. 如果某位女友的头像全部被删除，则代表该不导入该女友的头像（不影响本地导入功能）\n')
        rewriteable_word('完成挑选后，按任意键继续...')
        os.system('pause>nul') if WINOS else input('Press Enter to continue...')
        logger.info('程序继续运行')
        # 构建路径映射
        files = os.listdir(download_path)
        files.sort()
        temp_list = []
        for filename in reversed(files):
            actorname = filename.replace('.jpg', '')
            actorname = re.sub(r'-\d+', '', actorname)
            if '.jpg' in filename and actorname in actor_dict and actorname not in temp_list:
                pic_path_dict[filename] = os.path.join(download_path, filename)
                temp_list.append(actorname)
            else:
                # 删除多余的头像
                os.remove(os.path.join(download_path, filename))
        del temp_list
    else:
        # 构建路径映射
        for filename in os.listdir(download_path):
            actorname = filename.replace('.jpg', '')
            if '.jpg' in filename and actorname in actor_dict:
                if overwrite == 2:
                    if actorname in link_dict:  # link_dict 已经初始化筛选，key 为需要导入的演员名
                        pic_path_dict[filename] = download_path + filename
                else:
                    pic_path_dict[filename] = download_path + filename
    logger.info('下载头像目录构建完成')
    for root, dirs, files in os.walk(local_path):
        for filename in files:
            actorname = filename.replace('.jpg', '')
            file_path = os.path.join(root, filename)
            if '.jpg' in filename and actorname in actor_dict:
                if overwrite == 2 and actorname in exist_list:  # 覆盖导入且现在头像不存在
                    actor_md5 = md5(actorname.encode('UTF-8')).hexdigest()[12:-12]
                    file_size = str(os.path.getsize(file_path))
                    if actor_md5 not in inputed_dict or inputed_dict[actor_md5] != file_size:
                        pic_path_dict[filename] = file_path
                    inputed_dict[actor_md5] = file_size
                else:
                    pic_path_dict[filename] = file_path
    logger.info('本地头像目录构建完成')

    if pic_path_dict:
        if fixsize:
            print('\n>> 尺寸优化...')
            logger.info('开始优化头像尺寸')
            with alive_bar(len(pic_path_dict), enrich_print=False, dual_line=True) as bar:
                for filename, pic_path in pic_path_dict.items():
                    bar.text(
                        '正在优化：' + re.sub(r'（.*）', '', filename).replace('.jpg',
                                                                            '')) if '（' in filename else bar.text(
                        '正在优化：' +
                        filename.replace('.jpg', ''))
                    bar()
                    proc_md5 = md5((filename + '+2').encode('UTF-8')).hexdigest()[13:-13]
                    if not proc_flag or (proc_flag and not proc_md5 in proc_list):
                        result = fix_size(fixsize, pic_path)
                        if not result: pic_path_dict.pop(filename)
                    proc_log.write(proc_md5 + '\n')
            print('√ 优化完成  ')
            logger.info('尺寸优化完成')
        else:
            logger.info('未开启头像尺寸优化')

        print('\n>> 导入头像...')
        logger.info('导入头像')
        with alive_bar(len(pic_path_dict), enrich_print=False, dual_line=True) as bar:
            for filename, pic_path in pic_path_dict.items():
                actorname = filename.replace('.jpg', '')
                actorname = re.sub(r'1-\d+', '', actorname)
                bar.text(
                    '正在导入：' + re.sub(r'（.*）', '', filename).replace('.jpg', '')) if '（' in filename else bar.text(
                    '正在导入：' + actorname)
                bar()
                proc_md5 = md5((filename + '+3').encode('UTF-8')).hexdigest()[13:-13]
                if not proc_flag or (proc_flag and not proc_md5 in proc_list):
                    with open(pic_path, 'rb') as pic_bit:
                        b6_pic = b64encode(pic_bit.read())
                    url_post_img = host_url + 'Items/' + actor_dict[actorname] + '/Images/Primary'
                    input_avatar(url_post_img, b6_pic)
                # 个人信息刮削与头像是否已导入无关：续传时头像会跳过，但信息仍应补刮。
                # intro*.log 才是"已刮削"的唯一依据，否则上一次中断时已上传头像的演员永远补不上。
                if Get_Intro and (Intro_Mode == 2 or (
                        actorname not in introed_set
                        and (Intro_Mode == 1 or actorname not in intro_missed))):
                    bar.text(
                        '搜索信息：' + re.sub(r'（.*）', '', filename).replace('.jpg',
                                                                            '')) if '（' in filename else bar.text(
                        '搜索信息：' + actorname)
                    intro_result = intro_search_all(actor_dict[actorname], actorname)
                    if intro_result:
                        introed_set.add(actorname)
                        intro_log.write(actorname + '\n')
                    elif intro_result is INTRO_MISS:
                        intro_missed.add(actorname)
                        intro_log.write(INTRO_MISS_PREFIX + actorname + '\n')
                proc_log.write(proc_md5 + '\n')
                while True:
                    if threading.active_count() > max_upload_connect + 1:
                        time.sleep(0.01)
                    else:
                        break
                num_suc += 1
        rewriteable_word('>> 即将完成')
        for thr_status in threading.enumerate():  # 等待子线程运行结束
            try:
                thr_status.join()
            except RuntimeError:
                continue
        print('√ 导入完成  ')
        print(
            '\nEmby / Jellyfin 演职人员共 ' + str(len(list_persons)) + ' 人，其中 ' + str(num_exist) + ' 人之前已有头像')
        print('本次导入/更新头像 ' + str(num_suc) + ' 枚，还有 ' + str(num_fail) + ' 人没有头像\n')
        logger.info(
            '导入头像完成，成功/失败/存在/总数：' + str(num_suc) + '/' + str(num_fail) + '/' + str(num_exist) + '/' + str(
                len(list_persons)))
        if not overwrite:
            print('-- 未开启覆盖已有头像，所以跳过了一些演员，详见 Getter 目录下的记录清单')
        if fs_blocked:
            print('-- 信息刮削因连续失败已在本轮停用，本次未刮削的演员下次运行会重新尝试')
    # 补充刮削：本次没有任何头像要导入时（overwrite = 0 且都已有头像、或 overwrite = 2 增量模式、
    # 或导入后下载目录被清空），上方导入循环不会执行，已导入头像但没记录信息的演员就永远补不上。
    # 这里以"服务器上已有头像的演员"为集合单独补一轮，只处理尚未记录在 intro*.log 的。
    # 仅在 pic_path_dict 为空时触发，正常导入流程保持原有行为不受影响。
    if Get_Intro and intro_log and not fs_blocked and not pic_path_dict:
        # 演员名 → Id：actor_dict 只收录"本次需要处理"的演员（overwrite = 0 时为空），补刮不能依赖它
        intro_id_map = {}
        for dic_each_actor in list_persons:
            intro_id_map.setdefault(dic_each_actor['Name'], dic_each_actor['Id'])
        intro_id_map.update(actor_dict)
        if Intro_Mode == 2:
            pending = [name for name in exist_list if name in intro_id_map]
        elif Intro_Mode == 1:
            pending = [name for name in exist_list
                       if name not in introed_set and name in intro_id_map]
        else:
            pending = [name for name in exist_list
                       if name not in introed_set and name not in intro_missed and name in intro_id_map]
        if pending:
            print('\n>> 补充个人信息...')
            logger.info('补刮个人信息，待处理演员：' + str(len(pending)))
            with alive_bar(len(pending), enrich_print=False, dual_line=True) as bar:
                for actorname in pending:
                    bar.text('搜索信息：' + actorname)
                    bar()
                    intro_result = intro_search_all(intro_id_map[actorname], actorname)
                    if intro_result:
                        introed_set.add(actorname)
                        intro_log.write(actorname + '\n')
                    elif intro_result is INTRO_MISS:
                        intro_missed.add(actorname)
                        intro_log.write(INTRO_MISS_PREFIX + actorname + '\n')
                    if fs_blocked:
                        print('\n!! 信息刮削已熔断，停止本轮补刮')
                        break
            print('√ 补充个人信息完成  ')
    if Get_Intro and intro_missed:
        print('-- 有 ' + str(len(intro_missed)) + ' 位演员在信息源中查不到，已记录在 Getter/intro*.log，'
              '下次运行不再重复查询（想重试请删除这些行）')
    proc_log.close()
    if intro_log: intro_log.close()
    fs_destroy_session()
    # 断点文件可能已被手工删除，或另一个实例收尾时删掉；这是清理动作，
    # 不该让程序在跑完全部工作之后崩在最后一步
    try:
        if os.path.exists('./Getter/proc.tmp'):
            os.remove('./Getter/proc.tmp')
        else:
            logger.warning('断点记录 proc.tmp 已不存在，跳过清理')
    except OSError:
        logger.warning('断点记录清理失败：' + format_exc())
    if overwrite == 2 and not Conflict_Proc:
        down_log = open('./Getter/down' + md5_host_url + '.log', 'w', encoding="UTF-8")
        down_log.write(
            '## Gfriends Inputer 导入记录 ##\n## 请注意：删除本文件会导致服务器 ' + host_url + ' 的增量更新功能重置\n' + md5_config + '\n')
        for key, value in inputed_dict.items():
            down_log.write(key + '|' + value + '\n')
        down_log.close()
    else:
        print('\n√ 没有需要导入的头像')
        logger.info('没有需要导入的头像')
except KeyboardInterrupt:
    logger.info('用户强制停止')
    print('× 用户强制停止')
except SystemExit:
    logger.error('已知错误')
    print('× 已知错误，请查阅 Getter 目录的 logger.log 日志文件。')
except:
    logger.error('未知错误：' + format_exc())
    print('× 未知错误，请查阅 Getter 目录的 logger.log 日志文件。')
if WINOS and not quiet_flag:
    print('按任意键退出程序...')
    os.system('pause>nul')
logger.info('退出程序')
