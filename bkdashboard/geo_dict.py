"""地名中文字库。

ip2region 返回的是英文国家名和少量拼音市名。这里把它们翻成中文，页面只显示中文，
匹配仍然用库里的原值。

两个来源，后面的覆盖前面的：

    bkdashboard/geo_dict.py   本文件，随面板分发
    data/geo-dict.json    你自己的字库，升级面板不会被覆盖

data/geo-dict.json 的格式与下面三个表一致，可以只写要改的条目：

    {
      "countries":  {"United States": {"zh": "美国", "py": "meiguo"}},
      "provinces":  {"内蒙古": {"zh": "内蒙古自治区", "py": "neimenggu"}},
      "cities":     {"Guang'an": {"zh": "广安市"}}
    }

新增条目会在目录里立即生效；改名不需要动 IP 库。
"""

import json
import os

# ---------------- countries / regions ----------------
COUNTRIES = {
    # 亚洲
    "Afghanistan": "阿富汗", "Armenia": "亚美尼亚", "Azerbaijan": "阿塞拜疆",
    "Bahrain": "巴林", "Bangladesh": "孟加拉国", "Bhutan": "不丹",
    "Brunei Darussalam": "文莱", "Cambodia": "柬埔寨", "Cyprus": "塞浦路斯",
    "Georgia": "格鲁吉亚", "India": "印度", "Indonesia": "印度尼西亚", "Iran": "伊朗",
    "Iraq": "伊拉克", "Israel": "以色列", "Japan": "日本", "Jordan": "约旦",
    "Kazakhstan": "哈萨克斯坦", "Kuwait": "科威特", "Kyrgyzstan": "吉尔吉斯斯坦",
    "Laos": "老挝", "Lebanon": "黎巴嫩", "Malaysia": "马来西亚", "Maldives": "马尔代夫",
    "Mongolia": "蒙古", "Myanmar": "缅甸", "Nepal": "尼泊尔", "North Korea": "朝鲜",
    "Oman": "阿曼", "Pakistan": "巴基斯坦", "Palestine": "巴勒斯坦",
    "Philippines": "菲律宾", "Qatar": "卡塔尔", "Saudi Arabia": "沙特阿拉伯",
    "Singapore": "新加坡", "South Korea": "韩国", "Sri Lanka": "斯里兰卡",
    "Syria": "叙利亚", "Tajikistan": "塔吉克斯坦", "Thailand": "泰国",
    "Timor-Leste": "东帝汶", "Türkiye": "土耳其", "Turkmenistan": "土库曼斯坦",
    "United Arab Emirates": "阿拉伯联合酋长国", "Uzbekistan": "乌兹别克斯坦",
    "Viet Nam": "越南", "Yemen": "也门", "印度": "印度",
    # 欧洲
    "Albania": "阿尔巴尼亚", "Andorra": "安道尔", "Austria": "奥地利",
    "Belarus": "白俄罗斯", "Belgium": "比利时",
    "Bosnia and Herzegovina": "波斯尼亚和黑塞哥维那", "Bulgaria": "保加利亚",
    "Croatia": "克罗地亚", "Czechia": "捷克", "Denmark": "丹麦", "Estonia": "爱沙尼亚",
    "Faroe Islands": "法罗群岛", "Finland": "芬兰", "France": "法国", "Germany": "德国",
    "Gibraltar": "直布罗陀", "Greece": "希腊", "Guernsey": "根西岛",
    "Holy See": "梵蒂冈", "Hungary": "匈牙利", "Iceland": "冰岛", "Ireland": "爱尔兰",
    "Isle of Man": "马恩岛", "Italy": "意大利", "Jersey": "泽西岛", "Kosovo": "科索沃",
    "Latvia": "拉脱维亚", "Liechtenstein": "列支敦士登", "Lithuania": "立陶宛",
    "Luxembourg": "卢森堡", "Malta": "马耳他", "Moldova": "摩尔多瓦", "Monaco": "摩纳哥",
    "Montenegro": "黑山", "Netherlands": "荷兰", "North Macedonia": "北马其顿",
    "Norway": "挪威", "Poland": "波兰", "Portugal": "葡萄牙", "Romania": "罗马尼亚",
    "Russia": "俄罗斯", "San Marino": "圣马力诺", "Serbia": "塞尔维亚",
    "Slovakia": "斯洛伐克", "Slovenia": "斯洛文尼亚", "Spain": "西班牙",
    "Svalbard and Jan Mayen": "斯瓦尔巴和扬马延", "Sweden": "瑞典",
    "Switzerland": "瑞士", "Ukraine": "乌克兰", "United Kingdom": "英国",
    "Åland": "奥兰群岛",
    # 非洲
    "Algeria": "阿尔及利亚", "Angola": "安哥拉", "Benin": "贝宁", "Botswana": "博茨瓦纳",
    "Burkina Faso": "布基纳法索", "Burundi": "布隆迪", "Cabo Verde": "佛得角",
    "Cameroon": "喀麦隆", "Central African Republic": "中非", "Chad": "乍得",
    "Comoros": "科摩罗", "Congo": "刚果（布）", "Côte d'Ivoire": "科特迪瓦",
    "DR Congo": "刚果（金）", "Djibouti": "吉布提", "Egypt": "埃及",
    "Equatorial Guinea": "赤道几内亚", "Eritrea": "厄立特里亚", "Eswatini": "斯威士兰",
    "Ethiopia": "埃塞俄比亚", "Gabon": "加蓬", "Gambia": "冈比亚", "Ghana": "加纳",
    "Guinea": "几内亚", "Guinea-Bissau": "几内亚比绍", "Kenya": "肯尼亚",
    "Lesotho": "莱索托", "Liberia": "利比里亚", "Libya": "利比亚",
    "Madagascar": "马达加斯加", "Malawi": "马拉维", "Mali": "马里",
    "Mauritania": "毛里塔尼亚", "Mauritius": "毛里求斯", "Mayotte": "马约特",
    "Morocco": "摩洛哥", "Mozambique": "莫桑比克", "Namibia": "纳米比亚",
    "Niger": "尼日尔", "Nigeria": "尼日利亚", "Réunion": "留尼汪", "Rwanda": "卢旺达",
    "Sao Tome and Principe": "圣多美和普林西比", "Senegal": "塞内加尔",
    "Seychelles": "塞舌尔", "Sierra Leone": "塞拉利昂", "Somalia": "索马里",
    "South Africa": "南非", "South Sudan": "南苏丹", "Sudan": "苏丹",
    "Tanzania": "坦桑尼亚", "Togo": "多哥", "Tunisia": "突尼斯", "Uganda": "乌干达",
    "Zambia": "赞比亚", "Zimbabwe": "津巴布韦",
    # 北美洲
    "Anguilla": "安圭拉", "Antigua and Barbuda": "安提瓜和巴布达", "Aruba": "阿鲁巴",
    "Bahamas": "巴哈马", "Barbados": "巴巴多斯", "Belize": "伯利兹", "Bermuda": "百慕大",
    "British Virgin Islands": "英属维尔京群岛", "Canada": "加拿大",
    "Caribbean Netherlands": "荷兰加勒比区", "Cayman Islands": "开曼群岛",
    "Costa Rica": "哥斯达黎加", "Cuba": "古巴", "Curaçao": "库拉索",
    "Dominica": "多米尼克", "Dominican Republic": "多米尼加", "El Salvador": "萨尔瓦多",
    "Greenland": "格陵兰", "Grenada": "格林纳达", "Guadeloupe": "瓜德罗普",
    "Guatemala": "危地马拉", "Haiti": "海地", "Honduras": "洪都拉斯",
    "Jamaica": "牙买加", "Martinique": "马提尼克", "Mexico": "墨西哥",
    "Montserrat": "蒙特塞拉特", "Nicaragua": "尼加拉瓜", "Panama": "巴拿马",
    "Puerto Rico": "波多黎各", "Saint Barthélemy": "圣巴泰勒米",
    "Saint Kitts and Nevis": "圣基茨和尼维斯", "Saint Lucia": "圣卢西亚",
    "Saint Martin": "圣马丁", "Saint Pierre and Miquelon": "圣皮埃尔和密克隆",
    "Saint Vincent and the Grenadines": "圣文森特和格林纳丁斯",
    "Sint Maarten": "荷属圣马丁", "Trinidad and Tobago": "特立尼达和多巴哥",
    "Turks and Caicos Islands": "特克斯和凯科斯群岛", "United States": "美国",
    "United States Virgin Islands": "美属维尔京群岛", "美国": "美国",
    # 南美洲
    "Argentina": "阿根廷", "Bolivia": "玻利维亚", "Brazil": "巴西", "Chile": "智利",
    "Colombia": "哥伦比亚", "Ecuador": "厄瓜多尔", "Falkland Islands": "马尔维纳斯群岛",
    "French Guiana": "法属圭亚那", "Guyana": "圭亚那", "Paraguay": "巴拉圭",
    "Peru": "秘鲁", "Suriname": "苏里南", "Uruguay": "乌拉圭", "Venezuela": "委内瑞拉",
    # 大洋洲
    "American Samoa": "美属萨摩亚", "Australia": "澳大利亚", "Cook Islands": "库克群岛",
    "Fiji": "斐济", "French Polynesia": "法属波利尼西亚", "Guam": "关岛",
    "Kiribati": "基里巴斯", "Marshall Islands": "马绍尔群岛",
    "Micronesia": "密克罗尼西亚", "Nauru": "瑙鲁", "New Caledonia": "新喀里多尼亚",
    "New Zealand": "新西兰", "Niue": "纽埃", "Norfolk Island": "诺福克岛",
    "Northern Mariana Islands": "北马里亚纳群岛", "Palau": "帕劳",
    "Papua New Guinea": "巴布亚新几内亚", "Pitcairn": "皮特凯恩", "Samoa": "萨摩亚",
    "Solomon Islands": "所罗门群岛", "Tokelau": "托克劳", "Tonga": "汤加",
    "Tuvalu": "图瓦卢", "Vanuatu": "瓦努阿图", "Wallis and Futuna": "瓦利斯和富图纳",
    # 南极洲
    "Antarctica": "南极洲",
}

# ---------------- mainland provinces ----------------
# py is the full pinyin used for sorting; the four municipalities sort first.
PROVINCES = {
    "北京市": {"zh": "北京市", "py": "beijing", "municipal": True},
    "天津市": {"zh": "天津市", "py": "tianjin", "municipal": True},
    "上海市": {"zh": "上海市", "py": "shanghai", "municipal": True},
    "重庆市": {"zh": "重庆市", "py": "chongqing", "municipal": True},
    "河北省": {"zh": "河北省", "py": "hebei"},
    "山西省": {"zh": "山西省", "py": "shanxi"},
    "辽宁省": {"zh": "辽宁省", "py": "liaoning"},
    "吉林省": {"zh": "吉林省", "py": "jilin"},
    "黑龙江省": {"zh": "黑龙江省", "py": "heilongjiang"},
    "江苏省": {"zh": "江苏省", "py": "jiangsu"},
    "浙江省": {"zh": "浙江省", "py": "zhejiang"},
    "安徽省": {"zh": "安徽省", "py": "anhui"},
    "福建省": {"zh": "福建省", "py": "fujian"},
    "江西省": {"zh": "江西省", "py": "jiangxi"},
    "山东省": {"zh": "山东省", "py": "shandong"},
    "河南省": {"zh": "河南省", "py": "henan"},
    "湖北省": {"zh": "湖北省", "py": "hubei"},
    "湖南省": {"zh": "湖南省", "py": "hunan"},
    "广东省": {"zh": "广东省", "py": "guangdong"},
    "海南省": {"zh": "海南省", "py": "hainan"},
    "四川省": {"zh": "四川省", "py": "sichuan"},
    "贵州省": {"zh": "贵州省", "py": "guizhou"},
    "云南省": {"zh": "云南省", "py": "yunnan"},
    "陕西省": {"zh": "陕西省", "py": "shaanxi"},
    "甘肃省": {"zh": "甘肃省", "py": "gansu"},
    "青海省": {"zh": "青海省", "py": "qinghai"},
    "内蒙古": {"zh": "内蒙古自治区", "py": "neimenggu"},
    "广西": {"zh": "广西壮族自治区", "py": "guangxi"},
    "西藏": {"zh": "西藏自治区", "py": "xizang"},
    "宁夏": {"zh": "宁夏回族自治区", "py": "ningxia"},
    "新疆": {"zh": "新疆维吾尔自治区", "py": "xinjiang"},
}

# ---------------- cities the database spells in pinyin ----------------
CITIES = {
    "Guang'an": "广安市",
    "Changzhi": "长治市",
    "Shuozhou": "朔州市",
    "Xinyu": "新余市",
    "Shahejie": "沙河街",
    "Taichung County": "台中县",
}

# Hong Kong / Macao / Taiwan stay out of the mainland tab and are listed in Asia.
SPECIAL = {
    "香港特别行政区": {"zh": "中国香港", "value": "中国|香港特别行政区"},
    "澳门特别行政区": {"zh": "中国澳门", "value": "中国|澳门特别行政区"},
    "台湾省": {"zh": "中国台湾", "value": "中国|台湾省"},
}


def user_dict_path():
    from . import conf
    return os.path.join(conf.DATA_DIR, "geo-dict.json")


def _merge(base, over):
    if not isinstance(over, dict):
        return base
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            merged = dict(out[k])
            merged.update(v)
            out[k] = merged
        else:
            out[k] = v
    return out


def load():
    """(countries, provinces, cities) with data/geo-dict.json applied on top."""
    countries = {k: {"zh": v} for k, v in COUNTRIES.items()}
    provinces = {k: dict(v) for k, v in PROVINCES.items()}
    cities = {k: {"zh": v} for k, v in CITIES.items()}
    try:
        with open(user_dict_path(), "r", encoding="utf-8") as f:
            over = json.load(f)
    except (OSError, ValueError):
        over = {}
    if isinstance(over, dict):
        countries = _merge(countries, over.get("countries"))
        provinces = _merge(provinces, over.get("provinces"))
        cities = _merge(cities, over.get("cities"))
    return countries, provinces, cities


def zh_of(table, key, default=""):
    item = table.get(key)
    if isinstance(item, dict):
        return item.get("zh") or default or key
    if isinstance(item, str):
        return item
    return default or key


def py_of(table, key):
    item = table.get(key)
    if isinstance(item, dict):
        return (item.get("py") or "").lower()
    return ""
