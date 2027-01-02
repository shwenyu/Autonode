#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""
Clash Verge 多代理组自动选优（带本地网页控制台）

支持同时管理多个代理组，每组独立配置间隔、地区偏好、防抖参数。
对 ChatGPT 这类"高风控"分组，可开启「验证」步骤：
先用中性地址筛出前 N 名，再各发一次目标地址探测，避免批量请求被打限速。

启动:
  ./clash_auto_node.py --serve      # 常驻 + 网页控制台（LaunchAgent 用）
  ./clash_auto_node.py --once [id]  # 只跑一次
  ./clash_auto_node.py --dry-run    # 只测速不切换

控制台: http://127.0.0.1:8765
配置:   ~/.config/autonode/config.json
日志:   ~/.config/autonode/pick.log
"""

import concurrent.futures
import glob
import html
import http.client
import json
import os
import platform
import plistlib
import re
import shutil
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = "3.0.20"

BASE_DIR = os.path.expanduser("~/.config/autonode")
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
LOG_FILE = os.path.join(BASE_DIR, "pick.log")
LOG_MAX_BYTES = 512 * 1024

REGION_CHOICES = [
    "日本", "新加坡", "美国", "香港", "台湾", "韩国",
    "德国", "英国", "荷兰", "法国", "加拿大", "澳大利亚",
    "马来西亚", "泰国", "越南", "菲律宾", "印度尼西亚",
    "土耳其", "迪拜", "瑞士", "西班牙", "意大利", "瑞典",
    "波兰", "巴西", "阿根廷", "南非", "新西兰", "爱尔兰",
    "奥地利", "比利时", "丹麦", "挪威", "芬兰", "俄罗斯", "印度",
]

REGION_UNKNOWN = "未知"

REGION_ALIASES = {
    "日本": ["日本", "japan", "jp", "jpn", "tokyo", "osaka", "nrt", "hnd", "kix", "东京", "大阪"],
    "新加坡": ["新加坡", "singapore", "sg", "sgp", "狮城"],
    "美国": ["美国", "united states", "usa", "us", "america", "lax", "sjc", "seattle", "dallas",
             "ashburn", "silicon", "洛杉矶", "西雅图", "硅谷", "纽约"],
    "香港": ["香港", "hong kong", "hongkong", "hk", "hkg"],
    "台湾": ["台湾", "台灣", "taiwan", "tw", "twn", "taipei", "台北"],
    "韩国": ["韩国", "韓國", "korea", "kr", "kor", "seoul", "首尔", "仁川"],
    "德国": ["德国", "germany", "de", "deu", "frankfurt", "fra", "berlin", "法兰克福"],
    "英国": ["英国", "united kingdom", "uk", "gbr", "london", "lon", "lhr", "伦敦"],
    "荷兰": ["荷兰", "netherlands", "nl", "nld", "amsterdam", "ams", "阿姆斯特丹"],
    "法国": ["法国", "france", "fr", "paris", "cdg", "巴黎"],
    "加拿大": ["加拿大", "canada", "ca", "can", "toronto", "vancouver", "多伦多"],
    "澳大利亚": ["澳大利亚", "澳洲", "australia", "au", "aus", "sydney", "syd", "悉尼"],
    "马来西亚": ["马来西亚", "malaysia", "my", "mys", "kuala lumpur", "吉隆坡"],
    "泰国": ["泰国", "thailand", "th", "tha", "bangkok", "曼谷"],
    "越南": ["越南", "vietnam", "vn", "vnm", "hanoi", "河内"],
    "菲律宾": ["菲律宾", "philippines", "ph", "phl", "manila", "马尼拉"],
    "印度尼西亚": ["印度尼西亚", "印尼", "indonesia", "id", "idn", "jakarta", "雅加达"],
    "土耳其": ["土耳其", "turkey", "tr", "tur", "istanbul", "伊斯坦布尔"],
    "迪拜": ["迪拜", "dubai", "ae", "are", "阿联酋"],
    "瑞士": ["瑞士", "switzerland", "ch", "che", "zurich", "苏黎世"],
    "西班牙": ["西班牙", "spain", "es", "esp", "madrid", "马德里"],
    "意大利": ["意大利", "italy", "it", "ita", "milan", "米兰"],
    "瑞典": ["瑞典", "sweden", "se", "swe", "stockholm", "斯德哥尔摩"],
    "波兰": ["波兰", "poland", "pl", "pol", "warsaw", "华沙"],
    "巴西": ["巴西", "brazil", "br", "bra", "sao paulo", "圣保罗"],
    "阿根廷": ["阿根廷", "argentina", "ar", "arg", "buenos aires"],
    "南非": ["南非", "south africa", "za", "zaf", "johannesburg"],
    "新西兰": ["新西兰", "new zealand", "nz", "nzl", "auckland", "奥克兰"],
    "爱尔兰": ["爱尔兰", "ireland", "ie", "irl", "dublin", "都柏林"],
    "奥地利": ["奥地利", "austria", "at", "aut", "vienna", "维也纳"],
    "比利时": ["比利时", "belgium", "be", "bel", "brussels", "布鲁塞尔"],
    "丹麦": ["丹麦", "denmark", "dk", "dnk", "copenhagen", "哥本哈根"],
    "挪威": ["挪威", "norway", "no", "nor", "oslo", "奥斯陆"],
    "芬兰": ["芬兰", "finland", "fi", "fin", "helsinki", "赫尔辛基"],
    "俄罗斯": ["俄罗斯", "russia", "ru", "rus", "moscow", "莫斯科"],
    "印度": ["印度", "india", "in", "ind", "mumbai", "孟买"],
}

REGION_EXTRA = {
    "中国": ["中国", "china", "cn", "chn", "回国", "上海", "北京", "广州", "深圳"],
    "乌克兰": ["乌克兰", "ukraine", "ua", "ukr", "kyiv", "kiev"],
    "以色列": ["以色列", "israel", "il", "isr", "tel aviv"],
    "保加利亚": ["保加利亚", "bulgaria", "bg", "bgr", "sofia"],
    "克罗地亚": ["克罗地亚", "croatia", "hr", "hrv", "zagreb"],
    "哈萨克斯坦": ["哈萨克斯坦", "kazakhstan", "kz", "kaz", "almaty"],
    "哥斯达黎加": ["哥斯达黎加", "costa rica", "cr", "cri"],
    "埃及": ["埃及", "egypt", "eg", "egy", "cairo"],
    "塞尔维亚": ["塞尔维亚", "serbia", "rs", "srb", "belgrade"],
    "墨西哥": ["墨西哥", "mexico", "mx", "mex"],
    "尼日利亚": ["尼日利亚", "nigeria", "ng", "nga", "lagos"],
    "巴基斯坦": ["巴基斯坦", "pakistan", "pk", "pak", "karachi"],
    "希腊": ["希腊", "greece", "gr", "grc", "athens"],
    "智利": ["智利", "chile", "cl", "chl", "santiago"],
    "柬埔寨": ["柬埔寨", "cambodia", "kh", "khm", "phnom penh"],
    "秘鲁": ["秘鲁", "peru", "pe", "per", "lima"],
    "立陶宛": ["立陶宛", "lithuania", "lt", "ltu", "vilnius"],
    "老挝": ["老挝", "laos", "la", "lao", "vientiane"],
    "阿尔巴尼亚": ["阿尔巴尼亚", "albania", "al", "alb", "tirana"],
    "马里": ["马里", "mali", "ml", "mli", "bamako"],
    "匈牙利": ["匈牙利", "hungary", "hu", "hun", "budapest"],
    "捷克": ["捷克", "czech", "cz", "cze", "prague"],
    "罗马尼亚": ["罗马尼亚", "romania", "ro", "rou", "bucharest"],
    "斯洛伐克": ["斯洛伐克", "slovakia", "sk", "svk", "bratislava"],
    "斯洛文尼亚": ["斯洛文尼亚", "slovenia", "si", "svn", "ljubljana"],
    "爱沙尼亚": ["爱沙尼亚", "estonia", "ee", "est", "tallinn"],
    "拉脱维亚": ["拉脱维亚", "latvia", "lv", "lva", "riga"],
    "卢森堡": ["卢森堡", "luxembourg", "lu", "lux"],
    "葡萄牙": ["葡萄牙", "portugal", "pt", "prt", "lisbon"],
    "哥伦比亚": ["哥伦比亚", "colombia", "co", "col", "bogota"],
    "沙特阿拉伯": ["沙特", "沙特阿拉伯", "saudi", "sa", "sau", "riyadh"],
    "卡塔尔": ["卡塔尔", "qatar", "qa", "qat", "doha"],
    "孟加拉": ["孟加拉", "bangladesh", "bd", "bgd", "dhaka"],
    "斯里兰卡": ["斯里兰卡", "sri lanka", "lk", "lka", "colombo"],
    "尼泊尔": ["尼泊尔", "nepal", "np", "npl", "kathmandu"],
    "缅甸": ["缅甸", "myanmar", "mm", "mmr", "yangon"],
    "澳门": ["澳门", "澳門", "macau", "macao", "mo"],
    "关岛": ["关岛", "guam", "gu"],
    "阿曼": ["阿曼", "oman", "om", "omn", "muscat"],
    "科威特": ["科威特", "kuwait", "kw", "kwt"],
    "约旦": ["约旦", "jordan", "jo", "jor", "amman"],
    "黎巴嫩": ["黎巴嫩", "lebanon", "lb", "lbn", "beirut"],
    "摩洛哥": ["摩洛哥", "morocco", "ma", "mar", "casablanca"],
    "突尼斯": ["突尼斯", "tunisia", "tn", "tun", "tunis"],
    "肯尼亚": ["肯尼亚", "kenya", "ke", "ken", "nairobi"],
    "加纳": ["加纳", "ghana", "gh", "gha", "accra"],
    "塞舌尔": ["塞舌尔", "seychelles", "sc", "syc"],
    "毛里求斯": ["毛里求斯", "mauritius", "mu", "mus"],
    "巴拿马": ["巴拿马", "panama", "pa", "pan"],
    "乌拉圭": ["乌拉圭", "uruguay", "uy", "ury", "montevideo"],
    "巴拉圭": ["巴拉圭", "paraguay", "py", "pry", "asuncion"],
    "玻利维亚": ["玻利维亚", "bolivia", "bo", "bol", "lapaz"],
    "委内瑞拉": ["委内瑞拉", "venezuela", "ve", "ven", "caracas"],
    "厄瓜多尔": ["厄瓜多尔", "ecuador", "ec", "ecu", "quito"],
}
REGION_ALIASES.update(REGION_EXTRA)
for _r in REGION_EXTRA:
    if _r not in REGION_CHOICES:
        REGION_CHOICES.append(_r)

_REGION_STATE = {"overrides": {}, "servers": {}}


def _match_aliases(text):
    low = (text or "").lower()
    if not low:
        return None
    for region, aliases in REGION_ALIASES.items():
        for alias in aliases:
            if alias.isascii() and len(alias) <= 3:
                if re.search(r"(?<![a-z])%s(?![a-z])" % re.escape(alias), low):
                    return region
            elif alias in low:
                return region
    return None


def detect_region(name):
    """识别链：人工覆盖 > 节点名 > 服务器主机名 > 未知。"""
    overrides = _REGION_STATE.get("overrides") or {}
    if name in overrides:
        return overrides[name]
    hit = _match_aliases(name)
    if hit:
        return hit
    server = (_REGION_STATE.get("servers") or {}).get(name)
    if server:
        return _match_aliases(server)
    return None


def load_profile_servers(clash_dir):
    """从当前订阅里解析 节点名 -> 服务器地址，供地区推断兜底。"""
    if not clash_dir:
        return {}
    try:
        with open(os.path.join(clash_dir, "profiles.yaml"), encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return {}
    m = re.search(r"^current:\s*(\S+)\s*$", text, re.M)
    if not m:
        return {}
    path = os.path.join(clash_dir, "profiles", "%s.yaml" % m.group(1))
    try:
        with open(path, encoding="utf-8") as fh:
            body = fh.read()
    except OSError:
        return {}
    servers = {}
    for line in body.splitlines():
        if "server:" not in line:
            continue
        nm = re.search(r"name:\s*(?:'([^']*)'|\"([^\"]*)\"|([^,}]+))", line)
        sv = re.search(r"server:\s*([^,}\s]+)", line)
        if nm and sv:
            name = (nm.group(1) or nm.group(2) or nm.group(3) or "").strip()
            if name:
                servers[name] = sv.group(1).strip()
    return servers


def refresh_region_state(cfg, servers=None):
    _REGION_STATE["overrides"] = dict(cfg.get("region_overrides") or {})
    if servers is not None:
        _REGION_STATE["servers"] = dict(servers)


SELECTION_PROFILES = {
    "aggressive": {"interval_seconds": 120, "keep_factor": 1.15, "keep_offset_ms": 15,
                   "manual_hold_seconds": 600,
                   "label": "激进（追最快）"},
    "balanced": {"interval_seconds": 300, "keep_factor": 1.30, "keep_offset_ms": 30,
                 "manual_hold_seconds": 1800,
                 "label": "稳健（默认）"},
    "conservative": {"interval_seconds": 900, "keep_factor": 2.00, "keep_offset_ms": 200,
                     "manual_hold_seconds": 3600,
                     "label": "保守（少换 IP）"},
}


def apply_selection_profile(g, name):
    preset = SELECTION_PROFILES.get(name)
    if not preset:
        return False
    for k in ("interval_seconds", "keep_factor", "keep_offset_ms", "manual_hold_seconds"):
        g[k] = preset[k]
    g["profile"] = name
    return True


COMMON = {
    "enabled": True,
    "test_url": "https://www.gstatic.com/generate_204",
    "timeout_ms": 3000,
    "interval_seconds": 300,
    "min_healthy": 3,
    "keep_factor": 1.30,
    "keep_offset_ms": 30,
    "max_workers": 8,
    "verify_url": "",
    "verify_top": 0,
    "verify_timeout_ms": 8000,
    "verify_mode": "lazy",
    "verify_good_ms": 2000,
    "verify_gap_seconds": 1.5,
    "manual_hold_seconds": 1800,
}

DEFAULT_GROUPS = [
    {
        "id": "main",
        "label": "手动选择节点",
        "group": "♻️ 手动选择节点",
        "enabled": True,
        "interval_seconds": 300,
        "min_healthy": 3,
        "keep_factor": 1.30,
        "keep_offset_ms": 30,
        "max_workers": 8,
        "test_url": "https://www.gstatic.com/generate_204",
        "verify_url": "",
        "verify_top": 0,
        "regions": ["日本", "新加坡", "美国", "香港", "台湾", "韩国",
                    "德国", "英国", "荷兰", "法国", "加拿大", "澳大利亚"],
    },
    {
        "id": "ai",
        "label": "🧲 AI",
        "group": "🧲 AI",
        "enabled": True,
        "interval_seconds": 1800,
        "min_healthy": 2,
        "keep_factor": 1.50,
        "keep_offset_ms": 100,
        "max_workers": 6,
        "test_url": "https://www.gstatic.com/generate_204",
        # 只对前 3 名各发一次 chatgpt 探测，避免批量请求被 Cloudflare 限速
        "verify_url": "https://chatgpt.com/cdn-cgi/trace",
        "verify_top": 3,
        "regions": ["日本", "新加坡", "美国", "德国", "英国", "韩国",
                    "台湾", "加拿大", "法国", "荷兰"],
    },
]

DEFAULT_CONFIG = {
    "enabled": True,
    "socket": "",
    "api_host": "127.0.0.1",
    "api_port": 9090,
    "api_secret": "",
    "clash_dir": "",
    "port": 8765,
    "groups": [],
    "custom_groups": [],
    "vpn_keep": [],
    "region_overrides": {},
    "sub_health": {},
    "sub_poll_interval": 600,
    "health_patrol": True,
    "health_patrol_interval": 300,
    "monitor_enabled": True,
    "monitor_interval": 21600,
    "vpn_interval": 60,
    "routes": [],
}

EXCLUDE_KEYWORDS = (
    "剩余流量", "距离下次", "套餐到期", "官網", "官网", "懒人",
    "手动选择", "自动选择", "负载均衡", "故障转移",
    "DIRECT", "REJECT", "REJECT-DROP", "PASS",
    "♻️", "⚖️", "🌏", "🎬", "📺", "🔎", "🧲", "📲", "🎙", "☁️", "🍎",
)


# ------------------------------------------------------------------ 基础

def _normalize_group(item):
    cfg = dict(COMMON)
    cfg.update(item)
    cfg.setdefault("id", "g%d" % abs(hash(cfg.get("group", ""))))
    cfg.setdefault("label", cfg.get("group", "group"))
    label = cfg.get("label") or ""
    if not cfg.get("role"):
        cfg["role"] = "ai" if "AI" in label.upper() else "general"
    cfg.setdefault("profile", "balanced")
    if not isinstance(cfg.get("exclude_keywords"), list):
        cfg["exclude_keywords"] = []
    if not isinstance(cfg.get("pinned_node"), str):
        cfg["pinned_node"] = ""
    if cfg["profile"] not in SELECTION_PROFILES:
        cfg["profile"] = "balanced"
    if cfg["role"] == "ai":
        # AI 通道：低频、粘滞（只要当前节点验证通过就不换），避免 IP 漂移触发风控
        item_interval = item.get("interval_seconds")
        if not item_interval:
            cfg["interval_seconds"] = 1800
        if item.get("keep_factor") is None:
            cfg["keep_factor"] = 2.0
        if item.get("keep_offset_ms") is None:
            cfg["keep_offset_ms"] = 300
        if not cfg.get("verify_url"):
            cfg["verify_url"] = "https://chatgpt.com/cdn-cgi/trace"
            cfg["verify_top"] = int(cfg.get("verify_top") or 3)
    cfg["interval_seconds"] = max(60, int(cfg["interval_seconds"]))
    cfg["min_healthy"] = max(1, int(cfg["min_healthy"]))
    cfg["max_workers"] = max(1, int(cfg["max_workers"]))
    if not isinstance(cfg.get("regions"), list) or not cfg["regions"]:
        cfg["regions"] = ["日本", "新加坡", "美国"]
    return cfg


STATE_DIR = os.path.join(BASE_DIR, "state")
HEALTH_FILE = os.path.join(STATE_DIR, "sub_health.json")
OPS_FILE = os.path.join(STATE_DIR, "operations.jsonl")


def _ensure_state_dir():
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
    except OSError:
        pass


def load_health():
    try:
        with open(HEALTH_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_health(health):
    _ensure_state_dir()
    try:
        tmp = HEALTH_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(health, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, HEALTH_FILE)
    except OSError:
        pass


def record_op(op_type, phase, detail=None):
    _ensure_state_dir()
    entry = {"ts": int(time.time()), "type": op_type, "phase": phase}
    if detail:
        entry["detail"] = detail
    try:
        with open(OPS_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        if os.path.getsize(OPS_FILE) > 256 * 1024:
            with open(OPS_FILE, "r", encoding="utf-8") as fh:
                lines = fh.readlines()[-300:]
            with open(OPS_FILE, "w", encoding="utf-8") as fh:
                fh.writelines(lines)
    except OSError:
        pass


def current_subscription():
    try:
        cur, items = read_subscriptions()
    except Exception:
        return {"uid": "", "name": ""}
    for it in items:
        if it["uid"] == cur:
            return {"uid": cur, "name": it["name"]}
    return {"uid": cur, "name": ""}


def load_config():
    """读取配置：以默认值为底，合并已保存的全部键（不再白名单）。"""
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as fh:
            saved = json.load(fh)
    except Exception:
        return cfg

    if not isinstance(saved, dict):
        return cfg

    for key, val in saved.items():
        if key in ("group", "groups"):
            continue
        cfg[key] = val

    groups = saved.get("groups")
    if isinstance(groups, list) and groups:
        cfg["groups"] = [_normalize_group(g) for g in groups]
    elif "group" in saved:  # 兼容旧版单组配置
        legacy = {k: v for k, v in saved.items() if k not in ("port", "socket", "enabled")}
        legacy.setdefault("id", "main")
        legacy.setdefault("label", legacy.get("group", "手动选择节点"))
        cfg["groups"] = [_normalize_group(legacy), _normalize_group(DEFAULT_GROUPS[1])]
    return cfg


_CONFIG_LOCK = threading.RLock()


def save_config(cfg):
    with _CONFIG_LOCK:
        os.makedirs(BASE_DIR, exist_ok=True)
        # 保留上一版，误改/异常时可回退
        if os.path.exists(CONFIG_FILE):
            try:
                shutil.copy2(CONFIG_FILE, CONFIG_FILE + ".bak")
            except OSError:
                pass
        tmp = CONFIG_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, CONFIG_FILE)


# AI 站点默认清单（用于一键预置分流规则）
AI_PROVIDERS = [
    ("chatgpt", "ChatGPT", "https://chatgpt.com/cdn-cgi/trace"),
    ("claude", "Claude", "https://claude.ai/"),
    ("gemini", "Gemini", "https://gemini.google.com/"),
    ("perplexity", "Perplexity", "https://www.perplexity.ai/"),
    ("copilot", "Copilot", "https://copilot.microsoft.com/"),
    ("grok", "Grok", "https://grok.com/"),
]

AI_DOMAINS = [
    "openai.com", "chatgpt.com", "oaistatic.com", "oaiusercontent.com",
    "anthropic.com", "claude.ai", "gemini.google.com", "bard.google.com",
    "copilot.microsoft.com", "perplexity.ai", "poe.com", "midjourney.com",
    "huggingface.co", "openrouter.ai", "groq.com", "together.ai",
    "x.ai", "grok.com", "character.ai", "runwayml.com",
]


# ---------------------------------------------------------------- 环境探测

CLASH_DIR_CANDIDATES = [
    "~/Library/Application Support/io.github.clash-verge-rev.clash-verge-rev",
    "~/.local/share/io.github.clash-verge-rev.clash-verge-rev",
    "~/.config/io.github.clash-verge-rev.clash-verge-rev",
    "~/AppData/Roaming/io.github.clash-verge-rev.clash-verge-rev",
    # 其他常见客户端
    "~/Library/Application Support/clash-verge",
    "~/Library/Application Support/ClashX",
    "~/.config/clash",
    "~/.config/mihomo",
    "~/AppData/Roaming/clash",
    "~/AppData/Roaming/mihomo",
]

SOCKET_GLOBS = [
    "/var/run/clash-verge-service/users/*/verge-mihomo.sock",
    "/var/tmp/verge/verge-mihomo.sock",
    "/tmp/verge-mihomo.sock",
    "/tmp/verge/*.sock",
    "/tmp/mihomo.sock",
    "/tmp/clash*.sock",
    "~/.config/mihomo/*.sock",
]


def detect_clash_dir():
    for path in CLASH_DIR_CANDIDATES:
        path = os.path.expanduser(path)
        if os.path.isdir(path):
            return path
    return ""


def detect_socket(current=""):
    if current and os.path.exists(current):
        return current
    for pattern in SOCKET_GLOBS:
        for hit in sorted(glob.glob(os.path.expanduser(pattern))):
            if os.path.exists(hit):
                return hit
    return current


def active_rules_uid(clash_dir):
    """从 profiles.yaml 里找出当前订阅对应的「规则模板」uid。"""
    try:
        with open(os.path.join(clash_dir, "profiles.yaml"), encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return None, None
    m = re.search(r"^current:\s*(\S+)\s*$", text, re.M)
    if not m:
        return None, None
    cur = m.group(1)
    start = text.find("- uid: %s" % cur)
    if start < 0:
        return cur, None
    nxt = text.find("- uid:", start + 5)
    block = text[start:(nxt if nxt > 0 else len(text))]
    m2 = re.search(r"^\s+rules:\s*(\S+)\s*$", block, re.M)
    return cur, (m2.group(1) if m2 else None)


def active_groups_uid(clash_dir):
    """当前订阅的「分组模板」uid。"""
    try:
        with open(os.path.join(clash_dir, "profiles.yaml"), encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        return None, None
    m = re.search(r"^current:\s*(\S+)\s*$", text, re.M)
    if not m:
        return None, None
    cur = m.group(1)
    start = text.find("- uid: %s" % cur)
    if start < 0:
        return cur, None
    nxt = text.find("- uid:", start + 5)
    blk = text[start:(nxt if nxt > 0 else len(text))]
    m2 = re.search(r"^\s+groups:\s*(\S+)\s*$", blk, re.M)
    return cur, (m2.group(1) if m2 else None)


def write_groups(clash_dir, uid, groups):
    """把自定义分组写进 Verge 的分组模板（prepend）。"""
    path = os.path.join(clash_dir, "profiles", "%s.yaml" % uid)
    if not os.path.isdir(os.path.dirname(path)):
        raise RuntimeError("找不到 profiles 目录")
    if os.path.exists(path) and not os.path.exists(path + ".bak"):
        shutil.copy2(path, path + ".bak")
    lines = ["# Generated by autonode（自定义分组）", "prepend:"]
    for g in groups:
        lines.append("  - name: " + json.dumps(g.get("name", ""), ensure_ascii=False))
        lines.append("    type: select")
        lines.append("    proxies:")
        for m in g.get("members", []):
            lines.append("      - " + json.dumps(m, ensure_ascii=False))
    if not groups:
        lines = ["# Generated by autonode（自定义分组）", "prepend: []"]
    lines += ["append: []", "delete: []", ""]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    os.replace(tmp, path)
    return path


def list_targets(ctx):
    """可选的分流目标：分组在前，DIRECT/REJECT 放最后（避免默认选中直连）。"""
    groups = []
    try:
        data = api(ctx, "GET", "/proxies", timeout=10).get("proxies", {})
        for name, info in data.items():
            if info.get("type") in ("Selector", "URLTest", "Fallback") and name.strip().upper() != "GLOBAL":
                if name not in groups:
                    groups.append(name)
    except Exception:
        pass
    return groups + ["DIRECT", "REJECT"]


QUIC_REJECT_DOMAINS = ["openai.com", "chatgpt.com", "oaistatic.com", "oaiusercontent.com"]


def ai_compat_routes(target):
    """ChatGPT 稳定所需的最小规则集：AI 域名走目标分组 + 拒绝其 QUIC(UDP/443)。"""
    out = []
    for dom in AI_DOMAINS:
        out.append({"type": "DOMAIN-SUFFIX", "value": dom, "target": target})
    for dom in QUIC_REJECT_DOMAINS:
        out.append({"type": "AND",
                    "value": "((DOMAIN-SUFFIX,%s),(NETWORK,udp),(DST-PORT,443))" % dom,
                    "target": "REJECT"})
    return out


ROUTES_APPLIED_FILE = os.path.join(STATE_DIR, "routes_applied.json")
ROUTES_HISTORY_FILE = os.path.join(STATE_DIR, "routes_history.jsonl")


def push_routes_history(routes):
    """每次覆盖规则前留一份快照，便于回滚。"""
    if not routes:
        return
    _ensure_state_dir()
    try:
        entry = {"ts": int(time.time()), "routes": [dict(r) for r in routes]}
        with open(ROUTES_HISTORY_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        # 只保留最近 20 份
        if os.path.getsize(ROUTES_HISTORY_FILE) > 512 * 1024:
            with open(ROUTES_HISTORY_FILE, "r", encoding="utf-8") as fh:
                lines = fh.readlines()[-20:]
            with open(ROUTES_HISTORY_FILE, "w", encoding="utf-8") as fh:
                fh.writelines(lines)
    except OSError:
        pass


def load_routes_history(limit=10):
    try:
        with open(ROUTES_HISTORY_FILE, "r", encoding="utf-8") as fh:
            lines = fh.readlines()[-limit:]
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except Exception:
                continue
        return out
    except Exception:
        return []


def save_applied_routes(routes):
    _ensure_state_dir()
    try:
        with open(ROUTES_APPLIED_FILE, "w", encoding="utf-8") as fh:
            json.dump({"ts": int(time.time()),
                       "routes": [dict(r) for r in routes]}, fh,
                      ensure_ascii=False, indent=2)
    except OSError:
        pass


def load_applied_routes():
    try:
        with open(ROUTES_APPLIED_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data.get("routes") if isinstance(data, dict) else None
    except Exception:
        return None


def write_rules(clash_dir, uid, routes):
    path = os.path.join(clash_dir, "profiles", "%s.yaml" % uid)
    if not os.path.isdir(os.path.dirname(path)):
        raise RuntimeError("找不到 profiles 目录：%s" % os.path.dirname(path))
    if os.path.exists(path) and not os.path.exists(path + ".bak"):
        shutil.copy2(path, path + ".bak")

    lines = ["# Generated by autonode（网页控制台的分流规则）", "prepend:"]
    for r in routes:
        rule = "%s,%s,%s" % (r.get("type", "DOMAIN-SUFFIX"), r.get("value", ""), r.get("target", "DIRECT"))
        lines.append("  - " + json.dumps(rule, ensure_ascii=False))
    if not routes:
        lines = ["# Generated by autonode（网页控制台的分流规则）", "prepend: []"]
    lines += ["append: []", "delete: []", ""]

    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    os.replace(tmp, path)
    return path


def windows_self_install():
    """PyInstaller 单文件 exe 首次运行时：把自己装到 %APPDATA%，建快捷方式并启动。"""
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    dest = os.path.join(appdata, "autonode")
    os.makedirs(dest, exist_ok=True)
    exe_dst = os.path.join(dest, "ClashAutoNode.exe")
    src = sys.executable
    if os.path.abspath(src) != os.path.abspath(exe_dst):
        shutil.copy2(src, exe_dst)

    ps = (
        "$ws=New-Object -ComObject WScript.Shell;"
        "$s=$ws.CreateShortcut([IO.Path]::Combine([Environment]::GetFolderPath('Startup'),'ClashAutoNode.lnk'));"
        "$s.TargetPath='%s';$s.Arguments='--installed --serve';$s.WorkingDirectory='%s';$s.WindowStyle=7;$s.Save();"
        "$u=[IO.Path]::Combine([Environment]::GetFolderPath('Desktop'),'Clash 节点控制台.url');"
        "Set-Content -Path $u -Value '[InternetShortcut]','URL=http://127.0.0.1:8765' -Encoding ASCII"
        % (exe_dst, dest)
    )
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                   capture_output=True)

    subprocess.Popen([exe_dst, "--installed", "--serve"],
                     creationflags=0x00000008, close_fds=True)
    time.sleep(1.5)
    webbrowser.open("http://127.0.0.1:8765/")

    # 安装信息 + 兼容性提示
    try:
        import ctypes
        info = (
            "Windows 版本 : %s\n"
            "系统架构     : %s\n"
            "运行环境     : 自带 Python 运行时（无需系统安装）\n\n"
            "安装位置 : %s\n"
            "控制台   : http://127.0.0.1:8765\n\n"
            "已创建：开机自启 + 桌面快捷方式。\n"
            "关闭窗口不会停止后台服务；卸载请运行 uninstall.ps1。"
        ) % (platform.version(), platform.machine(), dest)
        ctypes.windll.user32.MessageBoxW(0, info, "Clash 节点自动选优 - 安装完成", 0x40)
    except Exception:
        pass
    return True


def _prefs_vpn_services():
    """从系统网络配置里读取 VPN 服务（scutil 看不到时的兜底）。"""
    try:
        with open("/Library/Preferences/SystemConfiguration/preferences.plist", "rb") as fh:
            data = plistlib.load(fh)
    except Exception:
        return []
    out = []
    for sid, svc in (data.get("NetworkServices") or {}).items():
        itf = svc.get("Interface") or {}
        itype = itf.get("Type") or ""
        sub = itf.get("SubType") or ""
        if itype != "VPN" and not (itype == "PPP" and sub):
            continue
        out.append({"id": sid, "name": svc.get("UserDefinedName") or sid,
                    "proto": ("%s/%s" % (itype, sub)).strip("/")})
    return out


SESSION_TRAFFIC = {"download": 0, "upload": 0, "since": time.time()}
_CONN_LAST = {}
_NETTOP_LAST = {}


def _acc(down_delta, up_delta):
    if down_delta > 0:
        SESSION_TRAFFIC["download"] += down_delta
    if up_delta > 0:
        SESSION_TRAFFIC["upload"] += up_delta


def traffic_sampler(engine):
    """每 2 秒采样一次，累计本次运行以来的流量。服务退出即清零。"""
    while True:
        try:
            if controller_alive(engine.cfg):
                ctx = controller_ctx(engine.cfg)
                data = api(ctx, "GET", "/connections", timeout=6)
                conns = data.get("connections") or []
                alive = set()
                for c in conns:
                    cid = c.get("id")
                    if not cid:
                        continue
                    alive.add(cid)
                    up = c.get("upload") or 0
                    down = c.get("download") or 0
                    if cid in _CONN_LAST:
                        pu, pd = _CONN_LAST[cid]
                        _acc(down - pd, up - pu)
                    _CONN_LAST[cid] = (up, down)
                for cid in list(_CONN_LAST):
                    if cid not in alive:
                        del _CONN_LAST[cid]
            else:
                totals = nettop_bytes()
                for name, val in totals.items():
                    prev = _NETTOP_LAST.get(name)
                    _NETTOP_LAST[name] = val["download"]
                    if prev is not None and val["download"] > prev:
                        _acc(val["download"] - prev, 0)
                for name in list(_NETTOP_LAST):
                    if name not in totals:
                        del _NETTOP_LAST[name]
        except Exception:
            pass
        time.sleep(2)


def _profiles_path():
    cfg = load_config()
    d = cfg.get("clash_dir") or detect_clash_dir()
    return os.path.join(d, "profiles.yaml") if d else ""


def read_subscriptions():
    """解析 Verge 的 profiles.yaml，列出远程订阅。"""
    path = _profiles_path()
    if not path or not os.path.exists(path):
        return "", []
    try:
        text = open(path, encoding="utf-8").read()
    except OSError:
        return "", []
    m = re.search(r"^current:\s*(\S+)\s*$", text, re.M)
    current = m.group(1) if m else ""
    items = []
    for blk in re.split(r"\n(?=- uid: )", text):
        uid = re.search(r"^- uid:\s*(\S+)", blk, re.M)
        if not uid:
            continue
        typ = re.search(r"^\s+type:\s*(\S+)", blk, re.M)
        if not typ or typ.group(1) != "remote":
            continue
        name = re.search(r"^\s+name:\s*(.+?)\s*$", blk, re.M)
        url = re.search(r"^\s+url:\s*(\S+)", blk, re.M)
        upd = re.search(r"^\s+updated:\s*(\d+)", blk, re.M)
        upload = re.search(r"^\s+upload:\s*(\d+)", blk, re.M)
        download = re.search(r"^\s+download:\s*(\d+)", blk, re.M)
        total = re.search(r"^\s+total:\s*(\d+)", blk, re.M)
        expire = re.search(r"^\s+expire:\s*(\d+)", blk, re.M)
        items.append({
            "uid": uid.group(1),
            "name": (name.group(1).strip("'\"") if name else uid.group(1)),
            "url": url.group(1) if url else "",
            "updated": int(upd.group(1)) if upd else 0,
            "upload": int(upload.group(1)) if upload else 0,
            "download": int(download.group(1)) if download else 0,
            "total": int(total.group(1)) if total else 0,
            "expire": int(expire.group(1)) if expire else 0,
        })
    return current, items


def _sub_probe(url):
    """拉一次订阅，返回可用性样本。"""
    t0 = time.time()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "clash-verge/v2.0.0"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = resp.read()
            code = resp.status
        ms = int((time.time() - t0) * 1000)
        text = data.decode("utf-8", "ignore")
        nodes = text.count("type: vless") + text.count("type: vmess") + text.count("type: trojan") \
            + text.count("type: ss") + text.count("type: hysteria")
        return {"t": int(time.time()), "ok": code == 200 and len(data) > 200,
                "ms": ms, "bytes": len(data), "nodes": nodes, "code": code}
    except Exception as exc:
        return {"t": int(time.time()), "ok": False, "ms": None, "bytes": 0,
                "nodes": 0, "code": 0, "error": str(exc)[:120]}


def poll_subscriptions(engine, force=False):
    health = load_health()
    current, items = read_subscriptions()
    for it in items:
        if not it["url"]:
            continue
        sample = _sub_probe(it["url"])
        rec = dict(health.get(it["uid"]) or {})
        samples = list(rec.get("samples") or [])
        samples.append(sample)
        rec["samples"] = samples[-24:]
        health[it["uid"]] = rec
    save_health(health)
    return health


def sub_poller(engine):
    while True:
        try:
            interval = max(120, int(engine.cfg.get("sub_poll_interval", 600)))
        except Exception:
            interval = 600
        time.sleep(interval)
        try:
            poll_subscriptions(engine)
        except Exception:
            pass


def write_subswitch_state(state):
    _ensure_state_dir()
    try:
        with open(os.path.join(STATE_DIR, "subswitch.json"), "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2)
    except OSError:
        pass


def switch_subscription(engine, uid):
    """切换当前订阅：预检 -> 备份 -> 退出 -> 写入 -> 启动 -> 验证 -> 失败回滚。"""
    steps = []

    def rec(step, ok, detail=""):
        steps.append({"step": step, "ok": bool(ok), "detail": detail})
        record_op("subscription", step, {"uid": uid, "ok": bool(ok), "detail": detail})

    def fail(msg):
        rec("failed", False, msg)
        write_subswitch_state({"ok": False, "uid": uid, "error": msg, "steps": steps})
        return {"ok": False, "error": msg, "steps": steps}

    if not IS_MAC:
        return {"ok": False, "error": "该功能仅支持 macOS + Clash Verge"}

    path = _profiles_path()
    if not path or not os.path.exists(path):
        return fail("找不到 profiles.yaml")
    try:
        text = open(path, encoding="utf-8").read()
    except OSError as exc:
        return fail("读取 profiles.yaml 失败：%s" % exc)
    if not re.search(r"^- uid:\s*%s\s*$" % re.escape(uid), text, re.M):
        return fail("订阅不存在")
    mcur = re.search(r"^current:\s*(\S+)\s*$", text, re.M)
    cur_before = mcur.group(1) if mcur else ""
    rec("precheck", True, "目标 %s，当前 %s" % (uid, cur_before))

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    bak = "%s.bak-autonode-%s" % (path, stamp)
    try:
        shutil.copy2(path, bak)
        rec("backup", True, os.path.basename(bak))
    except OSError as exc:
        return fail("备份失败：%s" % exc)

    subprocess.run(["pkill", "-TERM", "-f", "Clash Verge.app/Contents/MacOS/clash-verge"],
                   capture_output=True)
    deadline = time.time() + 15
    while time.time() < deadline and controller_alive(engine.cfg):
        time.sleep(0.5)
    rec("quit", True)

    try:
        new_text = re.sub(r"^current:\s*\S+\s*$", "current: %s" % uid,
                          text, count=1, flags=re.M)
        tmp = path + ".tmp-autonode"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(new_text)
        os.replace(tmp, path)
        rec("write", True)
    except OSError as exc:
        return fail("写入失败：%s" % exc)

    subprocess.run(["open", "-b", "io.github.clash-verge-rev.clash-verge-rev"],
                   capture_output=True)

    ok_alive = False
    deadline = time.time() + 45
    while time.time() < deadline:
        if controller_alive(engine.cfg):
            ok_alive = True
            break
        time.sleep(1)
    rec("start", ok_alive)

    verified = False
    cur_now = ""
    try:
        cur_now = (re.search(r"^current:\s*(\S+)\s*$",
                             open(path, encoding="utf-8").read(), re.M) or [None, ""])[1] or ""
    except OSError:
        pass
    if ok_alive:
        try:
            px = api(controller_ctx(engine.cfg), "GET", "/proxies", timeout=8).get("proxies", {})
            verified = bool(px)
        except Exception:
            verified = False
    rec("verify", verified and cur_now == uid, "订阅=%s 内核=%s" % (cur_now, "有分组" if verified else "无"))

    if not (ok_alive and verified and cur_now == uid):
        try:
            shutil.copy2(bak, path)
            subprocess.run(["open", "-b", "io.github.clash-verge-rev.clash-verge-rev"],
                           capture_output=True)
            rec("rollback", True, cur_before)
        except OSError as exc:
            rec("rollback", False, str(exc))
        return fail("切换后验证失败，已回滚到原订阅")

    engine.bump_epoch("subscription-switch")
    engine.sub_uid = ""
    rec("done", True)
    write_subswitch_state({"ok": True, "uid": uid, "steps": steps})
    return {"ok": True, "uid": uid, "steps": steps}


def _norm_target(q):
    q = (q or "").strip()
    if "://" in q:
        try:
            q = urllib.parse.urlparse(q).hostname or q
        except Exception:
            pass
    return q.strip("/").lower()


def _chain_of(proxies, name, depth=0):
    p = proxies.get(name)
    if not p or depth > 6:
        return [name]
    if p.get("type") in ("Selector", "URLTest", "Fallback", "LoadBalance"):
        now = p.get("now")
        if not now or now == name:
            return [name]
        return [name] + _chain_of(proxies, now, depth + 1)
    return [name]


def _fuzzy_rules(rules, host, is_proc, limit=5):
    """精确未命中时，按关键词/后缀相似度找最可能的规则。"""
    tokens = [t for t in host.replace("/", ".").split(".") if t]
    host_labels = set(tokens)
    scored = []
    for i, r in enumerate(rules):
        typ = (r.get("type") or "")
        payload = (r.get("payload") or "").strip().lower()
        if not payload:
            continue
        score = 0
        if typ in ("Domain", "DOMAIN", "DomainSuffix", "DOMAIN-SUFFIX",
                   "DomainKeyword", "DOMAIN-KEYWORD"):
            if payload == host:
                score = 100
            elif host.endswith("." + payload):
                score = 85
            elif payload.endswith("." + host):
                score = 75
            elif payload in host:
                score = 62 + min(len(payload), 20)
            elif host in payload:
                score = 55 + min(len(host), 20)
            else:
                plabels = set(p for p in payload.split(".") if p)
                common = len(host_labels & plabels)
                if common:
                    score = 30 + common * 5
        elif typ in ("ProcessName", "PROCESS-NAME"):
            if payload == host:
                score = 100
            elif payload in host or host in payload:
                score = 45
        elif typ in ("Match", "MATCH"):
            continue
        if score > 0:
            scored.append((score, i, r))
    scored.sort(key=lambda x: (-x[0], x[1]))
    out = []
    for score, i, r in scored[:limit]:
        out.append({"index": i + 1, "score": score, "type": r.get("type"),
                    "payload": r.get("payload"), "proxy": r.get("proxy")})
    return out


def resolve_path(engine, target):
    """给定域名/URL/进程名，解析它实际会走哪条规则、哪个分组、哪个节点。"""
    host = _norm_target(target)
    if not host:
        return {"ok": False, "error": "缺少目标"}
    ctx = controller_ctx(engine.cfg)
    if not (ctx.get("unix") or ctx.get("host")):
        return {"ok": False, "error": "控制器不可用"}
    try:
        rules = api(ctx, "GET", "/rules", timeout=10).get("rules") or []
        proxies = api(ctx, "GET", "/proxies", timeout=10).get("proxies") or {}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    is_proc = ("." not in host) and ("/" not in host) and (" " not in host)
    matched = None
    for i, r in enumerate(rules):
        typ = (r.get("type") or "")
        payload = (r.get("payload") or "").strip().lower()
        hit = False
        if is_proc:
            if typ in ("ProcessName", "PROCESS-NAME") and payload == host:
                hit = True
            elif typ in ("Match", "MATCH"):
                hit = True
        else:
            if typ in ("Domain", "DOMAIN"):
                hit = payload == host
            elif typ in ("DomainSuffix", "DOMAIN-SUFFIX"):
                hit = host == payload or host.endswith("." + payload)
            elif typ in ("DomainKeyword", "DOMAIN-KEYWORD"):
                hit = payload in host
            elif typ in ("Match", "MATCH"):
                hit = True
        if hit:
            matched = {"index": i + 1, "type": r.get("type"),
                       "payload": r.get("payload"), "proxy": r.get("proxy")}
            break

    if not matched:
        fuzzy = _fuzzy_rules(rules, host, is_proc)
        if fuzzy:
            best = fuzzy[0]
            # 用最相似的规则继续解析链路与风险
            matched = {"index": best["index"], "type": best["type"],
                       "payload": best["payload"], "proxy": best["proxy"]}
            confidence = "similar"
            candidates = fuzzy
        else:
            return {"ok": True, "target": host, "isProcess": is_proc,
                    "totalRules": len(rules), "matched": None, "confidence": "none",
                    "candidates": [], "steps": [], "risk": "unknown"}
    else:
        confidence = "exact"
        candidates = [{"index": matched["index"], "score": 100, "type": matched["type"],
                       "payload": matched["payload"], "proxy": matched["proxy"]}]

    suggestion = None
    if matched["type"] in ("Match", "MATCH"):
        confidence = "fallback"
        fuzzy = [c for c in _fuzzy_rules(rules, host, is_proc) if c["score"] >= 50]
        candidates = fuzzy
        if fuzzy:
            top = fuzzy[0]
            sug_chain = _chain_of(proxies, top["proxy"])
            suggestion = {"index": top["index"], "type": top["type"],
                          "payload": top["payload"], "proxy": top["proxy"],
                          "chain": sug_chain, "score": top["score"]}

    outbound = matched["proxy"]
    chain = _chain_of(proxies, outbound)
    node = chain[-1] if chain else outbound
    ptype = (proxies.get(outbound) or {}).get("type", "")

    # 本地纳管信息
    managed = None
    for g in engine.cfg.get("groups") or []:
        if g.get("group") == outbound:
            managed = g
            break

    # 影响范围：指向该出口的规则数 + 委托给它的分组
    direct_rules = sum(1 for r in rules if r.get("proxy") == outbound)
    delegates = [n for n, p in proxies.items()
                 if p.get("type") in ("Selector", "URLTest", "Fallback", "LoadBalance")
                 and p.get("now") == outbound and n != outbound]

    # IP 波动评估：看整条链路里每个分组的控制方式
    managed_by_name = {g.get("group"): g for g in (engine.cfg.get("groups") or [])}
    sticky_hit = ""
    switchy_hit = ""
    auto_hit = ""
    for name in chain:
        if name in managed_by_name:
            role = managed_by_name[name].get("role")
            if role == "ai":
                sticky_hit = sticky_hit or name
            else:
                switchy_hit = switchy_hit or name
        pi = proxies.get(name) or {}
        if pi.get("type") in ("URLTest", "Fallback", "LoadBalance"):
            auto_hit = auto_hit or name

    if outbound in ("DIRECT", "REJECT"):
        risk, reason = "low", "直连/拒绝，不经代理节点，IP 随本地网络"
    elif auto_hit:
        risk, reason = "high", "链路中的 <%s> 由内核自动更换成员，出口 IP 会波动" % auto_hit
    elif switchy_hit:
        risk, reason = "high", "链路中的 <%s> 使用延迟择优，节点被换时出口 IP 会变化" % switchy_hit
    elif sticky_hit:
        risk, reason = "low", "链路中的 <%s> 为粘滞策略，验证通过不换节点" % sticky_hit
    elif delegates:
        risk, reason = "medium", "被 %d 个分组委托，任一组改选都会改变出口" % len(delegates)
    elif ptype == "Selector":
        risk, reason = "medium", "手动选择型但未纳管，客户端内改选会改变出口"
    else:
        risk, reason = "medium", "出口类型 %s，需人工确认稳定性" % (ptype or "未知")

    return {
        "ok": True, "target": host, "isProcess": is_proc,
        "totalRules": len(rules), "matched": matched,
        "outbound": outbound, "outboundType": ptype,
        "chain": chain, "node": node,
        "managed": bool(managed),
        "role": (managed or {}).get("role"),
        "holdSeconds": (managed or {}).get("manual_hold_seconds"),
        "directRules": direct_rules,
        "delegateCount": len(delegates),
        "delegates": delegates[:8],
        "risk": risk, "riskReason": reason,
        "confidence": confidence,
        "candidates": candidates,
        "suggestion": suggestion,
        "steps": [matched["type"] + " " + str(matched["payload"] or "")],
    }


def _selector_names(proxies):
    return [n for n, i in proxies.items()
            if i.get("type") in ("Selector", "URLTest", "Fallback") and n.upper() != "GLOBAL"]


def _auto_match(role, names):
    """没记忆时的兜底匹配：先按角色关键词，再按常见命名，最后取第一个。"""
    if role == "ai":
        for n in names:
            up = n.upper()
            if any(k in up for k in ("AI", "GPT", "OPENAI", "CLAUDE")):
                return n
    for n in names:
        if any(k in n for k in ("手动", "选择", "Select", "select")):
            return n
    return names[0] if names else None


def create_ai_client_group(engine):
    """在当前订阅里创建「🧲 AI」客户端分组并绑定，返回结果字典。"""
    ctx = controller_ctx(engine.cfg)
    try:
        px = api(ctx, "GET", "/proxies", timeout=8).get("proxies", {})
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    for g in engine.cfg.get("groups") or []:
        if g.get("role") == "ai" and g.get("enabled") and g.get("group") in px:
            return {"ok": True, "already": True, "group": g["group"]}
    used = set(px.keys())
    for cg in engine.cfg.get("custom_groups") or []:
        used.add(cg.get("name"))
    name = "🧲 AI"
    if name in used:
        name = "AutoNode AI"
        if name in used:
            return {"ok": False, "error": "分组名已被占用"}
    best = None
    for n, info in px.items():
        if info.get("type") != "Selector" or n.upper() == "GLOBAL":
            continue
        nodes = [x for x in (info.get("all") or []) if is_node(x)]
        if best is None or len(nodes) > len(best[1]):
            best = (n, nodes)
    members = best[1] if best else []
    if len(members) < 1:
        return {"ok": False, "error": "找不到可用节点"}
    cur, guid = active_groups_uid(engine.cfg.get("clash_dir", ""))
    if not guid:
        return {"ok": False, "error": "当前订阅没有「分组」模板，请在客户端手动创建"}
    custom = [cg for cg in (engine.cfg.get("custom_groups") or [])
              if cg.get("name") != name]
    custom.append({"name": name, "members": members})
    try:
        written = write_groups(engine.cfg["clash_dir"], guid, custom)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    engine.cfg["custom_groups"] = custom
    ai = next((g for g in engine.cfg.get("groups") or []
               if g.get("role") == "ai" or g.get("id") == "ai"), None)
    if ai is None:
        ai = {"id": "ai"}
        engine.cfg.setdefault("groups", []).append(ai)
    ai.update({
        "group": name, "label": name, "enabled": True, "role": "ai",
        "profile": ai.get("profile") or "conservative",
        "verify_url": "https://chatgpt.com/cdn-cgi/trace",
        "verify_top": max(3, int(ai.get("verify_top") or 0)),
        "exclude_keywords": ai.get("exclude_keywords") or ["香港", "直连", "5x"],
    })
    ai = _normalize_group(ai)
    for i, item in enumerate(engine.cfg["groups"]):
        if item.get("id") == ai["id"]:
            engine.cfg["groups"][i] = ai
    save_config(engine.cfg)
    runner = engine.runners.get(ai["id"])
    if runner:
        runner.cfg = ai
    if not runner:
        engine.runners[ai["id"]] = Runner(engine, ai)
        threading.Thread(target=engine.runners[ai["id"]].loop, daemon=True).start()
    threading.Thread(target=restart_verge, daemon=True).start()
    record_op("groups", "ensure-ai", {"name": name, "members": len(members),
                                      "file": written})
    log("已创建 AI 分组 %s（成员 %d 个），等待内核重启" % (name, len(members)))
    return {"ok": True, "created": True, "group": name,
            "members": len(members), "restarting": True}


def sync_subscription(engine):
    """订阅切换时自动恢复该订阅的记忆绑定与规则；首次运行自动纳管。"""
    now = time.time()
    if now - getattr(engine, "_sub_sync_at", 0) < 4:
        return
    engine._sub_sync_at = now
    cur = current_subscription().get("uid", "")
    if not cur:
        return
    ctx = controller_ctx(engine.cfg)
    try:
        proxies = api(ctx, "GET", "/proxies", timeout=6).get("proxies", {})
    except Exception:
        return

    groups = engine.cfg.get("groups") or []
    if not groups:
        found = engine._bootstrap_groups()
        if found:
            engine.cfg["groups"] = found
            save_config(engine.cfg)
            for g in found:
                engine.runners[g["id"]] = Runner(engine, g)
            engine.bump_epoch("bootstrap")
            record_op("groups", "bootstrap", {"count": len(found)})
            # 首次运行：若订阅里没有可用的 AI 分组，自动创建一个
            names = _selector_names(proxies)
            ai_like = [n for n in names
                       if any(k in n.upper() for k in ("AI", "GPT", "OPENAI"))]
            bound = {g.get("group") for g in found}
            free = [n for n in names if n not in bound]
            if ai_like:
                name = ai_like[0]
            elif free:
                name = free[0]
            else:
                name = ""
            if name:
                ai = next((g for g in engine.cfg["groups"]
                           if g.get("role") == "ai" or g.get("id") == "ai"), None)
                if ai:
                    ai["group"] = name
                    ai["label"] = name
                    ai["role"] = "ai"
                    ai["enabled"] = True
                    ai["verify_url"] = "https://chatgpt.com/cdn-cgi/trace"
                    ai["verify_top"] = max(3, int(ai.get("verify_top") or 0))
                    ai = _normalize_group(ai)
                    for i, item in enumerate(engine.cfg["groups"]):
                        if item.get("id") == ai["id"]:
                            engine.cfg["groups"][i] = ai
                    runner = engine.runners.get(ai["id"])
                    if runner:
                        runner.cfg = ai
                    save_config(engine.cfg)
            else:
                threading.Thread(target=create_ai_client_group,
                                 args=(engine,), daemon=True).start()
        return

    prev = getattr(engine, "sub_uid", "")
    invalid = any(g.get("group") not in proxies for g in groups)
    need_restore = bool(prev != cur) or invalid
    if not need_restore:
        binds = engine.cfg.setdefault("sub_bindings", {})
        snapshot = {g["id"]: g.get("group") for g in groups}
        routes = [dict(r) for r in (engine.cfg.get("routes") or [])]
        store = engine.cfg.setdefault("sub_routes", {})
        dirty = False
        if binds.get(cur) != snapshot:
            binds[cur] = snapshot
            dirty = True
        if store.get(cur) != routes:
            store[cur] = routes
            dirty = True
        if dirty:
            save_config(engine.cfg)
        return

    # ---------- 需要恢复 ----------
    if prev and prev != cur:
        engine.cfg.setdefault("sub_bindings", {})[prev] = {
            g["id"]: g.get("group") for g in groups
        }
        engine.cfg.setdefault("sub_routes", {})[prev] = [
            dict(r) for r in (engine.cfg.get("routes") or [])
        ]

    names = _selector_names(proxies)
    valid_targets = set(names) | {"DIRECT", "REJECT"}
    mem = (engine.cfg.get("sub_bindings") or {}).get(cur) or {}
    changed = 0
    for g in groups:
        want = mem.get(g["id"])
        if not want or want not in proxies:
            want = _auto_match(g.get("role", "general"), names)
        if want and g.get("group") != want:
            g["group"] = want
            runner = engine.runners.get(g["id"])
            if runner:
                runner.cfg = g
            changed += 1
        # 钉住的节点只做有效性判断，不自动清除：
        # 控制器短暂不可用或切订阅时都可能临时看不到该节点，清掉会丢用户意图


    bucket = (engine.cfg.get("sub_routes") or {}).get(cur)
    if bucket is not None:
        new_routes = [dict(r) for r in bucket]
    else:
        new_routes = [dict(r) for r in (engine.cfg.get("routes") or [])]
    fallback = next((g.get("group") for g in groups if g.get("enabled")),
                    groups[0].get("group") if groups else "")
    retargeted = 0
    for r in new_routes:
        if r.get("target") not in valid_targets and fallback:
            r["target"] = fallback
            retargeted += 1
    engine.cfg["routes"] = new_routes
    engine.sub_uid = cur
    engine.cfg.setdefault("sub_bindings", {})[cur] = {g["id"]: g.get("group") for g in groups}
    engine.cfg.setdefault("sub_routes", {})[cur] = [dict(r) for r in new_routes]
    save_config(engine.cfg)
    engine.bump_epoch("subscription-restore")
    record_op("subscription", "restored",
              {"uid": cur, "rebound": changed, "routes": len(new_routes),
               "retargeted": retargeted})
    log("[订阅] %s：恢复绑定 %d 个分组、%d 条规则（迁移失效目标 %d 条）"
        % (cur, changed, len(new_routes), retargeted))


LEAF_TYPES = ("Shadowsocks", "ShadowsocksR", "Vmess", "Vless", "Trojan", "Hysteria",
              "Hysteria2", "Tuic", "WireGuard", "Snell", "Mieru", "Socks5", "Http",
              "SS", "VMess", "VLESS", "Trojan-go")


def patrol_once(engine):
    """执行一次巡检，返回修复列表。"""
    ctx = controller_ctx(engine.cfg)
    if not (ctx.get("unix") or ctx.get("host")):
        return []
    proxies = api(ctx, "GET", "/proxies", timeout=10).get("proxies", {})
    if not proxies:
        return []
    managed = {g.get("group") for g in engine.cfg.get("groups") or []}
    cache = {}

    def alive(name):
        if name in cache:
            return cache[name]
        p = proxies.get(name) or {}
        if p.get("type") not in LEAF_TYPES:
            cache[name] = True
            return True
        ok = bool(probe_delay(ctx, name, "https://www.gstatic.com/generate_204", 4000))
        if not ok:
            time.sleep(1.2)
            ok = bool(probe_delay(ctx, name, "https://www.gstatic.com/generate_204", 4000))
        cache[name] = ok
        return ok

    ref = ""
    cand = proxies.get("♻️ 手动选择节点") or {}
    if cand and cand.get("type") in LEAF_TYPES:
        if alive("♻️ 手动选择节点"):
            ref = "♻️ 手动选择节点"
    elif cand.get("now") and alive(cand["now"]):
        ref = "♻️ 手动选择节点"
    if not ref:
        for n, p in proxies.items():
            if p.get("type") in LEAF_TYPES and alive(n):
                ref = n
                break
    if not ref:
        return []

    fixed = []
    for name, info in proxies.items():
        if info.get("type") not in ("Selector", "URLTest", "Fallback", "LoadBalance"):
            continue
        if name.upper() == "GLOBAL" or name in managed or name == ref:
            continue
        now = info.get("now") or ""
        if not now or now.upper() in ("DIRECT", "REJECT") or now == name:
            continue
        if alive(now):
            continue
        try:
            api(ctx, "PUT", "/proxies/%s" % urllib.parse.quote(name, safe=""),
                {"name": ref}, timeout=8)
            fixed.append([name, now, ref])
        except Exception:
            continue
    if fixed:
        for f in fixed:
            log("[巡检] %s 的节点 %s 不可用 → 改为 %s" % tuple(f))
        record_op("health", "patrol", {"fixed": fixed})
    return fixed


def health_patrol(engine):
    time.sleep(20)
    while True:
        try:
            if engine.cfg.get("health_patrol", True):
                patrol_once(engine)
        except Exception:
            pass
        try:
            interval = max(120, int(engine.cfg.get("health_patrol_interval", 300)))
        except Exception:
            interval = 300
        time.sleep(interval)


def _app_executable(app_path):
    import plistlib
    info = os.path.join(app_path, "Contents", "Info.plist")
    try:
        with open(info, "rb") as fh:
            data = plistlib.load(fh)
        exe = data.get("CFBundleExecutable") or ""
        if exe:
            full = os.path.join(app_path, "Contents", "MacOS", exe)
            if os.path.exists(full):
                return full
    except Exception:
        pass
    macos = os.path.join(app_path, "Contents", "MacOS")
    if os.path.isdir(macos):
        for n in sorted(os.listdir(macos)):
            full = os.path.join(macos, n)
            if os.path.isfile(full) and os.access(full, os.X_OK):
                return full
    return ""


def create_proxy_launcher(engine, app_path, name=""):
    if not IS_MAC:
        return {"ok": False, "error": "仅支持 macOS"}
    app_path = os.path.abspath(os.path.expanduser(app_path or ""))
    if not os.path.isdir(app_path) or not app_path.endswith(".app"):
        return {"ok": False, "error": "请给出 .app 的完整路径"}
    exe = _app_executable(app_path)
    if not exe:
        return {"ok": False, "error": "找不到可执行文件"}
    base = name.strip() or os.path.splitext(os.path.basename(app_path))[0]
    out_dir = os.path.expanduser("~/Applications")
    os.makedirs(out_dir, exist_ok=True)
    bundle = os.path.join(out_dir, "%s 代理.app" % base)
    macos = os.path.join(bundle, "Contents", "MacOS")
    os.makedirs(macos, exist_ok=True)
    port = int(engine.cfg.get("port_proxy") or 7897)
    script = """#!/bin/bash
# 大小写都设置：部分程序（如 libcurl）只认小写
export HTTP_PROXY="http://127.0.0.1:{port}"
export HTTPS_PROXY="http://127.0.0.1:{port}"
export ALL_PROXY="socks5://127.0.0.1:{port}"
export NO_PROXY="127.0.0.1,localhost,::1,*.local"
export http_proxy="$HTTP_PROXY"
export https_proxy="$HTTPS_PROXY"
export all_proxy="$ALL_PROXY"
export no_proxy="$NO_PROXY"
exec "{exe}" "$@"
""".format(port=port, exe=exe)
    launcher = os.path.join(macos, "launcher")
    with open(launcher, "w", encoding="utf-8") as fh:
        fh.write(script)
    os.chmod(launcher, 0o755)
    info = os.path.join(bundle, "Contents", "Info.plist")
    plist = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>%s 代理</string>
  <key>CFBundleIdentifier</key><string>local.autonode.launcher.%s</string>
  <key>CFBundleExecutable</key><string>launcher</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
</dict></plist>
""" % (base, abs(hash(base + exe)))
    with open(info, "w", encoding="utf-8") as fh:
        fh.write(plist)
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", bundle], capture_output=True)
    record_op("launcher", "created", {"app": app_path, "bundle": bundle})
    log("[启动器] %s → %s" % (app_path, bundle))
    return {"ok": True, "bundle": bundle, "executable": exe, "proxy": port}


NODE_HEALTH_FILE = os.path.join(STATE_DIR, "node_health.json")


def _node_delay(ctx, node, url, timeout_ms=4000):
    q = urllib.parse.quote(node, safe="")
    u = urllib.parse.quote(url, safe="")
    try:
        res = api(ctx, "GET", "/proxies/%s/delay?url=%s&timeout=%d" % (q, u, timeout_ms), timeout=10)
        ms = res.get("delay")
        return int(ms) if isinstance(ms, (int, float)) else None
    except Exception:
        return None


def monitor_once(engine):
    """节点日检：逐个测试纳管分组的成员节点，保存快照。"""
    from concurrent.futures import ThreadPoolExecutor
    ctx = controller_ctx(engine.cfg)
    try:
        proxies = api(ctx, "GET", "/proxies", timeout=10).get("proxies", {})
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    result = {"ts": int(time.time()), "groups": {}}
    for g in engine.cfg.get("groups") or []:
        members = ((proxies.get(g.get("group")) or {}).get("all")) or []
        nodes = [n for n in members if n in proxies and proxies[n].get("type") in LEAF_TYPES]
        if not nodes:
            continue
        url = g.get("verify_url") or "https://www.gstatic.com/generate_204"
        with ThreadPoolExecutor(max_workers=8) as pool:
            vals = list(pool.map(lambda n: _node_delay(ctx, n, url), nodes))
        ms = {n: v for n, v in zip(nodes, vals)}
        ok = [n for n, v in ms.items() if v]
        result["groups"][g["id"]] = {
            "label": g.get("label"), "total": len(nodes), "ok": len(ok),
            "failed": [n for n, v in ms.items() if not v], "ms": ms,
        }
        log("[日检] %s: %d/%d 可用" % (g.get("label"), len(ok), len(nodes)))
    try:
        _ensure_state_dir()
        with open(NODE_HEALTH_FILE, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False)
    except OSError:
        pass
    return result


def node_monitor(engine):
    time.sleep(90)
    while True:
        try:
            if engine.cfg.get("monitor_enabled", True):
                monitor_once(engine)
        except Exception:
            pass
        try:
            interval = max(3600, int(engine.cfg.get("monitor_interval", 21600)))
        except Exception:
            interval = 21600
        time.sleep(interval)


def load_monitor():
    try:
        with open(NODE_HEALTH_FILE, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {"ts": 0, "groups": {}}


def pin_guard(engine):
    """钉住节点失效保护：失效时临时切到经过目标验证的备用节点，保留钉住并在 30 分钟后重试。"""
    from concurrent.futures import ThreadPoolExecutor
    time.sleep(30)
    fails = {}
    while not engine.stopped:
        try:
            time.sleep(75)
            ctx = controller_ctx(engine.cfg)
            proxies = api(ctx, "GET", "/proxies", timeout=10).get("proxies", {})
            for g in list(engine.cfg.get("groups") or []):
                pin = (g.get("pinned_node") or "").strip()
                if not pin or not g.get("enabled", True):
                    continue
                grp = proxies.get(g.get("group")) or {}
                members = grp.get("all") or []
                if pin not in members:
                    fails[g["id"]] = 0
                    continue
                verify_url = g.get("verify_url") or "https://www.gstatic.com/generate_204"
                ok1 = _node_delay(ctx, pin, "https://www.gstatic.com/generate_204")
                ok2 = _node_delay(ctx, pin, verify_url)
                runner = engine.group(g["id"])
                if ok1 or ok2:
                    fails[g["id"]] = 0
                    if runner is not None:
                        runner.override_node = ""
                        runner.override_until = 0.0
                    continue
                fails[g["id"]] = fails.get(g["id"], 0) + 1
                if fails[g["id"]] < 2:
                    continue
                # 备用节点：优先能通过目标验证的，其次按延迟
                cands = [m for m in members if m != pin and m in proxies
                         and proxies[m].get("type") in LEAF_TYPES]
                def probe(n):
                    # 连续两次目标验证都通过才作为备用，避免选到时好时坏的节点
                    v1 = _node_delay(ctx, n, verify_url)
                    if not v1:
                        return None
                    v2 = _node_delay(ctx, n, verify_url)
                    if not v2:
                        return None
                    return (n, max(v1, v2))
                alt, alt_ms = None, None
                # 先只考虑 pro-*/直连-* 节点，lite-* 作为最后备选
                for pool_nodes in ([c for c in cands if not c.startswith("lite-")], cands):
                    with ThreadPoolExecutor(max_workers=8) as pool:
                        for r in pool.map(probe, pool_nodes):
                            if not r:
                                continue
                            if alt_ms is None or r[1] < alt_ms:
                                alt, alt_ms = r[0], r[1]
                    if alt:
                        break
                if not alt:
                    fails[g["id"]] = 0
                    continue
                try:
                    api(ctx, "PUT", "/proxies/%s" % urllib.parse.quote(g["group"], safe=""),
                        {"name": alt}, timeout=10)
                    if runner is not None:
                        runner.override_node = alt
                        runner.override_until = time.time() + 1800
                    fails[g["id"]] = 0
                    msg = "钉住节点 %s 连续失效，临时切到备用 %s (%s)，30 分钟后重试" % (
                        pin, alt, fmt_ms(alt_ms))
                    log("[%s] %s" % (g.get("label"), msg))
                    record_op("pin-guard", "temp-failover", {"group": g.get("label"),
                                                             "from": pin, "to": alt})
                except Exception as exc:
                    log("[%s] 钉住失效切换失败：%s" % (g.get("label"), exc))
        except Exception:
            pass


def build_runtime(engine):
    """统一运行快照：订阅、内核、TUN、分组当前选择、能力与新鲜度。"""
    sync_subscription(engine)
    now = time.time()
    sub = current_subscription()
    ok = controller_alive(engine.cfg)
    if ok:
        engine.last_ctl_ok = now
    cfg = {}
    tun = {}
    conns = 0
    try:
        if ok:
            ctx = controller_ctx(engine.cfg)
            cfg = api(ctx, "GET", "/configs", timeout=6)
            tun = cfg.get("tun") or {}
            conns = len((api(ctx, "GET", "/connections", timeout=6).get("connections") or []))
    except Exception:
        cfg, tun, conns = {}, {}, 0

    groups = []
    for gid, runner in engine.runners.items():
        snap = runner.snapshot()
        groups.append({
            "id": gid,
            "label": runner.cfg.get("label", gid),
            "role": runner.cfg.get("role", "general"),
            "enabled": bool(runner.cfg.get("enabled", True)),
            "current": snap.get("current"),
            "current_ms": snap.get("current_ms"),
            "last_run": snap.get("last_run"),
            "last_action": (snap.get("last_detail") or {}).get("action"),
        })

    ctl = engine.controller or {}
    return {
        "ok": True,
        "now": int(now),
        "epoch": getattr(engine, "epoch", 0),
        "configRevision": int(engine.cfg.get("config_revision", 1)),
        "subscription": sub,
        "controller": {
            "ok": ok,
            "kind": ctl.get("kind"),
            "target": ctl.get("target"),
            "checkedAgoSeconds": int(now - engine.last_ctl_ok) if engine.last_ctl_ok else None,
        },
        "config": {
            "mode": cfg.get("mode"),
            "mixedPort": cfg.get("mixed-port") or cfg.get("port"),
            "tun": {"enable": bool(tun.get("enable")), "stack": tun.get("stack") or ""},
            "connections": conns,
        },
        "groups": groups,
        "capabilities": {
            "canSwitchGroup": ok,
            "canWriteTemplates": True,
            "canControlSystemVpn": IS_MAC,
            "canControlNeVpn": False,
        },
    }


def controller_alive(cfg):
    """真实探测控制器是否可用（避免使用启动时缓存的过期状态）。"""
    try:
        ctx = controller_ctx(cfg or {})
    except Exception:
        return False
    if not (ctx.get("unix") or ctx.get("host")):
        return False
    try:
        api(ctx, "GET", "/version", timeout=3)
        return True
    except Exception:
        return False


ENTERPRISE_VPNS = [
    {"name": "aTrust", "key": "atrust", "bundle": "com.electron.atrust",
     "path": "/Applications/aTrust.app", "proc": "atrust"},
    {"name": "EasyConnect", "key": "easyconnect", "bundle": "com.sangfor.Easyconnect",
     "path": "/Applications/EasyConnect.app", "proc": "easyconnect"},
    {"name": "FortiClient", "key": "forticlient", "bundle": "com.fortinet.FortiClient",
     "path": "/Applications/FortiClient.app", "proc": "forticlient"},
]


def _listening_ports(proc_hint):
    try:
        out = subprocess.run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"],
                             capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return []
    ports = set()
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 9 or proc_hint not in parts[0].lower():
            continue
        port = parts[8].rsplit(":", 1)[-1]
        if port.isdigit():
            ports.add(int(port))
    return sorted(ports)


def enterprise_vpns():
    """已安装的企业 VPN 客户端及其运行状态（只做感知，不做登录）。"""
    clients = [c.lower() for c in _running_vpn_clients()]
    items = []
    for app in ENTERPRISE_VPNS:
        if not os.path.isdir(app["path"]):
            continue
        running = app["key"] in clients
        items.append({
            "name": app["name"],
            "bundle": app["bundle"],
            "running": running,
            "ports": _listening_ports(app["proc"]) if running else [],
        })
    return items


def _active_vpn_name():
    """正在使用的系统 VPN 名称（由隧道 + 运行中的客户端推断）。"""
    if not _active_tunnel():
        return ""
    clients = _running_vpn_clients()
    if not clients:
        return "系统 VPN"
    return clients[0]


def nettop_bytes():
    """按进程累计流量（nettop 采样，无 Clash 时使用）。"""
    try:
        out = subprocess.run(["nettop", "-x", "-l", "1", "-J", "bytes_in,bytes_out"],
                             capture_output=True, text=True, timeout=20).stdout
    except Exception:
        return {}
    totals = {}
    for line in out.splitlines():
        m = re.match(r"^(\S+?)(?:\.\d+)?\s+(\d+)\s+(\d+)\s*$", line)
        if not m:
            continue
        name = m.group(1)
        down = int(m.group(2))
        up = int(m.group(3))
        item = totals.setdefault(name.lower(), {"name": name, "download": 0, "upload": 0})
        item["download"] += down
        item["upload"] += up
    return totals


def lsof_apps():
    """无 Clash 时用系统连接表粗略统计每个应用的连接。"""
    try:
        out = subprocess.run(["lsof", "-nP", "-i", "-iTCP"], capture_output=True,
                             text=True, timeout=12).stdout
    except Exception:
        return []
    agg = {}
    for line in out.splitlines()[1:]:
        if "ESTABLISHED" not in line:
            continue
        parts = line.split()
        if len(parts) < 9:
            continue
        name = parts[0].replace("\\x20", " ")
        item = agg.setdefault(name, {"name": name, "conns": 0, "hosts": set()})
        item["conns"] += 1
        endpoint = parts[8]
        if "->" in endpoint:
            host = endpoint.split("->")[-1].rsplit(":", 1)[0]
            if host:
                item["hosts"].add(host)
    totals = nettop_bytes()
    apps = []
    for v in agg.values():
        low = v["name"].lower()
        hit = totals.get(low)
        if hit is None:
            for key, val in totals.items():
                if key.startswith(low) or low.startswith(key):
                    hit = val
                    break
        apps.append({"name": v["name"], "conns": v["conns"],
                     "download": (hit["download"] if hit else None),
                     "upload": (hit["upload"] if hit else None),
                     "rules": [], "outbound": [], "hosts": sorted(v["hosts"])[:2]})
    apps.sort(key=lambda a: -((a["download"] or 0) + (a["upload"] or 0)))
    return apps


def _default_gateway():
    try:
        out = subprocess.run(["route", "-n", "get", "default"],
                             capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return ""
    m = re.search(r"gateway:\s*(\S+)", out)
    return m.group(1) if m else ""


def _active_tunnel():
    """当前默认路由是否走的 utun 隧道（系统 VPN / 其它代理的 TUN）。"""
    try:
        out = subprocess.run(["route", "-n", "get", "default"],
                             capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return None
    m = re.search(r"interface:\s*(\S+)", out)
    if not m or not m.group(1).startswith("utun"):
        return None
    iface = m.group(1)
    ip = ""
    try:
        cfg = subprocess.run(["ifconfig", iface], capture_output=True, text=True, timeout=5).stdout
        mm = re.search(r"inet (\d+\.\d+\.\d+\.\d+)", cfg)
        if mm:
            ip = mm.group(1)
    except Exception:
        pass
    return {"iface": iface, "ip": ip}


VPN_CLIENTS = [
    ("shadowrocket", "Shadowrocket"),
    ("atrust", "aTrust"),
    ("easyconnect", "EasyConnect"),
    ("forticlient", "FortiClient"),
    ("wireguard", "WireGuard"),
    ("tailscale", "Tailscale"),
    ("surge", "Surge"),
    ("clashx", "ClashX"),
    ("stash", "Stash"),
]


def _running_vpn_clients():
    """当前正在运行的 VPN 客户端（用于识别非托管的 NE 隧道）。"""
    try:
        out = subprocess.run(["ps", "-axo", "comm="], capture_output=True,
                             text=True, timeout=8).stdout.lower()
    except Exception:
        return []
    return [label for key, label in VPN_CLIENTS if key in out]


def list_system_vpns():
    """列出系统 VPN：scutil 优先，失败时回退到网络配置。"""
    if not IS_MAC:
        return []
    vpns = []
    seen = set()
    try:
        out = subprocess.run(["scutil", "--nc", "list"], capture_output=True,
                             text=True, timeout=10).stdout
        for line in out.splitlines():
            m = re.match(r'^\*?\s*\(([^)]+)\)\s+(\S+)\s+(\S+)\s+"([^"]+)"\s+\[([^\]]+)\]',
                         line.strip())
            if m:
                vpns.append({"status": m.group(1), "id": m.group(2), "type": m.group(3),
                             "name": m.group(4), "proto": m.group(5)})
                seen.add(m.group(4))
    except Exception:
        pass

    for svc in _prefs_vpn_services():
        if svc["name"] in seen:
            continue
        status = "Unknown"
        try:
            st = subprocess.run(["scutil", "--nc", "status", svc["name"]],
                                capture_output=True, text=True, timeout=5).stdout
            first = (st or "").strip().splitlines()
            if first and first[0].strip():
                status = first[0].strip()
        except Exception:
            pass
        entry = {"status": status, "id": svc["id"], "type": "VPN",
                 "name": svc["name"], "proto": svc["proto"]}
        if "/" in svc["proto"] and svc["proto"].split("/", 1)[0] == "VPN":
            entry["bundle"] = svc["proto"].split("/", 1)[1]
        vpns.append(entry)

    # 非托管隧道：客户端进程在跑 + 默认路由被 utun 接管 → 视为已连接
    clients = _running_vpn_clients()
    tunnel = _active_tunnel()
    for v in vpns:
        if v.get("status") == "Unknown" and tunnel:
            for label in clients:
                if label.lower() in v["name"].lower() or (v.get("bundle") or "").lower().find(label.lower()) >= 0:
                    v["status"] = "Connected (NE)"
                    v["managed"] = False
                    break
        if v.get("bundle"):
            v["managed"] = False
        else:
            v.setdefault("managed", True)
    return vpns


def vpn_tick(engine, cooldown=None):
    """检查一轮需要保持的 VPN，返回本轮尝试重连的名称列表。"""
    cooldown = cooldown if cooldown is not None else {}
    names = list(engine.cfg.get("vpn_keep") or [])
    if not names:
        return []
    try:
        current = {v["name"]: v["status"] for v in list_system_vpns()}
    except Exception:
        return []
    now = time.time()
    acted = []
    for name in names:
        status = current.get(name)
        if status is None or status == "Connected":
            cooldown.pop(name, None)
            continue
        if now - cooldown.get(name, 0) < 120:
            continue
        cooldown[name] = now
        res = vpn_action(name, "connect")
        detail = "成功" if res.get("ok") else ("失败：" + str(res.get("error") or res.get("output")))
        log("[VPN] %s 当前 %s，自动重连%s" % (name, status, detail))
        acted.append(name)
    return acted


def vpn_watchdog(engine):
    """定时检查「保持连接」的系统 VPN，断线自动重连。"""
    if not IS_MAC:
        return
    cooldown = {}
    while True:
        try:
            interval = max(15, int(engine.cfg.get("vpn_interval", 60)))
        except Exception:
            interval = 60
        time.sleep(interval)
        vpn_tick(engine, cooldown)


def build_vpn_mobileconfig(name, kind, server, account, password, secret):
    """生成 VPN 配置描述文件（.mobileconfig），由系统弹窗确认安装。"""
    import uuid as _uuid
    uid = str(_uuid.uuid4()).upper()
    payload = {
        "PayloadType": "com.apple.vpn.managed",
        "PayloadVersion": 1,
        "PayloadIdentifier": "com.autonode.vpn." + uid,
        "PayloadUUID": uid,
        "PayloadDisplayName": name,
        "UserDefinedName": name,
        "VPNType": kind,
    }
    if kind == "IKEv2":
        payload["IKEv2"] = {
            "RemoteAddress": server,
            "LocalIdentifier": account or server,
            "RemoteIdentifier": server,
            "AuthenticationMethod": "None",
            "ExtendedAuthEnabled": 1,
        }
        payload["PPP"] = {"AuthName": account or "", "AuthPassword": password or ""}
    else:
        payload["PPP"] = {
            "AuthName": account or "",
            "AuthPassword": password or "",
            "CommRemoteAddress": server,
        }
        payload["IPSec"] = {
            "AuthenticationMethod": "SharedSecret",
            "SharedSecret": (secret or "").encode("utf-8"),
        }
    root = {
        "PayloadType": "Configuration",
        "PayloadVersion": 1,
        "PayloadIdentifier": "com.autonode.profile." + uid,
        "PayloadUUID": str(_uuid.uuid4()).upper(),
        "PayloadDisplayName": name,
        "PayloadOrganization": "Autonode",
        "PayloadContent": [payload],
    }
    return plistlib.dumps(root)


def vpn_action(name, action):
    if not IS_MAC:
        return {"ok": False, "error": "系统 VPN 托管目前只支持 macOS"}
    if action not in ("connect", "disconnect"):
        return {"ok": False, "error": "unknown action"}
    if not name:
        return {"ok": False, "error": "缺少 VPN 名称"}
    cmd = ["scutil", "--nc", "start" if action == "connect" else "stop", name]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    ok = r.returncode == 0
    return {"ok": ok, "output": (r.stdout or r.stderr or "").strip()}


GITHUB_REPO = "shwenyu/Autonode"
LATEST_URL = "https://api.github.com/repos/%s/releases/latest" % GITHUB_REPO


def _ver_tuple(text):
    nums = re.findall(r"\d+", str(text or ""))
    return tuple(int(n) for n in nums[:3])


def check_update():
    req = urllib.request.Request(
        LATEST_URL,
        headers={"User-Agent": "Autonode/" + VERSION,
                 "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        return {"ok": False, "error": "查询失败：%s" % exc, "current": VERSION}
    latest = str(data.get("tag_name") or "").lstrip("v")
    assets = [{"name": a.get("name"), "url": a.get("browser_download_url"),
               "size": a.get("size")} for a in (data.get("assets") or [])]
    return {
        "ok": True,
        "current": VERSION,
        "latest": latest,
        "has_update": _ver_tuple(latest) > _ver_tuple(VERSION),
        "url": data.get("html_url"),
        "published": data.get("published_at"),
        "notes": (data.get("body") or "")[:2000],
        "assets": assets,
    }


ALLOWED_ASSET_HOSTS = ("github.com", "objects.githubusercontent.com",
                       "github-releases.githubusercontent.com")


def apply_update(asset_url, asset_name, mode="install"):
    if not asset_url or not asset_name:
        return {"ok": False, "error": "缺少下载地址"}
    parsed = urllib.parse.urlparse(asset_url)
    if parsed.scheme != "https" or parsed.netloc not in ALLOWED_ASSET_HOSTS:
        return {"ok": False, "error": "下载地址不在允许的域名内"}
    if not re.search(r"\.(pkg|zip)$", asset_name, re.I):
        return {"ok": False, "error": "只接受 pkg / zip 附件"}
    dest_dir = os.path.join(os.path.expanduser("~"), "Downloads")
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, os.path.basename(asset_name))
    try:
        req = urllib.request.Request(asset_url, headers={"User-Agent": "Autonode/" + VERSION})
        with urllib.request.urlopen(req, timeout=60) as resp, open(dest, "wb") as fh:
            shutil.copyfileobj(resp, fh)
    except Exception as exc:
        return {"ok": False, "error": "下载失败：%s" % exc}

    if IS_MAC and asset_name.lower().endswith(".pkg"):
        if mode == "install":
            script = 'do shell script "installer -pkg %s -target /" with administrator privileges' % dest.replace('"', '\\"')
            try:
                subprocess.Popen(["osascript", "-e", script])
                return {"ok": True, "mode": "install", "file": dest, "message": "已弹出管理员授权，确认后自动安装"}
            except Exception as exc:
                return {"ok": False, "error": "拉起安装失败：%s" % exc, "file": dest}
    subprocess.run(["open", dest], capture_output=True)
    return {"ok": True, "mode": "download", "file": dest, "message": "已下载并打开，请按提示完成安装"}


def live_apps():
    """按进程聚合当前连接，给出每个应用实际走的出口。"""
    ctx = controller_ctx(load_config())
    try:
        data = api(ctx, "GET", "/connections", timeout=10)
        cfg = api(ctx, "GET", "/configs", timeout=10)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    agg = {}
    for c in data.get("connections") or []:
        meta = c.get("metadata") or {}
        name = meta.get("process") or ""
        if not name:
            continue
        item = agg.setdefault(name, {"name": name, "path": meta.get("processPath") or "",
                                     "conns": 0, "upload": 0, "download": 0,
                                     "rules": set(), "outbound": set(), "hosts": set()})
        item["conns"] += 1
        item["upload"] += c.get("upload") or 0
        item["download"] += c.get("download") or 0
        if c.get("rule"):
            item["rules"].add("%s %s" % (c.get("rule"), c.get("rulePayload") or ""))
        chains = c.get("chains") or []
        if chains:
            item["outbound"].add(chains[0])
        if meta.get("host"):
            item["hosts"].add(meta["host"])
    apps = []
    for v in agg.values():
        apps.append({"name": v["name"], "path": v["path"], "conns": v["conns"],
                     "upload": v["upload"], "download": v["download"],
                     "rules": sorted(v["rules"])[:3], "outbound": sorted(v["outbound"]),
                     "hosts": sorted(v["hosts"])[:3]})
    apps.sort(key=lambda a: -(a["upload"] + a["download"]))
    tun = cfg.get("tun") or {}
    return {"ok": True, "apps": apps, "count": len(apps),
            "tun": bool(tun.get("enable")),
            "find_process_mode": cfg.get("find-process-mode") or "",
            "mode": cfg.get("mode") or ""}


def tun_state():
    ctx = controller_ctx(load_config())
    try:
        cfg = api(ctx, "GET", "/configs", timeout=10)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    tun = cfg.get("tun") or {}
    return {
        "ok": True,
        "enable": bool(tun.get("enable")),
        "stack": tun.get("stack") or "",
        "auto_route": bool(tun.get("auto-route")),
        "dns_hijack": tun.get("dns-hijack") or [],
        "mixed_port": cfg.get("mixed-port") or cfg.get("port"),
        "mode": cfg.get("mode"),
        "core": cfg.get("version") or "",
    }


def service_label():
    """找出本机安装的 LaunchAgent（本地/分发版本 label 可能不同）。"""
    for path in glob.glob(os.path.expanduser("~/Library/LaunchAgents/*autonode*.plist")):
        try:
            out = subprocess.run(["plutil", "-extract", "Label", "raw", "-o", "-", path],
                                 capture_output=True, text=True, timeout=5)
            label = (out.stdout or "").strip()
            if out.returncode == 0 and label:
                return path, label
        except Exception:
            continue
    return None, None


def service_control(action):
    """stop / restart 后台服务。用独立进程执行，避免把自己杀掉时请求中断。"""
    if not IS_MAC:
        # Windows/Linux：没有 launchd，直接退出进程；开机自启由快捷方式/启动项决定
        if action == "stop":
            threading.Timer(0.5, lambda: os._exit(0)).start()
        return {"ok": True, "action": action, "note": "no-launchd"}

    plist, label = service_label()
    if not label:
        return {"ok": False, "error": "找不到 LaunchAgent（可能不是用安装脚本装的）"}
    uid = os.getuid()
    domain = "gui/%d/%s" % (uid, label)
    gui_domain = "gui/%d" % uid
    record_op("service", action, {"label": label})

    def _run():
        time.sleep(1.2)
        if action == "restart":
            r = subprocess.run(["launchctl", "kickstart", "-k", domain],
                               capture_output=True, timeout=20)
            if r.returncode == 0:
                log("[服务] 已通过 kickstart 重启")
                return
            log("[服务] kickstart 失败（rc=%d），尝试 bootstrap" % r.returncode)
            b = subprocess.run(["launchctl", "bootstrap", gui_domain, plist],
                               capture_output=True, timeout=25)
            if b.returncode == 0:
                log("[服务] 已通过 bootstrap 启动")
            else:
                log("[服务] bootstrap 失败：%s" % (b.stderr or b"")[:160].decode("utf-8", "ignore"))
            return
        subprocess.run(["launchctl", "bootout", domain],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)

    threading.Thread(target=_run, daemon=True).start()
    return {"ok": True, "label": label, "action": action}


IS_WIN = platform.system() == "Windows"
IS_MAC = platform.system() == "Darwin"


def restart_verge():
    """让 Verge 重新生成配置并拉起内核（内核是 root 进程，只能由它自己重启）。"""
    if IS_WIN:
        subprocess.run(["taskkill", "/IM", "Clash Verge.exe", "/F"], capture_output=True)
        time.sleep(2)
        try:
            os.startfile("clash-verge://")   # 由协议拉起客户端
        except Exception:
            pass
        return True
    subprocess.run(["pkill", "-TERM", "-f", "Clash Verge.app/Contents/MacOS/clash-verge"],
                   check=False)
    time.sleep(2)
    r = subprocess.run(["open", "-b", "io.github.clash-verge-rev.clash-verge-rev"], check=False)
    if r.returncode != 0:
        subprocess.run(["open", "-a", "Clash Verge"], check=False)
    return True


def fetch_subscription(url, timeout=25):
    """拉一次订阅做校验，返回 (ok, info)。"""
    import urllib.request
    if not re.match(r"^https?://", url or ""):
        return False, {"error": "只支持 http/https 链接"}

    # 先走本地代理（多半已开着），失败再直连
    for proxy in ("http://127.0.0.1:7897", None):
        try:
            handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy})] if proxy else []
            opener = urllib.request.build_opener(*handlers)
            req = urllib.request.Request(url, headers={
                "User-Agent": "clash-verge/v2.5.10",
                "Accept": "*/*",
            })
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read(400000)
                text = raw.decode("utf-8", "ignore")
                looks = ("proxies:" in text) or ("proxy-groups:" in text)
                return True, {
                    "status": resp.status,
                    "size": len(raw),
                    "clash": looks,
                    "via": proxy or "direct",
                    "head": text[:120].replace("\n", " "),
                }
        except Exception as exc:
            last = str(exc)
    return False, {"error": last}


def rescan_groups(engine):
    """重新扫描代理组，把新出现的分组加进来（订阅导入后调用）。"""
    engine.controller = detect_controller(engine.cfg) or {}
    found = engine._bootstrap_groups()
    known = {g.get("group") for g in engine.cfg.get("groups", [])}
    added = []
    next_id = 1 + max([int(g["id"][1:]) for g in engine.cfg["groups"]
                       if g["id"].startswith("g") and g["id"][1:].isdigit()] or [0])
    # 只补「主分组」：名字里带 手动 / AI / 选择 的，最多 2 个，
    # 避免把国外流媒体、Discord 这类细分分组也纳管。
    def primary(g):
        label = g.get("label", "")
        return ("手动" in label) or ("AI" in label.upper()) or ("选择" in label)

    for g in [x for x in found if primary(x)][:2]:
        if g["group"] in known:
            continue
        g["id"] = "g%d" % next_id
        next_id += 1
        engine.cfg["groups"].append(g)
        runner = Runner(engine, g)
        engine.runners[g["id"]] = runner
        threading.Thread(target=runner.loop, daemon=True).start()
        added.append(g["label"])
    if added:
        save_config(engine.cfg)
        log("重新扫描：新增分组 %s" % "、".join(added))
    return added


def log(msg):
    os.makedirs(BASE_DIR, exist_ok=True)
    try:
        if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > LOG_MAX_BYTES:
            os.replace(LOG_FILE, LOG_FILE + ".1")
    except OSError:
        pass
    line = "[%s] %s\n" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError:
        pass


def fmt_ms(value):
    return "%dms" % value if isinstance(value, int) and value > 0 else "-"


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path, timeout=10):
        super().__init__("localhost", timeout=timeout)
        self._unix_path = path

    def connect(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._unix_path)
        self.sock = sock


def controller_ctx(cfg):
    """把配置里的控制器信息转成统一描述：unix socket 或 TCP。"""
    unix = cfg.get("socket") or ""
    if unix and os.path.exists(unix):
        return {"unix": unix, "secret": cfg.get("api_secret", "")}
    return {"host": cfg.get("api_host", "127.0.0.1"),
            "port": int(cfg.get("api_port", 9090)),
            "secret": cfg.get("api_secret", "")}


def detect_controller(cfg):
    """先找 Clash Verge 的 unix socket，再试各客户端的常见控制端口。"""
    path = detect_socket(cfg.get("socket", ""))
    if path:
        cfg["socket"] = path
        return {"kind": "unix", "target": path}
    for port in (cfg.get("api_port") or 9090, 9097, 9091, 9099, 9093, 6170):
        ctx = {"host": "127.0.0.1", "port": int(port), "secret": cfg.get("api_secret", "")}
        try:
            info = api(ctx, "GET", "/version", timeout=2)
            if info.get("version"):
                cfg["api_port"] = int(port)
                return {"kind": "tcp", "target": "127.0.0.1:%d" % int(port),
                        "version": info.get("version")}
        except Exception:
            continue
    return None


def api(ctx, method, path, payload=None, timeout=90):
    secret = ctx.get("secret") or ""
    if ctx.get("unix"):
        conn = UnixHTTPConnection(ctx["unix"], timeout=timeout)
    else:
        conn = http.client.HTTPConnection(ctx.get("host", "127.0.0.1"),
                                          int(ctx.get("port", 9090)), timeout=timeout)
    try:
        body = None
        headers = {}
        if secret:
            headers["Authorization"] = "Bearer " + secret
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        if resp.status >= 400:
            raise RuntimeError("%s %s -> HTTP %s %s" % (method, path, resp.status, raw[:200]))
        return json.loads(raw) if raw else {}
    finally:
        conn.close()


# ------------------------------------------------------------------ 选优

def is_node(name):
    return not any(k in name for k in EXCLUDE_KEYWORDS)


def region_priority(name, regions):
    region = detect_region(name)
    if region is None:
        if REGION_UNKNOWN in regions:
            return len(regions), REGION_UNKNOWN
        return None
    if region in regions:
        return regions.index(region), region
    return None


def probe_delay(ctx, node, url, timeout_ms):
    path = "/proxies/%s/delay?url=%s&timeout=%d" % (
        urllib.parse.quote(node, safe=""),
        urllib.parse.quote(url, safe=""),
        int(timeout_ms),
    )
    try:
        res = api(ctx, "GET", path, timeout=int(timeout_ms) / 1000.0 + 6)
        delay = res.get("delay")
        return delay if isinstance(delay, int) and delay > 0 else None
    except Exception:
        return None


def evaluate(ctx, g):
    """两阶段筛选：先全量中性测速，再对前 N 名做目标验证。"""
    group_path = "/proxies/%s" % urllib.parse.quote(g["group"], safe="")
    group = api(ctx, "GET", group_path, timeout=10)
    all_nodes = group.get("all") or []
    current = group.get("now") or ""

    nodes = [n for n in all_nodes if is_node(n)]
    excl = [str(k).lower() for k in (g.get("exclude_keywords") or []) if str(k).strip()]
    excluded = 0
    if excl:
        kept = []
        for n in nodes:
            low = n.lower()
            if any(k in low for k in excl):
                excluded += 1
            else:
                kept.append(n)
        nodes = kept
    pinned = (g.get("pinned_node") or "").strip()
    if pinned and pinned in all_nodes and pinned not in nodes:
        nodes.append(pinned)          # 钉住的节点不受排除词影响
    targets = [n for n in nodes if region_priority(n, g["regions"]) is not None or n == pinned]
    stats = {"all": len(all_nodes), "nodes": len(nodes), "region": len(targets),
             "probed": 0, "verify_failed": 0, "excluded": excluded}

    delays = {}

    def probe(name):
        return name, probe_delay(ctx, name, g["test_url"], g["timeout_ms"])

    with concurrent.futures.ThreadPoolExecutor(max_workers=int(g["max_workers"])) as pool:
        for name, ms in pool.map(probe, targets):
            if ms:
                delays[name] = ms

    candidates = []
    for name, ms in delays.items():
        pri, region = region_priority(name, g["regions"]) or (999, "未知")
        candidates.append({"name": name, "region": region, "priority": pri,
                           "ms": ms, "verify_ms": None})
    candidates.sort(key=lambda x: (x["ms"], x["priority"]))
    stats["probed"] = len(candidates)
    if pinned:
        # 钉住的节点排到最前；测速失败也保留（可能是测速地址被该节点屏蔽）
        cand = next((c for c in candidates if c["name"] == pinned), None)
        if cand is None and pinned in all_nodes:
            cand = {"name": pinned, "region": "未知", "priority": 999,
                    "ms": 9999, "verify_ms": None}
            candidates.append(cand)
        if cand is not None:
            candidates = [cand] + [c for c in candidates if c is not cand]

    # 第二阶段：目标验证
    # 关键：必须**串行**探测。同一出口 IP 并发打 chatgpt.com 会被 Cloudflare 判为异常
    # （实测 3 并发全部失败，逐个间隔 3 秒则 3/3 成功）。
    # lazy（默认）：先验证当前节点，合格就收工；不合格才逐个验证候选，命中即停。
    if g.get("verify_url") and int(g.get("verify_top", 0)) > 0:
        mode = g.get("verify_mode", "lazy")
        good_ms = int(g.get("verify_good_ms", 2000))
        vtimeout = g.get("verify_timeout_ms", 8000)
        verify_gap = float(g.get("verify_gap_seconds", 1.5))

        cur_v = None
        if current and is_node(current) and (not pinned or current == pinned):
            cur_v = probe_delay(ctx, current, g["verify_url"], vtimeout)
            if mode == "lazy" and cur_v and cur_v <= good_ms:
                for c in candidates:
                    if c["name"] == current:
                        c["verify_ms"] = cur_v
                return current, delays.get(current), candidates, "current-good", len(targets), stats
            time.sleep(verify_gap)

        shortlist = candidates[:int(g["verify_top"])]
        good = []
        for c in shortlist:
            if c["name"] == current:
                c["verify_ms"] = cur_v
            else:
                c["verify_ms"] = probe_delay(ctx, c["name"], g["verify_url"], vtimeout)
            if c["verify_ms"]:
                good.append(c)
                if c["verify_ms"] <= good_ms:
                    break  # 已经足够好，不再多打
            time.sleep(verify_gap)

        if good:
            good.sort(key=lambda x: x["verify_ms"])
            rest = [c for c in candidates if c not in shortlist]
            candidates = good + rest
        else:
            stats["verify_failed"] = max(0, len(shortlist) - len(good))
            return current, delays.get(current), candidates, "verify-all-failed", len(targets), stats

    return current, delays.get(current), candidates, None, len(targets), stats


def _filter_hint(stats):
    """把"为什么一个可用节点都没有"翻译成人话。"""
    all_n = stats.get("all", 0)
    nodes = stats.get("nodes", 0)
    region = stats.get("region", 0)
    probed = stats.get("probed", 0)
    parts = []
    if stats.get("excluded"):
        parts.append("关键词排除 %d" % stats["excluded"])
    if all_n - nodes - stats.get("excluded", 0):
        parts.append("非节点 %d" % (all_n - nodes - stats.get("excluded", 0)))
    if nodes - region:
        parts.append("地区不匹配 %d" % (nodes - region))
    if region - probed:
        parts.append("测速失败 %d" % (region - probed))
    return "共 %d：%s" % (all_n, "，".join(parts)) if parts else "共 %d" % all_n


def run_group(engine, g, dry_run=False, runner=None):
    ctx = controller_ctx(engine.cfg)
    epoch = runner.manual_epoch if runner is not None else 0
    start_epoch = getattr(engine, "epoch", 0)
    start_sub = current_subscription().get("uid", "")
    res = {"at": datetime.now().strftime("%H:%M:%S"), "group": g["label"], "id": g["id"]}

    def _stale():
        if getattr(engine, "epoch", start_epoch) != start_epoch:
            return "运行上下文已变化（订阅/配置更新），本轮结果作废"
        if current_subscription().get("uid", "") != start_sub:
            return "当前订阅已切换，本轮结果作废"
        return ""

    if not (ctx.get("unix") or ctx.get("host")):
        res.update(action="skip", message="Clash 未运行（找不到控制端口）")
        log("[%s] 跳过：找不到 Clash 控制端口" % g["label"])
        return res

    try:
        try:
            current, current_ms, candidates, flag, total_nodes, stats = evaluate(ctx, g)
        except Exception as exc:
            msg = str(exc)
            if "404" in msg or "Resource not found" in msg:
                msg = "绑定分组「%s」在当前订阅中不存在，请在分组卡片点「重新绑定」" % g["group"]
            res.update(action="skip", message=msg)
            log("[%s] %s" % (g["label"], msg))
            return res
    except Exception as exc:
        res.update(action="error", message=str(exc))
        log("[%s] 测速失败 %s" % (g["label"], exc))
        return res

    res.update(current=current, current_ms=current_ms,
               candidates=[{k: v for k, v in c.items() if k != "priority"} for c in candidates[:40]],
               total=len(candidates))

    # 钉住且已在该节点：严格保持不变，即使目标验证临时失败也不切换
    _pin_strict = (g.get("pinned_node") or "").strip()
    if _pin_strict and current == _pin_strict:
        if runner is not None:
            runner.override_node = ""
            runner.override_until = 0.0
        msg = "已钉住 %s，保持不变（不自动切换）" % _pin_strict
        res.update(action="keep", message=msg, best=_pin_strict, best_ms=current_ms)
        log("[%s] %s" % (g["label"], msg))
        return res
    if (_pin_strict and runner is not None
            and getattr(runner, "override_node", "") == current
            and time.time() < getattr(runner, "override_until", 0.0)):
        msg = "钉住节点 %s 暂不可用，临时使用备用 %s" % (_pin_strict, current)
        res.update(action="keep", message=msg, best=current, best_ms=current_ms)
        log("[%s] %s" % (g["label"], msg))
        return res

    def _is_excluded(name):
        low = str(name or "").lower()
        return any(str(k).lower() in low
                   for k in (g.get("exclude_keywords") or []) if str(k).strip())

    _override_ok = bool(runner is not None and _pin_strict
                        and getattr(runner, "override_node", "") == current
                        and time.time() < getattr(runner, "override_until", 0.0))
    if (flag == "current-good" and not _is_excluded(current)
            and (not _pin_strict or current == _pin_strict or _override_ok)):
        cur_v = None
        for c in candidates:
            if c["name"] == current:
                cur_v = c.get("verify_ms")
                break
        msg = "当前节点 %s 验证通过（%s），保持不动" % (current, fmt_ms(cur_v or current_ms))
        res.update(action="keep", message=msg, best=current, best_ms=cur_v or current_ms)
        log("[%s] %s" % (g["label"], msg))
        return res

    if flag == "verify-all-failed":
        if _pin_strict:
            # 钉住模式下目标验证失败也不换节点；若还没在钉住节点上就先切回去
            if current != _pin_strict and any(c["name"] == _pin_strict for c in candidates):
                try:
                    api(ctx, "PUT", "/proxies/%s" % urllib.parse.quote(g["group"], safe=""),
                        {"name": _pin_strict}, timeout=10)
                    msg = "验证暂不通过，切回钉住节点 %s" % _pin_strict
                    res.update(action="switch", message=msg, best=_pin_strict,
                               current=_pin_strict)
                    log("[%s] %s" % (g["label"], msg))
                    return res
                except Exception:
                    pass
            msg = "钉住节点 %s 验证暂不通过，保持 %s 不动" % (_pin_strict, current or "-")
            res.update(action="skip", message=msg)
            log("[%s] %s" % (g["label"], msg))
            return res
        # 目标站点全都不通时，如果当前节点连基础测速都没响应，说明它已经死了，
        # 此时回退到基础延迟最好的节点，总比守着一个死节点强。
        if current_ms is None and candidates:
            fallback = candidates[0]

            stale_msg = _stale()
            if stale_msg:
                res.update(action="skip", message=stale_msg)
                log("[%s] %s" % (g["label"], stale_msg))
                return res

            if dry_run:
                msg = "DRY-RUN 将回退 %s -> %s (%s)" % (
                    current or "-", fallback["name"], fmt_ms(fallback["ms"]))
                res.update(action="dry-run", message=msg,
                           best=fallback["name"], best_ms=fallback["ms"])
                log("[%s] %s" % (g["label"], msg))
                return res

            if runner is not None and runner.manual_epoch != epoch:
                msg = "检测到手动切换，放弃回退"
                res.update(action="skip", message=msg)
                log("[%s] %s" % (g["label"], msg))
                return res

            try:
                api(ctx, "PUT", "/proxies/%s" % urllib.parse.quote(g["group"], safe=""),
                    {"name": fallback["name"]}, timeout=10)
                msg = "目标验证全失败且当前节点无响应，回退到 %s (%s)" % (
                    fallback["name"], fmt_ms(fallback["ms"]))
                res.update(action="switch", message=msg, best=fallback["name"],
                           best_ms=fallback["ms"], current=fallback["name"],
                           current_ms=fallback["ms"])
                log("[%s] %s" % (g["label"], msg))
                return res
            except Exception as exc:
                log("[%s] 回退切换失败：%s" % (g["label"], exc))

        msg = "候选节点全部未通过目标验证，保持 %s 不动" % (current or "-")
        res.update(action="skip", message=msg)
        log("[%s] %s" % (g["label"], msg))
        return res

    # 阈值按池子大小自适应：小订阅（<6 个）不应因为挂一个节点就永远不切
    floor = int(g["min_healthy"])
    if total_nodes:
        floor = min(floor, max(1, total_nodes // 2))
        if total_nodes <= 2:
            floor = 1
    current_dead = current_ms is None
    # 钉住的节点可以绕过最小可用数量限制（活跃池很小的时候也要能切过去）
    _pin = (g.get("pinned_node") or "").strip()
    _pin_cand = any(c["name"] == _pin for c in candidates) if _pin else False
    _pin_pending = bool(_pin and current != _pin and _pin_cand)
    if len(candidates) < floor and not (current_dead and candidates) and not _pin_pending:
        msg = "可用节点仅 %d 个（阈值 %d，共 %d），不切换" % (
            len(candidates), floor, total_nodes or len(candidates))
        if not candidates and stats.get("all"):
            msg += " · " + _filter_hint(stats)
        res.update(action="skip", message=msg)
        log("[%s] %s" % (g["label"], msg))
        return res

    pin = (g.get("pinned_node") or "").strip()
    best = candidates[0]
    if pin:
        best = next((c for c in candidates if c["name"] == pin), best)
    best_score = best["verify_ms"] or best["ms"]

    cur_verify = None
    for c in candidates:
        if c["name"] == current:
            cur_verify = c["verify_ms"]
            break
    cur_score = cur_verify or current_ms

    verify_on = bool(g.get("verify_url")) and int(g.get("verify_top", 0)) > 0

    # 钉住的节点本身验证不通过时不要切过去，先守住当前可用节点
    if verify_on and pin and best.get("name") == pin and not best.get("verify_ms"):
        msg = "钉住节点 %s 未通过目标验证，保持当前 %s" % (pin, current or "-")
        res.update(action="skip", message=msg)
        log("[%s] %s" % (g["label"], msg))
        return res
    if verify_on:
        # 验证模式下必须同类比较：当前节点没通过验证（None）就视为不可用
        keep = (
            cur_verify is not None
            and best.get("verify_ms") is not None
            and cur_verify <= best["verify_ms"] * float(g["keep_factor"]) + int(g["keep_offset_ms"])
        )
        cur_score = cur_verify
    else:
        keep = (
            is_node(current)
            and region_priority(current, g["regions"]) is not None
            and isinstance(cur_score, int) and cur_score > 0
            and cur_score <= best_score * float(g["keep_factor"]) + int(g["keep_offset_ms"])
        )

    tag = "[%s] " % g["label"]
    if keep and _is_excluded(current):
        keep = False
    if pin and current != pin:
        keep = False
    if keep:
        msg = "保持 %s (%s)，最优 %s (%s)" % (current, fmt_ms(cur_score), best["name"], fmt_ms(best_score))
        res.update(action="keep", message=msg, best=best["name"], best_ms=best_score)
        log(tag + msg)
        return res

    stale_msg = _stale()
    if stale_msg:
        res.update(action="skip", message=stale_msg)
        log(tag + stale_msg)
        return res

    if dry_run:
        msg = "DRY-RUN 将切换 %s (%s) -> %s (%s)" % (current or "-", fmt_ms(cur_score),
                                                       best["name"], fmt_ms(best_score))
        res.update(action="dry-run", message=msg, best=best["name"], best_ms=best_score)
        log(tag + msg)
        return res

    if runner is not None and runner.manual_epoch != epoch:
        msg = "检测到手动切换，放弃本轮自动切换"
        res.update(action="skip", message=msg)
        log("[%s] %s" % (g["label"], msg))
        return res

    try:
        api(ctx, "PUT", "/proxies/%s" % urllib.parse.quote(g["group"], safe=""),
            {"name": best["name"]}, timeout=10)
    except Exception as exc:
        res.update(action="error", message="切换失败: %s" % exc)
        log(tag + "切换失败 %s -> %s : %s" % (current, best["name"], exc))
        return res

    msg = "切换 %s (%s) -> %s (%s) [%s]" % (current or "-", fmt_ms(cur_score),
                                            best["name"], fmt_ms(best_score), best["region"])
    res.update(action="switch", message=msg, best=best["name"], best_ms=best_score,
               current=best["name"], current_ms=best_score)
    log(tag + msg)
    return res


def switch_group_node(engine, gid, name):
    """手动把某个分组切到指定节点，并在 hold 时间内禁止自动切换。"""
    runner = engine.group(gid)
    if not runner:
        return {"ok": False, "error": "unknown group"}
    runner.manual_epoch += 1
    ctx = controller_ctx(engine.cfg)
    try:
        api(ctx, "PUT", "/proxies/%s" % urllib.parse.quote(runner.cfg["group"], safe=""),
            {"name": name}, timeout=10)
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    hold = int(runner.cfg.get("manual_hold_seconds", 1800))
    runner.hold_until = time.time() + hold
    runner.status["current"] = name
    runner.status["current_ms"] = None
    runner.status["last_detail"] = {
        "action": "manual",
        "at": datetime.now().strftime("%H:%M:%S"),
        "message": "手动切换到 %s，锁定 %d 分钟" % (name, hold // 60),
    }
    log("[%s] 手动切换到 %s（锁定 %d 分钟）"
        % (runner.cfg.get("label", gid), name, hold // 60))
    return {"ok": True, "hold_seconds": hold}


def site_check(engine, gid, url, top=12):
    """按需诊断：某个网址在哪些节点上能打开（不会常驻轮询）。"""
    runner = engine.group(gid)
    if not runner:
        engine.site = {"running": False, "url": url, "gid": gid, "results": [],
                       "error": "unknown group"}
        return
    ctx = controller_ctx(engine.cfg)
    g = runner.cfg
    engine.site = {"running": True, "url": url, "gid": gid, "results": [], "error": None}
    try:
        _p = resolve_path(engine, url)
        _m = _p.get("matched") or {}
        engine.site["route"] = {
            "outbound": _p.get("outbound"),
            "chain": _p.get("chain") or [],
            "rule": {"index": _m.get("index"), "type": _m.get("type"),
                     "payload": _m.get("payload")},
        }
    except Exception:
        engine.site["route"] = None

    try:
        data = api(ctx, "GET", "/proxies/%s" % urllib.parse.quote(g["group"], safe=""), timeout=10)
        all_nodes = [n for n in (data.get("all") or []) if is_node(n)]
        current = data.get("now") or ""

        # 优先复用上一轮已知的延迟排行，避免每次都对上百个节点做全量测速
        cached = [c.get("name") for c in (runner.status.get("candidates") or [])
                  if c.get("name") in all_nodes]
        delays = {}

        if len(cached) >= 4:
            ranked = cached
        else:
            def warm(name):
                return name, probe_delay(ctx, name, "https://www.gstatic.com/generate_204", 2000)

            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                for name, ms in pool.map(warm, all_nodes[:60]):
                    if ms:
                        delays[name] = ms
            ranked = sorted(delays, key=lambda n: delays[n])

        shortlist = ([current] if current else []) + \
                    [n for n in ranked if n != current][:max(1, top - 1)]

        results = []
        for idx, name in enumerate(shortlist):
            ms = probe_delay(ctx, name, url, 8000)
            results.append({"name": name, "ms": ms, "warm": delays.get(name)})
            engine.site["results"] = results
            engine.site["progress"] = "%d/%d" % (idx + 1, len(shortlist))
            time.sleep(1)
    except Exception as exc:
        engine.site["error"] = str(exc)
    finally:
        engine.site["running"] = False


# ------------------------------------------------------------------ 引擎

class Runner(object):
    def __init__(self, engine, gcfg):
        self.engine = engine
        self.cfg = gcfg
        self.lock = threading.Lock()
        self.status = {"running": False, "last_run": None,
                       "last_detail": {"action": "none", "message": "尚未运行"}}
        self.next_at = time.time()
        self.hold_until = 0.0
        self.manual_epoch = 0
        self.override_node = ""
        self.override_until = 0.0

    def loop(self):
        while not self.engine.stopped:
            now = time.time()
            if (self.cfg.get("enabled") and now >= self.next_at
                    and now >= self.hold_until):
                self.run(block=True)
                self.next_at = time.time() + int(self.cfg["interval_seconds"])
            time.sleep(1)

    def run(self, block=False):
        def job():
            if not self.lock.acquire(blocking=False):
                return
            try:
                self.status["running"] = True
                epoch = self.manual_epoch
                res = run_group(self.engine, self.cfg, runner=self)
                if self.manual_epoch != epoch:
                    return
                self.status["last_detail"] = res
                self.status["last_run"] = res.get("at")
                self.status["current"] = res.get("current")
                self.status["current_ms"] = res.get("current_ms")
                self.status["candidates"] = res.get("candidates", [])
            except Exception as exc:
                self.status["last_detail"] = {"action": "error", "message": str(exc),
                                              "at": datetime.now().strftime("%H:%M:%S")}
            finally:
                self.status["running"] = False
                self.lock.release()

        if block:
            job()
        else:
            threading.Thread(target=job, daemon=True).start()
        self.next_at = time.time() + int(self.cfg["interval_seconds"])

    def snapshot(self):
        st = dict(self.status)
        st["config"] = self.cfg
        st["hold_remaining"] = max(0, int(self.hold_until - time.time()))
        return st


class Engine(object):
    def __init__(self):
        self.cfg = load_config()
        self.cfg["clash_dir"] = self.cfg.get("clash_dir") or detect_clash_dir()
        self.controller = detect_controller(self.cfg) or {}
        self.epoch = 1
        self.last_ctl_ok = 0.0
        self.cfg.setdefault("config_revision", 1)
        self.cfg.setdefault("schema_version", 2)
        refresh_region_state(self.cfg, load_profile_servers(self.cfg.get("clash_dir")))
        self.stopped = False
        self.site = {"running": False, "url": "", "results": []}
        if not self.cfg.get("groups"):
            self.cfg["groups"] = self._bootstrap_groups()
        save_config(self.cfg)
        self.runners = {}
        for g in self.cfg["groups"]:
            self.runners[g["id"]] = Runner(self, g)
        self._started = False

    def bump_epoch(self, reason):
        self.epoch += 1
        record_op("epoch", "bumped", {"reason": reason, "epoch": self.epoch})
        return self.epoch

    def add_group(self, name):
        name = (name or "").strip()
        if not name or name.upper() == "GLOBAL":
            return None
        if any(g.get("group") == name for g in self.cfg["groups"]):
            return None
        next_id = 1 + max([int(g["id"][1:]) for g in self.cfg["groups"]
                           if g["id"].startswith("g") and g["id"][1:].isdigit()] or [0])
        g = _normalize_group({"id": "g%d" % next_id, "label": name, "group": name,
                              "enabled": True, "interval_seconds": 900})
        self.cfg["groups"].append(g)
        save_config(self.cfg)
        runner = Runner(self, g)
        self.runners[g["id"]] = runner
        threading.Thread(target=runner.loop, daemon=True).start()
        log("新增分组：%s" % name)
        return g

    def remove_group(self, gid):
        for idx, g in enumerate(self.cfg["groups"]):
            if g["id"] != gid:
                continue
            self.cfg["groups"].pop(idx)
            save_config(self.cfg)
            runner = self.runners.pop(gid, None)
            if runner:
                runner.cfg["enabled"] = False
            log("移除分组：%s" % g.get("label", gid))
            return True
        return False

    def _bootstrap_groups(self):
        """首次运行时自动发现可管理的选择器分组。"""
        ctx = controller_ctx(self.cfg)
        try:
            data = api(ctx, "GET", "/proxies", timeout=5).get("proxies", {})
        except Exception:
            return []
        names = []
        for name, info in data.items():
            if info.get("type") != "Selector":
                continue
            if name.upper() == "GLOBAL":
                continue
            if (info.get("now") or "").upper() in ("DIRECT", "REJECT"):
                continue          # 本来就是直连的分组（国内网站/苹果服务等）不用管
            names.append(name)

        def score(n):
            s = 0
            if "手动" in n:
                s -= 10
            if "AI" in n.upper():
                s -= 8
            if "选择" in n:
                s -= 5
            return s

        order = list(data)
        names.sort(key=lambda n: (score(n), order.index(n)))

        groups = []
        for name in names[:6]:
            groups.append(_normalize_group({
                "id": "g%d" % (len(groups) + 1),
                "label": name,
                "group": name,
                "enabled": True,
                "interval_seconds": 900,
            }))
        return groups

    def start(self):
        if self._started:
            return
        self._started = True
        for r in self.runners.values():
            threading.Thread(target=r.loop, daemon=True).start()
        threading.Thread(target=self._watch_env, daemon=True).start()

    def _watch_env(self):
        """Clash 后启动 / 首次安装时，自动探测分组并接管。"""
        while not self.stopped:
            if not self.runners:
                self.controller = detect_controller(self.cfg) or {}
                groups = self._bootstrap_groups()
                if groups:
                    self.cfg["groups"] = groups
                    save_config(self.cfg)
                    for g in groups:
                        runner = Runner(self, g)
                        self.runners[g["id"]] = runner
                        threading.Thread(target=runner.loop, daemon=True).start()
                    log("自动发现 %d 个分组：%s" % (len(groups),
                                                "、".join(g["label"] for g in groups)))
            time.sleep(10)

    def group(self, gid):
        return self.runners.get(gid)

    def update_group(self, gid, patch):
        cfg = json.loads(json.dumps(self.cfg))
        for g in cfg["groups"]:
            if g["id"] != gid:
                continue
            if isinstance(patch, dict) and patch.get("profile"):
                apply_selection_profile(g, str(patch["profile"]))
            for key in ("enabled", "group", "label", "interval_seconds", "min_healthy",
                        "keep_factor", "keep_offset_ms", "max_workers", "test_url",
                        "verify_url", "verify_top", "timeout_ms", "regions",
                        "verify_mode", "verify_good_ms", "manual_hold_seconds", "role", "profile", "exclude_keywords", "pinned_node"):
                if key not in patch:
                    continue
                try:
                    g[key] = patch[key]
                    _normalize_group(dict(g))   # 先校验能否归一化
                except Exception:
                    g.pop(key, None)
            try:
                g = _normalize_group(g)
            except Exception:
                continue
            for i, item in enumerate(cfg["groups"]):
                if item["id"] == gid:
                    cfg["groups"][i] = g
            self.cfg = cfg
            save_config(cfg)
            runner = self.runners.get(gid)
            if runner:
                runner.cfg = g
                runner.next_at = time.time() + int(g["interval_seconds"])
            log("[%s] 配置已更新：间隔 %ss，地区 %s，防抖 %.2f +%dms，验证 %d 个"
                % (g["label"], g["interval_seconds"], ",".join(g["regions"]),
                   float(g["keep_factor"]), int(g["keep_offset_ms"]), int(g.get("verify_top") or 0)))
            return g
        return None


# ------------------------------------------------------------------ 网页

PAGE = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Autonode</title>
<style>
:root{
  --page:#f7f8fa; --card:#ffffff; --side:#ffffff;
  --line:#eef0f3; --line-soft:#f4f5f7;
  --text:#111111; --text-2:#5b6169; --text-3:#767b83;
  --accent:#111111;
  --ok:#0f7b3f; --ok-bg:#eefaf2;
  --warn:#9a5b00; --warn-bg:#fdf6e9;
  --bad:#b3261e; --bad-bg:#fdeeed;
  --radius:10px;
  --shadow:0 1px 2px rgba(17,17,17,.04),0 4px 16px rgba(17,17,17,.04);
}
*{box-sizing:border-box}
button{white-space:nowrap}
[hidden]{display:none!important}
html,body{height:100%}
body{margin:0;background:var(--page);color:var(--text);
  font:14px/1.55 -apple-system,BlinkMacSystemFont,"SF Pro Text","PingFang SC",sans-serif;
  -webkit-font-smoothing:antialiased}
a{color:inherit}

/* 外壳 */
.shell{display:grid;grid-template-columns:232px minmax(0,1fr);min-height:100vh}
.side{background:var(--side);padding:22px 14px 16px;display:flex;flex-direction:column;
  position:sticky;top:0;height:100vh}
.brand{display:flex;align-items:center;gap:10px;padding:0 8px 22px}
.logo{width:28px;height:28px;border-radius:8px;background:#111;color:#fff;
  display:grid;place-items:center;font-weight:700;font-size:14px}
.bname{font-weight:600;font-size:14px;letter-spacing:-.01em}
.bmeta{font-size:11px;color:var(--text-3);margin-top:1px}

/* 导航分组 */
.navwrap{display:flex;flex-direction:column;gap:10px}
.navtop{display:flex;align-items:center;gap:9px;width:100%;justify-content:flex-start;
  padding:10px 10px;border:0;border-radius:8px;background:transparent;color:var(--text-2);
  font-size:13px;font-weight:450;cursor:pointer;transition:background .18s,color .18s}
.navtop svg{width:16px;height:16px;stroke:currentColor;fill:none;stroke-width:1.6;
  stroke-linecap:round;stroke-linejoin:round;opacity:.85}
.navtop:hover{background:#fafbfc;color:var(--text)}
.navtop.on{background:#f3f4f6;color:var(--text);font-weight:600}
.navgroup{display:flex;flex-direction:column}
.navhead{display:flex;align-items:center;justify-content:space-between;width:100%;
  padding:6px 10px;border:0;background:transparent;color:var(--text-3);
  font-size:11.5px;font-weight:500;letter-spacing:.02em;cursor:pointer;border-radius:8px}
.navhead:hover{color:var(--text-2);background:#fafbfc}
.navhead svg{width:13px;height:13px;stroke:currentColor;fill:none;stroke-width:1.8;
  stroke-linecap:round;stroke-linejoin:round;transition:transform .22s ease}
.navgroup.collapsed .navhead svg{transform:rotate(-90deg)}
.navgroup.collapsed .navsub{display:none}
.navsub{display:flex;flex-direction:column;gap:1px;margin-left:15px;padding-left:11px;
  border-left:1px solid var(--line);margin-top:2px}
.navsub button{display:flex;align-items:center;gap:9px;width:100%;justify-content:flex-start;
  padding:9px 10px;border:0;border-radius:8px;background:transparent;color:var(--text-2);
  font-size:13px;font-weight:450;cursor:pointer;transition:background .18s,color .18s}
.navsub button svg{width:16px;height:16px;flex:none;stroke:currentColor;fill:none;
  stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round;opacity:.85}
.navsub button:hover{background:#fafbfc;color:var(--text)}
.navsub button.on{background:#f3f4f6;color:var(--text);font-weight:600}
.side-foot{margin-top:auto;padding:14px 10px 2px;display:flex;flex-direction:column;
  gap:5px;font-size:11px;color:var(--text-3)}
.side-foot .badge{align-self:flex-start}

.main{min-width:0;display:flex;flex-direction:column}
.topbar{display:flex;justify-content:space-between;align-items:center;gap:16px;
  padding:24px 36px 8px;position:sticky;top:0;z-index:20;
  background:linear-gradient(var(--page) 72%,rgba(247,248,250,0))}
.topbar h1{font-size:19px;font-weight:600;letter-spacing:-.015em;margin:0}
.topbar .row{gap:2px}
.ctxbar{display:flex;gap:16px;flex-wrap:wrap;font-size:11.5px;color:var(--text-3);
  padding:0 36px 8px;margin-top:-4px}
.ctxbar b{font-weight:500;color:var(--text-2)}
.content{padding:10px 36px 72px;width:100%;max-width:1080px}

/* 卡片：统一圆角 + 微弱投影，作为层级高光 */
.card{background:var(--card);border-radius:var(--radius);padding:20px;margin-bottom:14px;
  box-shadow:var(--shadow);animation:rise .3s cubic-bezier(.2,.7,.3,1) both}
.card h2{font-size:12px;font-weight:600;color:var(--text-3);letter-spacing:.02em;margin:0 0 12px}
@keyframes rise{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}
@media(prefers-reduced-motion:reduce){.card{animation:none}*{transition:none!important}}

/* KPI */
.kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-bottom:14px}
.kpi{background:var(--card);border-radius:10px;padding:16px 18px;box-shadow:var(--shadow)}
.klabel{font-size:11.5px;color:var(--text-3)}
.kval{font-size:23px;font-weight:600;letter-spacing:-.02em;margin-top:6px;line-height:1.2}
.kfoot{display:none}
@media(max-width:1040px){.kpis{grid-template-columns:repeat(2,minmax(0,1fr))}}

/* 按钮 */
button{appearance:none;background:#fff;border:1px solid var(--line);color:var(--text);
  border-radius:8px;padding:7px 13px;font-size:12.5px;font-weight:500;cursor:pointer;
  font-family:inherit;transition:background .18s,border-color .18s,opacity .18s}
button:hover{background:#fafbfc;border-color:#e3e6ea}
button:active{opacity:.75}
button.primary{background:var(--accent);border-color:var(--accent);color:#fff}
button.primary:hover{background:#000;border-color:#000}
button.ghost{background:transparent;border-color:transparent;color:var(--text-2)}
button.ghost:hover{background:#f3f4f6;color:var(--text)}
button:disabled{opacity:.45;cursor:default}

/* 表单 */
label{display:block;margin:12px 0 5px;font-size:11.5px;color:var(--text-3);font-weight:500}
input,select{width:100%;background:#fff;border:1px solid var(--line);color:var(--text);
  border-radius:8px;padding:8px 11px;font-size:13px;font-family:inherit;
  transition:border-color .18s,box-shadow .18s}
input::placeholder{color:var(--text-3)}
input:focus,select:focus{outline:none;border-color:#c9ced6;box-shadow:0 0 0 3px rgba(17,17,17,.06)}
select{appearance:none;background-image:linear-gradient(45deg,transparent 50%,var(--text-3) 50%),linear-gradient(135deg,var(--text-3) 50%,transparent 50%);
  background-position:calc(100% - 15px) 56%,calc(100% - 10px) 56%;background-size:5px 5px,5px 5px;
  background-repeat:no-repeat;padding-right:28px}

/* 状态 */
.badge{display:inline-block;padding:2px 9px;border-radius:999px;font-size:11.5px;
  font-weight:500;background:#f3f4f6;color:var(--text-2)}
.badge.ok{background:var(--ok-bg);color:var(--ok)}
.badge.warn{background:var(--warn-bg);color:var(--warn)}
.badge.bad{background:var(--bad-bg);color:var(--bad)}

/* 表格 */
table{width:100%;border-collapse:collapse;font-size:13px}
th{text-align:left;padding:9px 8px;color:var(--text-3);font-weight:500;
  font-size:11px;border-bottom:1px solid var(--line)}
td{text-align:left;padding:12px 8px;border-bottom:1px solid var(--line-soft);vertical-align:middle}
tr:last-child td{border-bottom:0}
tbody tr:hover td{background:#fbfcfd}

.pathline{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.pstep{background:#f7f8fa;border-radius:9px;padding:7px 11px;font-size:12.5px;color:var(--text)}
.pstep b{font-weight:600}
.pstep.small{font-size:11.5px;color:var(--text-2)}
.parrow{color:var(--text-3);opacity:.6;font-size:12px}
.pathnote{margin-top:10px;font-size:11.5px;color:var(--text-3)}
.pathrisk{margin-top:8px;font-size:12px}

/* 其他 */
.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:20px}
@media(max-width:760px){.grid{grid-template-columns:1fr}}
.muted{color:var(--text-3)}
.mono{font-family:ui-monospace,SFMono-Regular,"SF Mono",Menlo,monospace;font-size:12.5px}
.big{font-size:19px;font-weight:600;letter-spacing:-.01em;word-break:break-all}
.ghd{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
.ghd .row{gap:2px}
.gname{font-weight:600;letter-spacing:-.01em}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px}
.chip{display:flex;align-items:center;gap:6px;background:#f7f8fa;border-radius:8px;
  padding:6px 10px;font-size:12.5px;cursor:pointer;user-select:none}
.chip input{width:auto;margin:0}
details summary{cursor:pointer;font-size:12.5px;color:var(--text-2);margin-top:16px;padding:4px 0}
details summary:hover{color:var(--text)}
pre{background:#f7f8fa;border-radius:10px;padding:14px;max-height:60vh;overflow:auto;
  font-size:12px;line-height:1.5;margin:0;white-space:pre-wrap;color:#3f4550}

/* 分组卡片：收起 / 切换按钮 */
.iconbtn{width:26px;height:26px;padding:0;display:grid;place-items:center;border:0;
  border-radius:8px;background:transparent;color:var(--text-3);flex:none}
.iconbtn:hover{background:#f3f4f6;color:var(--text)}
.iconbtn svg{width:15px;height:15px;stroke:currentColor;fill:none;stroke-width:1.8;
  stroke-linecap:round;stroke-linejoin:round;transition:transform .22s ease}
.gcard.collapsed .iconbtn svg{transform:rotate(-90deg)}
.gcard.collapsed .gbody{display:none}
.gsum{font-size:12px;color:var(--text-3)}
.gcard:not(.collapsed) .gsum{display:none}
.gcard td button{padding:5px 10px;font-size:12px;white-space:nowrap}
.gcard td:last-child{width:78px}

.bars{display:flex;align-items:flex-end;gap:6px;height:64px}
.bar{flex:1;background:#e9ecf0;border-radius:6px;min-height:8px;transition:height .32s ease}
.quick{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px}
.quick button{display:flex;flex-direction:column;align-items:flex-start;gap:3px;padding:14px;
  border:1px solid var(--line);background:#fff;text-align:left;font-size:13px;font-weight:500;border-radius:10px}
.quick button span{font-size:11.5px;color:var(--text-3);font-weight:400}
.quick button:hover{background:#fafbfc;border-color:#e3e6ea}
@media(max-width:900px){.quick{grid-template-columns:repeat(2,minmax(0,1fr))}}

.manual h3{font-size:12.5px;font-weight:600;margin:14px 0 4px;color:var(--text)}
.manual p{font-size:12.5px;color:var(--text-2);margin:0 0 2px;line-height:1.6}
.manual h3:first-child{margin-top:2px}

#toast{position:fixed;left:50%;bottom:26px;transform:translateX(-50%);background:#111;color:#fff;
  padding:9px 16px;border-radius:10px;font-size:12.5px;z-index:80;box-shadow:0 8px 24px rgba(17,17,17,.18);
  animation:rise .2s ease both}
#toast[hidden]{display:none}

/* 弹窗 */
.modal{position:fixed;inset:0;background:rgba(17,17,17,.28);
  backdrop-filter:saturate(120%) blur(6px);-webkit-backdrop-filter:saturate(120%) blur(6px);
  display:flex;align-items:center;justify-content:center;padding:26px;z-index:60;
  animation:fade .2s ease both}
.modal[hidden]{display:none}
.modal .box{background:#fff;border-radius:14px;width:min(880px,100%);max-height:84vh;
  padding:22px;display:flex;flex-direction:column;gap:12px;
  box-shadow:0 24px 60px rgba(17,17,17,.2);animation:pop .24s cubic-bezier(.2,.7,.3,1) both}
@keyframes fade{from{opacity:0}to{opacity:1}}
@keyframes pop{from{opacity:0;transform:translateY(6px) scale(.99)}to{opacity:1;transform:none}}

@media(max-width:860px){
  .shell{grid-template-columns:1fr}
  .side{position:static;height:auto;flex-direction:row;align-items:center;gap:10px;
    padding:10px 14px;overflow-x:auto}
  .brand{display:none}
  .navwrap{flex-direction:row;gap:6px}
  .navgroup{flex-direction:row;align-items:center}
  .navhead{display:none}
  .navsub{flex-direction:row;margin:0;padding:0;border:0;gap:2px}
  .navsub button{width:auto;white-space:nowrap;padding:7px 10px}
  .navsub button svg{display:none}
  .side-foot{display:none}
  .topbar{padding:16px 18px 6px}
  .content{padding:8px 18px 56px}
}
</style></head>
<body>
<div class="shell">

<aside class="side">
  <div class="brand">
    <div class="logo">A</div>
    <div><div class="bname">Autonode</div><div class="bmeta">节点自动选优</div></div>
  </div>

  <div class="navwrap">
    <button class="navtop" data-nav="overview">
      <svg viewBox="0 0 24 24"><path d="M4 11.5 12 4l8 7.5"/><path d="M6.5 10v9h11v-9"/></svg>
      概览</button>

    <div class="navgroup" data-group="policy">
      <button class="navhead" data-toggle="policy">策略
        <svg viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg></button>
      <div class="navsub">
        <button data-nav="groups" class="on">
          <svg viewBox="0 0 24 24"><rect x="3.5" y="3.5" width="7" height="7" rx="2"/><rect x="13.5" y="3.5" width="7" height="7" rx="2"/><rect x="3.5" y="13.5" width="7" height="7" rx="2"/><rect x="13.5" y="13.5" width="7" height="7" rx="2"/></svg>
          分组</button>
        <button data-nav="routes">
          <svg viewBox="0 0 24 24"><circle cx="5" cy="6" r="2.2"/><circle cx="19" cy="18" r="2.2"/><path d="M7.2 6h5.3a4 4 0 0 1 0 8h-4a3.5 3.5 0 0 0 0 7h8.3"/></svg>
          分流规则</button>
      </div>
    </div>

    <div class="navgroup" data-group="resource">
      <button class="navhead" data-toggle="resource">资源
        <svg viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg></button>
      <div class="navsub">
        <button data-nav="sub">
          <svg viewBox="0 0 24 24"><path d="M12 4v11"/><path d="m7.5 10.5 4.5 4.5 4.5-4.5"/><path d="M5 19.5h14"/></svg>
          订阅</button>
      </div>
    </div>

    <div class="navgroup" data-group="network">
      <button class="navhead" data-toggle="network">网络
        <svg viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg></button>
      <div class="navsub">
        <button data-nav="tun">
          <svg viewBox="0 0 24 24"><path d="M4 7h16"/><path d="M4 12h16"/><path d="M4 17h10"/></svg>
          TUN</button>
        <button data-nav="vpn">
          <svg viewBox="0 0 24 24"><path d="M12 3.5 19 6v5.6c0 4-2.9 6.9-7 8.9-4.1-2-7-4.9-7-8.9V6z"/></svg>
          VPN</button>
      </div>
    </div>

    <div class="navgroup" data-group="observe">
      <button class="navhead" data-toggle="observe">观察
        <svg viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg></button>
      <div class="navsub">
        <button data-nav="apps">
          <svg viewBox="0 0 24 24"><rect x="3.5" y="4.5" width="17" height="15" rx="3"/><path d="M3.5 9h17"/></svg>
          连接与应用</button>
        <button data-nav="site">
          <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17"/><path d="M12 3.5c2.6 2.6 2.6 14.4 0 17-2.6-2.6-2.6-14.4 0-17z"/></svg>
          站点诊断</button>
      </div>
    </div>
  </div>

  <div class="side-foot">
    <span id="state" class="badge">加载中</span>
    <div id="ctl"></div>
    <div id="aistat"></div>
    <div id="ver"></div>
  </div>
</aside>

<div class="main">
  <header class="topbar">
    <h1 id="pagetitle">概览</h1>
    <div class="row">
      <button id="updatebtn" class="primary" style="display:none">更新</button>
      <button id="helpbtn" class="ghost">帮助</button>
      <button id="logbtn" class="ghost">日志</button>
      <button id="restartbtn" class="ghost">重启服务</button>
      <button id="quitbtn" class="ghost">退出</button>
    </div>
  </header>
  <div class="ctxbar" id="ctxbar"></div>
  <div class="content">

<section id="sec-overview">
  <div class="card">
    <div class="row" style="justify-content:space-between;align-items:flex-start">
      <div>
        <div class="muted" style="font-size:12px">分组当前选择</div>
        <div id="ov-groups" style="margin-top:8px"></div>
        <div class="muted" id="ov-vpnline" style="margin-top:10px;font-size:12px"></div>
      </div>
      <div class="row" style="gap:6px">
        <span id="ov-mode" class="badge">模式 —</span>
        <span id="ov-tun" class="badge">TUN —</span>
        <span id="ov-vpn" class="badge">VPN —</span>
      </div>
    </div>
  </div>

  <div class="kpis">
    <div class="kpi"><div class="klabel">Clash 客户端</div><div class="kval" id="ov-ctl">—</div><div class="kfoot" id="ov-ctl-foot">—</div></div>
    <div class="kpi"><div class="klabel">混合端口</div><div class="kval" id="ov-port">—</div><div class="kfoot">本地代理入口</div></div>
    <div class="kpi"><div class="klabel">连接数</div><div class="kval" id="ov-conns">—</div><div class="kfoot">内核活动连接</div></div>
    <div class="kpi"><div class="klabel">延迟</div><div class="kval" id="ov-delay">—</div><div class="kfoot" id="ov-delay-foot">点击测速</div></div>
  </div>

  <div class="card">
    <h2>快速入口</h2>
    <div class="quick">
      <button data-goto="groups">分组<span>选择与设置</span></button>
      <button data-goto="routes">分流规则<span>域名 / 进程</span></button>
      <button data-goto="apps">连接与应用<span>实时出口</span></button>
      <button data-goto="vpn">系统 VPN<span>状态与保活</span></button>
    </div>
  </div>
</section>

<section id="sec-groups" hidden>
  <div class="card" id="no-clash" hidden>
    <div class="big">未检测到 Clash 控制器</div>
    <div class="muted" style="margin-top:6px">分组选优需要 Clash 客户端在运行，当前只有系统 VPN。</div>
  </div>
  <div class="card">
    <div class="row">
      <select id="addsel" style="flex:1"></select>
      <button id="addbtn">纳管已有分组</button>
      <button id="newgroupbtn" class="ghost">创建客户端分组</button>
      <button id="rescanbtn" class="ghost">重新发现分组</button>
      <button id="mkaigroup" class="ghost">创建 AI 分组</button>
    </div>
    <div class="muted" id="addmsg" style="margin-top:6px"></div>
  </div>
  <div id="gcards"></div>
</section>

<section id="sec-routes" hidden>
  <div class="card">
    <div class="row" style="justify-content:space-between"><h2 style="margin:0">分流规则</h2>
      <button id="rt-aifix" class="ghost">ChatGPT 兼容</button></div>
    <table><thead><tr><th style="width:150px">匹配方式</th><th>值</th><th style="width:190px">走向</th><th style="width:52px"></th></tr></thead>
    <tbody id="rt"></tbody></table>
    <div class="row" style="margin-top:10px;gap:8px;flex-wrap:nowrap">
      <select id="rt-type" style="width:132px;flex:none">
        <option value="DOMAIN-SUFFIX">域名后缀</option>
        <option value="DOMAIN">完整域名</option>
        <option value="DOMAIN-KEYWORD">域名关键词</option>
        <option value="IP-CIDR">IP 段</option>
        <option value="PROCESS-NAME">进程名</option>
      </select>
      <input id="rt-value" placeholder="example.com" style="flex:1;min-width:140px">
      <select id="rt-target" style="width:150px"></select>
      <button id="rt-add">添加</button>
      <span id="rt-dirty" class="badge warn" hidden>未应用</span>
      <button class="primary" id="rt-apply">应用</button>
    </div>
    <div class="muted" id="rt-msg" style="margin-top:8px"></div>
  </div>
</section>

<section id="sec-sub" hidden>
  <div class="card">
    <div class="row" style="justify-content:space-between">
      <h2 style="margin:0">订阅</h2>
      <div class="row"><button id="sub-poll" class="ghost">检测</button>
        <button id="sub-refresh" class="ghost">刷新</button></div>
    </div>
    <table style="margin-top:6px">
      <thead><tr><th>名称</th><th style="width:64px">当前</th><th style="width:120px">用量</th>
      <th style="width:96px">到期</th><th style="width:120px">更新</th><th>可用性</th><th style="width:84px"></th></tr></thead>
      <tbody id="subs-body"></tbody>
    </table>
  </div>

  <div class="card">
    <h2>订阅导入</h2>
    <div class="row">
      <input id="sub-url" placeholder="https://example.com/api/v1/client/subscribe?token=..." style="flex:1">
      <button id="sub-check">校验</button>
      <button class="primary" id="sub-import">导入</button>
      <button class="ghost" id="sub-rescan">同步分组</button>
    </div>
    <div class="muted" id="sub-msg" style="margin-top:8px"></div>
  </div>
</section>

<section id="sec-site" hidden>
  <div class="card">
    <div class="row" style="justify-content:space-between">
      <h2 style="margin:0">诊断</h2>
      <div class="row">
        <select id="site-group" style="width:190px"></select>
        <input id="site-url" placeholder="域名、URL 或进程名，如 openai.com" style="width:420px">
        <button class="primary" id="site-run">解析并测试</button>
      </div>
    </div>
    <div class="muted" id="site-route" style="margin-top:10px;font-size:12px"></div>
    <div id="path-result" style="margin-top:8px"></div>
    <div class="muted" id="site-msg" style="margin-top:12px">未运行</div>
    <div id="site-res" style="margin-top:10px"></div>
  </div>

  <div class="card">
    <div class="row" style="justify-content:space-between">
      <h2 style="margin:0">稳定性测速</h2>
      <div class="row"><select id="ov-group" style="width:170px"></select>
        <select id="ov-node" style="width:190px"><option value="">当前节点</option></select>
        <button class="primary" id="ov-test">开始测速</button></div>
    </div>
    <div class="row" style="margin-top:16px;gap:12px">
      <span id="ov-result" style="font-size:15px;font-weight:500;color:var(--text-3)">未测速</span>
      <span id="ov-stab" class="badge" hidden></span>
    </div>
  </div>
</section>



<section id="sec-apps" hidden>
  <div class="card">
    <h2>代理启动器</h2>
    <div class="row" style="margin-top:10px">
      <select id="lk-app" style="width:260px"></select>
      <button class="primary" id="lk-create">生成启动器</button>
      <span class="muted" id="lk-msg"></span>
    </div>
    <div id="lk-result" style="margin-top:10px"></div>
  </div>

  <div class="kpis">
    <div class="kpi"><div class="klabel">活跃应用</div><div class="kval" id="k-apps">–</div><div class="kfoot">当前有连接</div></div>
    <div class="kpi"><div class="klabel">连接总数</div><div class="kval" id="k-conns">–</div><div class="kfoot">内核活动连接</div></div>
    <div class="kpi"><div class="klabel">本次运行下载</div><div class="kval" id="k-dl">–</div><div class="kfoot">本会话累计</div></div>
    <div class="kpi"><div class="klabel">TUN</div><div class="kval" id="k-tun">–</div><div class="kfoot" id="k-tun-foot">—</div></div>
  </div>
  <div class="card">
    <div class="row" style="justify-content:space-between">
      <div><b>连接与应用</b> <span id="apps-badge" class="badge">-</span></div>
      <button id="apps-refresh" class="ghost">刷新</button>
    </div>
    <div class="muted" id="apps-note" style="margin-top:8px">-</div>
    <table style="margin-top:10px">
      <thead><tr><th>应用</th><th style="width:60px">连接</th><th style="width:130px">流量</th>
      <th id="apps-head">命中规则</th><th style="width:150px">当前出口</th><th style="width:86px"></th><th style="width:86px"></th></tr></thead>
      <tbody id="apps-body"></tbody>
    </table>
  </div>
</section>

<section id="sec-tun" hidden>
  <div class="card">
    <div class="row" style="justify-content:space-between">
      <div><h2 style="margin:0;display:inline">TUN</h2> <span id="tun-badge" class="badge">-</span></div>
      <button id="tun-refresh" class="ghost">刷新</button>
    </div>
    <div class="muted" id="tun-info" style="margin-top:8px">-</div>
  </div>

  <div class="card">
    <div class="row" style="justify-content:space-between">
      <h2 style="margin:0">进程规则</h2>
    </div>
    <table style="margin-top:6px"><thead><tr><th>进程</th><th style="width:200px">走向</th><th style="width:60px"></th></tr></thead>
    <tbody id="proc-body"></tbody></table>
    <div class="row" style="margin-top:10px">
      <input id="proc-name" list="proc-list" placeholder="进程名，例如 codex" style="flex:1">
      <datalist id="proc-list"></datalist>
      <select id="proc-target" style="width:200px"></select>
      <button id="proc-add">添加规则</button>
      <span class="muted" id="proc-msg"></span>
    </div>
  </div>

  <div class="card">
    <div class="row" style="justify-content:space-between">
      <h2 style="margin:0">排除网段</h2>
      <button id="tun-copy" class="ghost">复制</button>
    </div>
    <div class="mono muted" id="tun-exclude" style="margin-top:8px;line-height:1.9">
      10.0.0.0/8<br>172.16.0.0/12<br>192.168.0.0/16<br>127.0.0.0/8<br>169.254.0.0/16
    </div>
  </div>
</section>

<section id="sec-vpn" hidden>
  <div class="card">
    <h2>系统 VPN</h2>
    <div class="row" style="margin-top:10px">
      <button id="vpn-new" class="primary">新建 VPN</button>
      <button id="vpn-refresh">刷新</button>
      <a class="muted" id="vpn-settings" href="x-apple.systempreferences:com.apple.NetworkExtensionSettingsUI.NESettingsUIExtension">打开 VPN 设置 →</a>
    </div>
    <div class="muted" id="vpn-tunnel" style="margin-top:6px"></div>
    <table style="margin-top:10px">
      <thead><tr><th>名称</th><th>类型</th><th>状态</th><th style="width:80px">保持</th><th style="width:100px"></th></tr></thead>
      <tbody id="vpn-body"></tbody>
    </table>
    <div class="muted" id="vpn-msg" style="margin-top:8px"></div>
  </div>

  <div class="card" id="ent-card" hidden>
    <h2>企业 VPN</h2>
    <table><thead><tr><th>应用</th><th style="width:90px">状态</th><th>本地端口</th><th style="width:80px"></th></tr></thead>
    <tbody id="ent-body"></tbody></table>
  </div>
</section>

<div class="modal" id="askmodal" hidden>
  <div class="box" style="max-width:420px;gap:10px">
    <div id="ask-title" style="font-weight:600;font-size:15px"></div>
    <div id="ask-body" class="muted" style="font-size:13px;line-height:1.6"></div>
    <div class="row" style="justify-content:flex-end;gap:6px;margin-top:4px">
      <button id="ask-cancel" class="ghost">取消</button>
      <button id="ask-ok" class="primary">确定</button>
    </div>
  </div>
</div>

<div id="toast" hidden></div>

<div class="modal" id="helpmodal" hidden>
  <div class="box">
    <div class="row" style="justify-content:space-between"><b>使用手册</b><button id="help-close" class="ghost">关闭</button></div>
    <div class="manual">
      <h3>概览</h3><p>显示当前出口、Clash 客户端状态与系统 VPN 隧道，可做 3 次串行延迟测量。没有 Clash 时自动切到「系统 VPN 模式」。</p>
      <h3>分组</h3><p>从 Clash 客户端已有的分组里挑一个纳管。AI 通道分组采用粘滞策略：验证通过就不换节点。最少可用节点阈值会随节点池大小自动下调，小订阅不会被误判为"不可用"。</p>
      <h3>分流规则</h3><p>按域名 / IP 段 / 进程名决定走向。保存后点「保存并应用」会重启内核（仅 Clash Verge 支持）。TUN 关闭时进程规则不生效。</p>
      <h3>订阅</h3><p>粘贴订阅链接，先校验可访问性，再交给客户端导入。</p>
      <h3>站点诊断</h3><p>只在你点击时运行：串行测试哪些节点能打开目标站点，避免并发触发风控。</p>
      <h3>VPN</h3><p>系统配置型 VPN 可直接连接/断开，并可勾选「保持」每 60 秒检查、断线重连。Shadowrocket / aTrust 这类 Network Extension 应用只能识别状态并打开客户端，无法由本工具开关。</p>
      <h3>企业 VPN</h3><p>aTrust / EasyConnect / FortiClient 只做运行状态与本地端口感知，登录与连接需在客户端内完成；它们建的是系统级隧道，优先级高于 Clash 规则。</p>
      <h3>应用</h3><p>有 Clash 时按进程显示实时连接与出口；无 Clash 时退化为系统连接统计（只有连接数，没有流量字节）。</p>
    </div>
  </div>
</div>

<div class="modal" id="updatemodal" hidden>
  <div class="box">
    <div class="row" style="justify-content:space-between"><b>检查更新</b><button id="up-close" class="ghost">关闭</button></div>
    <div id="up-body" class="muted" style="max-height:45vh;overflow:auto">查询中…</div>
    <div class="row"><button class="primary" id="up-apply" hidden>下载并安装</button><span class="muted" id="up-msg"></span></div>
  </div>
</div>

<div class="modal" id="vpnmodal" hidden>
  <div class="box">
    <div class="row" style="justify-content:space-between"><b>新建 VPN（生成配置描述文件）</b><button id="vpn-close" class="ghost">关闭</button></div>
    <div class="grid">
      <div><label>名称</label><input id="vpn-name" placeholder="学校 VPN"></div>
      <div><label>类型</label><select id="vpn-type"><option value="IKEv2">IKEv2</option><option value="L2TP">L2TP over IPSec</option></select></div>
      <div><label>服务器</label><input id="vpn-server" placeholder="vpn.example.edu"></div>
      <div><label>账号</label><input id="vpn-account" placeholder="用户名"></div>
      <div><label>密码</label><input id="vpn-password" type="password"></div>
      <div><label>共享密钥（L2TP 需要）</label><input id="vpn-secret" type="password"></div>
    </div>
    <div class="row"><button class="primary" id="vpn-create">生成并安装</button><span class="muted" id="vpn-create-msg"></span></div>
  </div>
</div>

<div class="modal" id="regionmodal" hidden>
  <div class="box">
    <div class="row" style="justify-content:space-between"><b>未识别地区的节点</b><button id="rg-close" class="ghost">关闭</button></div>
    <div style="overflow:auto;max-height:55vh"><table><thead><tr><th>节点</th><th style="width:180px">地区</th></tr></thead>
    <tbody id="rg-body"></tbody></table></div>
    <div class="muted" id="rg-excluded" style="max-height:130px;overflow:auto"></div>
    <div class="muted" id="rg-msg"></div>
  </div>
</div>

<div class="modal" id="newgroupmodal" hidden>
  <div class="box">
    <div class="row" style="justify-content:space-between"><b>创建客户端分组</b><button id="ng-close" class="ghost">关闭</button></div>
    <label>分组名称</label><input id="ng-name" placeholder="例如 AI-Claude">
    <label>成员（可多选，按住 ⌘/Ctrl）</label>
    <select id="ng-members" multiple size="10" style="width:100%"></select>
    <div class="row"><button class="primary" id="ng-create">创建并应用</button><span class="muted" id="ng-msg"></span></div>
  </div>
</div>
<div class="modal" id="logmodal" hidden>
  <div class="box">
    <div class="row" style="justify-content:space-between"><b>运行日志</b><div class="row"><button id="logreload" class="ghost">刷新</button><button id="logclose" class="ghost">关闭</button></div></div>
    <pre id="logpre" class="mono"><!--LOGTAIL--></pre>
  </div>
</div>

</div>
</div>
</div>
<script>
var STATUS=null, CTL={}, ROUTES=[], RT_TARGETS=[], SITE={}, NAV='overview';
var TITLES = {overview:'概览', groups:'分组与选优', routes:'分流规则', sub:'订阅', site:'站点诊断', vpn:'系统 VPN', apps:'连接与应用', tun:'TUN'};
var PROVIDERS=[];

function loadProviders(){
  get('/api/presets/ai-providers').then(function(d){
    PROVIDERS = d.providers || [];
    if(STATUS){ var box=el('gcards'); if(box) box.dataset.sig=''; renderGroups(STATUS); updateGroups(STATUS); }
  });
}

function el(id){ return document.getElementById(id); }
function badge(t,c){ return '<span class="badge '+(c||'')+'">'+t+'</span>'; }
function post(u,b){ return fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b||{})}).then(function(r){return r.json();}); }
function get(u){ return fetch(u,{cache:'no-store'}).then(function(r){return r.json();}); }

document.querySelectorAll('[data-toggle]').forEach(function(h){
  h.onclick = function(){
    var g = h.closest('.navgroup');
    g.classList.toggle('collapsed');
    try {
      var m = JSON.parse(localStorage.getItem('autonode.nav') || '{}');
      m[h.dataset.toggle] = g.classList.contains('collapsed');
      localStorage.setItem('autonode.nav', JSON.stringify(m));
    } catch(e){}
  };
});

document.querySelectorAll('[data-nav]').forEach(function(b){
  b.onclick = function(){
    NAV = b.dataset.nav;
    loadRuntime(true);
    var pt = el('pagetitle'); if(pt) pt.textContent = TITLES[NAV] || '';
    if(location.hash !== '#' + NAV){ try{ history.replaceState(null,'','#'+NAV); }catch(e){} }
    document.querySelectorAll('[data-nav]').forEach(function(x){ x.classList.toggle('on', x===b); });
    ['overview','groups','routes','sub','site','vpn','apps','tun'].forEach(function(n){ el('sec-'+n).hidden = (n!==NAV); });
    if(NAV==='overview') loadOverview();
    if(NAV==='routes'){ loadRoutes(); loadTun(); }
    if(NAV==='site' && STATUS) fillSiteGroups(STATUS);
    if(NAV==='vpn') loadVpns();
    if(NAV==='sub') loadSubs();
    if(NAV==='tun'){ loadTun(); loadRoutes(); }
    if(NAV==='apps'){ loadRoutes(); loadApps(); loadLauncherApps(); }
    if(NAV==='site'){ loadOverview(); }
  };
});

el('newgroupbtn').onclick = function(){
  el('newgroupmodal').hidden = false;
  el('ng-msg').textContent = '';
  get('/api/proxies').then(function(d){
    el('ng-members').innerHTML = (d.proxies||[]).map(function(n){
      var q = String(n).replace(/&/g,'&amp;').replace(/"/g,'&quot;');
      return '<option value="'+q+'">'+esc(n)+'</option>';
    }).join('');
  });
};
el('ng-close').onclick = function(){ el('newgroupmodal').hidden = true; };
el('newgroupmodal').onclick = function(e){ if(e.target===el('newgroupmodal')) el('newgroupmodal').hidden = true; };
el('ng-create').onclick = function(){
  var name = (el('ng-name').value||'').trim();
  var members = Array.from(el('ng-members').selectedOptions).map(function(o){ return o.value; });
  if(!name || !members.length){ el('ng-msg').textContent = '填名称并选成员'; return; }
  el('ng-msg').textContent = '创建中…';
  post('/api/groups/create',{name:name, members:members}).then(function(r){
    el('ng-msg').textContent = r.ok ? '已写入，内核重启中（约 15 秒后点「扫描新分组」）'
                                    : ('失败：' + (r.error||''));
  });
};

function openRegionModal(){
  el('regionmodal').hidden = false;
  el('rg-msg').textContent = '加载中…';
  get('/api/regions/unknown').then(function(d){
    var regs = d.regions || [];
    var opts = '<option value="">（未设置）</option>' + regs.map(function(r){
      return '<option value="' + r + '">' + r + '</option>';
    }).join('');
    var rows = (d.nodes || []).map(function(n){
      var q = String(n).replace(/&/g, '&amp;').replace(/"/g, '&quot;');
      return '<tr><td class="mono">' + n + '</td><td><select data-rg="' + q + '">' + opts + '</select></td></tr>';
    }).join('');
    el('rg-body').innerHTML = rows || '<tr><td colspan="2" class="muted">全部节点都已识别出地区</td></tr>';
    el('rg-msg').textContent = (d.nodes || []).length
      ? ('共 ' + d.nodes.length + ' 个未识别')
      : '所有真实节点都已识别出地区';
    var ex = d.excluded || [];
    el('rg-excluded').innerHTML = ex.length
      ? ('<div style="margin-top:10px">已排除的非节点条目（不参与测速）：</div>'
         + ex.map(function(x){ return '<div class="mono" style="font-size:12px">· ' + x.name + '</div>'; }).join(''))
      : '';
  }).catch(function(){ el('rg-msg').textContent = '加载失败'; });
}

if(el('rg-close')) el('rg-close').onclick = function(){ el('regionmodal').hidden = true; };
if(el('regionmodal')) el('regionmodal').onclick = function(e){
  if(e.target === el('regionmodal')) el('regionmodal').hidden = true;
};

document.addEventListener('change', function(e){
  var sel = e.target;
  if(!sel || !sel.matches || !sel.matches('select[data-rg]')) return;
  post('/api/regions/override', {name: sel.dataset.rg, region: sel.value}).then(function(){
    el('rg-msg').textContent = '已保存：' + sel.dataset.rg + ' → ' + (sel.value || '未设置');
  });
});

function askModal(title, body, okText, cb){
  el('ask-title').textContent = title;
  el('ask-body').textContent = body;
  el('ask-ok').textContent = okText || '确定';
  el('askmodal').hidden = false;
  window.__askCb = cb;
}

if(el('ask-cancel')) el('ask-cancel').onclick = function(){ el('askmodal').hidden = true; window.__askCb = null; };
if(el('ask-ok')) el('ask-ok').onclick = function(){
  el('askmodal').hidden = true;
  var cb = window.__askCb; window.__askCb = null; if(cb) cb();
};
if(el('askmodal')) el('askmodal').onclick = function(e){
  if(e.target === el('askmodal')){ el('askmodal').hidden = true; window.__askCb = null; }
};

var toastTimer = null;
function notify(msg){
  var t = el('toast');
  if(!t) return;
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(function(){ t.hidden = true; }, 2400);
}

function esc(v){
  return String(v == null ? '' : v)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function fmtBytes(n){
  n = n || 0;
  if(n > 1048576) return (n/1048576).toFixed(1) + ' MB';
  if(n > 1024) return (n/1024).toFixed(0) + ' KB';
  return n + ' B';
}

function fillProcTargets(){
  var sel = el('proc-target');
  if(!sel) return;
  var keep = sel.value;
  sel.innerHTML = RT_TARGETS.map(function(t){
    var q = String(t).replace(/&/g,'&amp;').replace(/"/g,'&quot;');
    return '<option value="'+q+'">'+esc(t)+'</option>';
  }).join('');
  if(keep && RT_TARGETS.indexOf(keep) >= 0){ sel.value = keep; return; }
  var ai = RT_TARGETS.filter(function(t){ return /(^|[^A-Za-z])AI([^A-Za-z]|$)/i.test(t); })[0];
  sel.value = ai || RT_TARGETS[0] || '';
}

function renderProcRules(){
  var rows = (ROUTES || []).filter(function(r){ return r.type === 'PROCESS-NAME'; });
  var tb = el('proc-body');
  if(!tb) return;
  tb.innerHTML = rows.map(function(r, i){
    var idx = ROUTES.indexOf(r);
    var opts = RT_TARGETS.map(function(t){
      var q = String(t).replace(/&/g,'&amp;').replace(/"/g,'&quot;');
      return '<option value="'+q+'"'+(t===r.target?' selected':'')+'>'+esc(t)+'</option>';
    }).join('');
    return '<tr><td class="mono">'+esc(r.value)+'</td><td><select data-proct="'+idx+'" style="width:100%">'+opts+'</select></td>'
      + '<td><button data-procdel="'+idx+'">删</button></td></tr>';
  }).join('') || '<tr><td colspan="3" class="muted">还没有进程规则</td></tr>';
}

function loadLauncherApps(){
  var sel = el('lk-app');
  if(!sel) return;
  get('/api/launcher/apps').then(function(d){
    sel.innerHTML = ((d && d.apps) || []).map(function(p){
      var q = String(p).replace(/&/g,'&amp;').replace(/"/g,'&quot;');
      var nm = p.split('/').pop().replace(/\.app$/,'');
      return '<option value="'+q+'">'+esc(nm)+'</option>';
    }).join('');
  }).catch(function(){});
}

if(el('lk-create')) el('lk-create').onclick = function(){
  var app = el('lk-app') ? el('lk-app').value : '';
  if(!app){ el('lk-msg').textContent = '先选一个应用'; return; }
  el('lk-msg').textContent = '生成中…';
  post('/api/launcher/create', {app: app}).then(function(r){
    if(!r || !r.ok){ el('lk-msg').textContent = '失败：' + ((r && r.error) || ''); return; }
    el('lk-msg').textContent = '已生成';
    var q = String(r.bundle).replace(/&/g,'&amp;').replace(/"/g,'&quot;');
    el('lk-result').innerHTML = '<div class="muted" style="font-size:12px">' + esc(r.bundle) + '</div>'
      + '<div class="row" style="margin-top:8px"><button data-lk-open="'+q+'">打开</button>'
      + '<span class="muted" style="font-size:11.5px">启动时会带上 HTTP_PROXY/HTTPS_PROXY/ALL_PROXY</span></div>';
  });
};

document.addEventListener('click', function(e){
  var t = e.target;
  if(!t || !t.closest) return;
  var b = t.closest('button[data-lk-open]');
  if(b){
    post('/api/launcher/open', {bundle: b.dataset.lkOpen}).then(function(r){
      if(r && r.ok) notify('已启动'); else notify('启动失败');
    });
  }
});

function loadApps(){
  get('/api/apps').then(function(d){
    var badge = el('apps-badge');
    if(!d.ok){ if(badge){ badge.textContent='读取失败'; badge.className='badge bad'; } return; }
    var sysMode = (d.mode === 'system');
    if(badge){
      badge.textContent = sysMode ? '系统统计' : (d.tun ? 'TUN 已开启' : 'TUN 已关闭');
      badge.className = 'badge ' + (sysMode ? '' : (d.tun ? 'ok' : 'warn'));
    }
    var head = el('apps-head');
    if(head) head.textContent = sysMode ? '连接对象' : '命中规则';
    el('apps-note').textContent = sysMode
      ? ('系统统计 · ' + d.count + ' 个应用')
      : ('进程识别 ' + (d.find_process_mode || '-') + ' · 共 ' + d.count + ' 个应用');

    var conns = 0;
    (d.apps || []).forEach(function(a){ conns += a.conns; });
    var dl = (d.session && d.session.download) || 0;
    if(el('k-apps')) el('k-apps').textContent = String(d.count);
    if(el('k-conns')) el('k-conns').textContent = String(conns);
    if(el('k-dl')) el('k-dl').textContent = fmtBytes(dl);
    if(el('k-tun')){
      if(sysMode){
        el('k-tun').textContent = '—';
        el('k-tun').style.color = 'var(--text-3)';
      } else {
        el('k-tun').textContent = d.tun ? '已开启' : '已关闭';
        el('k-tun').style.color = d.tun ? 'var(--ok)' : 'var(--warn)';
      }
    }
    if(el('k-tun-foot')) el('k-tun-foot').textContent = '进程识别 ' + (d.find_process_mode || '-');

    var tb = el('apps-body');
    tb.innerHTML = (d.apps || []).map(function(a){
      var q = String(a.name).replace(/&/g,'&amp;').replace(/"/g,'&quot;');
      var outs = a.outbound || [];
      var out = outs.length ? (outs[0] + (outs.length > 1 ? ' 等' + outs.length + '个' : '')) : '-';
      var cls = '';
      var outColor = /DIRECT/i.test(out) ? 'var(--text-3)' : 'var(--text)';
      return '<tr><td><div class="mono">'+esc(a.name)+'</div>'
        + '<div class="muted" style="font-size:11px">'+esc((a.hosts||[])[0]||'')+'</div></td>'
        + '<td>'+a.conns+'</td><td>'+(sysMode ? '<span class="muted">—</span>' : fmtBytes(a.download)+' ↓')+'</td>'
        + '<td class="muted" style="font-size:12px">'+esc(sysMode ? ((a.hosts||[]).join(' · ')||'-') : ((a.rules||[])[0]||'-'))+'</td>'
        + '<td>' + (sysMode ? '<span class="muted">—</span>'
            : '<span class="badge '+cls+'" style="white-space:nowrap;color:'+outColor+'">'+esc(out)+'</span>') + '</td>'
        + '<td><button class="ghost" data-apprule="'+q+'" style="white-space:nowrap">＋规则</button></td></tr>';
    }).join('') || '<tr><td colspan="6" class="muted">当前没有带进程信息的连接</td></tr>';

    var dl = el('proc-list');
    if(dl) dl.innerHTML = (d.apps || []).map(function(a){
      return '<option value="'+String(a.name).replace(/"/g,'&quot;')+'">';
    }).join('');

    var sel = el('proc-target');
    if(sel && !sel.options.length){
      sel.innerHTML = RT_TARGETS.map(function(t){
        var q = String(t).replace(/&/g,'&amp;').replace(/"/g,'&quot;');
        return '<option value="'+q+'">'+t+'</option>';
      }).join('');
    }
    renderProcRules();
  }).catch(function(){});
}

if(el('apps-refresh')) el('apps-refresh').onclick = function(){ loadRoutes(); loadApps(); };

document.addEventListener('click', function(e){
  var t = e.target;
  if(!t || !t.closest) return;
  var pb = t.closest('button[data-profile]');
  if(pb){
    var pcard = pb.closest('.gcard');
    var pgid = pcard ? pcard.dataset.gid : '';
    if(pgid){
      post('/api/config', {id: pgid, patch: {profile: pb.dataset.profile}}).then(function(r){
        if(r && r.ok){ notify('已切换到「' + pb.textContent + '」'); refresh(); }
        else { notify('切换失败'); }
      });
    }
    return;
  }
  var b = t.closest('button[data-apprule]');
  if(b){
    var proc = b.dataset.apprule;
    var tunBtn = document.querySelector('[data-nav="tun"]');
    if(tunBtn) tunBtn.click();
    fillProcTargets();
    setTimeout(function(){
      var pn = el('proc-name');
      if(pn){ pn.value = proc; pn.focus(); }
      notify('已填入进程名，选择走向后点「添加规则」');
    }, 80);
    return;
  }
  var d = t.closest('button[data-procdel]');
  if(d){
    ROUTES.splice(parseInt(d.dataset.procdel, 10), 1);
    saveRoutes().then(renderProcRules);
  }
});

document.addEventListener('change', function(e){
  var s = e.target;
  if(!s || !s.matches || !s.matches('select[data-proct]')) return;
  var i = parseInt(s.dataset.proct, 10);
  if(ROUTES[i]){ ROUTES[i].target = s.value; saveRoutes(); }
});

if(el('proc-add')) el('proc-add').onclick = function(){
  var name = (el('proc-name').value || '').trim();
  var target = el('proc-target').value || '';
  if(!name){ el('proc-msg').textContent = '先填进程名'; return; }
  if(!target){
    el('proc-msg').textContent = '先选择走向（分组 / DIRECT / REJECT）';
    return;
  }
  ROUTES.push({type: 'PROCESS-NAME', value: name, target: target});
  saveRoutes().then(function(){
    el('proc-msg').textContent = '已添加 PROCESS-NAME,' + name + ' → ' + target;
    el('proc-name').value = '';
    renderProcRules();
  });
};

function fmtGB(n){
  if(!n) return '—';
  return (n / 1073741824).toFixed(1) + ' GB';
}

function fmtDate(ts){
  if(!ts) return '—';
  var d = new Date(ts * 1000);
  var p = function(x){ return (x < 10 ? '0' : '') + x; };
  return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate());
}

function fmtTime(ts){
  if(!ts) return '—';
  var d = new Date(ts * 1000);
  var p = function(x){ return (x < 10 ? '0' : '') + x; };
  return p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
}

function renderSubs(d){
  var tb = el('subs-body');
  if(!tb) return;
  var items = d.items || [];
  if(!items.length){
    tb.innerHTML = '<tr><td colspan="7" class="muted">没有找到订阅</td></tr>';
    return;
  }
  tb.innerHTML = items.map(function(it){
    var isCur = (it.uid === d.current);
    var used = (it.upload || 0) + (it.download || 0);
    var dots = (it.samples || []).map(function(sp){
      var c = sp.ok ? 'var(--ok)' : 'var(--bad)';
      return '<span style="display:inline-block;width:5px;height:5px;border-radius:50%;background:' + c + ';margin-right:3px"></span>';
    }).join('');
    var health = it.total_count
      ? (it.ok_count + '/' + it.total_count + ' · ' + (it.avg_ms ? it.avg_ms + ' ms' : '—'))
      : '未检测';
    var q = String(it.uid).replace(/"/g, '&quot;');
    var act = isCur ? '<span class="muted">使用中</span>'
      : '<button data-sub-act="' + q + '">切换</button>';
    return '<tr><td>' + esc(it.name) + '</td>'
      + '<td>' + (isCur ? '<span class="badge ok">当前</span>' : '') + '</td>'
      + '<td class="muted">' + (used ? (used / 1073741824).toFixed(1) : '0') + ' / '
      + (it.total ? Math.round(it.total / 1073741824) : '—') + ' GB</td>'
      + '<td class="muted">' + fmtDate(it.expire) + '</td>'
      + '<td class="muted">' + fmtTime(it.updated) + '</td>'
      + '<td><div>' + dots + '</div><div class="muted" style="font-size:11.5px;margin-top:3px">' + health + '</div></td>'
      + '<td>' + act + '</td></tr>';
  }).join('');
}

function loadSubs(){
  get('/api/subscriptions').then(function(d){
    if(!d.ok) return;
    renderSubs(d);
  }).catch(function(){});
}

if(el('sub-refresh')) el('sub-refresh').onclick = loadSubs;
if(el('sub-poll')) el('sub-poll').onclick = function(){
  el('sub-poll').disabled = true;
  notify('正在检测订阅…');
  post('/api/subscriptions/poll', {}).then(function(){
    el('sub-poll').disabled = false;
    loadSubs();
    notify('检测完成');
  }).catch(function(){ el('sub-poll').disabled = false; });
};

document.addEventListener('click', function(e){
  var t = e.target;
  if(!t || !t.closest) return;
  var b = t.closest('button[data-sub-act]');
  if(!b) return;
  var uid = b.dataset.subAct;
  askModal('切换订阅', '会退出并重启 Clash Verge，约 15–20 秒；切换后分组与规则随新订阅变化。', '切换', function(){
    notify('切换中，最长约 60 秒…');
    var pages = document.querySelectorAll('#subs-body button');
    pages.forEach(function(b){ b.disabled = true; });
    post('/api/subscriptions/activate', {uid: uid}).then(function(r){
      pages.forEach(function(b){ b.disabled = false; });
      if(!r.ok){ notify('切换失败：' + (r.error || '') + '（已回滚）'); return; }
      notify('切换完成，正在刷新…');
      setTimeout(function(){ location.reload(); }, 2500);
    }).catch(function(){
      pages.forEach(function(b){ b.disabled = false; });
      notify('切换请求超时，请稍后刷新查看');
    });
  });
});

var __lastRuntime = 0;

function loadRuntime(force){
  var now = Date.now();
  if(!force && now - __lastRuntime < 25000) return;
  __lastRuntime = now;
  get('/api/v2/runtime').then(function(d){
    if(!d || !d.ok) return;
    var bits = [];
    bits.push('订阅 <b>' + esc((d.subscription && d.subscription.name) || '未知') + '</b>');
    bits.push('内核 ' + (d.controller.ok ? '<b>已连接</b>' : '未连接'));
    bits.push('模式 ' + esc(d.config.mode || '—'));
    bits.push('TUN ' + (d.config.tun.enable ? '<b>已开</b>' : '已关'));
    bits.push('连接 ' + (d.config.connections || 0));
    if(d.controller.checkedAgoSeconds !== null && d.controller.checkedAgoSeconds !== undefined){
      bits.push('采集 ' + d.controller.checkedAgoSeconds + 's 前');
    }
    var bar = el('ctxbar');
    if(bar) bar.innerHTML = bits.join('<span style="opacity:.35">·</span>');
  }).catch(function(){});
}

function renderPath(d){
  var box = el('path-result');
  if(!box) return;
  if(!d.ok){
    box.innerHTML = '<span class="muted">' + esc(d.error || '解析失败') + '</span>';
    return;
  }
  if(!d.matched){
    box.innerHTML = '<span class="muted">没有匹配的规则（可能未进入内核，或被 TUN 排除）</span>';
    return;
  }
  var steps = [];
  steps.push('<span class="pstep"><b>' + esc(d.target) + '</b></span>');
  steps.push('<span class="parrow">→</span>');
  steps.push('<span class="pstep">规则 #' + d.matched.index + ' · '
    + esc(String(d.matched.type)) + ' ' + esc(String(d.matched.payload || '')) + '</span>');
  (d.chain || []).forEach(function(name){
    steps.push('<span class="parrow">→</span>');
    steps.push('<span class="pstep">' + esc(name) + '</span>');
  });

  var conf = d.confidence || 'exact';
  var confTxt = conf === 'exact' ? '精确命中' : (conf === 'fallback' ? '兜底命中' : (conf === 'similar' ? '相似匹配' : '未命中'));
  var confCls = conf === 'exact' ? 'ok' : (conf === 'none' ? 'bad' : 'warn');

  var riskCls = d.risk === 'low' ? 'ok' : (d.risk === 'high' ? 'bad' : 'warn');
  var riskTxt = d.risk === 'low' ? 'IP 稳定' : (d.risk === 'high' ? 'IP 可能波动' : '需留意');
  var note = '共 ' + d.totalRules + ' 条规则 · 命中第 ' + d.matched.index + ' 条，前 '
    + (d.matched.index - 1) + ' 条未命中（已省略）';
  var extra = '直接规则 ' + d.directRules + ' · 委托分组 ' + d.delegateCount;
  if(d.isProcess) extra += ' · 进程规则';

  var html = '<div class="pathline">' + steps.join('') + '</div>'
    + '<div class="pathnote"><span class="badge ' + confCls + '">' + confTxt + '</span> '
    + esc(note) + '<span style="opacity:.4"> · </span>' + esc(extra) + '</div>'
    + '<div class="pathrisk"><span class="badge ' + riskCls + '">' + riskTxt + '</span> '
    + '<span class="muted">' + esc(d.riskReason || '') + '</span></div>';

  if(d.suggestion){
    var sg = d.suggestion;
    html += '<div class="pathnote" style="margin-top:10px">相似规则：'
      + '<button class="ghost" data-path-suggest="' + esc(sg.payload) + '">'
      + esc(String(sg.type)) + ' ' + esc(String(sg.payload)) + '</button>'
      + ' → ' + esc(sg.chain.join(' → ')) + '</div>';
  }
  box.innerHTML = html;
}

function runPath(){
  var v = (el('site-url').value || '').trim();
  if(!v) return;
  el('path-result').innerHTML = '<span class="muted">解析中…</span>';
  get('/api/path?target=' + encodeURIComponent(v)).then(renderPath).catch(function(){
    el('path-result').innerHTML = '<span class="muted">请求失败</span>';
  });
}



document.addEventListener('click', function(e){
  var t = e.target;
  if(!t || !t.closest) return;
  var b = t.closest('button[data-path-suggest]');
  if(b && el('site-url')){
    el('site-url').value = b.dataset.pathSuggest;
    runPath();
  }
});

(function(){
  try {
    var q = new URLSearchParams(location.search).get('target');
    if(q && el('site-url')){ el('site-url').value = q; runPath(); }
  } catch(e){}
})();
if(el('site-url')) el('site-url').onkeydown = function(e){ if(e.key === 'Enter') runPath(); };

function loadOverview(){
  get('/api/overview').then(function(d){
    var clash = !!d.clash;
    window.__ovClash = clash;

    if(el('no-clash')) el('no-clash').hidden = clash;

    if(clash){
      var gs = d.groups || [];
      el('ov-groups').innerHTML = gs.map(function(g){
        return '<div style="margin-bottom:12px">'
          + '<div class="muted" style="font-size:12px">'+esc(g.label)+'</div>'
          + '<div class="big">'+esc(g.current || '—')+'</div>'
          + '<div class="muted" style="font-size:12px">'
          + (g.current_ms ? g.current_ms + ' ms' : '延迟未知') + ' · 上次 ' + (g.last_run || '—') + '</div></div>';
      }).join('') || '<div class="muted">还没有纳管分组</div>';
    } else {
      var vname = (d.vpn && d.vpn.name) || '系统 VPN';
      el('ov-groups').innerHTML = '<div class="big">' + vname + '</div>'
        + '<div class="muted" style="margin-top:6px">系统 VPN 模式</div>';
    }

    el('ov-mode').textContent = clash ? ('模式 ' + (d.mode || '—')) : '无 Clash';
    el('ov-tun').textContent = clash ? ('TUN ' + (d.tun && d.tun.enable ? '已开' : '已关')) : 'TUN —';
    el('ov-tun').className = 'badge ' + (clash && d.tun && d.tun.enable ? 'ok' : '');
    var tunnel = d.vpn && d.vpn.tunnel;
    el('ov-vpn').textContent = tunnel ? ('VPN ' + tunnel.iface) : 'VPN 未连接';
    el('ov-vpn').className = 'badge ' + (tunnel ? 'ok' : '');

    var vline = [];
    if(tunnel) vline.push(tunnel.iface + (tunnel.ip ? ' · ' + tunnel.ip : ''));
    if(d.vpn && (d.vpn.clients || []).length) vline.push('客户端：' + d.vpn.clients.join('、'));
    if(d.network && d.network.gateway) vline.push('网关 ' + d.network.gateway);
    el('ov-vpnline').textContent = vline.join(' · ');

    if(clash){
      var ctl = d.controller || {};
      el('ov-ctl').textContent = !ctl.kind ? '无'
        : (ctl.kind === 'unix' ? 'Clash Verge' : 'Clash');
      if(el('ov-ctl-foot')) el('ov-ctl-foot').textContent = ctl.target || '';
      el('ov-port').textContent = d.mixed_port || '—';
      el('ov-conns').textContent = d.connections != null ? d.connections : '—';
      var sel = el('ov-group');
      var cur = sel.value;
      sel.innerHTML = (d.groups || []).map(function(g){
        var q = String(g.id).replace(/"/g, '&quot;');
        return '<option value="'+q+'">'+esc(g.label)+'</option>';
      }).join('');
      if(cur) sel.value = cur;
      sel.disabled = false;
      sel.onchange = function(){ loadOvNodes(); renderOvResult(); };
      loadOvNodes();
      renderOvResult();
    } else {
      el('ov-ctl').textContent = '无';
      if(el('ov-ctl-foot')) el('ov-ctl-foot').textContent = '';
      el('ov-port').textContent = '—';
      el('ov-conns').textContent = '—';
      var sel2 = el('ov-group');
      sel2.innerHTML = '<option value="">系统 VPN（直连测量）</option>';
      sel2.disabled = true;
      renderOvResult();
    }
  }).catch(function(){});
}

var OV_RESULT = {};

function ovKey(){
  var gid = el('ov-group') ? el('ov-group').value : '';
  var node = el('ov-node') ? el('ov-node').value : '';
  return window.__ovClash ? ((gid || '') + '|' + (node || '@current')) : 'system';
}

function loadOvNodes(){
  var gid = el('ov-group') ? el('ov-group').value : '';
  var sel = el('ov-node');
  if(!sel) return;
  if(!window.__ovClash || !gid){ sel.innerHTML = '<option value="">当前节点</option>'; sel.disabled = true; return; }
  get('/api/nodes?id=' + encodeURIComponent(gid)).then(function(d){
    var opts = '<option value="">当前节点' + (d.now ? '（' + d.now + '）' : '') + '</option>';
    opts += (d.nodes || []).map(function(n){
      var q = String(n).replace(/&/g,'&amp;').replace(/"/g,'&quot;');
      return '<option value="' + q + '">' + n + '</option>';
    }).join('');
    sel.innerHTML = opts;
    sel.disabled = false;
    renderOvResult();
  }).catch(function(){});
}

function renderOvResult(){
  var res = el('ov-result'), badge = el('ov-stab');
  if(!res) return;
  var r = OV_RESULT[ovKey()];
  if(!r){
    res.textContent = '未测速';
    res.style.fontSize = '15px';
    res.style.fontWeight = '500';
    res.style.color = 'var(--text-3)';
    if(badge) badge.hidden = true;
    if(el('ov-delay')) el('ov-delay').textContent = '—';
    return;
  }
  res.textContent = r.avg + ' ms';
  res.style.fontSize = '26px';
  res.style.fontWeight = '600';
  res.style.color = '';
  if(badge){ badge.hidden = false; badge.textContent = r.label; badge.className = 'badge ' + r.cls; }
  if(el('ov-delay')) el('ov-delay').textContent = r.avg + ' ms';
}

if(el('ov-test')) el('ov-test').onclick = function(){
  var clash = !!window.__ovClash;
  var gid = el('ov-group').value;
  if(clash && !gid){ el('ov-result').textContent = '无可用分组'; return; }
  var key = ovKey();
  el('ov-test').disabled = true;
  el('ov-result').textContent = '测速中…';
  el('ov-stab').hidden = true;

  var node = el('ov-node') ? el('ov-node').value : '';
  var url = clash ? ('/api/latency?id=' + encodeURIComponent(gid)
                     + (node ? '&node=' + encodeURIComponent(node) : '')) : '/api/net-latency';
  get(url).then(function(d){
    el('ov-test').disabled = false;
    if(!d.ok){
      el('ov-result').textContent = d.error || '测速失败';
      return;
    }
    var jitter = d.jitter || 0;
    var okCount = d.ok_count || 0;
    var avg = d.avg || 0;
    var stable = okCount === 3 && jitter <= Math.max(30, Math.round(avg * 0.25));
    var mid = okCount === 3 && jitter <= Math.max(80, Math.round(avg * 0.6));

    OV_RESULT[key] = {
      avg: avg || '—',
      label: stable ? '稳定' : (mid ? '一般' : '不稳定'),
      cls: stable ? 'ok' : (mid ? 'warn' : 'bad')
    };
    renderOvResult();
  }).catch(function(){
    el('ov-test').disabled = false;
    el('ov-result').textContent = '请求失败';
  });
};

document.addEventListener('click', function(e){
  var t = e.target;
  if(!t || !t.closest) return;
  var b = t.closest('button[data-goto]');
  if(b){
    var nb = document.querySelector('[data-nav="' + b.dataset.goto + '"]');
    if(nb) nb.click();
  }
});

function checkUpdateSilently(){
  var btn = el('updatebtn');
  if(!btn) return;
  get('/api/update/check').then(function(d){
    if(d && d.ok && d.has_update){
      btn.textContent = '更新 v' + d.latest;
      btn.style.display = '';
    } else {
      btn.style.display = 'none';
    }
  }).catch(function(){ btn.style.display = 'none'; });
}

function loadTun(){
  get('/api/tun').then(function(d){
    var b = el('tun-badge');
    if(!b) return;
    if(!d.ok){ b.textContent = '读取失败'; b.className = 'badge bad'; el('tun-info').textContent = d.error || ''; return; }
    b.textContent = d.enable ? '已开启' : '已关闭';
    b.className = 'badge ' + (d.enable ? 'ok' : 'warn');
    el('tun-info').textContent = '栈 ' + (d.stack||'-') + ' · 模式 ' + (d.mode||'-')
      + ' · 混合端口 ' + (d.mixed_port||'-') + ' · DNS 劫持 ' + ((d.dns_hijack||[]).join(',')||'-');
  }).catch(function(){});
}

if(el('mkaigroup')) el('mkaigroup').onclick = function(){
  askModal('创建 AI 分组', '会在当前订阅里创建一个名为「🧲 AI」的分组（含全部节点），然后重启内核。', '创建', function(){
    notify('正在创建并重启内核…');
    post('/api/groups/ensure-ai', {}).then(function(r){
      if(!r || !r.ok){ notify('创建失败：' + ((r && r.error) || '')); return; }
      if(r.already){ notify('已存在可用的 AI 分组：' + r.group); return; }
      notify('已创建「' + r.group + '」（' + r.members + ' 个节点），等待内核重启');
      var tries = 0;
      var timer = setInterval(function(){
        tries++;
        fetch('/api/status', {cache:'no-store'}).then(function(){
          clearInterval(timer); refresh(); notify('AI 分组已就绪');
        }).catch(function(){
          if(tries > 25){ clearInterval(timer); notify('内核重启超时，请稍后刷新'); }
        });
      }, 1500);
    });
  });
};

if(el('tun-refresh')) el('tun-refresh').onclick = loadTun;
if(el('proc-target')) fillProcTargets();
if(el('tun-copy')) el('tun-copy').onclick = function(){
  var text = (el('tun-exclude') ? el('tun-exclude').innerText : '').trim();
  if(navigator.clipboard){ navigator.clipboard.writeText(text).then(function(){ notify('已复制排除网段'); }); }
};
if(el('tun-add')) el('tun-add').onclick = function(){
  var proc = (el('tun-proc').value || '').trim();
  if(!proc){ el('tun-msg').textContent = '先填进程名'; return; }
  var target = (el('rt-target') && el('rt-target').value) || '';
  if(!target || target === 'DIRECT' || target === 'REJECT'){
    el('tun-msg').textContent = '先在下方「走向」里选一个分组';
    return;
  }
  ROUTES.push({type: 'PROCESS-NAME', value: proc, target: target});
  saveRoutes().then(function(){
    el('tun-msg').textContent = '已添加 PROCESS-NAME,' + proc + ' → ' + target;
  });
};

function openUpdate(){
  el('updatemodal').hidden = false;
  el('up-body').textContent = '查询中…';
  el('up-apply').hidden = true;
  el('up-msg').textContent = '';
  get('/api/update/check').then(function(d){
    if(!d.ok){ el('up-body').textContent = d.error || '查询失败'; return; }
    if(!d.has_update){
      el('up-body').innerHTML = '已是最新版本 <b>v' + d.current + '</b>';
      return;
    }
    el('up-body').innerHTML = '当前 <b>v' + d.current + '</b> → 最新 <b>v' + d.latest + '</b>'
      + '<br><br>' + String(d.notes || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/\n/g, '<br>');
    var assets = d.assets || [];
    var pick = assets.filter(function(a){ return /\.pkg$/i.test(a.name || ''); })[0]
            || assets.filter(function(a){ return /\.zip$/i.test(a.name || ''); })[0];
    if(pick){ window.__upAsset = pick; el('up-apply').hidden = false; }
    else { el('up-msg').textContent = '这个 Release 没有可安装的附件'; }
  }).catch(function(){ el('up-body').textContent = '查询失败'; });
}

if(el('updatebtn')) el('updatebtn').onclick = openUpdate;

if(el('refreshbtn')) el('refreshbtn').onclick = function(){
  refresh();
  if(NAV === 'overview') loadOverview();
  else if(NAV === 'apps'){ loadRoutes(); loadApps(); }
  else if(NAV === 'vpn') loadVpns();
  else if(NAV === 'routes'){ loadRoutes(); loadTun(); }
};
if(el('helpbtn')) el('helpbtn').onclick = function(){ el('helpmodal').hidden = false; };
if(el('help-close')) el('help-close').onclick = function(){ el('helpmodal').hidden = true; };
if(el('helpmodal')) el('helpmodal').onclick = function(e){
  if(e.target === el('helpmodal')) el('helpmodal').hidden = true;
};
if(el('up-close')) el('up-close').onclick = function(){ el('updatemodal').hidden = true; };
if(el('updatemodal')) el('updatemodal').onclick = function(e){
  if(e.target === el('updatemodal')) el('updatemodal').hidden = true;
};
if(el('up-apply')) el('up-apply').onclick = function(){
  var a = window.__upAsset; if(!a) return;
  el('up-msg').textContent = '下载中…';
  el('up-apply').disabled = true;
  post('/api/update/apply', {url: a.url, name: a.name, mode: 'install'}).then(function(r){
    el('up-msg').textContent = r.message || r.error || '';
    if(!r.ok) el('up-apply').disabled = false;
  });
};

function loadVpns(){
  get('/api/vpn').then(function(d){
    var STATE = {'Connected':['已连接','ok'], 'Disconnected':['未连接',''],
                 'Connecting':['连接中…','warn'], 'Disconnecting':['断开中…','warn'],
                 'Connected (NE)':['已连接 · 隧道','ok'], 'Unknown':['未注册','warn']};
    var rows = (d.vpns||[]).map(function(v){
      var q = String(v.name).replace(/&/g,'&amp;').replace(/"/g,'&quot;');
      var st = STATE[v.status] || [v.status, ''];
      var on = (v.status === 'Connected');
      var on2 = (d.keep||[]).indexOf(v.name) >= 0;
      var bundle = v.bundle || '';
      var action;
      if(v.managed === false){
        action = '<button data-vpn-open data-bundle="'+bundle+'" data-name="'+q+'">打开应用</button>';
      } else if(v.status === 'Unknown'){
        action = '<button data-vpn-settings>去设置</button>';
      } else {
        action = on ? '<button data-vpn="disconnect" data-name="'+q+'">断开</button>'
                    : '<button data-vpn="connect" data-name="'+q+'">连接</button>';
      }
      var keepCell = (v.managed === false) ? '-' : '<input type="checkbox" data-keep="'+q+'"'+(on2?' checked':'')+'>';
      return '<tr><td>'+esc(v.name)+'</td><td class="muted">'+esc(v.proto)+'</td>'
        + '<td><span class="badge '+st[1]+'">'+st[0]+'</span></td>'
        + '<td>'+keepCell+'</td><td>'+action+'</td></tr>';
    }).join('');
    var tb = el('vpn-body');
    if(tb) tb.innerHTML = rows || '<tr><td colspan="5" class="muted">系统里没有找到 VPN 配置（可在系统设置里添加）</td></tr>';
    var link = el('vpn-settings');
    if(link && d.settings_url) link.setAttribute('href', d.settings_url);
    if(d.settings_url) window.__vpnSettings = d.settings_url;

    var tun = el('vpn-tunnel');
    if(tun){
      var bits = [];
      if(d.tunnel){
        bits.push('系统隧道 ' + d.tunnel.iface + (d.tunnel.ip ? '（' + d.tunnel.ip + '）' : '')
                  + ' 已接管默认路由');
      }
      if((d.clients||[]).length){
        bits.push('运行中的 VPN 客户端：' + d.clients.join('、'));
      }
      tun.textContent = bits.join(' · ');
    }

    var ents = d.enterprise || [];
    var entCard = el('ent-card');
    if(entCard){
      entCard.hidden = !ents.length;
      if(ents.length){
        el('ent-body').innerHTML = ents.map(function(a){
          var q = String(a.name).replace(/&/g,'&amp;').replace(/"/g,'&quot;');
          var b = String(a.bundle || '').replace(/"/g,'&quot;');
          return '<tr><td>'+esc(a.name)+'</td>'
            + '<td><span class="badge '+(a.running?'ok':'')+'">'+(a.running?'运行中':'未运行')+'</span></td>'
            + '<td class="mono muted">'+esc((a.ports||[]).join(', ')||'—')+'</td>'
            + '<td><button data-vpn-open data-bundle="'+b+'" data-name="'+q+'">打开</button></td></tr>';
        }).join('');
      }
    }

    var msg = el('vpn-msg');
    if(msg) msg.textContent = (d.platform && d.platform !== 'Darwin')
      ? ('当前平台 ' + d.platform + ' 暂不支持') : '';
  }).catch(function(){});
}

if(el('vpn-refresh')) el('vpn-refresh').onclick = loadVpns;

if(el('vpn-new')) el('vpn-new').onclick = function(){
  el('vpnmodal').hidden = false;
  el('vpn-create-msg').textContent = '';
};
if(el('vpn-close')) el('vpn-close').onclick = function(){ el('vpnmodal').hidden = true; };
if(el('vpnmodal')) el('vpnmodal').onclick = function(e){
  if(e.target === el('vpnmodal')) el('vpnmodal').hidden = true;
};
if(el('vpn-create')) el('vpn-create').onclick = function(){
  var body = {
    name: (el('vpn-name').value || '').trim(),
    type: el('vpn-type').value,
    server: (el('vpn-server').value || '').trim(),
    account: (el('vpn-account').value || '').trim(),
    password: el('vpn-password').value,
    secret: el('vpn-secret').value
  };
  if(!body.name || !body.server){ el('vpn-create-msg').textContent = '名称和服务器必填'; return; }
  el('vpn-create-msg').textContent = '生成中…';
  post('/api/vpn/create', body).then(function(r){
    el('vpn-create-msg').textContent = r.ok
      ? '已生成，请在系统弹窗里点「安装」'
      : ('失败：' + (r.error || ''));
    if(r.ok) setTimeout(function(){ el('vpnmodal').hidden = true; loadVpns(); }, 2500);
  });
};

document.addEventListener('change', function(e){
  var c = e.target;
  if(!c || !c.matches || !c.matches('input[data-keep]')) return;
  post('/api/vpn/keep',{name:c.dataset.keep, enabled:c.checked}).then(function(){
    loadVpns();
  });
});

document.addEventListener('click', function(e){
  var t = e.target;
  if(!t || !t.closest) return;
  var st = t.closest('button[data-vpn-settings]');
  if(st){
    if(window.__vpnSettings){ window.location.href = window.__vpnSettings; }
    else { notify('请在系统设置 → VPN 里查看'); }
    return;
  }
  var op = t.closest('button[data-vpn-open]');
  if(op){
    post('/api/vpn/open', {bundle: op.dataset.bundle, name: op.dataset.name}).then(function(r){
      if(!r.ok) notify('打开失败：' + (r.error || ''));
    });
    return;
  }
  var b = t.closest('button[data-vpn]');
  if(!b) return;
  b.disabled = true;
  post('/api/vpn',{name:b.dataset.name, action:b.dataset.vpn}).then(function(r){
    if(!r.ok) notify('操作失败：' + (r.error || r.output || ''));
    setTimeout(loadVpns, 1500);
  });
});

loadProviders();
loadRoutes();
loadOverview();
checkUpdateSilently();

(function(){
  try {
    var m = JSON.parse(localStorage.getItem('autonode.nav') || '{}');
    Object.keys(m).forEach(function(k){
      if(!m[k]) return;
      var g = document.querySelector('.navgroup[data-group="' + k + '"]');
      if(g) g.classList.add('collapsed');
    });
  } catch(e){}

  var t = (location.hash || '').replace('#','');
  var b = t && document.querySelector('[data-nav="' + t + '"]');
  if(b){ b.click(); }
})();

var logTimer = null;

function loadLog(){
  var ctrl = window.AbortController ? new AbortController() : null;
  var timer = setTimeout(function(){ if(ctrl) ctrl.abort(); }, 5000);
  fetch('/api/log',{cache:'no-store', signal: ctrl ? ctrl.signal : undefined})
    .then(function(r){ if(!r.ok) throw new Error('HTTP '+r.status); return r.text(); })
    .then(function(t){ el('logpre').textContent = t || '（日志为空）'; })
    .catch(function(e){
      el('logpre').textContent += '\n\n[刷新失败：' + (e && e.name === 'AbortError' ? '请求超时' : e.message) + ']';
    })
    .then(function(){ clearTimeout(timer); });
}

function openLog(){
  el('logmodal').hidden = false;
  loadLog();
  if(logTimer) clearInterval(logTimer);
  logTimer = setInterval(loadLog, 3000);
}

function closeLog(){
  el('logmodal').hidden = true;
  if(logTimer){ clearInterval(logTimer); logTimer = null; }
}

el('logbtn').onclick = openLog;

el('quitbtn').onclick = function(){
  askModal('退出后台服务', '自动选节点与 AI 保活会停止，页面将无法访问。', '退出', function(){
    post('/api/service',{action:'stop'}).then(function(r){
      if(!r.ok){ notify('退出失败：' + (r.error || '')); return; }
      document.body.innerHTML = '<div style="display:flex;height:100vh;align-items:center;justify-content:center;'
        + 'font:14px -apple-system;color:#767b83">服务已退出</div>';
      setTimeout(function(){ try { window.close(); } catch(e){} }, 500);
    });
  });
};

el('restartbtn').onclick = function(){
  askModal('重启服务', '会重启后台服务并自动刷新页面，约 5 秒。', '重启', function(){
    post('/api/service',{action:'restart'}).then(function(r){
      if(!r.ok){ notify('重启失败：' + (r.error || '')); return; }
      el('state').textContent = '重启中…';
      var tries = 0;
      var timer = setInterval(function(){
        tries++;
        fetch('/api/status', {cache:'no-store'}).then(function(){
          clearInterval(timer); location.reload();
        }).catch(function(){
          if(tries > 20){ clearInterval(timer); notify('重启超时，请重新打开应用'); }
        });
      }, 1000);
    });
  });
};
el('logreload').onclick = loadLog;
el('logclose').onclick = closeLog;
el('logmodal').onclick = function(e){ if(e.target===el('logmodal')) closeLog(); };
document.addEventListener('keydown', function(e){ if(e.key==='Escape') closeLog(); });

/* ---------------- 分组 ---------------- */
function groupCard(g){
  var c = g.config, id = g.id;
  return '<div class="card gcard" data-gid="'+id+'">'
    + '<div class="ghd"><div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">'
    + '<button class="iconbtn" data-act="collapse" title="收起/展开">'
    + '<svg viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg></button>'
    + '<span class="gname">'+esc(g.label)+'</span> <span class="badge" data-role="role" style="display:none"></span>'
    + (g.invalid ? ' <span class="badge bad">绑定失效</span>' : '')
    + (g.config.enabled === false ? ' <span class="badge">已暂停</span>' : '')
    + ' <span class="gsum" data-role="summary"></span></div>'
    + '<div class="row"><button data-act="run">立即检测</button>'
    + '<button data-act="toggle" class="ghost">暂停</button>'
    + (g.config.pinned_node
        ? '<button data-act="unpin" class="ghost">取消钉住</button>'
        : '<button data-act="pin" class="ghost">钉住当前</button>')
    + '<button data-act="remove" class="ghost">停止纳管</button></div></div>'
    + '<div class="gbody">'
    + '<div class="muted" data-role="scope" style="margin-top:8px;font-size:11.5px"></div>'
    + (g.invalid
        ? '<div class="row" style="margin-top:10px;gap:8px"><span class="badge bad">当前订阅没有这个分组</span>'
          + '<select data-role="rebind-sel" style="width:210px"></select>'
          + '<button data-act="rebind">重新绑定</button></div>'
        : '')
    + '<div class="grid" style="margin-top:14px">'
    + '<div><div class="muted">当前节点</div><div class="big mono" data-role="current">-</div>'
    + '<div class="muted" data-role="meta">-</div><div class="muted" data-role="last">-</div></div>'
    + '<div><div class="muted">本轮结果</div><div data-role="action" style="margin:6px 0">-</div>'
    + '<div class="muted" data-role="msg">-</div></div></div>'
    + '<div style="margin-top:12px"><table><thead><tr><th>节点</th><th>地区</th><th style="width:70px">延迟</th><th style="width:84px">目标验证</th><th style="width:62px"></th></tr></thead>'
    + '<tbody data-role="cand"></tbody></table></div>'
    + '<details><summary>设置</summary><div class="grid">'
    + '<div><label>检查间隔</label><select data-field="interval_seconds"></select>'
    + '<label>测速地址</label><input data-field="test_url">'
    + '<label>AI 服务（验证用）</label><select data-field="verify_provider"></select>'
    + '<label>自定义验证地址（留空关闭验证）</label><input data-field="verify_url">'
    + '<label>手动切换后锁定(分钟)</label><input data-field="manual_hold_seconds" type="number" min="0" step="5">'
    + '</div><div>'
    + '<label>防抖系数</label><input data-field="keep_factor" type="number" step="0.05" min="1">'
    + '<label>防抖偏移(ms)</label><input data-field="keep_offset_ms" type="number" step="10" min="0">'
    + '<label>最少可用节点</label><input data-field="min_healthy" type="number" min="1">'
    + '<label>验证候选数</label><input data-field="verify_top" type="number" min="0">'
    + '<label>策略档位</label><div class="row" data-role="profiles" style="gap:6px">'
    + '<button class="ghost" data-profile="aggressive">激进</button>'
    + '<button class="ghost" data-profile="balanced">稳健</button>'
    + '<button class="ghost" data-profile="conservative">保守</button></div>'
    + '<label>角色</label><select data-field="role"><option value="ai">AI 通道（粘滞，只在失效时换）</option><option value="general">通用（按延迟择优）</option></select>'
    + '</div></div>'
    + '<label style="margin-top:12px">地区偏好</label><div class="chips" data-role="regions"></div>'
    + '<div class="muted" data-role="regionstat" style="margin-top:8px;font-size:11.5px"></div>'
    + '<label>排除关键词</label><input data-field="exclude_keywords" placeholder="逗号分隔，如：直连, 5x, 轮换">'
    + '<div class="row" style="margin-top:12px"><button class="primary" data-act="save">保存设置</button><button class="ghost" data-act="regions">未识别地区…</button><button class="ghost" data-act="allregions">全选地区</button>'
    + '<span class="muted" data-role="save"></span></div></details></div></div>';
}

var COLLAPSE_KEY = 'autonode.collapsed';

function collapsedMap(){
  try { return JSON.parse(localStorage.getItem(COLLAPSE_KEY) || '{}') || {}; }
  catch(e){ return {}; }
}

function saveCollapsed(map){
  try { localStorage.setItem(COLLAPSE_KEY, JSON.stringify(map)); } catch(e){}
}

function applyCollapse(card, gid){
  if(!card) return;
  var map = collapsedMap();
  card.classList.toggle('collapsed', !!map[gid]);
}

function loadRebindOptions(card){
  var sel = card.querySelector('[data-role="rebind-sel"]');
  if(!sel) return;
  get('/api/groups/available').then(function(d){
    if(!d || !d.ok) return;
    sel.innerHTML = (d.groups || []).map(function(g){
      var q = String(g.name).replace(/&/g,'&amp;').replace(/"/g,'&quot;');
      return '<option value="' + q + '">' + esc(g.name) + ' (' + esc(g.type) + ')</option>';
    }).join('');
  }).catch(function(){});
}

function loadGroupScope(card, gid){
  var box = card.querySelector('[data-role="scope"]');
  if(!box) return;
  get('/api/group/scope?id=' + encodeURIComponent(gid)).then(function(d){
    if(!d || !d.ok) return;
    var parts = ['影响范围：直接规则 ' + d.directRules];
    if(d.delegateCount){
      parts.push('委托分组 ' + d.delegateCount
        + '（' + (d.delegates || []).slice(0, 3).join('、')
        + (d.delegateCount > 3 ? '…' : '') + '）');
    }
    if((d.ruleSamples || []).length){
      parts.push('例：' + d.ruleSamples[0]);
    }
    box.textContent = parts.join(' · ');
  }).catch(function(){});
}

function loadRegionStat(card, gid){
  var box = card.querySelector('[data-role="regionstat"]');
  if(!box) return;
  get('/api/nodes?id=' + encodeURIComponent(gid)).then(function(d){
    if(!d || d.matched === undefined) return;
    box.textContent = '地区筛选：' + d.matched + ' / ' + d.real + ' 个节点'
      + (d.filtered ? '（' + d.filtered + ' 个被地区偏好排除）' : '');
    box.style.color = d.matched ? 'var(--text-3)' : 'var(--warn)';
  }).catch(function(){});
}

function fillGroupForm(card, g){
  if(!card) return;
  var c = (g && g.config) || {};
  function field(k){ return card.querySelector('[data-field="'+k+'"]'); }
  function set(k, v){ var e = field(k); if(e) e.value = v; }

  var sel = field('interval_seconds');
  if(sel){
    if(!sel.options.length){
      [60,120,180,300,600,900,1800,3600].forEach(function(v){
        var o = document.createElement('option');
        o.value = v; o.textContent = (v < 3600 ? (v/60) + ' 分钟' : '1 小时');
        sel.appendChild(o);
      });
    }
    set('interval_seconds', String(c.interval_seconds || 300));
  }

  set('test_url', c.test_url || '');
  set('verify_url', c.verify_url || '');
  set('keep_factor', c.keep_factor);
  set('keep_offset_ms', c.keep_offset_ms);
  set('min_healthy', c.min_healthy);
  set('verify_top', c.verify_top || 0);
  set('manual_hold_seconds', Math.round((c.manual_hold_seconds || 1800) / 60));
  set('role', c.role || 'general');
  set('exclude_keywords', (c.exclude_keywords || []).join(', '));
  var prof = c.profile || 'balanced';
  card.querySelectorAll('[data-role="profiles"] button').forEach(function(b){
    b.className = (b.dataset.profile === prof) ? 'primary' : 'ghost';
  });

  var psel = field('verify_provider');
  if(psel){
    var opts = '<option value="">（不使用验证）</option>'
      + PROVIDERS.map(function(p){ return '<option value="'+p.url+'">'+p.name+'</option>'; }).join('')
      + '<option value="__custom">自定义…</option>';
    psel.innerHTML = opts;
    var hit = PROVIDERS.filter(function(p){ return p.url === (c.verify_url || ''); })[0];
    psel.value = hit ? hit.url : ((c.verify_url || '') ? '__custom' : '');
    psel.onchange = function(){
      if(psel.value === '__custom'){ var v = field('verify_url'); if(v) v.focus(); return; }
      set('verify_url', psel.value);
    };
  }

  var box = card.querySelector('[data-role="regions"]');
  if(box){
    var cur = c.regions || [];
    var choices = (window.STATUS && STATUS.region_choices) || [];
    box.innerHTML = choices.concat(['未知']).map(function(r){
      var on = cur.indexOf(r) >= 0 ? ' checked' : '';
      return '<label class="chip"><input type="checkbox" value="'+r+'"'+on+'>'+r+'</label>';
    }).join('');
  }
}

function renderGroups(s){
  var box = el('gcards');
  var html = s.groups.map(groupCard).join('');
  var __sig = s.groups.map(function(g){
    return g.id + g.label + '|' + (g.invalid?'1':'0') + (g.config.enabled?'1':'0')
      + '|' + (g.config.pinned_node||'');
  }).join(';');
  if(box.dataset.sig !== __sig){
    box.innerHTML = html;
    box.dataset.sig = __sig;
    s.groups.forEach(function(g){
      var card = box.querySelector('[data-gid="'+g.id+'"]');
      fillGroupForm(card, g);
      applyCollapse(card, g.id);
      loadRegionStat(card, g.id);
      loadGroupScope(card, g.id);
      if(g.invalid) loadRebindOptions(card);
    });
  }
}

var NODES_CACHE = {};

function updateGroups(s){
  s.groups.forEach(function(g){
    var card = document.querySelector('.gcard[data-gid="'+g.id+'"]'); if(!card) return;
    var st = g.status || {}, d = st.last_detail || {};
    var rb = card.querySelector('[data-role="role"]');
    if(rb){
      rb.textContent = (g.config.role === 'ai') ? 'AI 通道' : '通用';
      rb.className = 'badge ' + (g.config.role === 'ai' ? 'warn' : '');
      rb.style.display = '';
    }
    card.querySelector('[data-role="current"]').textContent = st.current || '未知';
    card.querySelector('[data-role="meta"]').textContent = (st.current_ms ? st.current_ms+' ms' : '延迟未知');
    var hold = st.hold_remaining > 0 ? ' · 手动锁定 '+Math.ceil(st.hold_remaining/60)+' 分钟' : '';
    var sum = card.querySelector('[data-role="summary"]');
    if(sum) sum.textContent = (st.current || '未知') + (st.current_ms ? ' · ' + st.current_ms + ' ms' : '');
    card.querySelector('[data-role="last"]').textContent = '上次运行：'+(st.last_run||'-')+(st.running?' · 测速中…':'')+hold;
    var map = {switch:['已切换','ok'],keep:['保持不变','ok'],skip:['已跳过','warn'],error:['出错','bad'],manual:['手动','ok'],'dry-run':['演练','warn'],none:['等待','']};
    var m = map[d.action]||['-',''];
    card.querySelector('[data-role="action"]').innerHTML = badge(m[0], m[1]);
    card.querySelector('[data-role="msg"]').textContent = d.message || '-';
    var latMap = {};
    (st.candidates||[]).forEach(function(c){ latMap[c.name]=c; });
    var cached = (NODES_CACHE[g.id] && NODES_CACHE[g.id].items) || null;
    if(!cached || (Date.now() - (NODES_CACHE[g.id]||{}).t > 15000)){
      get('/api/nodes?id='+encodeURIComponent(g.id)).then(function(nd){
        if(nd && nd.items){ NODES_CACHE[g.id] = {t: Date.now(), items: nd.items}; updateGroups(STATUS); }
      }).catch(function(){});
    }
    var merged = [];
    var seenNames = {};
    (cached || []).forEach(function(it){
      var c = latMap[it.name] || null;
      seenNames[it.name]=1;
      merged.push({name: it.name, region: it.region, pinned: !!it.pinned,
                   ms: c ? c.ms : null, verify_ms: c ? c.verify_ms : null});
    });
    (st.candidates||[]).forEach(function(c){
      if(seenNames[c.name]) return;
      merged.push({name: c.name, region: c.region, pinned: g.config.pinned_node===c.name,
                   ms: c.ms, verify_ms: c.verify_ms});
    });
    merged.sort(function(a,b){
      if(a.pinned !== b.pinned) return a.pinned ? -1 : 1;
      var am = (a.ms==null?1e9:a.ms), bm = (b.ms==null?1e9:b.ms);
      if(am !== bm) return am - bm;
      return a.name.localeCompare(b.name);
    });
    var rows = merged.map(function(c){
      var q = c.name.replace(/"/g,'&quot;');
      var pinTag = (g.config.pinned_node === c.name) ? ' <span class="badge">钉住</span>' : '';
      var msTxt = (c.ms === null || c.ms === undefined) ? '<span class="muted">未测</span>' : (c.ms+' ms');
      return '<tr><td class="mono">'+esc(c.name)+pinTag+'</td><td>'+esc(c.region)+'</td><td>'+msTxt+'</td><td>'
        + (c.verify_ms? c.verify_ms+' ms':'-') + '</td>'
        + '<td><button data-act="switch" data-node="'+q+'">切换</button></td></tr>';
    }).join('');
    card.querySelector('[data-role="cand"]').innerHTML = rows || '<tr><td colspan="5" class="muted">暂无数据</td></tr>';
    var tb = card.querySelector('[data-act="toggle"]');
    if(tb) tb.textContent = g.config.enabled ? '暂停' : '恢复';
  });
}

document.addEventListener('click', function(e){
  var t = e.target; if(!t || !t.closest) return;
  var btn = t.closest('.gcard [data-act]');
  if(!btn) return;
  var card = btn.closest('.gcard'), gid = card.dataset.gid, act = btn.dataset.act;
  var g = (STATUS.groups||[]).filter(function(x){return x.id===gid;})[0];
  if(act==='run'){ post('/api/run',{id:gid}); setTimeout(refresh,800); }
  else if(act==='toggle'){ post('/api/config',{id:gid,patch:{enabled:!g.config.enabled}}).then(refresh); }
  else if(act==='remove'){
    askModal('移除分组', '不再自动管理「' + g.label + '」，客户端配置不受影响。', '移除', function(){
      post('/api/groups/remove',{id:gid}).then(function(){ refresh(); });
    });
  }
  else if(act==='switch'){ post('/api/switch',{id:gid,name:btn.dataset.node}).then(function(){ setTimeout(refresh,600); }); }
  else if(act==='collapse'){
    var map = collapsedMap();
    map[gid] = !map[gid];
    saveCollapsed(map);
    card.classList.toggle('collapsed', !!map[gid]);
  }
  else if(act==='pin'){
    var curNode = (g.status || {}).current;
    if(!curNode){ notify('当前没有节点'); return; }
    post('/api/config', {id: gid, patch: {pinned_node: curNode}}).then(function(r){
      notify(r && r.ok ? ('已钉住 ' + curNode) : '钉住失败'); refresh();
    });
  }
  else if(act==='unpin'){
    post('/api/config', {id: gid, patch: {pinned_node: ''}}).then(function(r){
      notify(r && r.ok ? '已取消钉住' : '操作失败'); refresh();
    });
  }
  else if(act==='rebind'){
    var sel2 = card.querySelector('[data-role="rebind-sel"]');
    var ng = sel2 ? sel2.value : '';
    if(!ng){ notify('先选一个目标分组'); return; }
    post('/api/groups/bind', {id: gid, group: ng, migrateRoutes: true}).then(function(r){
      if(r && r.ok){
        notify('已绑定到 ' + ng + (r.routesMigrated ? '，迁移 ' + r.routesMigrated + ' 条规则' : ''));
        refresh();
      } else notify('绑定失败：' + ((r && r.error) || ''));
    });
  }
  else if(act==='allregions'){
    card.querySelectorAll('[data-role="regions"] input').forEach(function(i){ i.checked = true; });
    notify('已全选地区，记得点「保存设置」');
  }
  else if(act==='regions'){ openRegionModal(); }
  else if(act==='save'){
    var regions = Array.from(card.querySelectorAll('[data-role="regions"] input:checked')).map(function(i){return i.value;});
    var patch = {
      interval_seconds: parseInt(card.querySelector('[data-field="interval_seconds"]').value,10),
      test_url: card.querySelector('[data-field="test_url"]').value.trim(),
      verify_url: card.querySelector('[data-field="verify_url"]').value.trim(),
      keep_factor: parseFloat(card.querySelector('[data-field="keep_factor"]').value),
      keep_offset_ms: parseInt(card.querySelector('[data-field="keep_offset_ms"]').value,10),
      min_healthy: parseInt(card.querySelector('[data-field="min_healthy"]').value,10),
      verify_top: parseInt(card.querySelector('[data-field="verify_top"]').value,10),
      manual_hold_seconds: parseInt(card.querySelector('[data-field="manual_hold_seconds"]').value,10)*60,
      role: card.querySelector('[data-field="role"]').value,
      exclude_keywords: (field('exclude_keywords').value || '').split(/[,，\s]+/).filter(Boolean),
      regions: regions
    };
    post('/api/config',{id:gid,patch:patch}).then(function(){
      card.querySelector('[data-role="save"]').textContent = '已保存';
      setTimeout(function(){ card.querySelector('[data-role="save"]').textContent=''; }, 2500);
    });
  }
});

el('addbtn').onclick = function(){
  var name = el('addsel').value;
  if(!name) return;
  post('/api/groups/add',{name:name}).then(function(r){
    el('addmsg').textContent = r.ok ? ('已添加：'+name) : '添加失败（可能已存在）';
    refresh();
  });
};
el('rescanbtn').onclick = function(){
  post('/api/groups/rescan',{}).then(function(r){
    el('addmsg').textContent = (r.added&&r.added.length) ? ('新增：'+r.added.join('、')) : '没有新分组';
    refresh();
  });
};

function loadAvailable(){
  get('/api/groups/available').then(function(r){
    var sel = el('addsel');
    var free = (r.groups||[]).filter(function(x){ return !x.managed; });
    sel.innerHTML = free.map(function(x){
      var q=String(x.name).replace(/&/g,'&amp;').replace(/"/g,'&quot;');
      return '<option value="'+q+'">'+q+'（当前：'+x.now+'）</option>';
    }).join('') || '<option value="">（没有可添加的分组）</option>';
  });
}

/* ---------------- 分流 ---------------- */
function loadRoutes(){
  get('/api/routes').then(function(d){
    ROUTES = d.routes || [];
    RT_TARGETS = d.targets || ['DIRECT'];
    var sel = el('rt-target');
    var keep = sel.dataset.init ? sel.value : '';
    sel.innerHTML = RT_TARGETS.map(function(t){
      var q=String(t).replace(/&/g,'&amp;').replace(/"/g,'&quot;');
      return '<option value="'+q+'">'+t+'</option>';
    }).join('');
    if(keep) sel.value = keep;
    renderRoutes(d);
    if(!sel.dataset.init){
      var aiName = RT_TARGETS.filter(function(t){ return /AI$/i.test(t) || /(^|[^A-Za-z])AI([^A-Za-z]|$)/i.test(t); })[0];
      sel.value = aiName || RT_TARGETS[0] || '';
      if(STATUS) sel.dataset.init = '1';
    }
  });
}

document.addEventListener('change', function(e){
  var s = e.target;
  if(!s || !s.matches || !s.matches('select[data-rtt]')) return;
  var i = parseInt(s.dataset.rtt, 10);
  if(ROUTES[i]){ ROUTES[i].target = s.value; saveRoutes(); }
});
function renderRoutes(d){
  el('rt').innerHTML = (ROUTES||[]).map(function(r,i){
    var opts = RT_TARGETS.map(function(t){
      var q = String(t).replace(/&/g,'&amp;').replace(/"/g,'&quot;');
      return '<option value="'+q+'"'+(t === r.target ? ' selected' : '')+'>'+esc(t)+'</option>';
    }).join('');
    var bad = RT_TARGETS.indexOf(r.target) < 0;
    var tgt = bad
      ? r.target + ' <span class="badge bad">缺失</span>'
      : r.target;
    return '<tr><td>'+esc(r.type)+'</td><td class="mono">'+esc(r.value)+'</td>'
      + '<td><select data-rtt="'+i+'" style="width:100%">'+opts+'</select>'
      + (bad ? '<div class="muted" style="font-size:11px;margin-top:3px">当前订阅没有这个分组</div>' : '')
      + '</td>'
      + '<td><button data-rtdel="'+i+'">删</button></td></tr>';
  }).join('') || '<tr><td colspan="4" class="muted">还没有规则</td></tr>';
  if(d && d.rules_uid === null) el('rt-msg').textContent = '提示：当前订阅没有「规则」模板，应用会失败。';
  if(el('rt-dirty')) el('rt-dirty').hidden = !(d && d.dirty);
}
function saveRoutes(){ return post('/api/routes',{routes:ROUTES}).then(function(r){ ROUTES = r.routes||ROUTES; renderRoutes(); }); }
if(el('rt-aifix')) el('rt-aifix').onclick = function(){
  post('/api/routes/ai-fix', {}).then(function(r){
    if(!r || !r.ok){ notify('失败：' + ((r && r.error) || '')); return; }
    notify('已补充 ' + r.added + ' 条规则（AI 域名 → ' + r.target + '，QUIC 已拦截），点「应用」生效');
    return get('/api/routes');
  }).then(function(d){
    if(d && d.routes){ ROUTES = d.routes; renderRoutes(); }
  });
};

el('rt-add').onclick = function(){
  var v = (el('rt-value').value||'').trim(); if(!v) return;
  ROUTES.push({type:el('rt-type').value, value:v, target:el('rt-target').value});
  el('rt-value').value='';
  saveRoutes().then(function(){ el('rt-msg').textContent='已添加，点「保存并应用」生效'; });
};
document.addEventListener('click', function(e){
  var t=e.target; if(!t||!t.closest) return;
  var b=t.closest('button[data-rtdel]');
  if(b){ ROUTES.splice(parseInt(b.dataset.rtdel,10),1); saveRoutes(); }
});
el('rt-apply').onclick = function(){
  if(CTL.kind !== 'unix'){ el('rt-msg').textContent='分流规则应用依赖 Clash Verge 的配置目录'; return; }
  el('rt-msg').textContent = '正在写入并重启内核…（约 15 秒）';
  post('/api/routes',{routes:ROUTES}).then(function(){ return post('/api/routes/apply',{}); })
    .then(function(r){ el('rt-msg').textContent = r.ok ? '已写入，内核重启中（约 15 秒）' : ('失败：'+(r.error||'')); });
};

/* ---------------- 订阅 ---------------- */
el('sub-check').onclick = function(){
  var u=(el('sub-url').value||'').trim(); if(!u){ el('sub-msg').textContent='先填链接'; return; }
  el('sub-msg').textContent='校验中…';
  post('/api/subscribe/check',{url:u}).then(function(r){
    if(r.ok){ var i=r.info;
      el('sub-msg').textContent='可访问 · '+Math.round((i.size||0)/1024)+' KB · '
        +(i.clash?'看起来是 Clash 配置':'不像标准 Clash 配置（可能是 base64）')+' · 经由 '+i.via;
    } else el('sub-msg').textContent='失败：'+((r.info&&r.info.error)||'');
  });
};
el('sub-import').onclick = function(){
  var u=(el('sub-url').value||'').trim(); if(!u){ el('sub-msg').textContent='先填链接'; return; }
  if(CTL.kind === 'unix'){
    window.location.href='clash://install-config?url='+encodeURIComponent(u);
    el('sub-msg').textContent='已请求 Verge 导入：确认并启用后，点「同步分组」';
  } else if(navigator.clipboard){
    navigator.clipboard.writeText(u).then(function(){ el('sub-msg').textContent='已复制，去客户端里粘贴导入'; });
  } else {
    el('sub-msg').textContent='手动复制：'+u;
  }
};
el('sub-rescan').onclick = function(){
  post('/api/groups/rescan',{}).then(function(r){
    el('sub-msg').textContent=(r.added&&r.added.length)?('新增分组：'+r.added.join('、')):'没有新分组';
    refresh();
  });
};

/* ---------------- 站点诊断 ---------------- */
function fillSiteGroups(s){
  var sel=el('site-group');
  var cur=sel.value;
  sel.innerHTML=(s.groups||[]).map(function(g){
    var q=String(g.id).replace(/"/g,'&quot;');
    return '<option value="'+q+'">'+esc(g.label)+'</option>';
  }).join('');
  if(cur) sel.value=cur;
}
el('site-run').onclick = function(){
  runPath();
  var gid=el('site-group').value, u=(el('site-url').value||'').trim();
  if(!gid||!u){ el('site-msg').textContent='选分组 + 填网址'; return; }
  el('site-msg').textContent='测试中…'; el('site-res').innerHTML='';
  post('/api/sitecheck',{id:gid,url:u}).then(function(){ pollSite(); });
};
function pollSite(){
  get('/api/sitecheck').then(function(s){
    var gid=(STATUS.groups||[]).filter(function(g){return g.label===s.gid;})[0];
    var rows=(s.results||[]).map(function(x){
      var ok=x.ms?'<span style="color:var(--ok)">'+x.ms+' ms</span>':'<span style="color:var(--bad)">打不开</span>';
      var q=x.name.replace(/"/g,'&quot;');
      return '<tr><td class="mono">'+esc(x.name)+'</td><td>'+ok+'</td>'
        + '<td><button data-site-switch="'+q+'">切换</button></td></tr>';
    }).join('');
    el('site-res').innerHTML = rows?('<table><thead><tr><th>节点</th><th>结果</th><th style="width:62px"></th></tr></thead><tbody>'+rows+'</tbody></table>'):'';
    el('site-msg').textContent = s.running ? ('测试中 '+(s.progress||'')+' …')
      : (s.error?('出错：'+s.error):('完成，共 '+((s.results||[]).length)+' 个节点'));
    var rt = s.route;
    if(el('site-route')){
      if(rt && rt.outbound){
        var ruleTxt = (rt.rule && rt.rule.type)
          ? ('规则 #' + rt.rule.index + ' ' + rt.rule.type + ' ' + (rt.rule.payload || ''))
          : '无匹配规则';
        el('site-route').textContent = '你的实际走向：' + ruleTxt + ' → '
          + ((rt.chain && rt.chain.length) ? rt.chain.join(' → ') : rt.outbound);
      } else {
        el('site-route').textContent = '';
      }
    }
    if(s.running) setTimeout(pollSite, 1500);
  });
}
document.addEventListener('click', function(e){
  var t=e.target; if(!t||!t.closest) return;
  var b=t.closest('button[data-site-switch]');
  if(b){
    post('/api/switch',{id:el('site-group').value, name:b.dataset.siteSwitch})
      .then(function(){ el('site-msg').textContent='已切换'; refresh(); });
  }
});

/* ---------------- 刷新 ---------------- */
var failCount = 0, retryTimer = null;

function setState(text, cls){
  var e = el('state');
  if(!e) return;
  e.textContent = text;
  e.className = 'badge ' + (cls || '');
}

function refresh(){
  var ctrl = window.AbortController ? new AbortController() : null;
  var timer = setTimeout(function(){ if(ctrl) ctrl.abort(); }, 4000);
  fetch('/api/status',{cache:'no-store', signal: ctrl ? ctrl.signal : undefined})
   .then(function(r){ if(!r.ok) throw new Error('HTTP '+r.status); return r.json(); })
   .then(function(s){
    clearTimeout(timer);
    failCount = 0;
    STATUS = s;
    CTL = s.controller || {};
    if(!CTL || !CTL.kind){
      el('ctl').textContent = '未检测到 Clash 客户端';
      el('aistat').textContent = '';
    } else {
      el('ctl').textContent = CTL.kind==='unix' ? 'Clash Verge (unix socket)'
        : ('控制器 ' + CTL.target);
    }
    setState('运行中', 'ok');
    if(el('ver')) el('ver').textContent = 'v' + (s.version || '');
    el('sub-import').textContent = (CTL.kind==='unix')?'在 Verge 中导入':'复制订阅链接';
    var ai = (s.groups||[]).filter(function(g){ return (g.config.role||'') === 'ai'; })[0];
    if(CTL && CTL.kind){
      el('aistat').textContent = ai ? ('AI 通道：'+(ai.status.current||'-')+' · '+
        (ai.status.current_ms? ai.status.current_ms+' ms':'未测')) : '未配置 AI 通道';
    } else {
      el('aistat').textContent = '';
    }
    renderGroups(s);
    updateGroups(s);
    if(NAV==='site') fillSiteGroups(s);
    var rtSel = el('rt-target');
    if(rtSel && !rtSel.dataset.init && NAV==='routes') loadRoutes();
    if(!el('addsel').options.length || el('addsel').options[0].value==='') loadAvailable();
   })
   .catch(function(){
    clearTimeout(timer);
    failCount++;
    if(failCount >= 3){ setState('连接失败', 'bad'); }
    else { setState('连接中…', 'warn'); }
    if(!retryTimer){
      retryTimer = setTimeout(function(){ retryTimer = null; refresh(); }, 1200);
    }
   });
}

document.addEventListener('visibilitychange', function(){
  if(!document.hidden){ failCount = 0; refresh(); }
});

refresh(); setInterval(refresh, 5000);
setTimeout(loadAvailable, 800);
</script></body></html>
"""


class Handler(BaseHTTPRequestHandler):
    engine = None

    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def _guard(self):
        """限制为本地控制台所需的最小暴露面。"""
        host = (self.headers.get("Host") or "").strip()
        port = str(self.server.server_address[1]) if getattr(self, "server", None) else ""
        allowed = {"127.0.0.1:%s" % port, "localhost:%s" % port, "[::1]:%s" % port}
        if host and host not in allowed:
            self._send(403, json.dumps({"error": "forbidden host"}))
            return False
        origin = (self.headers.get("Origin") or "").strip()
        if origin:
            ok_origin = ("http://127.0.0.1:%s" % port, "http://localhost:%s" % port,
                         "http://[::1]:%s" % port)
            if origin not in ok_origin:
                self._send(403, json.dumps({"error": "forbidden origin"}))
                return False
        return True

    def do_GET(self):
        if not self._guard():
            return
        path = urllib.parse.urlparse(self.path).path
        eng = self.engine
        if path in ("/", "/index.html"):
            try:
                with open(LOG_FILE, "r", encoding="utf-8") as fh:
                    tail = "".join(fh.readlines()[-100:])
            except OSError:
                tail = "（暂无日志）"
            page = PAGE.replace("<!--LOGTAIL-->", html.escape(tail or "（暂无日志）"))
            return self._send(200, page, "text/html; charset=utf-8")
        if path == "/api/group/scope":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            gid = (qs.get("id") or [""])[0]
            runner = eng.runners.get(gid)
            if runner is None:
                return self._send(404, json.dumps({"ok": False, "error": "分组不存在"},
                                                  ensure_ascii=False))
            name = runner.cfg.get("group", "")
            ctx = controller_ctx(eng.cfg)
            try:
                rules = api(ctx, "GET", "/rules", timeout=10).get("rules") or []
                proxies = api(ctx, "GET", "/proxies", timeout=10).get("proxies") or {}
            except Exception as exc:
                return self._send(200, json.dumps({"ok": False, "error": str(exc)},
                                                  ensure_ascii=False))
            direct = [r for r in rules if r.get("proxy") == name]
            delegates = [n for n, p in proxies.items()
                         if p.get("type") in ("Selector", "URLTest", "Fallback", "LoadBalance")
                         and p.get("now") == name and n != name]
            samples = ["%s %s" % (r.get("type"), r.get("payload") or "") for r in direct[:3]]
            return self._send(200, json.dumps({
                "ok": True, "group": name,
                "directRules": len(direct), "ruleSamples": samples,
                "delegateCount": len(delegates), "delegates": delegates[:8],
            }, ensure_ascii=False))
        if path == "/api/path":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            target = (qs.get("target") or [""])[0]
            return self._send(200, json.dumps(resolve_path(eng, target), ensure_ascii=False))
        if path == "/api/v2/runtime":
            return self._send(200, json.dumps(build_runtime(eng), ensure_ascii=False))
        if path == "/api/v2/config":
            cfg = dict(eng.cfg)
            cfg.pop("api_secret", None)
            return self._send(200, json.dumps({
                "ok": True, "revision": int(cfg.get("config_revision", 1)),
                "schemaVersion": int(cfg.get("schema_version", 2)),
                "config": cfg}, ensure_ascii=False))
        if path == "/api/overview":
            vpn_info = {"tunnel": _active_tunnel(), "clients": _running_vpn_clients(),
                        "name": _active_vpn_name()}
            body = {"ok": True, "clash": False, "vpn": vpn_info, "version": VERSION,
                    "controller": eng.controller, "groups": [],
                    "network": {"gateway": _default_gateway()}}
            alive = controller_alive(eng.cfg)
            if alive:
                eng.controller = detect_controller(eng.cfg) or eng.controller
            ctx = controller_ctx(eng.cfg)
            try:
                if not alive:
                    raise RuntimeError("controller unreachable")
                cfg = api(ctx, "GET", "/configs", timeout=8)
                conns = api(ctx, "GET", "/connections", timeout=8)
                tun = cfg.get("tun") or {}
                groups = []
                for gid, runner in eng.runners.items():
                    snap = runner.snapshot()
                    groups.append({"id": gid, "label": runner.cfg.get("label", gid),
                                   "role": runner.cfg.get("role", "general"),
                                   "current": snap.get("current"),
                                   "current_ms": snap.get("current_ms"),
                                   "last_run": snap.get("last_run")})
                body.update({
                    "clash": True, "mode": cfg.get("mode"),
                    "mixed_port": cfg.get("mixed-port") or cfg.get("port"),
                    "tun": {"enable": bool(tun.get("enable")), "stack": tun.get("stack") or ""},
                    "connections": len(conns.get("connections") or []),
                    "groups": groups,
                })
            except Exception as exc:
                body["error"] = str(exc)
            return self._send(200, json.dumps(body, ensure_ascii=False))

        if path == "/api/net-latency":
            samples = []
            for i in range(3):
                t0 = time.time()
                try:
                    req = urllib.request.Request("https://www.gstatic.com/generate_204",
                                                 headers={"User-Agent": "Autonode/" + VERSION})
                    with urllib.request.urlopen(req, timeout=6) as resp:
                        resp.read(1)
                    samples.append(int((time.time() - t0) * 1000))
                except Exception:
                    samples.append(None)
                if i < 2:
                    time.sleep(0.6)
            ok = [x for x in samples if x]
            body = {"ok": True, "samples": samples,
                    "min": min(ok) if ok else None,
                    "max": max(ok) if ok else None,
                    "avg": round(sum(ok) / len(ok)) if ok else None,
                    "jitter": (max(ok) - min(ok)) if len(ok) > 1 else 0,
                    "ok_count": len(ok)}
            return self._send(200, json.dumps(body, ensure_ascii=False))

        if path == "/api/latency":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            gid = (qs.get("id") or [""])[0]
            want = (qs.get("node") or [""])[0].strip()
            runner = eng.runners.get(gid)
            if runner is None:
                return self._send(404, json.dumps({"ok": False, "error": "分组不存在"}, ensure_ascii=False))
            ctx = controller_ctx(eng.cfg)
            snap = runner.snapshot()
            node = want or snap.get("current")
            if not node:
                return self._send(200, json.dumps({"ok": False, "error": "当前没有节点"}, ensure_ascii=False))
            url = runner.cfg.get("test_url")
            samples = []
            for i in range(3):
                samples.append(probe_delay(ctx, node, url, int(runner.cfg.get("timeout_ms", 3000))))
                if i < 2:
                    time.sleep(0.9)
            ok = [x for x in samples if x]
            body = {"ok": True, "node": node, "group": runner.cfg.get("label", gid),
                    "samples": samples,
                    "min": min(ok) if ok else None,
                    "max": max(ok) if ok else None,
                    "avg": round(sum(ok) / len(ok)) if ok else None,
                    "jitter": (max(ok) - min(ok)) if len(ok) > 1 else 0,
                    "ok_count": len(ok)}
            return self._send(200, json.dumps(body, ensure_ascii=False))

        if path == "/api/status":
            sync_subscription(eng)
            try:
                _px = api(controller_ctx(eng.cfg), "GET", "/proxies", timeout=6).get("proxies", {})
            except Exception:
                _px = {}
            try:
                _px = api(controller_ctx(eng.cfg), "GET", "/proxies", timeout=6).get("proxies", {})
            except Exception:
                _px = {}
            groups = []
            for gid, runner in eng.runners.items():
                snap = runner.snapshot()
                snap["id"] = gid
                snap["label"] = runner.cfg.get("label", gid)
                groups.append({"id": gid, "label": runner.cfg.get("label", gid),
                               "status": snap, "config": runner.cfg,
                               "invalid": bool(_px) and runner.cfg["group"] not in _px})
            ctl = dict(eng.controller or {})
            ok = controller_alive(eng.cfg)
            prev = getattr(eng, "_ctl_ok", None)
            eng._ctl_ok = ok
            if ok:
                ctl = detect_controller(eng.cfg) or ctl
                eng.last_ctl_ok = time.time()
            else:
                ctl = {}
            eng.controller = ctl
            if ok and prev is False:
                for runner in eng.runners.values():
                    if runner.cfg.get("enabled"):
                        runner.run(block=False)
            body = {"enabled": eng.cfg["enabled"], "port": eng.cfg["port"],
                    "version": VERSION,
                    "controller": eng.controller,
                    "groups": groups, "region_choices": REGION_CHOICES}
            return self._send(200, json.dumps(body, ensure_ascii=False))
        if path == "/api/log":
            try:
                with open(LOG_FILE, "r", encoding="utf-8") as fh:
                    lines = fh.readlines()[-80:]
            except OSError:
                lines = ["（暂无日志）\n"]
            return self._send(200, "".join(lines), "text/plain; charset=utf-8")
        if path == "/api/nodes":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            gid = (qs.get("id") or [""])[0]
            runner = eng.group(gid)
            if not runner:
                return self._send(404, json.dumps({"error": "unknown group"}))
            try:
                data = api(controller_ctx(eng.cfg), "GET",
                           "/proxies/%s" % urllib.parse.quote(runner.cfg["group"], safe=""),
                           timeout=10)
            except Exception as exc:
                return self._send(500, json.dumps({"error": str(exc)}, ensure_ascii=False))
            all_nodes = data.get("all") or []
            nodes = [n for n in all_nodes if is_node(n)]
            matched = [n for n in nodes if region_priority(n, runner.cfg["regions"]) is not None]
            pinned = (runner.cfg.get("pinned_node") or "").strip()
            items = []
            for n in nodes:
                rp = region_priority(n, runner.cfg["regions"]) or \
                     region_priority(n, REGION_CHOICES) or (999, "未知")
                items.append({"name": n, "region": rp[1], "pinned": n == pinned})
            return self._send(200, json.dumps({
                "now": data.get("now"), "nodes": nodes, "items": items,
                "total": len(all_nodes), "real": len(nodes),
                "matched": len(matched), "filtered": len(nodes) - len(matched),
            }, ensure_ascii=False))
        if path == "/api/sitecheck":
            return self._send(200, json.dumps(self.engine.site, ensure_ascii=False))
        if path == "/api/groups/available":
            ctx = controller_ctx(eng.cfg)
            try:
                data = api(ctx, "GET", "/proxies", timeout=10).get("proxies", {})
            except Exception as exc:
                return self._send(500, json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
            managed = {g.get("group") for g in eng.cfg["groups"]}
            out = []
            for name, info in data.items():
                if info.get("type") not in ("Selector", "URLTest", "Fallback"):
                    continue
                if name.strip().upper() == "GLOBAL":
                    continue
                out.append({"name": name, "type": info.get("type"),
                            "now": info.get("now"), "managed": name in managed})
            return self._send(200, json.dumps({"ok": True, "groups": out}, ensure_ascii=False))
        if path == "/api/regions/unknown":
            ctx = controller_ctx(eng.cfg)
            try:
                data = api(ctx, "GET", "/proxies", timeout=10).get("proxies", {})
            except Exception as exc:
                return self._send(500, json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
            unknown = []
            excluded = []
            for name, info in data.items():
                ptype = info.get("type")
                if ptype in ("Selector", "URLTest", "Fallback", "Direct", "Reject", "Compatible",
                             "Pass", "PassRule", "RejectDrop"):
                    continue
                if not is_node(name):
                    excluded.append({"name": name, "type": ptype})
                    continue
                if detect_region(name) is None:
                    unknown.append(name)
            return self._send(200, json.dumps({"ok": True, "nodes": unknown,
                                               "excluded": excluded,
                                               "regions": REGION_CHOICES,
                                               "overrides": eng.cfg.get("region_overrides") or {}},
                                              ensure_ascii=False))
        if path == "/api/update/check":
            return self._send(200, json.dumps(check_update(), ensure_ascii=False))
        if path == "/api/apps":
            data = live_apps()
            if not data.get("ok"):
                apps = lsof_apps()
                data = {"ok": True, "apps": apps, "count": len(apps), "mode": "system",
                        "tun": False, "find_process_mode": "",
                        "notice": "系统统计"}
            else:
                data["mode"] = "clash"
            data["session"] = {
                "download": SESSION_TRAFFIC["download"],
                "upload": SESSION_TRAFFIC["upload"],
                "seconds": int(time.time() - SESSION_TRAFFIC["since"]),
            }
            return self._send(200, json.dumps(data, ensure_ascii=False))
        if path == "/api/tun":
            return self._send(200, json.dumps(tun_state(), ensure_ascii=False))
        if path == "/api/vpn":
            return self._send(200, json.dumps({
                "ok": True, "vpns": list_system_vpns(), "platform": platform.system(),
                "tunnel": _active_tunnel(),
                "clients": _running_vpn_clients(),
                "enterprise": enterprise_vpns(),
                "settings_url": "x-apple.systempreferences:com.apple.NetworkExtensionSettingsUI.NESettingsUIExtension",
                "keep": eng.cfg.get("vpn_keep") or [],
                "interval": eng.cfg.get("vpn_interval", 60)}, ensure_ascii=False))
        if path == "/api/presets/ai-providers":
            return self._send(200, json.dumps(
                {"ok": True, "providers": [{"id": i, "name": n, "url": u} for i, n, u in AI_PROVIDERS]},
                ensure_ascii=False))
        if path == "/api/proxies":
            ctx = controller_ctx(eng.cfg)
            try:
                data = api(ctx, "GET", "/proxies", timeout=10).get("proxies", {})
            except Exception as exc:
                return self._send(500, json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
            names = [k for k, v in data.items()
                     if v.get("type") not in ("Selector", "URLTest", "Fallback", "Direct", "Reject", "Compatible")]
            return self._send(200, json.dumps({"ok": True, "proxies": names}, ensure_ascii=False))
        if path == "/api/subscriptions":
            current, items = read_subscriptions()
            health = load_health() or (eng.cfg.get("sub_health") or {})
            for it in items:
                rec = health.get(it["uid"]) or {}
                samples = rec.get("samples") or []
                ok = [x for x in samples if x.get("ok")]
                it["samples"] = samples[-12:]
                it["ok_count"] = len(ok)
                it["total_count"] = len(samples)
                it["avg_ms"] = round(sum(x["ms"] for x in ok if x.get("ms")) / len(ok)) if ok else None
                it["last_ms"] = samples[-1]["ms"] if samples else None
                it["last_ok"] = bool(samples[-1]["ok"]) if samples else None
                it["nodes_seen"] = samples[-1]["nodes"] if samples else 0
            return self._send(200, json.dumps({
                "ok": True, "current": current, "items": items,
                "interval": eng.cfg.get("sub_poll_interval", 600),
            }, ensure_ascii=False))
        if path == "/api/presets/ai":
            return self._send(200, json.dumps({"ok": True, "domains": AI_DOMAINS},
                                              ensure_ascii=False))
        if path == "/api/launcher/apps":
            apps = []
            for d in ("/Applications", os.path.expanduser("~/Applications")):
                try:
                    for n in sorted(os.listdir(d)):
                        if n.endswith(".app") and not n.endswith(" 代理.app"):
                            apps.append(os.path.join(d, n))
                except OSError:
                    pass
            return self._send(200, json.dumps({"ok": True, "apps": apps}, ensure_ascii=False))
        if path == "/api/monitor":
            data = load_monitor()
            brief = {"ts": data.get("ts"), "groups": {}}
            for gid, info in (data.get("groups") or {}).items():
                brief["groups"][gid] = {
                    "label": info.get("label"), "total": info.get("total"),
                    "ok": info.get("ok"), "failed": info.get("failed"),
                }
            return self._send(200, json.dumps(brief, ensure_ascii=False))
        if path == "/api/routes/history":
            hist = load_routes_history(10)
            return self._send(200, json.dumps({
                "ok": True,
                "history": [{"ts": h.get("ts"), "count": len(h.get("routes") or [])}
                            for h in hist]}, ensure_ascii=False))
        if path == "/api/routes":
            ctx = controller_ctx(eng.cfg)
            cur, uid = active_rules_uid(eng.cfg.get("clash_dir", ""))
            return self._send(200, json.dumps({
                "routes": eng.cfg.get("routes", []),
                "targets": list_targets(ctx),
                "rules_uid": uid,
                "active_profile": cur,
                "dirty": (load_applied_routes() !=
                          [dict(r) for r in (eng.cfg.get("routes") or [])]),
                "clash_dir": eng.cfg.get("clash_dir", ""),
            }, ensure_ascii=False))
        return self._send(404, json.dumps({"error": "not found"}))

    def do_PATCH(self):
        self.do_POST()

    def do_POST(self):
        if not self._guard():
            return
        path = urllib.parse.urlparse(self.path).path
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            self._send(400, json.dumps({"error": "bad content-length"}))
            return
        if length < 0 or length > 1024 * 1024:
            self._send(413, json.dumps({"error": "payload too large"}))
            return
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            payload = {}

        if path == "/api/routes":
            routes = payload.get("routes")
            if isinstance(routes, list):
                clean = []
                for r in routes[:200]:
                    if not isinstance(r, dict):
                        continue
                    val = str(r.get("value") or "").strip()
                    tgt = str(r.get("target") or "").strip()
                    typ = str(r.get("type") or "DOMAIN-SUFFIX").strip().upper()
                    if val and tgt:
                        clean.append({"type": typ, "value": val, "target": tgt})
                push_routes_history(self.engine.cfg.get("routes") or [])
                self.engine.cfg["routes"] = clean
                cur_uid = current_subscription().get("uid", "")
                if cur_uid:
                    self.engine.cfg.setdefault("sub_routes", {})[cur_uid] = [
                        dict(r) for r in clean]
                save_config(self.engine.cfg)
            return self._send(200, json.dumps({"ok": True,
                                               "routes": self.engine.cfg.get("routes", [])},
                                              ensure_ascii=False))
        if path == "/api/subscribe/check":
            ok, info = fetch_subscription(str(payload.get("url") or "").strip())
            return self._send(200, json.dumps({"ok": ok, "info": info}, ensure_ascii=False))
        if path == "/api/regions/override":
            name = str(payload.get("name") or "").strip()
            region = str(payload.get("region") or "").strip()
            if not name:
                return self._send(400, json.dumps({"ok": False, "error": "缺少节点名"}, ensure_ascii=False))
            overrides = dict(self.engine.cfg.get("region_overrides") or {})
            if region:
                overrides[name] = region
            else:
                overrides.pop(name, None)
            self.engine.cfg["region_overrides"] = overrides
            save_config(self.engine.cfg)
            refresh_region_state(self.engine.cfg)
            return self._send(200, json.dumps({"ok": True, "overrides": overrides}, ensure_ascii=False))
        if path == "/api/update/apply":
            res = apply_update(str(payload.get("url") or ""),
                               str(payload.get("name") or ""),
                               str(payload.get("mode") or "install"))
            return self._send(200, json.dumps(res, ensure_ascii=False))
        if path == "/api/routes/ai-fix":
            ctx = controller_ctx(self.engine.cfg)
            valid = set(list_targets(ctx))
            target = str(payload.get("target") or "").strip()
            if not target:
                for g in self.engine.cfg.get("groups") or []:
                    if g.get("role") == "ai" and g.get("group") in valid:
                        target = g["group"]
                        break
                if not target:
                    for g in self.engine.cfg.get("groups") or []:
                        if g.get("enabled") and g.get("group") in valid:
                            target = g["group"]
                            break
            if target not in valid:
                return self._send(422, json.dumps({
                    "ok": False, "error": "没有可用的目标分组"}, ensure_ascii=False))
            routes = [dict(r) for r in (self.engine.cfg.get("routes") or [])]
            have = {(r.get("type"), r.get("value")) for r in routes}
            added = 0
            for r in ai_compat_routes(target):
                if (r["type"], r["value"]) not in have:
                    routes.append(r)
                    added += 1
            self.engine.cfg["routes"] = routes
            cur_uid = current_subscription().get("uid", "")
            if cur_uid:
                self.engine.cfg.setdefault("sub_routes", {})[cur_uid] = [dict(r) for r in routes]
            save_config(self.engine.cfg)
            record_op("routes", "ai-compat", {"target": target, "added": added})
            return self._send(200, json.dumps({
                "ok": True, "target": target, "added": added,
                "total": len(routes)}, ensure_ascii=False))
        if path == "/api/subscriptions/poll":
            poll_subscriptions(self.engine, force=True)
            return self._send(200, json.dumps({"ok": True}, ensure_ascii=False))
        if path == "/api/subscriptions/activate":
            uid = str(payload.get("uid") or "").strip()
            res = switch_subscription(self.engine, uid)
            if res.get("ok"):
                self.engine.bump_epoch("subscription-switch")
            return self._send(200, json.dumps(res, ensure_ascii=False))
        if path == "/api/vpn":
            res = vpn_action(str(payload.get("name") or ""), str(payload.get("action") or ""))
            return self._send(200, json.dumps(res, ensure_ascii=False))
        if path == "/api/vpn/create":
            name = str(payload.get("name") or "").strip()
            server = str(payload.get("server") or "").strip()
            kind = str(payload.get("type") or "IKEv2")
            if not name or not server:
                return self._send(400, json.dumps({"ok": False, "error": "需要名称和服务器地址"}, ensure_ascii=False))
            try:
                data = build_vpn_mobileconfig(name, kind, server,
                                              str(payload.get("account") or ""),
                                              str(payload.get("password") or ""),
                                              str(payload.get("secret") or ""))
            except Exception as exc:
                return self._send(500, json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
            out = os.path.join(tempfile.gettempdir(), "autonode-vpn-%d.mobileconfig" % int(time.time()))
            with open(out, "wb") as fh:
                fh.write(data)
            os.chmod(out, 0o600)
            subprocess.run(["open", out], capture_output=True)

            def _cleanup(path):
                time.sleep(90)
                try:
                    if os.path.exists(path):
                        os.remove(path)
                except OSError:
                    pass

            threading.Thread(target=_cleanup, args=(out,), daemon=True).start()
            log("[VPN] 已生成配置描述文件：%s（等待系统确认安装）" % out)
            return self._send(200, json.dumps({"ok": True, "file": out}, ensure_ascii=False))
        if path == "/api/vpn/open":
            bundle = str(payload.get("bundle") or "").strip()
            name = str(payload.get("name") or "").strip()
            allowed = {app["bundle"] for app in ENTERPRISE_VPNS}
            for v in list_system_vpns():
                if v.get("bundle"):
                    allowed.add(v["bundle"])
            if bundle and bundle not in allowed:
                return self._send(400, json.dumps({"ok": False, "error": "未知应用"}, ensure_ascii=False))
            if not bundle and not name:
                return self._send(400, json.dumps({"ok": False, "error": "缺少应用标识"}, ensure_ascii=False))
            try:
                if bundle:
                    subprocess.Popen(["open", "-b", bundle])
                elif name:
                    subprocess.Popen(["open", "-a", name])
                else:
                    return self._send(400, json.dumps({"ok": False, "error": "缺少应用标识"}, ensure_ascii=False))
            except Exception as exc:
                return self._send(500, json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
            return self._send(200, json.dumps({"ok": True}, ensure_ascii=False))
        if path == "/api/vpn/keep":
            name = str(payload.get("name") or "").strip()
            enabled = bool(payload.get("enabled"))
            keep = [n for n in (self.engine.cfg.get("vpn_keep") or []) if n != name]
            if enabled and name:
                keep.append(name)
            self.engine.cfg["vpn_keep"] = keep
            save_config(self.engine.cfg)
            log("[VPN] %s 保持连接：%s" % (name, "开" if enabled else "关"))
            return self._send(200, json.dumps({"ok": True, "keep": keep}, ensure_ascii=False))
        if path == "/api/groups/create":
            name = str(payload.get("name") or "").strip()
            members = [str(m) for m in (payload.get("members") or []) if str(m).strip()]
            if not name or len(members) < 1:
                return self._send(400, json.dumps({"ok": False, "error": "需要名称和至少一个成员"},
                                                  ensure_ascii=False))
            cur, guid = active_groups_uid(self.engine.cfg.get("clash_dir", ""))
            if not guid:
                return self._send(400, json.dumps({"ok": False, "error": "当前订阅没有「分组」模板，无法创建"},
                                                  ensure_ascii=False))
            custom = [g for g in self.engine.cfg.get("custom_groups", []) if g.get("name") != name]
            custom.append({"name": name, "members": members})
            try:
                written = write_groups(self.engine.cfg["clash_dir"], guid, custom)
            except Exception as exc:
                return self._send(500, json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
            self.engine.cfg["custom_groups"] = custom
            save_config(self.engine.cfg)
            threading.Thread(target=restart_verge, daemon=True).start()
            log("创建分组 %s（成员 %d 个），等待内核重启" % (name, len(members)))
            return self._send(200, json.dumps({"ok": True, "file": written, "restarting": True},
                                              ensure_ascii=False))
        if path == "/api/launcher/create":
            return self._send(200, json.dumps(create_proxy_launcher(
                self.engine, str(payload.get("app") or ""),
                str(payload.get("name") or "")), ensure_ascii=False))
        if path == "/api/launcher/open":
            bundle = str(payload.get("bundle") or "")
            if not os.path.isdir(bundle):
                return self._send(404, json.dumps({"ok": False, "error": "启动器不存在"},
                                                  ensure_ascii=False))
            subprocess.run(["open", bundle], capture_output=True)
            return self._send(200, json.dumps({"ok": True}, ensure_ascii=False))
        if path == "/api/monitor/run":
            try:
                return self._send(200, json.dumps(monitor_once(self.engine), ensure_ascii=False))
            except Exception as exc:
                return self._send(200, json.dumps({"ok": False, "error": str(exc)},
                                                  ensure_ascii=False))
        if path == "/api/health/patrol":
            try:
                fixed = patrol_once(self.engine)
                return self._send(200, json.dumps({"ok": True, "fixed": fixed},
                                                  ensure_ascii=False))
            except Exception as exc:
                return self._send(200, json.dumps({"ok": False, "error": str(exc)},
                                                  ensure_ascii=False))
        if path == "/api/groups/ensure-ai":
            res = create_ai_client_group(self.engine)
            return self._send(200, json.dumps(res, ensure_ascii=False))
        if path == "/api/groups/add":
            g = self.engine.add_group(str(payload.get("name") or ""))
            return self._send(200, json.dumps({"ok": bool(g),
                                               "group": ({"id": g["id"], "label": g["label"]} if g else None)},
                                              ensure_ascii=False))
        if path == "/api/groups/remove":
            ok = self.engine.remove_group(str(payload.get("id") or ""))
            return self._send(200, json.dumps({"ok": ok}, ensure_ascii=False))
        if path == "/api/service":
            action = str(payload.get("action") or "")
            if action not in ("stop", "restart"):
                return self._send(400, json.dumps({"ok": False, "error": "unknown action"}))
            return self._send(200, json.dumps(service_control(action), ensure_ascii=False))
        if path == "/api/groups/rescan":
            added = rescan_groups(self.engine)
            return self._send(200, json.dumps({"ok": True, "added": added}, ensure_ascii=False))
        if path == "/api/routes/restore":
            idx = int(payload.get("index", 0) or 0)
            hist = load_routes_history(20)
            if not hist:
                return self._send(404, json.dumps({"ok": False, "error": "没有历史快照"},
                                                  ensure_ascii=False))
            entry = hist[-1 - idx] if 0 <= idx < len(hist) else None
            if not entry:
                return self._send(404, json.dumps({"ok": False, "error": "索引超出范围"},
                                                  ensure_ascii=False))
            push_routes_history(self.engine.cfg.get("routes") or [])
            self.engine.cfg["routes"] = [dict(r) for r in (entry.get("routes") or [])]
            cur_uid = current_subscription().get("uid", "")
            if cur_uid:
                self.engine.cfg.setdefault("sub_routes", {})[cur_uid] = [
                    dict(r) for r in self.engine.cfg["routes"]]
            save_config(self.engine.cfg)
            record_op("routes", "restored-history", {"index": idx,
                                                     "count": len(self.engine.cfg["routes"])})
            return self._send(200, json.dumps({
                "ok": True, "count": len(self.engine.cfg["routes"]),
                "routes": self.engine.cfg["routes"]}, ensure_ascii=False))
        if path == "/api/routes/apply":
            cur, uid = active_rules_uid(self.engine.cfg.get("clash_dir", ""))
            if not uid:
                return self._send(400, json.dumps(
                    {"ok": False, "error": "当前订阅没有「规则」模板，无法写入"}, ensure_ascii=False))
            try:
                written = write_rules(self.engine.cfg["clash_dir"], uid,
                                      self.engine.cfg.get("routes", []))
            except Exception as exc:
                return self._send(500, json.dumps({"ok": False, "error": str(exc)},
                                                  ensure_ascii=False))
            threading.Thread(target=restart_verge, daemon=True).start()
            self.engine.bump_epoch("rules-apply")
            save_applied_routes(self.engine.cfg.get("routes") or [])
            record_op("rules", "applied", {"file": os.path.basename(written)})
            return self._send(200, json.dumps({"ok": True, "file": written},
                                              ensure_ascii=False))
        if path == "/api/sitecheck":
            gid = payload.get("id")
            url = (payload.get("url") or "").strip()
            if not url:
                return self._send(400, json.dumps({"ok": False, "error": "url required"}))
            if self.engine.site.get("running"):
                return self._send(200, json.dumps({"ok": True, "already": True}))
            threading.Thread(target=site_check, args=(self.engine, gid, url),
                             daemon=True).start()
            return self._send(200, json.dumps({"ok": True}))
        if path == "/api/switch":
            return self._send(200, json.dumps(
                switch_group_node(self.engine, payload.get("id"), payload.get("name")),
                ensure_ascii=False))
        if path == "/api/run":
            gid = payload.get("id")
            for rid, runner in self.engine.runners.items():
                if gid in (None, "", rid):
                    runner.run(block=False)
            return self._send(200, json.dumps({"ok": True}))
        if path == "/api/groups/bind":
            gid = payload.get("id")
            new_group = str(payload.get("group") or "").strip()
            migrate = bool(payload.get("migrateRoutes"))
            runner = self.engine.runners.get(gid)
            if runner is None:
                return self._send(404, json.dumps({"ok": False, "error": "分组不存在"},
                                                  ensure_ascii=False))
            if not new_group:
                return self._send(400, json.dumps({"ok": False, "error": "缺少目标分组"},
                                                  ensure_ascii=False))
            ctx = controller_ctx(self.engine.cfg)
            try:
                px = api(ctx, "GET", "/proxies", timeout=8).get("proxies", {})
            except Exception as exc:
                return self._send(200, json.dumps({"ok": False, "error": str(exc)},
                                                  ensure_ascii=False))
            info = px.get(new_group)
            if not info or info.get("type") not in ("Selector", "URLTest", "Fallback"):
                return self._send(422, json.dumps({"ok": False, "error": "目标不是可管理分组"},
                                                  ensure_ascii=False))
            old_group = runner.cfg.get("group")
            cfg = json.loads(json.dumps(self.engine.cfg))
            for g in cfg.get("groups") or []:
                if g.get("id") == gid:
                    if g.get("label") == old_group:
                        g["label"] = new_group
                    g["group"] = new_group
            migrated = 0
            if migrate and old_group and old_group != new_group:
                for r in cfg.get("routes") or []:
                    if r.get("target") == old_group:
                        r["target"] = new_group
                        migrated += 1
            self.engine.cfg = cfg
            save_config(cfg)
            runner.cfg["group"] = new_group
            if runner.cfg.get("label") == old_group:
                runner.cfg["label"] = new_group
            runner.last_detail = {"action": "bound", "message": "已绑定到 " + new_group}
            cur_uid = current_subscription().get("uid", "")
            if cur_uid:
                self.engine.cfg.setdefault("sub_bindings", {})[cur_uid] = {
                    x["id"]: x.get("group") for x in self.engine.cfg.get("groups") or []
                }
                save_config(self.engine.cfg)
            self.engine.bump_epoch("group-rebind")
            record_op("group", "rebound", {"id": gid, "from": old_group,
                                           "to": new_group, "routes": migrated})
            return self._send(200, json.dumps({"ok": True, "group": new_group,
                                               "routesMigrated": migrated},
                                              ensure_ascii=False))
        if path == "/api/v2/config":
            expected = payload.get("expectedRevision")
            patch = payload.get("patch") or {}
            current_rev = int(self.engine.cfg.get("config_revision", 1))
            if expected is not None and int(expected) != current_rev:
                return self._send(409, json.dumps({
                    "ok": False, "error": "revision 冲突", "revision": current_rev},
                    ensure_ascii=False))
            allowed = ("enabled", "vpn_keep", "vpn_interval", "sub_poll_interval")
            applied = {}
            for key in allowed:
                if key not in patch:
                    continue
                val = patch[key]
                try:
                    if key in ("enabled",):
                        val = bool(val)
                    elif key in ("vpn_interval", "sub_poll_interval"):
                        val = max(120, int(val))
                    elif key == "vpn_keep":
                        val = [str(x) for x in (val or [])]
                    applied[key] = val
                except Exception:
                    return self._send(422, json.dumps({
                        "ok": False, "error": "字段无效: %s" % key}, ensure_ascii=False))
            if not applied:
                return self._send(422, json.dumps({
                    "ok": False, "error": "没有可应用的字段"}, ensure_ascii=False))
            self.engine.cfg.update(applied)
            self.engine.cfg["config_revision"] = current_rev + 1
            save_config(self.engine.cfg)
            record_op("config", "saved", {"revision": current_rev + 1, "keys": list(applied)})
            return self._send(200, json.dumps({
                "ok": True, "revision": current_rev + 1, "applied": applied},
                ensure_ascii=False))
        if path == "/api/config":
            gid = payload.get("id")
            patch = payload.get("patch") or {}
            if isinstance(patch, dict) and patch.get("enabled"):
                for g in self.engine.cfg.get("groups") or []:
                    if g.get("id") == gid:
                        continue
                    if g.get("enabled") and g.get("group") == next(
                            (x.get("group") for x in self.engine.cfg["groups"]
                             if x.get("id") == gid), None):
                        return self._send(409, json.dumps({
                            "ok": False,
                            "error": "「%s」已由另一个分组管理，不能同时启用" % g.get("group")},
                            ensure_ascii=False))
            updated = self.engine.update_group(gid, patch)
            return self._send(200, json.dumps({"ok": bool(updated), "config": updated}, ensure_ascii=False))
        return self._send(404, json.dumps({"error": "not found"}))


# ------------------------------------------------------------------ 入口

def main(argv):
    if IS_WIN and getattr(sys, "frozen", False) and "--installed" not in argv:
        windows_self_install()
        return 0
    engine = Engine()

    if "--once" in argv or "--dry-run" in argv:
        target = None
        for a in argv:
            if a in ("--once", "--dry-run"):
                continue
            target = a
        out = []
        for gid, runner in engine.runners.items():
            if target and target not in (gid, runner.cfg.get("group")):
                continue
            out.append(run_group(engine, runner.cfg, dry_run="--dry-run" in argv))
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    if "--serve" in argv:
        Handler.engine = engine
        port = int(engine.cfg["port"])
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        except OSError as exc:
            log("控制台启动失败（端口 %d）：%s" % (port, exc))
            return 1
        log("控制台已启动：http://127.0.0.1:%d（分组：%s）"
            % (port, "、".join(g["label"] for g in engine.cfg["groups"])))
        engine.start()
        threading.Thread(target=vpn_watchdog, args=(engine,), daemon=True).start()
        threading.Thread(target=sub_poller, args=(engine,), daemon=True).start()
        threading.Thread(target=traffic_sampler, args=(engine,), daemon=True).start()
        threading.Thread(target=health_patrol, args=(engine,), daemon=True).start()
        threading.Thread(target=node_monitor, args=(engine,), daemon=True).start()
        threading.Thread(target=pin_guard, args=(engine,), daemon=True).start()
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        return 0

    print(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
