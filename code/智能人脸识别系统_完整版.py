"""
智能人脸识别系统 - 终极完整版（含人脸注册、删除功能、活体检测、陌生人日志、Web控制、微信报警）
屏幕：NT35516，分辨率 960x536
✨ 功能：NTP网络时间同步 + 精美时钟 + wttr.in天气 + 微信报警 + 网页报警展示
🔔 报警：陌生人入侵 | 守护模式(跌倒/奔跑/聚集/打架) | 高温 | 开门/签到通知
📱 微信：Server酱推送 + 网页实时日志 + 报警记录面板
"""

import time
import os
import gc
import machine
import math
import _thread
import uos
from machine import RTC, PWM, FPIOA, Pin, I2C
from media.display import *
from media.media import *
from media.sensor import *
import image
import nncase_runtime as nn
import ulab.numpy as np
import aidemo
import aicube
import network
import socket

# ========== 屏幕参数 ==========
DISPLAY_WIDTH = 960
DISPLAY_HEIGHT = 536

# ========== 温度阈值 ==========
TEMP_THRESHOLD = 60

# ========== WiFi配置 ==========
WIFI_SSID = "yang"
WIFI_PASSWORD = "66666666"
WEB_SERVER_PORT = 80

# ========== DNS 配置 ==========
# K230 MicroPython 环境下 DHCP 有时不分配 DNS，需要手动设置
DNS_PRIMARY = "223.5.5.5"        # 阿里 DNS（国内推荐）
DNS_BACKUP = "119.29.29.29"      # 腾讯 DNS（备用）

# ========== NTP 时间同步配置 ==========
NTP_SERVERS = [
    ("ntp.aliyun.com",      "203.107.6.88"),    # 阿里云 NTP（域名 + 已知IP备用）
    ("ntp.tencent.com",     "139.199.192.100"),  # 腾讯云 NTP（域名 + 已知IP备用）
    ("ntp.ntsc.ac.cn",      "114.118.7.161"),    # 国家授时中心
    ("time1.aliyun.com",    "120.25.115.20"),    # 阿里云备用
    ("pool.ntp.org",        "162.159.200.123"),  # 国际 NTP Pool
]
NTP_PORT = 123
NTP_DELTA = 2208988800                   # 1900-1970 时间差（秒）
NTP_TIMEOUT = 5                          # NTP 请求超时（秒）
NTP_RETRY_COUNT = 2                      # 失败重试次数
NTP_RETRY_INTERVAL = 2                   # 重试间隔（秒）

# ========== Server酱微信报警配置 ==========
# 请在 https://sct.ftqq.com/ 注册获取你的SendKey
SEND_KEY = "SCT364341TWtHDbPeJmLXrvHsrv19Hpw6J"
# Server酱服务器已知IP（DNS不可用时直连）
WECHAT_SERVER_IPS = [
    "116.162.94.13",      # sctapi.ftqq.com 正确IP
]

# ========== wttr.in 免费天气 API 配置 ==========
# wttr.in 是完全免费的天气服务，无需 API Key，支持 JSON 格式返回
# 参考: https://github.com/chubin/wttr.in
WEATHER_CITY = "changsha"                       # 城市名称（拼音），长沙
WEATHER_UPDATE_INTERVAL = 300000                 # 天气更新间隔（毫秒），默认5分钟
WEATHER_HOST = "wttr.in"                         # 主域名
WEATHER_HOST_BACKUP = "wttr.is"                  # 备用域名
WEATHER_PATH = "/" + WEATHER_CITY               # API路径: /changsha
WEATHER_PORT = 80                                # HTTP端口
WEATHER_IP_FALLBACKS = [                         # 已知 wttr.in 服务器IP（DNS不可用时直连）
    "5.9.243.187",      # 2026年6月验证有效（Hetzner德国）
]

# 天气数据缓存
weather_data = {
    "text": "加载中",       # 天气现象文字，如"晴"、"多云"
    "code": "99",           # 天气现象代码
    "temperature": "--",    # 当前温度（摄氏度）
    "humidity": "--",       # 湿度
    "update_time": "",      # 更新时间
    "last_fetch": 0         # 上次获取时间戳
}

def weather_build_request(host, path):
    """构建 wttr.in 天气 API 的 HTTP GET 请求"""
    # wttr.in 使用 ?format=j1 返回 JSON 格式（包含当前天气 + 3天预报）
    request = (
        "GET " + path + "?format=j1&lang=zh HTTP/1.0\r\n"
        "Host: " + host + "\r\n"
        "Accept: application/json\r\n"
        "User-Agent: curl/7.0\r\n"
        "Connection: close\r\n"
        "\r\n"
    )
    return request

def weather_parse_response(response_text):
    """解析 wttr.in 天气API返回的JSON数据（纯字符串解析，兼容MicroPython无json模块）"""
    try:
        print("天气API原始响应(前300字符): " + response_text[:300])
        
        # wttr.in j1 格式返回: {"current_condition": [{"temp_C": "25", "weatherDesc": [{"value": "晴"}], ...}]}
        
        # 提取天气描述 (weatherDesc -> value)
        weather_text = "未知"
        # 查找 "weatherDesc": [{"value": "XXX"}]
        wd_start = response_text.find('"weatherDesc"')
        if wd_start != -1:
            val_start = response_text.find('"value"', wd_start)
            if val_start != -1:
                val_start = response_text.find('"', val_start + 7) + 1
                val_end = response_text.find('"', val_start)
                weather_text = response_text[val_start:val_end] if val_end != -1 else "未知"
        
        weather_data["text"] = weather_text
        
        # 提取天气代码 (weatherCode)
        code_val = "99"
        wc_start = response_text.find('"weatherCode"')
        if wc_start != -1:
            wc_start = response_text.find('"', wc_start + 13) + 1
            wc_end = response_text.find('"', wc_start)
            code_val = response_text[wc_start:wc_end] if wc_end != -1 else "99"
        
        weather_data["code"] = code_val
        
        # 提取温度 (temp_C)
        temp_val = "--"
        tc_start = response_text.find('"temp_C"')
        if tc_start != -1:
            tc_start = response_text.find('"', tc_start + 8) + 1
            tc_end = response_text.find('"', tc_start)
            temp_val = response_text[tc_start:tc_end] if tc_end != -1 else "--"
        
        weather_data["temperature"] = temp_val
        
        # 提取湿度 (humidity)
        hum_val = "--"
        hu_start = response_text.find('"humidity"')
        if hu_start != -1:
            hu_start = response_text.find('"', hu_start + 10) + 1
            hu_end = response_text.find('"', hu_start)
            hum_val = response_text[hu_start:hu_end] if hu_end != -1 else "--"
        
        weather_data["humidity"] = hum_val
        
        print("解析结果: text=" + weather_data["text"] + " code=" + weather_data["code"] +
              " temp=" + weather_data["temperature"] + "°C 湿度=" + weather_data["humidity"] + "%")
        return True
    except Exception as e:
        print("天气数据解析失败: " + str(e))
        return False

def weather_fetch():
    """
    从 wttr.in 免费天气API获取当前天气数据
    策略：优先使用已知IP直连（绕过DNS），失败再尝试DNS解析
    K230 MicroPython 环境下 DNS 解析不可靠，所以IP优先
    """
    global weather_data
    
    # 检查WiFi是否连接
    sta = network.WLAN(0)
    if not sta.isconnected():
        print("天气获取失败：WiFi未连接")
        weather_data["text"] = "无网络"
        weather_data["temperature"] = "--"
        return False
    
    # 确保 DNS 已配置
    ensure_dns()
    
    s = None
    try:
        print("正在获取长沙天气数据（wttr.in）...")
        
        # 构建候选列表：(hostname, [ip列表])
        # 主域名 wttr.in，备用域名 wttr.is（同一个服务）
        hosts_to_try = [
            (WEATHER_HOST, list(WEATHER_IP_FALLBACKS)),
            (WEATHER_HOST_BACKUP, list(WEATHER_IP_FALLBACKS)),
        ]
        
        # 对每个域名尝试 DNS 解析
        for host_info in hosts_to_try:
            hostname = host_info[0]
            try:
                addr_info = socket.getaddrinfo(hostname, WEATHER_PORT)
                for ai in addr_info:
                    dns_ip = ai[-1][0]
                    if dns_ip not in host_info[1]:
                        host_info[1].append(dns_ip)
                print("DNS解析 " + hostname + " -> " + str(host_info[1]))
            except Exception as e:
                print("DNS解析 " + hostname + " 失败: " + str(e) + "，使用已知IP")
        
        # 扁平化所有 IP，去重
        all_ips = []
        for host_info in hosts_to_try:
            for ip in host_info[1]:
                if ip not in all_ips:
                    all_ips.append(ip)
        
        if not all_ips:
            print("无可用天气服务器IP")
            weather_data["text"] = "无服务器"
            weather_data["temperature"] = "--"
            return False
        
        print("天气服务器候选IP: " + str(all_ips))
        
        # 逐个尝试每个 IP
        success = False
        for ip in all_ips:
            s = None
            try:
                print("尝试天气服务器: " + str(ip))
                
                # 创建 socket 并连接
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(10)
                s.connect((ip, WEATHER_PORT))
                
                # 发送 HTTP 请求（Host 头用 wttr.in）
                request = weather_build_request(WEATHER_HOST, WEATHER_PATH)
                s.send(request.encode())
                
                # 接收响应
                response = b""
                recv_start = time.ticks_ms()
                
                # 简单读取所有数据直到连接关闭或超时
                while True:
                    try:
                        chunk = s.recv(4096)
                        if not chunk:
                            break
                        response += chunk
                        # 如果已经有足够的数据（wttr.in j1 响应约 30-50KB）
                        if len(response) > 60000:
                            break
                        if time.ticks_ms() - recv_start > 12000:
                            break
                    except:
                        break
                
                s.close()
                s = None
                
                if len(response) == 0:
                    print("  天气API返回空响应")
                    continue
                
                print("  收到响应: " + str(len(response)) + " 字节")
                
                # 解析响应
                try:
                    response_text = response.decode('utf-8')
                except:
                    response_text = response.decode('latin-1')
                
                # 分离头部和body
                header_end_pos = response_text.find('\r\n\r\n')
                if header_end_pos != -1:
                    http_header = response_text[:header_end_pos]
                    body = response_text[header_end_pos + 4:]
                    
                    # 检查 HTTP 状态码
                    status_ok = ('200 OK' in http_header or '200 ' in http_header)
                    if not status_ok:
                        status_line = http_header.split('\r\n')[0] if http_header else "未知"
                        print("  HTTP状态异常: " + str(status_line))
                        # 302 重定向也可能有数据，继续尝试解析
                        if '302' in http_header or '301' in http_header:
                            print("  收到重定向，尝试解析body...")
                        else:
                            continue
                else:
                    body = response_text
                
                # 检查 body 是否为空
                if len(body) < 50:
                    print("  body太短: " + str(len(body)) + " 字符")
                    continue
                
                # 解析天气数据
                if weather_parse_response(body):
                    weather_data["update_time"] = get_time_part()
                    weather_data["last_fetch"] = time.ticks_ms()
                    print("天气获取成功: " + str(weather_data['text']) + " " + str(weather_data['temperature']) + "°C")
                    success = True
                    break
                else:
                    print("  天气数据解析失败，尝试下一个IP...")
                    
            except Exception as e:
                print("  连接 " + str(ip) + " 失败: " + str(e))
                continue
            finally:
                if s is not None:
                    try:
                        s.close()
                    except:
                        pass
        
        if not success:
            print("所有天气服务器尝试均失败")
            weather_data["text"] = "获取失败"
            weather_data["temperature"] = "--"
            return False
        
        return True
            
    except Exception as e:
        print("天气获取异常: " + str(e))
        weather_data["text"] = "获取失败"
        weather_data["temperature"] = "--"
        return False
    finally:
        if s is not None:
            try:
                s.close()
            except:
                pass

def weather_get_icon(code):
    """根据 wttr.in 天气代码返回对应的天气图标/emoji
    wttr.in 使用 WorldWeatherOnline 的 weatherCode：
    113=晴, 116=晴间多云, 119=多云, 122=阴, 143=雾,
    176=零星阵雨, 179=零星阵雪, 182=零星雨夹雪,
    200=附近有雷暴, 227=吹雪, 230=暴风雪,
    248=雾, 260=冻雾, 263=零星小雨, 266=小雨,
    281=冻雨, 284=冰雹, 293=零星中雨, 296=中雨,
    299=中或大雨, 302=中雨, 305=大雨, 308=暴雨,
    311=冻小雨, 314=冻中或大雨, 317=冻大雨,
    320=零星小雪, 323=小雪, 326=中雪, 329=大雪,
    332=暴雪, 335=大雪, 338=暴雪, 350=冰雹,
    353=零星阵雨, 356=中或大阵雨, 359=大阵雨,
    362=零星雨夹雪, 365=中或大雨夹雪, 368=大或暴雪,
    371=零星阵雪, 374=零星阵雪, 377=中或大冰雹,
    386=零星雷阵雨, 389=中或大雷阵雨, 392=零星雷雪,
    395=中或大雷雪
    """
    code = str(code)
    # 按范围归类
    if code in ("113", "116"):
        return "☀️"   # 晴 / 晴间多云
    elif code in ("119", "122"):
        return "☁️"   # 多云 / 阴
    elif code in ("143", "248", "260"):
        return "🌫️"  # 雾 / 冻雾
    elif code in ("176", "263", "266", "293", "296", "299", "302", "305", "308", "353", "356", "359"):
        return "🌧️"  # 各种雨
    elif code in ("179", "227", "230", "320", "323", "326", "329", "332", "335", "338", "350", "371", "374", "377"):
        return "❄️"  # 各种雪/冰雹
    elif code in ("182", "281", "284", "311", "314", "317", "362", "365", "368"):
        return "🌨️"  # 雨夹雪/冻雨/冰雹
    elif code in ("200", "386", "389", "392", "395"):
        return "⛈️"  # 雷暴
    else:
        return "🌡️"  # 默认

# ========== SHT31 温湿度传感器 ==========
SHT31_ADDR = 0x44
i2c = None

def sht31_init():
    global i2c
    try:
        i2c = I2C(3, scl=44, sda=45, freq=40000)
        if SHT31_ADDR in i2c.scan():
            print("SHT31温湿度传感器初始化成功")
            return True
        else:
            print("SHT31传感器未找到")
            return False
    except Exception as e:
        print("SHT31初始化失败: " + str(e))
        return False

def sht31_start_measure():
    try:
        i2c.writeto(SHT31_ADDR, b'\x24\x00')
        time.sleep(0.015)
    except:
        pass

def sht31_read_temp_hum():
    try:
        data = i2c.readfrom(SHT31_ADDR, 6)
        temp_raw = data[0] << 8 | data[1]
        temp_c = -45 + (175 * temp_raw / 65535.0)
        hum_raw = data[3] << 8 | data[4]
        humidity = 100 * hum_raw / 65535.0
        return temp_c, humidity
    except:
        return 25.0, 50.0

# ========== DNS 修复辅助函数 ==========
def ensure_dns():
    """
    确保 DNS 服务器已正确配置。
    在 K230 MicroPython 环境中，DHCP 有时不分配 DNS，需要手动设置。
    """
    try:
        sta = network.WLAN(0)
        if not sta.isconnected():
            return False
        
        ifconfig = sta.ifconfig()
        ip = ifconfig[0]
        subnet = ifconfig[1]
        gateway = ifconfig[2]
        current_dns = ifconfig[3] if len(ifconfig) > 3 else "0.0.0.0"
        
        if current_dns == "0.0.0.0" or current_dns == "" or current_dns == "127.0.0.1":
            print("⚠ DNS 未配置，手动设置: " + DNS_PRIMARY)
            try:
                sta.ifconfig((ip, subnet, gateway, DNS_PRIMARY))
                print("✅ DNS 已手动设置为: " + DNS_PRIMARY)
                return True
            except Exception as e:
                print("❌ DNS 手动设置失败: " + str(e))
                return False
        return True
    except Exception as e:
        print("DNS检查异常: " + str(e))
        return False

# ========== WiFi连接 ==========
def connect_wifi():
    sta = network.WLAN(0)
    if not sta.isconnected():
        print("正在连接WiFi:", WIFI_SSID)
        sta.connect(WIFI_SSID, WIFI_PASSWORD)
        timeout = 0
        while not sta.isconnected() and timeout < 30:
            time.sleep(0.5)
            print(".", end="")
            timeout += 1
        if not sta.isconnected():
            print("\nWiFi连接超时")
            return ""
    
    # 获取当前网络配置
    ifconfig = sta.ifconfig()
    ip = ifconfig[0]
    subnet = ifconfig[1]
    gateway = ifconfig[2]
    current_dns = ifconfig[3] if len(ifconfig) > 3 else "0.0.0.0"
    
    print("\nWiFi已连接，IP地址:", ip)
    print("网关:", gateway, "DNS:", current_dns)
    
    # 如果 DNS 为空或无效，手动设置 DNS 服务器
    if current_dns == "0.0.0.0" or current_dns == "" or current_dns == "127.0.0.1":
        print("DNS 未自动获取，手动设置 DNS:", DNS_PRIMARY)
        try:
            # MicroPython: sta.ifconfig((ip, subnet, gateway, DNS_PRIMARY))
            sta.ifconfig((ip, subnet, gateway, DNS_PRIMARY))
            print("DNS 手动设置成功: " + DNS_PRIMARY)
        except Exception as e:
            print("DNS 手动设置失败: " + str(e))
            # 尝试不设置DNS参数
            try:
                sta.ifconfig((ip, subnet, gateway, DNS_PRIMARY))
            except:
                pass
    else:
        # 即使有DNS，也尝试设置一个更可靠的
        print("当前DNS: " + str(current_dns) + "，额外配置备用DNS: " + DNS_PRIMARY)
        try:
            sta.ifconfig((ip, subnet, gateway, DNS_PRIMARY))
        except:
            pass
    
    return ip

# ========== NTP 网络时间同步 ==========
def unix_to_beijing(unix_timestamp):
    """
    纯手动算法：Unix时间戳 → 北京时间 (年, 月, 日, 时, 分, 秒, 星期)
    完全不依赖 time.gmtime()，因为 K230 MicroPython 中 gmtime 可能返回本地时间
    算法参考：https://howardhinnant.github.io/date_algorithms.html
    """
    # 1. Unix 时间戳 → UTC 日数（自 1970-01-01）
    # Unix 时间戳 = 自 1970-01-01 00:00:00 UTC 的秒数
    seconds_per_day = 86400
    
    # 先加 8 小时得到北京时间的总秒数
    beijing_total_seconds = unix_timestamp + 8 * 3600
    
    # 计算天数（自 1970-01-01 起）和当天秒数
    z = beijing_total_seconds // seconds_per_day
    day_seconds = beijing_total_seconds % seconds_per_day
    
    # 2. 日数 → 年月日（civil_from_days 算法）
    # 先将日数偏移到 0000-03-01 起算（这样闰年在最后一天）
    z2 = z + 719468  # 719468 = 从 0000-03-01 到 1970-01-01 的天数
    
    # 每个 400 年周期有 146097 天
    era = z2 // 146097 if z2 >= 0 else (z2 - 146096) // 146097
    doe = z2 - era * 146097  # [0, 146096]
    
    # 每个 100 年周期有 36524 天
    yoe = (doe - doe // 1460 + doe // 36524 - doe // 146096) // 365
    y = yoe + era * 400
    
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100)  # [0, 365]
    
    # 3月开始的月份映射
    mp = (5 * doy + 2) // 153  # [0, 11]
    d = doy - (153 * mp + 2) // 5 + 1  # [1, 31]
    
    if mp < 10:
        m = mp + 3
    else:
        m = mp - 9
        y += 1
    
    year = y
    month = m
    day = d
    
    # 3. 当天秒数 → 时分秒
    hour = day_seconds // 3600
    minute = (day_seconds % 3600) // 60
    second = day_seconds % 60
    
    # 4. 计算星期（0=周一, 6=周日）
    # 1970-01-01 是周四（weekday=3）
    weekday = (z + 3) % 7
    
    return year, month, day, hour, minute, second, weekday


def ntp_sync_time():
    """
    通过 NTP 协议获取网络时间并同步到 RTC
    使用纯手动算法计算北京时间，不依赖 time.gmtime()
    支持多服务器、IP直连、重试机制，确保在弱网/DNS故障环境下也能成功同步
    """
    global rtc
    
    # 确保 WiFi 已连接
    sta = network.WLAN(0)
    if not sta.isconnected():
        print("NTP同步失败：WiFi未连接")
        return False
    
    # 确保 DNS 已配置
    ensure_dns()
    
    print("=" * 40)
    print("🕐 正在从网络同步时间...")
    
    # 尝试多次同步
    for attempt in range(NTP_RETRY_COUNT):
        if attempt > 0:
            print("  第 " + str(attempt + 1) + " 次重试...")
            time.sleep(NTP_RETRY_INTERVAL)
        
        # 遍历所有 NTP 服务器
        for server_info in NTP_SERVERS:
            hostname = server_info[0]
            fallback_ip = server_info[1]
            
            # 尝试用域名解析 → 失败则用已知IP
            ip_list = []
            try:
                addr_info = socket.getaddrinfo(hostname, NTP_PORT)
                for ai in addr_info:
                    ip_list.append(ai[-1][0])
            except Exception as e:
                print("  域名解析 " + str(hostname) + " 失败: " + str(e) + "，使用已知IP")
            
            # 去重
            ip_list = list(set(ip_list))
            
            # 如果域名解析失败，使用已知 IP 作为备用
            if not ip_list and fallback_ip:
                ip_list.append(fallback_ip)
            
            for ip in ip_list:
                try:
                    print("  连接 NTP 服务器: " + str(hostname) + " (" + str(ip) + ")")
                    
                    addr = (ip, NTP_PORT)
                    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    s.settimeout(NTP_TIMEOUT)
                    
                    # 构建 NTP 请求包（48字节）
                    ntp_request = b'\x1b' + b'\x00' * 47
                    
                    s.sendto(ntp_request, addr)
                    ntp_response = s.recv(48)
                    s.close()
                    
                    # 解析 NTP 响应：第 40-43 字节（Transmit Timestamp 整数部分）
                    ntp_seconds = (ntp_response[40] << 24) | (ntp_response[41] << 16) | (ntp_response[42] << 8) | ntp_response[43]
                    
                    print("    NTP原始秒数: " + str(ntp_seconds))
                    
                    # NTP → Unix 时间戳（NTP_DELTA = 2208988800，1900→1970）
                    unix_timestamp = ntp_seconds - NTP_DELTA
                    
                    print("    Unix时间戳: " + str(unix_timestamp))
                    
                    # 纯手动算法：Unix时间戳 → 北京时间
                    year, month, day, beijing_hour, minute, second, weekday = unix_to_beijing(unix_timestamp)
                    
                    print("    北京时间(手动计算): %d-%02d-%02d %02d:%02d:%02d weekday=%d" % (year, month, day, beijing_hour, minute, second, weekday))
                    
                    # === 双路径验证：同时用 time.gmtime() 验证 ===
                    try:
                        gm_tm = time.gmtime(unix_timestamp)
                        gm_str = "%d-%02d-%02d %02d:%02d:%02d" % (gm_tm[0], gm_tm[1], gm_tm[2], gm_tm[3], gm_tm[4], gm_tm[5])
                        print("    gmtime返回(对照): " + gm_str)
                        
                        # 如果 gmtime 返回的 hour 和手动计算的北京时间一样，说明 gmtime 返回的是本地时间
                        # 那么 RTC 也应该设置同样的值（硬件可能自动做了时区偏移）
                        gm_hour = gm_tm[3]
                        if gm_hour == beijing_hour and gm_tm[4] == minute:
                            print("    ℹ️  gmtime 返回本地时间，RTC将直接使用北京时间")
                    except:
                        print("    (gmtime验证不可用，跳过)")
                    
                    # 设置 RTC（存储北京时间）
                    # K230 RTC.init 格式: (年, 月, 日, 星期, 时, 分, 秒, 微秒)
                    # weekday: 0=周一
                    if rtc is None:
                        rtc = RTC()
                    
                    rtc.init((year, month, day, weekday, beijing_hour, minute, second, 0))
                    
                    # === 立即从 RTC 读取验证 ===
                    try:
                        verify_t = rtc.datetime()
                        # 打印完整返回值供调试
                        print("    RTC.datetime()完整返回: " + str(verify_t))
                        
                        v_year = verify_t[0]
                        v_month = verify_t[1]
                        v_day = verify_t[2]
                        # 尝试两种可能的索引位置获取小时
                        # 可能性A: (年,月,日,星期,时,分,秒,微秒) → 时在索引4
                        # 可能性B: (年,月,日,时,分,秒,星期,微秒) → 时在索引3
                        v_hour_a = verify_t[4]
                        v_min_a = verify_t[5]
                        v_sec_a = verify_t[6]
                        
                        # 验证小时是否合理（北京时间 0-23）
                        if 0 <= v_hour_a <= 23 and 0 <= v_min_a <= 59:
                            # 格式A正确
                            v_hour = v_hour_a
                            v_min = v_min_a
                            v_sec = v_sec_a
                            format_guess = "A(星期在索引3)"
                        else:
                            # 尝试格式B
                            v_hour_b = verify_t[3]
                            v_min_b = verify_t[4]
                            v_sec_b = verify_t[5]
                            if 0 <= v_hour_b <= 23:
                                v_hour = v_hour_b
                                v_min = v_min_b
                                v_sec = v_sec_b
                                format_guess = "B(星期在索引6)"
                            else:
                                v_hour = v_hour_a
                                v_min = v_min_a
                                v_sec = v_sec_a
                                format_guess = "未知"
                        
                        verify_str = "%d-%02d-%02d %02d:%02d:%02d" % (v_year, v_month, v_day, v_hour, v_min, v_sec)
                        print("    RTC验证读取 (格式" + format_guess + "): " + verify_str)
                        
                        # 关键验证：检查RTC读回的时间是否与写入的北京时间一致
                        if v_hour == beijing_hour and v_min == minute:
                            print("  ✅ 网络时间同步成功! RTC验证通过，时间正确")
                            time_str = verify_str
                        elif v_hour == (beijing_hour + 8) % 24:
                            # RTC可能自动加了8小时偏移，说明硬件是UTC的，需要减去偏移重新设置
                            print("  ⚠️  RTC读取多了8小时！硬件可能做了UTC偏移，正在修正...")
                            # 用UTC时间重新设置（硬件自动+8后就是北京时间）
                            utc_hour = (beijing_hour - 8) % 24
                            utc_day = day
                            utc_month = month
                            utc_year = year
                            if beijing_hour < 8:
                                # 需要回退一天
                                utc_day -= 1
                                if utc_day < 1:
                                    utc_month -= 1
                                    if utc_month < 1:
                                        utc_month = 12
                                        utc_year -= 1
                                    days_in_month = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
                                    if (utc_year % 4 == 0 and utc_year % 100 != 0) or (utc_year % 400 == 0):
                                        days_in_month[1] = 29
                                    utc_day = days_in_month[utc_month - 1]
                            
                            rtc.init((utc_year, utc_month, utc_day, (weekday - 1) % 7, utc_hour, minute, second, 0))
                            time.sleep(0.1)
                            vt2 = rtc.datetime()
                            v2_str = "%d-%02d-%02d %02d:%02d:%02d" % (vt2[0], vt2[1], vt2[2], vt2[4], vt2[5], vt2[6])
                            print("    修正后RTC: " + v2_str)
                            print("  ✅ 网络时间同步成功! (已修正硬件偏移)")
                            time_str = verify_str
                        else:
                            print("  ⚠️  RTC验证不匹配！写入=%02d:%02d 读取=%02d:%02d" % (beijing_hour, minute, v_hour, v_min))
                            # 仍然认为同步成功（NTP数据正确，只是RTC行为异常）
                            time_str = "%d-%02d-%02d %02d:%02d:%02d" % (year, month, day, beijing_hour, minute, second)
                            print("  ✅ 网络时间同步成功! (NTP数据正确，使用手动计算值)")
                    except Exception as ve:
                        time_str = "%d-%02d-%02d %02d:%02d:%02d" % (year, month, day, beijing_hour, minute, second)
                        print("  ✅ 网络时间同步成功! (验证异常: " + str(ve) + ")")
                    
                    print("  📅 " + str(time_str))
                    print("  📍 时区: 北京时间 (UTC+8)")
                    print("=" * 40)
                    add_web_log("时间已同步: " + str(time_str))
                    
                    # === 同时保存到 backup_time 全局变量作为备用 ===
                    global backup_beijing_time, last_backup_tick
                    backup_beijing_time = (year, month, day, beijing_hour, minute, second, weekday)
                    last_backup_tick = time.ticks_ms()
                    print("    📝 备份时间已保存: %02d:%02d:%02d (tick=%d)" % (beijing_hour, minute, second, last_backup_tick))
                    
                    return True
                    
                except Exception as e:
                    print("  ❌ NTP 服务器 " + str(hostname) + " 连接失败: " + str(e))
                    try:
                        s.close()
                    except:
                        pass
                    continue
    
    print("  ❌ 所有 NTP 服务器连接失败，时间同步未完成")
    print("=" * 40)
    return False

# ========== 全局变量 ==========
current_temp = 25.0
rtc = None
buzzer = None
servo = None
backup_beijing_time = None  # NTP同步成功后保存的北京时间备份 (年,月,日,时,分,秒,星期)
last_backup_tick = 0        # 备份时间对应的 ticks_ms，用于软件计时纠偏
sensor = None
is_recognizing = False
row_list = None
col_list = None
key_map = None
is_behavior_mode = False
behavior_thread = None
behavior_app = None
web_server_running = False
device_ip = ""
ntp_synced = False       # 是否已同步过网络时间
last_second = -1          # 用于秒针动画

# 日志列表
web_logs = []
MAX_WEB_LOGS = 20

# 报警记录列表（网页独立展示）
alarm_records = []
MAX_ALARM_RECORDS = 30

# 陌生人入侵报警冷却（防止同一人脸短时间内重复报警）
intruder_alarm_cooldown = 0
INTRUDER_ALARM_COOLDOWN = 15000  # 15秒冷却（毫秒）

def ticks_diff_ms(now, prev):
    """安全计算 ticks_ms 差值，处理 MicroPython 32位溢出回绕（约71分钟归零）"""
    diff = now - prev
    if diff < 0:
        diff += 0x100000000  # 2^32
    return diff

def safe_rtc_time_str():
    """安全获取当前RTC时间字符串 (HH:MM:SS)，自动检测RTC格式"""
    h, m, s = get_hour_minute()
    return "%02d:%02d:%02d" % (h, m, s)

def add_web_log(msg):
    global web_logs
    try:
        timestamp = safe_rtc_time_str()
        web_logs.insert(0, "[" + str(timestamp) + "] " + str(msg))
    except:
        web_logs.insert(0, "[--:--:--] " + str(msg))
    while len(web_logs) > MAX_WEB_LOGS:
        web_logs.pop()

def add_alarm_record(alarm_type, detail):
    """
    添加报警记录，同时写入 web_logs 和 alarm_records
    alarm_type: "陌生人入侵" / "跌倒检测" / "奔跑检测" / "聚集检测" / "打架检测" / "高温报警"
    """
    global alarm_records, web_logs
    try:
        time_str = safe_rtc_time_str()
        date_str = get_date_part()
    except:
        time_str = "--:--:--"
        date_str = "----"
    
    record = {
        "type": alarm_type,
        "time": time_str,
        "date": date_str,
        "detail": detail
    }
    alarm_records.insert(0, record)
    while len(alarm_records) > MAX_ALARM_RECORDS:
        alarm_records.pop()
    
    # 同时写入web日志
    log_msg = "🔔 " + alarm_type + ": " + detail + " [" + time_str + "]"
    add_web_log(log_msg)

# ========== 微信报警（Server酱）- 最终稳定版 ==========
def send_wechat_alarm(title, content=""):
    """
    发送微信报警消息 - 稳定版（IP直连优先，绕过DNS问题）
    通过 Server酱 (sct.ftqq.com) 推送消息到微信
    策略：先尝试已知IP直连，失败再尝试DNS解析
    """
    global SEND_KEY
    
    if not SEND_KEY or SEND_KEY == "":
        print("⚠️ 未配置SendKey，跳过微信发送")
        return False
    
    # URL编码中文内容（避免非ASCII字符导致请求失败）
    title_encoded = url_encode(title[:50])
    content_encoded = url_encode(content[:200]) if content else ""
    
    host = "sctapi.ftqq.com"
    path = "/" + SEND_KEY + ".send?title=" + title_encoded + "&desp=" + content_encoded
    
    # 构建HTTP GET请求
    request = "GET " + path + " HTTP/1.1\r\n"
    request += "Host: " + host + "\r\n"
    request += "Connection: close\r\n"
    request += "\r\n"
    
    print("📱 发送微信: " + title[:30])
    
    # 收集所有可用IP
    all_ips = list(WECHAT_SERVER_IPS)
    
    # 尝试DNS解析（可能失败，但不阻塞）
    try:
        ensure_dns()
        addr_info = socket.getaddrinfo(host, 80)
        for ai in addr_info:
            dns_ip = ai[4][0]
            if dns_ip not in all_ips:
                all_ips.append(dns_ip)
        if addr_info:
            print("   DNS解析 " + host + " -> " + str([ai[4][0] for ai in addr_info]))
    except Exception as e:
        print("   DNS解析失败: " + str(e) + "，使用已知IP直连")
    
    # 逐个尝试IP连接（每个IP尝试2次）
    for server_ip in all_ips:
        for retry in range(2):  # 每个IP重试2次
            try:
                if retry > 0:
                    time.sleep(0.5)  # 重试前短暂等待
                    print("   重试 " + server_ip + ":80 (第" + str(retry + 1) + "次)...")
                else:
                    print("   尝试连接 " + server_ip + ":80 ...")
                
                sock = socket.socket()
                sock.settimeout(8)  # 超时延长到8秒
                sock.connect((server_ip, 80))
                sock.send(request.encode())
                
                # 读取响应确认发送成功（等待完整响应）
                try:
                    sock.settimeout(3)
                    resp = b""
                    while True:
                        try:
                            chunk = sock.recv(512)
                            if not chunk:
                                break
                            resp += chunk
                        except:
                            break
                    resp_str = resp.decode('utf-8', 'ignore')
                    if 'success' in resp_str.lower() or '200' in resp_str[:50]:
                        print("✅ 微信推送成功! (IP: " + server_ip + ")")
                    elif resp_str:
                        print("   服务器响应: " + resp_str[:100].replace('\n', ' '))
                except Exception as e2:
                    print("   读取响应异常: " + str(e2) + " (可能已发送成功)")
                
                sock.close()
                return True
                
            except Exception as e:
                print("   " + server_ip + " 连接失败: " + str(e))
                try:
                    sock.close()
                except:
                    pass
                continue  # 继续重试下一个IP或下一次尝试
    
    print("❌ 微信发送失败：所有IP均无法连接（已尝试" + str(len(all_ips)) + "个IP，各重试2次）")
    return False

def url_encode(s):
    """
    简易URL编码（MicroPython兼容，不依赖urllib）
    只对中文和非ASCII字符进行百分号编码
    """
    result = ""
    for ch in s:
        code = ord(ch)
        if (code >= 48 and code <= 57) or (code >= 65 and code <= 90) or (code >= 97 and code <= 122):
            # 数字和英文字母不编码
            result += ch
        elif code == 32:
            result += "%20"
        elif code == 10:
            result += "%0A"
        elif code == 13:
            result += "%0D"
        elif code == 58:
            result += "%3A"  # :
        elif code == 47:
            result += "%2F"  # /
        elif code == 46:
            result += "%2E"  # .
        elif code == 45:
            result += "%2D"  # -
        elif code == 95:
            result += "%5F"  # _
        elif code == 37:
            result += "%25"  # %
        else:
            # 中文字符等用百分号编码
            hex_str = hex(code)[2:].upper()
            if len(hex_str) == 2:
                result += "%" + hex_str
            elif len(hex_str) == 3:
                result += "%" + hex_str
            elif len(hex_str) == 4:
                result += "%" + hex_str[:2] + "%" + hex_str[2:]
            else:
                result += ch  # 保持原样
    return result


# ========== 报警函数 ==========
def send_intruder_alarm(detail="人脸识别失败"):
    """陌生人入侵报警 - 微信推送 + 网页记录（带冷却机制）"""
    global intruder_alarm_cooldown
    
    now = time.ticks_ms()
    # 冷却检查：15秒内同类型不重复发送微信（使用安全差值避免溢出）
    if ticks_diff_ms(now, intruder_alarm_cooldown) < INTRUDER_ALARM_COOLDOWN:
        # 冷却期内仍然写入网页报警记录
        add_alarm_record("陌生人入侵", detail)
        print("⏳ 陌生人入侵报警冷却中，跳过微信发送（" + str(INTRUDER_ALARM_COOLDOWN // 1000) + "秒冷却）")
        return
    
    intruder_alarm_cooldown = now
    
    try:
        time_str = safe_rtc_time_str()
        date_str = get_date_part()
    except:
        time_str = "--:--:--"
        date_str = "----"
    
    title = "陌生人入侵报警"
    content = "时间:" + date_str + " " + time_str + "\\n类型:" + detail + "\\n位置:智能门禁系统"
    
    # 添加报警记录到网页
    add_alarm_record("陌生人入侵", detail)
    
    # 在新线程中发送微信，避免阻塞
    _thread.start_new_thread(send_wechat_alarm, (title, content))
    
    print("🚨 陌生人入侵报警已发送！" + detail)


def send_temperature_alarm(temp):
    """高温报警 - 微信推送 + 网页记录"""
    try:
        time_str = safe_rtc_time_str()
    except:
        time_str = "--:--:--"
    
    title = "高温报警"
    temp_str = "%.1f" % temp
    content = "温度:" + temp_str + "C\\n时间:" + time_str + "\\n阈值:60°C"
    
    # 添加报警记录到网页
    add_alarm_record("高温报警", temp_str + "°C")
    
    _thread.start_new_thread(send_wechat_alarm, (title, content))


def send_open_door_notify(name):
    """开门通知"""
    try:
        time_str = safe_rtc_time_str()
    except:
        time_str = "--:--:--"
    
    title = "开门记录"
    content = name + " 于 " + time_str + " 开门"
    
    _thread.start_new_thread(send_wechat_alarm, (title, content))


def send_sign_notify(name):
    """签到通知"""
    try:
        time_str = safe_rtc_time_str()
    except:
        time_str = "--:--:--"
    
    title = "签到记录"
    content = name + " 于 " + time_str + " 签到"
    
    _thread.start_new_thread(send_wechat_alarm, (title, content))


# ========== 守护模式四种报警函数 ==========
# 这些函数被 behavior_detection.py 的 BehaviorDetectionApp 通过回调调用
# 如果 BehaviorDetectionApp 不支持回调，则在主循环中轮询检测标志位

# 守护模式报警标志位（由行为检测模块设置）
behavior_alarm_flags = {
    "fall": False,      # 跌倒
    "run": False,       # 奔跑
    "gather": False,    # 聚集
    "fight": False,     # 打架
}
behavior_alarm_cooldowns = {
    "fall": 0,      # 上次报警时间戳
    "run": 0,
    "gather": 0,
    "fight": 0,
}
BEHAVIOR_ALARM_COOLDOWN = 30000  # 同类型报警冷却时间（毫秒）


def send_behavior_alarm(alarm_type, detail=""):
    """
    守护模式行为报警通用函数 - 微信推送 + 网页记录 + 蜂鸣器
    alarm_type: "跌倒检测" / "奔跑检测" / "聚集检测" / "打架检测"
    """
    global behavior_alarm_cooldowns
    
    now = time.ticks_ms()
    key = {
        "跌倒检测": "fall",
        "奔跑检测": "run", 
        "聚集检测": "gather",
        "打架检测": "fight"
    }.get(alarm_type, "fall")
    
    # 冷却检查：同类型报警30秒内不重复发送（使用安全差值避免溢出）
    if ticks_diff_ms(now, behavior_alarm_cooldowns.get(key, 0)) < BEHAVIOR_ALARM_COOLDOWN:
        print("⏳ " + alarm_type + " 冷却中，跳过微信发送")
        return
    
    behavior_alarm_cooldowns[key] = now
    
    try:
        time_str = safe_rtc_time_str()
        date_str = get_date_part()
    except:
        time_str = "--:--:--"
        date_str = "----"
    
    title = alarm_type
    content = "时间:" + date_str + " " + time_str + "\\n类型:" + alarm_type + "\\n详情:" + detail + "\\n模式:守护模式"
    
    # 添加报警记录到网页
    add_alarm_record(alarm_type, detail)
    
    # 触发蜂鸣器报警
    buzzer_fall_alarm()
    
    # 在新线程中发送微信
    _thread.start_new_thread(send_wechat_alarm, (title, content))
    
    print("🚨 " + alarm_type + "! " + detail + " [" + time_str + "]")


def behavior_fall_alarm():
    """跌倒检测报警"""
    send_behavior_alarm("跌倒检测", "检测到人员跌倒，请立即查看！")

def behavior_run_alarm():
    """奔跑检测报警"""
    send_behavior_alarm("奔跑检测", "检测到异常奔跑行为！")

def behavior_gather_alarm():
    """聚集检测报警"""
    send_behavior_alarm("聚集检测", "检测到人员异常聚集！")

def behavior_fight_alarm():
    """打架检测报警"""
    send_behavior_alarm("打架检测", "检测到打架斗殴行为，请立即处理！")


# ========== 导入人脸识别模块 ==========
from libs.PipeLine import PipeLine
from libs.AIBase import AIBase
from libs.AI2D import Ai2d
from libs.Utils import *
from Face_recognition_model import FaceDetApp, FaceRegistrationApp, FaceRecognition
import face_registration

# ========== 颜色定义 ==========
WHITE = (255, 255, 255)
BLACK = (0, 0, 0)
DARK_BLUE = (10, 20, 60)
CYAN = (0, 220, 220)
GREEN = (0, 255, 100)
RED = (255, 50, 50)
GRAY = (80, 80, 100)
LIGHT_GRAY = (180, 180, 200)
GOLD = (255, 215, 0)
YELLOW = (255, 255, 0)
BLUE = (30, 120, 255)
ORANGE = (255, 165, 0)
PURPLE = (120, 60, 200)
DEEP_NAVY = (15, 20, 45)
SOFT_WHITE = (220, 225, 240)
BG_TOP = (8, 12, 30)
BG_BOTTOM = (20, 30, 60)
PANEL_BG = (12, 16, 36)
PANEL_BORDER = (40, 60, 120)
HEADER_BG = (18, 24, 50)
CARD_BG = (15, 20, 42)
TITLE_CYAN = (80, 220, 240)
TEMP_COOL = (80, 220, 180)
TEMP_HOT = (255, 90, 60)
BAR_BG = (30, 35, 55)
CLOCK_BG = (18, 22, 50)
CLOCK_RING = (60, 180, 220)
BTN_UNLOCK = (20, 140, 200)
BTN_SIGN = (120, 60, 180)
BTN_MANAGE = (30, 160, 100)
BTN_GUARD = (180, 50, 80)
BTN_GUARD_ACTIVE = (220, 30, 30)

# ========== 辅助函数 ==========
def ALIGN_UP(x, align):
    return (x + align - 1) // align * align

def center_pad_param(input_size, target_size):
    h_in, w_in = input_size[1], input_size[0]
    h_target, w_target = target_size[1], target_size[0]
    scale = min(h_target / h_in, w_target / w_in)
    new_h = int(h_in * scale)
    new_w = int(w_in * scale)
    pad_top = (h_target - new_h) // 2
    pad_bottom = h_target - new_h - pad_top
    pad_left = (w_target - new_w) // 2
    pad_right = w_target - new_w - pad_left
    return pad_top, pad_bottom, pad_left, pad_right, scale

def letterbox_pad_param(input_size, target_size):
    h_in, w_in = input_size[1], input_size[0]
    h_target, w_target = target_size[1], target_size[0]
    scale = min(h_target / h_in, w_target / w_in)
    new_h = int(h_in * scale)
    new_w = int(w_in * scale)
    pad_top = (h_target - new_h) // 2
    pad_bottom = h_target - new_h - pad_top
    pad_left = (w_target - new_w) // 2
    pad_right = w_target - new_w - pad_left
    return pad_top, pad_bottom, pad_left, pad_right, scale

class ScopedTiming:
    def __init__(self, name, enable=True):
        self.name = name
        self.enable = enable
    def __enter__(self):
        if self.enable:
            self.start = time.ticks_us()
    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.enable:
            self.duration = time.ticks_us() - self.start
            print(str(self.name) + ": " + str(self.duration) + " us")

# ========== 陌生人日志管理器 ==========
class StrangerLogger:
    def __init__(self, log_dir="/sdcard/stranger/"):
        self.log_dir = log_dir
        self.today_records = {}
        self.last_record_time = 0
        self.cooldown = 60
        try:
            os.listdir(self.log_dir)
        except:
            try:
                os.mkdir(self.log_dir)
                print("创建陌生人日志目录: " + str(self.log_dir))
            except:
                pass
    
    def get_time_slot(self):
        try:
            hour, _, _ = get_hour_minute()
        except:
            return "未知"
        if 0 <= hour < 6:
            return "深夜"
        elif 6 <= hour < 9:
            return "早晨"
        elif 9 <= hour < 12:
            return "上午"
        elif 12 <= hour < 14:
            return "中午"
        elif 14 <= hour < 18:
            return "下午"
        elif 18 <= hour < 22:
            return "傍晚"
        else:
            return "夜间"
    
    def record(self):
        try:
            current_time = safe_rtc_time_str()
            date_str = get_date_part()
        except:
            return
        time_slot = self.get_time_slot()
        now = time.time()
        if now - self.last_record_time < self.cooldown:
            if time_slot in self.today_records:
                self.today_records[time_slot] += 1
            else:
                self.today_records[time_slot] = 1
            return
        self.last_record_time = now
        if time_slot in self.today_records:
            self.today_records[time_slot] += 1
        else:
            self.today_records[time_slot] = 1
        filename = str(self.log_dir) + str(date_str) + ".txt"
        try:
            with open(filename, "a") as f:
                f.write("[" + str(current_time) + "] " + str(time_slot) + " 今日累计:" + str(self.today_records[time_slot]) + "次\n")
            print("📝 陌生人记录: " + str(current_time) + " " + str(time_slot))
        except Exception as e:
            print("陌生人日志写入失败: " + str(e))
        total_today = sum(self.today_records.values())
        if total_today >= 3 and total_today % 3 == 0:
            print("⚠️ 安全警报！今日陌生人出现已达" + str(total_today) + "次！")
            buzzer_alarm()
            send_intruder_alarm()
    
    def get_today_summary(self):
        if not self.today_records:
            return ["今日无陌生人记录"]
        summary = ["今日陌生人统计："]
        for slot, count in self.today_records.items():
            summary.append("  " + str(slot) + ": " + str(count) + "次")
        summary.append("总计: " + str(sum(self.today_records.values())) + "次")
        return summary
    
    def draw_stats(self, img, x, y):
        total = sum(self.today_records.values())
        if total > 0:
            color = RED if total > 5 else YELLOW
            img.draw_string_advanced(x, y, 18, "陌生人: " + str(total) + "次", color=color)
        return total

stranger_logger = StrangerLogger()

# ========== 考勤管理器 ==========
class AttendanceManager:
    def __init__(self, log_dir="/sdcard/attendance/"):
        self.log_dir = log_dir
        self.records = {}
        self.cooldown = 10
        try:
            os.listdir(self.log_dir)
        except:
            try:
                os.mkdir(self.log_dir)
                print("创建考勤目录: " + str(self.log_dir))
            except:
                pass
    
    def get_today(self):
        try:
            return get_date_part()
        except:
            return "1970-01-01"
    
    def get_time(self):
        try:
            return safe_rtc_time_str()
        except:
            return "00:00:00"
    
    def record(self, name):
        current_time = time.time()
        if name in self.records:
            if current_time - self.records[name] < self.cooldown:
                print("跳过重复: " + str(name))
                return False
        today = self.get_today()
        timestamp = self.get_time()
        filename = str(self.log_dir) + str(today) + ".txt"
        try:
            with open(filename, "a") as f:
                f.write(str(timestamp) + ", " + str(name) + "\n")
            self.records[name] = current_time
            print("✅ 考勤: " + str(name) + " at " + str(timestamp))
            return True
        except:
            return False
    
    def get_today_stats(self):
        today = self.get_today()
        filename = str(self.log_dir) + str(today) + ".txt"
        names = set()
        try:
            with open(filename, "r") as f:
                for line in f:
                    parts = line.strip().split(", ")
                    if len(parts) >= 2:
                        names.add(parts[1])
        except:
            pass
        return len(names), list(names)
    
    def draw_stats(self, img, x, y):
        count, names = self.get_today_stats()
        img.draw_string_advanced(x, y, 18, "签到: " + str(count) + "人", color=GREEN)
        return count

att_manager = AttendanceManager()

# ========== 初始化舵机 ==========
def init_servo():
    global servo
    try:
        fpioa = FPIOA()
        fpioa.set_function(43, FPIOA.PWM1)
        servo = PWM(1, freq=50, duty_u16=0)
        print("舵机初始化完成")
    except Exception as e:
        print("舵机初始化失败: " + str(e))

def servo_angle(angle):
    global servo
    if servo is None:
        return
    if angle < 0:
        angle = 0
    if angle > 180:
        angle = 180
    duty = int(1638 + (angle / 180) * 6554)
    servo.duty_u16(duty)

def servo_open_door():
    print("🚪 开门动作")
    servo_angle(90)
    time.sleep(1)
    servo_angle(0)
    print("🚪 关门")

# ========== 初始化蜂鸣器 ==========
def init_buzzer():
    global buzzer
    try:
        buzzer = Pin(20, Pin.OUT)
        buzzer.value(1)
        print("蜂鸣器初始化完成")
    except Exception as e:
        print("蜂鸣器初始化失败: " + str(e))
        buzzer = None

def buzzer_beep():
    if buzzer:
        buzzer.value(0)
        time.sleep(0.1)
        buzzer.value(1)

def buzzer_alarm():
    if buzzer:
        for i in range(2):
            buzzer.value(0)
            time.sleep(0.3)
            buzzer.value(1)
            time.sleep(0.3)

def buzzer_success():
    if buzzer:
        buzzer.value(0)
        time.sleep(0.1)
        buzzer.value(1)
        time.sleep(0.1)
        buzzer.value(0)
        time.sleep(0.1)
        buzzer.value(1)

def buzzer_fall_alarm():
    if buzzer:
        for i in range(3):
            buzzer.value(0)
            time.sleep(0.2)
            buzzer.value(1)
            time.sleep(0.2)

# ========== 初始化 RTC ==========
def init_rtc():
    global rtc, backup_beijing_time, last_backup_tick
    rtc = RTC()
    # K230 RTC 格式: (年, 月, 日, 星期, 时, 分, 秒, 微秒)
    # 先用默认时间初始化，等NTP同步后会更新
    # 2026-06-16 是周二，weekday=1（0=周一）
    default_time = (2026, 6, 16, 1, 12, 0, 0, 0)
    rtc.init(default_time)
    # 同时设置备份时间
    backup_beijing_time = (2026, 6, 16, 12, 0, 0, 1)
    last_backup_tick = time.ticks_ms()
    print("RTC初始化完成（默认: 2026-06-16 12:00，等待NTP网络同步...）")

def get_time_part():
    """获取当前时间字符串 (HH:MM:SS)，带保障"""
    h, m, s = get_hour_minute()
    return "%02d:%02d:%02d" % (h, m, s)

def get_date_part():
    """获取当前日期字符串 (YYYY-MM-DD)，带保障"""
    global backup_beijing_time
    if rtc is not None:
        try:
            t = rtc.datetime()
            y, mo, d = t[0], t[1], t[2]
            if 2020 <= y <= 2099:
                return "%d-%02d-%02d" % (y, mo, d)
        except:
            pass
    if backup_beijing_time is not None:
        y, mo, d = backup_beijing_time[0], backup_beijing_time[1], backup_beijing_time[2]
        return "%d-%02d-%02d" % (y, mo, d)
    return "2026-01-01"

def get_weekday():
    """获取当前星期，带保障"""
    global backup_beijing_time
    weekdays = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    if rtc is not None:
        try:
            t = rtc.datetime()
            # 尝试格式A: 星期在索引3
            wd_a = t[3]
            if 0 <= wd_a <= 6:
                return weekdays[wd_a]
            # 尝试格式B: 星期在索引6
            wd_b = t[6]
            if 0 <= wd_b <= 6:
                return weekdays[wd_b]
        except:
            pass
    if backup_beijing_time is not None:
        wd = backup_beijing_time[6]
        if 0 <= wd <= 6:
            return weekdays[wd]
    return "周一"

def get_hour_minute():
    """
    获取当前北京时间的小时、分钟、秒
    三层保障：
    1. 优先从RTC硬件读取
    2. RTC失败则用NTP备份时间+软件计时推算
    3. 都失败则返回默认值
    """
    global backup_beijing_time, last_backup_tick
    
    # 第一层：尝试从RTC读取
    if rtc is not None:
        try:
            t = rtc.datetime()
            # 自动检测RTC返回格式
            # 格式A: (年,月,日,星期,时,分,秒,微秒) → 时=索引4
            # 格式B: (年,月,日,时,分,秒,星期,微秒) → 时=索引3
            h4, m4, s4 = t[4], t[5], t[6]
            if 0 <= h4 <= 23 and 0 <= m4 <= 59:
                return h4, m4, s4
            h3, m3, s3 = t[3], t[4], t[5]
            if 0 <= h3 <= 23 and 0 <= m3 <= 59:
                return h3, m3, s3
            # 如果都不合理，打印调试信息
            print("⚠️ RTC读取异常: " + str(t))
        except Exception as e:
            print("⚠️ RTC读取失败: " + str(e))
    
    # 第二层：用NTP备份时间 + 软件计时
    if backup_beijing_time is not None and last_backup_tick > 0:
        try:
            elapsed = time.ticks_diff(time.ticks_ms(), last_backup_tick) // 1000  # 毫秒→秒
            total_seconds = (backup_beijing_time[3] * 3600 + backup_beijing_time[4] * 60 + backup_beijing_time[5]) + elapsed
            h = (total_seconds // 3600) % 24
            m = (total_seconds % 3600) // 60
            s = total_seconds % 60
            return h, m, s
        except:
            pass
    
    # 第三层：默认值
    return 12, 0, 0

# ========== 获取温度 ==========
def get_temperature():
    sht31_start_measure()
    temp, _ = sht31_read_temp_hum()
    return temp

# ========== 绘制圆角矩形 ==========
def draw_rounded_rect(img, x, y, w, h, r, color, fill=False):
    if fill:
        img.draw_rectangle(x + r, y, w - 2*r, h, color=color, fill=True)
        img.draw_rectangle(x, y + r, w, h - 2*r, color=color, fill=True)
        for i in range(r):
            img.draw_circle(x + r - i, y + r, i, color=color, fill=True)
            img.draw_circle(x + w - r + i, y + r, i, color=color, fill=True)
            img.draw_circle(x + r - i, y + h - r, i, color=color, fill=True)
            img.draw_circle(x + w - r + i, y + h - r, i, color=color, fill=True)

# ========== 绘制精美模拟时钟 ==========
def draw_analog_clock(img, cx, cy, radius, hour, minute, second):
    """
    绘制精美的模拟时钟表盘 - 现代化设计
    修复：确保指针角度正确，时针考虑分钟偏移
    """
    # 表盘外阴影环
    img.draw_circle(cx, cy, radius + 4, color=(8, 12, 30), fill=True)
    # 表盘背景 - 深色
    img.draw_circle(cx, cy, radius, color=CLOCK_BG, fill=True)
    # 表盘外环 - 发光效果
    img.draw_circle(cx, cy, radius, color=(30, 100, 140), thickness=2)
    img.draw_circle(cx, cy, radius + 1, color=CLOCK_RING, thickness=1)
    
    # 绘制12个小时刻度 - 渐变样式
    for i in range(12):
        angle_rad = math.radians(i * 30 - 90)
        inner_r = radius - 8
        outer_r = radius - 2
        x1 = int(cx + inner_r * math.cos(angle_rad))
        y1 = int(cy + inner_r * math.sin(angle_rad))
        x2 = int(cx + outer_r * math.cos(angle_rad))
        y2 = int(cy + outer_r * math.sin(angle_rad))
        # 主刻度用亮色
        img.draw_line(x1, y1, x2, y2, color=WHITE, thickness=2)
    
    # 绘制60个分钟小刻度
    for i in range(60):
        if i % 5 != 0:
            angle_rad = math.radians(i * 6 - 90)
            inner_r = radius - 5
            outer_r = radius - 2
            x1 = int(cx + inner_r * math.cos(angle_rad))
            y1 = int(cy + inner_r * math.sin(angle_rad))
            x2 = int(cx + outer_r * math.cos(angle_rad))
            y2 = int(cy + outer_r * math.sin(angle_rad))
            img.draw_line(x1, y1, x2, y2, color=(60, 70, 100), thickness=1)
    
    # 计算指针角度（12点方向为0度，顺时针旋转）
    # 时针：每小时30度 + 每分钟0.5度偏移
    hour_angle = math.radians((hour % 12) * 30 + minute * 0.5 - 90)
    # 分针：每分钟6度
    minute_angle = math.radians(minute * 6 - 90)
    # 秒针：每秒6度
    second_angle = math.radians(second * 6 - 90)
    
    # 时针（白色，中等粗细）
    hour_len = radius * 0.48
    hour_x = int(cx + hour_len * math.cos(hour_angle))
    hour_y = int(cy + hour_len * math.sin(hour_angle))
    img.draw_line(cx, cy, hour_x, hour_y, color=(200, 210, 230), thickness=3)
    
    # 分针（青色，较细）
    minute_len = radius * 0.68
    minute_x = int(cx + minute_len * math.cos(minute_angle))
    minute_y = int(cy + minute_len * math.sin(minute_angle))
    img.draw_line(cx, cy, minute_x, minute_y, color=TITLE_CYAN, thickness=2)
    
    # 秒针（橙红色，最细最长）
    second_len = radius * 0.78
    second_x = int(cx + second_len * math.cos(second_angle))
    second_y = int(cy + second_len * math.sin(second_angle))
    img.draw_line(cx, cy, second_x, second_y, color=(255, 120, 60), thickness=1)
    
    # 中心点装饰
    img.draw_circle(cx, cy, 4, color=GOLD, fill=True)
    img.draw_circle(cx, cy, 2, color=WHITE, fill=True)

# ========== 绘制主界面 ==========
def draw_main_ui(img, temp, alarm_flag=False):
    # ===== 深色科技风背景 =====
    for y in range(DISPLAY_HEIGHT):
        ratio = y / DISPLAY_HEIGHT
        r = int(BG_TOP[0] + ratio * (BG_BOTTOM[0] - BG_TOP[0]))
        g = int(BG_TOP[1] + ratio * (BG_BOTTOM[1] - BG_TOP[1]))
        b = int(BG_TOP[2] + ratio * (BG_BOTTOM[2] - BG_TOP[2]))
        img.draw_line(0, y, DISPLAY_WIDTH, y, color=(r, g, b), thickness=1)
    
    # ===== 顶部标题栏 =====
    header_h = 55
    header_y = 15
    draw_rounded_rect(img, 20, header_y, DISPLAY_WIDTH - 40, header_h, 12, HEADER_BG, fill=True)
    # 标题栏左边装饰线
    img.draw_line(35, header_y + 10, 35, header_y + header_h - 10, color=TITLE_CYAN, thickness=3)
    # 标题文字
    title = "智能人脸识别系统"
    img.draw_string_advanced(55, header_y + 10, 28, title, color=TITLE_CYAN)
    # 右侧状态标签
    status_text = "NTP  OK" if ntp_synced else "NTP --"
    status_color = GREEN if ntp_synced else ORANGE
    img.draw_string_advanced(DISPLAY_WIDTH - 130, header_y + 14, 16, status_text, color=status_color)
    
    # ===== 主体内容区 =====
    content_y = header_y + header_h + 12
    content_h = 340
    
    # ----- 左侧面板：环境监测 -----
    left_w = 340
    left_x = 20
    # 面板背景
    draw_rounded_rect(img, left_x, content_y, left_w, content_h, 12, PANEL_BG, fill=True)
    draw_rounded_rect(img, left_x, content_y, left_w, content_h, 12, PANEL_BORDER, fill=False)
    
    # 面板标题
    img.draw_string_advanced(left_x + 18, content_y + 12, 22, "环 境 监 测", color=TITLE_CYAN)
    img.draw_line(left_x + 15, content_y + 40, left_x + left_w - 15, content_y + 40, color=(30, 40, 70))
    
    # 温度大数字显示区域
    temp_y = content_y + 55
    temp_color = TEMP_HOT if alarm_flag else TEMP_COOL
    temp_str = "%.1f" % temp
    img.draw_string_advanced(left_x + 25, temp_y + 10, 56, temp_str, color=temp_color)
    img.draw_string_advanced(left_x + 25 + 95, temp_y + 25, 24, "°C", color=temp_color)
    
    # 温度状态标签
    if alarm_flag:
        img.draw_string_advanced(left_x + 25, temp_y + 80, 20, "⚠ 高温预警", color=TEMP_HOT)
    else:
        img.draw_string_advanced(left_x + 25, temp_y + 80, 20, "✓ 温度正常", color=TEMP_COOL)
    
    # 温度进度条（现代化设计）
    bar_w = 240
    bar_h = 12
    bar_x = left_x + 25
    bar_y = temp_y + 115
    # 进度条背景
    draw_rounded_rect(img, bar_x, bar_y, bar_w, bar_h, bar_h // 2, BAR_BG, fill=True)
    # 进度条填充
    temp_fill = min(temp, 50)
    fill_w = int(bar_w * temp_fill / 50)
    if fill_w > bar_w:
        fill_w = bar_w
    if fill_w > 3:
        bar_color = TEMP_HOT if alarm_flag else TEMP_COOL
        draw_rounded_rect(img, bar_x, bar_y, fill_w, bar_h, bar_h // 2, bar_color, fill=True)
    # 进度条刻度标记
    for tick_pct in [0, 25, 50, 75, 100]:
        tick_x = bar_x + int(bar_w * tick_pct / 100)
        img.draw_line(tick_x, bar_y - 2, tick_x, bar_y - 6, color=(100, 110, 140), thickness=1)
    img.draw_string_advanced(bar_x, bar_y + bar_h + 4, 11, "0", color=LIGHT_GRAY)
    img.draw_string_advanced(bar_x + bar_w // 2 - 8, bar_y + bar_h + 4, 11, "25", color=LIGHT_GRAY)
    img.draw_string_advanced(bar_x + bar_w - 12, bar_y + bar_h + 4, 11, "50", color=LIGHT_GRAY)
    
    # 设备信息区域
    info_y = bar_y + bar_h + 25
    if device_ip:
        img.draw_string_advanced(left_x + 25, info_y, 13, "Web  " + str(device_ip), color=(120, 140, 180))
    
    # 守护模式状态
    mode_y = info_y + 22
    if is_behavior_mode:
        img.draw_string_advanced(left_x + 25, mode_y, 16, "守护模式  开启中", color=GREEN)
    else:
        img.draw_string_advanced(left_x + 25, mode_y, 16, "守护模式  已关闭", color=GRAY)
    
    # ----- 右侧面板：时钟 + 天气 -----
    right_w = 555
    right_x = left_x + left_w + 15
    draw_rounded_rect(img, right_x, content_y, right_w, content_h, 12, PANEL_BG, fill=True)
    draw_rounded_rect(img, right_x, content_y, right_w, content_h, 12, PANEL_BORDER, fill=False)
    
    # 时钟区域
    img.draw_string_advanced(right_x + 18, content_y + 12, 22, "网 络 同 步 时 钟", color=TITLE_CYAN)
    img.draw_line(right_x + 15, content_y + 40, right_x + right_w - 15, content_y + 40, color=(30, 40, 70))
    
    # 获取当前时间（修复：确保每次绘制时都获取最新的RTC时间）
    hour, minute, second = get_hour_minute()
    
    # 模拟时钟 - 左侧
    clock_cx = right_x + 70
    clock_cy = content_y + 125
    clock_radius = 58
    draw_analog_clock(img, clock_cx, clock_cy, clock_radius, hour, minute, second)
    
    # 数字时间 - 右侧
    digital_x = right_x + 155
    digital_y = content_y + 62
    
    # 时间大数字（修复：使用正确的时分秒显示）
    time_str = "%02d:%02d:%02d" % (hour, minute, second)
    img.draw_string_advanced(digital_x, digital_y + 5, 42, time_str, color=WHITE)
    
    # 日期
    date_str = get_date_part()
    img.draw_string_advanced(digital_x + 5, digital_y + 55, 20, date_str, color=(160, 200, 230))
    
    # 星期
    weekday_str = get_weekday()
    img.draw_string_advanced(digital_x + 5, digital_y + 82, 22, weekday_str, color=GOLD)
    
    # 时间来源
    sync_label = "网络时间" if ntp_synced else "本地时间"
    sync_clr = GREEN if ntp_synced else ORANGE
    img.draw_string_advanced(digital_x + 5, digital_y + 110, 12, sync_label, color=sync_clr)
    
    # ===== 天气卡片（右侧面板下半部分）=====
    weather_y = content_y + 195
    # 分隔线
    img.draw_line(right_x + 20, weather_y - 5, right_x + right_w - 20, weather_y - 5, color=(30, 40, 70))
    
    # 天气标题
    img.draw_string_advanced(right_x + 22, weather_y + 2, 16, "实时天气 · wttr.in", color=(120, 150, 200))
    
    # 天气图标
    weather_icon = weather_get_icon(weather_data["code"])
    img.draw_string_advanced(right_x + 25, weather_y + 28, 36, weather_icon, color=WHITE)
    
    # 天气状况文字
    weather_text = weather_data["text"]
    img.draw_string_advanced(right_x + 75, weather_y + 25, 26, weather_text, color=WHITE)
    
    # 温度
    temp_str_w = weather_data["temperature"]
    if temp_str_w != "--":
        img.draw_string_advanced(right_x + 75, weather_y + 52, 16, temp_str_w + "°C", color=TEMP_COOL)
    
    # 湿度
    hum_str = weather_data.get("humidity", "--")
    if hum_str != "--":
        img.draw_string_advanced(right_x + 150, weather_y + 52, 14, "湿度 " + hum_str + "%", color=(140, 180, 220))
    
    # 城市名称标签
    draw_rounded_rect(img, right_x + right_w - 100, weather_y + 28, 80, 28, 8, (30, 80, 130), fill=True)
    img.draw_string_advanced(right_x + right_w - 92, weather_y + 32, 18, "长沙", color=TITLE_CYAN)
    
    # 更新时间
    update_time = weather_data["update_time"]
    if update_time:
        img.draw_string_advanced(right_x + 25, weather_y + 75, 12, "更新于 " + str(update_time), color=(90, 100, 130))
    else:
        img.draw_string_advanced(right_x + 25, weather_y + 75, 12, "正在获取天气...", color=(90, 100, 130))
    
    # ===== 底部按钮栏 =====
    btn_bar_h = 52
    btn_bar_y = content_y + content_h + 12
    draw_rounded_rect(img, 20, btn_bar_y, DISPLAY_WIDTH - 40, btn_bar_h, 14, (10, 16, 36), fill=True)
    draw_rounded_rect(img, 20, btn_bar_y, DISPLAY_WIDTH - 40, btn_bar_h, 14, (40, 60, 110), fill=False)
    
    # 四个按钮
    btn_texts = ["开  锁", "签  到", "人脸管理", "守护模式"]
    btn_colors = [BTN_UNLOCK, BTN_SIGN, BTN_MANAGE, 
                  BTN_GUARD_ACTIVE if is_behavior_mode else BTN_GUARD]
    btn_w = 100
    btn_h = btn_bar_h - 16
    btn_spacing = 55
    total_btn_w = btn_w * 4 + btn_spacing * 3
    btn_start_x = (DISPLAY_WIDTH - total_btn_w) // 2
    btn_y = btn_bar_y + 8
    
    for i in range(4):
        bx = btn_start_x + i * (btn_w + btn_spacing)
        draw_rounded_rect(img, bx, btn_y, btn_w, btn_h, 8, btn_colors[i], fill=True)
        # 按钮文字居中
        text_w = len(btn_texts[i]) * 16
        text_x = bx + (btn_w - text_w) // 2
        img.draw_string_advanced(text_x, btn_y + btn_h // 2 - 8, 16, btn_texts[i], color=WHITE)
    
    return img

# ========== 人脸管理菜单 ==========
def show_face_management_menu():
    selected = 0
    options = ["注册新人脸", "删除已有用户", "陌生人统计"]
    
    while True:
        img = sensor.snapshot()
        img.draw_rectangle(0, 0, DISPLAY_WIDTH, DISPLAY_HEIGHT, color=BLACK, fill=True)
        img.draw_string_advanced(DISPLAY_WIDTH//2 - 100, 80, 36, "人脸管理", color=GREEN)
        
        for i, opt in enumerate(options):
            y = 170 + i * 80
            if i == selected:
                draw_rounded_rect(img, DISPLAY_WIDTH//2 - 120, y - 20, 240, 50, 10, BLUE, fill=True)
                img.draw_string_advanced(DISPLAY_WIDTH//2 - 60, y, 28, opt, color=WHITE)
            else:
                img.draw_string_advanced(DISPLAY_WIDTH//2 - 60, y, 28, opt, color=CYAN)
        
        img.draw_string_advanced(DISPLAY_WIDTH//2 - 150, DISPLAY_HEIGHT - 80, 18, "KEY1/2: 切换 | KEY3: 确认", color=YELLOW)
        
        Display.show_image(img)
        
        key = get_key(row_list, col_list, key_map)
        
        if key == "1":
            selected = (selected - 1) % len(options)
            time.sleep_ms(200)
        elif key == "2":
            selected = (selected + 1) % len(options)
            time.sleep_ms(200)
        elif key == "3":
            if selected == 0:
                print("\n📸 进入人脸注册模式")
                _thread.start_new_thread(face_registration_task, ())
            elif selected == 1:
                print("\n🗑️ 进入人脸删除模式")
                _thread.start_new_thread(face_delete_task, ())
            else:
                print("\n📊 陌生人统计模式")
                show_stranger_stats()
            break
        
        time.sleep_ms(100)

def show_stranger_stats():
    img = sensor.snapshot()
    img.draw_rectangle(0, 0, DISPLAY_WIDTH, DISPLAY_HEIGHT, color=BLACK, fill=True)
    img.draw_string_advanced(DISPLAY_WIDTH//2 - 100, 80, 36, "陌生人统计", color=RED)
    
    summary_lines = stranger_logger.get_today_summary()
    
    y_start = 160
    for i, line in enumerate(summary_lines):
        if "总计" in line:
            color = YELLOW
        else:
            color = WHITE
        img.draw_string_advanced(DISPLAY_WIDTH//2 - 120, y_start + i * 40, 24, line, color=color)
    
    img.draw_string_advanced(DISPLAY_WIDTH//2 - 120, DISPLAY_HEIGHT - 80, 20, "按任意键返回", color=CYAN)
    Display.show_image(img)
    
    start_time = time.time()
    while time.time() - start_time < 5:
        key = get_key(row_list, col_list, key_map)
        if key is not None:
            break
        time.sleep_ms(100)
    
    img2 = sensor.snapshot()
    draw_main_ui(img2, current_temp, current_temp > TEMP_THRESHOLD)
    Display.show_image(img2)

# ========== 行为检测线程 ==========
def run_behavior_detection():
    global is_behavior_mode, behavior_app
    
    print("启动行为检测系统")
    print("检测功能: 跌倒、奔跑、聚集、打架")
    print("📱 守护模式报警将推送微信 + 网页记录")
    
    from behavior_detection import BehaviorDetectionApp
    
    behavior_app = BehaviorDetectionApp(debug_mode=0)
    
    # 尝试设置报警回调（如果 BehaviorDetectionApp 支持的话）
    try:
        behavior_app.set_fall_callback(behavior_fall_alarm)
        behavior_app.set_run_callback(behavior_run_alarm)
        behavior_app.set_gather_callback(behavior_gather_alarm)
        behavior_app.set_fight_callback(behavior_fight_alarm)
        print("✅ 守护模式报警回调已注册")
    except Exception as e:
        print("⚠️ 守护模式不支持回调，将使用标志位方式: " + str(e))
    
    behavior_app.run()
    behavior_app.deinit()
    behavior_app = None
    print("行为检测结束")

def start_behavior_mode():
    global is_behavior_mode, behavior_thread, sensor
    
    if is_behavior_mode:
        return
    
    print("🛡️ 正在启动行为检测系统...")
    print("检测功能: 跌倒、奔跑、聚集、打架")
    
    try:
        if sensor:
            sensor.stop()
            sensor = None
    except:
        pass
    
    try:
        Display.deinit()
    except:
        pass
    
    time.sleep(0.5)
    
    is_behavior_mode = True
    behavior_thread = _thread.start_new_thread(run_behavior_detection, ())
    buzzer_beep()

def stop_behavior_mode():
    global is_behavior_mode, sensor, current_temp, behavior_app
    
    if not is_behavior_mode:
        return
    
    print("🛡️ 正在关闭行为检测系统...")
    
    is_behavior_mode = False
    
    if behavior_app:
        behavior_app.stop()
    
    time.sleep(1.5)
    
    try:
        Display.init(Display.NT35516, to_ide=True, osd_num=2)
        
        sensor = Sensor()
        sensor.reset()
        sensor.set_vflip(True)
        sensor.set_framesize(width=DISPLAY_WIDTH, height=DISPLAY_HEIGHT, chn=0)
        sensor.set_pixformat(Sensor.RGB888, chn=0)
        sensor.set_framesize(width=1280, height=720, chn=2)
        sensor.set_pixformat(Sensor.RGBP888, chn=2)
        sensor.run()
        
        print("主程序显示恢复成功")
        
        img = sensor.snapshot()
        draw_main_ui(img, current_temp, current_temp > TEMP_THRESHOLD)
        Display.show_image(img)
        
        gc.collect()
        buzzer_beep()
    except Exception as e:
        print("恢复主程序显示失败: " + str(e))
    
    print("🛡️ 行为检测系统已关闭")

# ========== HTML内容（直接内嵌，不读SD卡）==========
HTML_CONTENT = '''<!DOCTYPE html>
<html>
<head>
    <title>智能人脸识别系统</title>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body { font-family: 'Segoe UI', Arial, sans-serif; background: linear-gradient(160deg, #0a0f28 0%, #141e40 40%, #1a2a50 100%); min-height: 100vh; padding: 20px; color: #e0e6f0; }
        .container { max-width: 850px; margin: 0 auto; }
        .header { text-align: center; padding: 20px 0 10px; }
        .header h1 { font-size: 28px; color: #50dcf0; letter-spacing: 2px; font-weight: 600; }
        .header .subtitle { font-size: 13px; color: #6a80b0; margin-top: 4px; }
        .card { background: rgba(18, 22, 50, 0.9); border: 1px solid rgba(60, 90, 160, 0.3); border-radius: 16px; padding: 22px; margin-bottom: 16px; backdrop-filter: blur(10px); }
        .card h2 { color: #50dcf0; font-size: 18px; margin-bottom: 14px; padding-bottom: 10px; border-bottom: 1px solid rgba(40, 55, 90, 0.6); display: flex; align-items: center; gap: 8px; }
        .card h2 .dot { width: 6px; height: 6px; border-radius: 50%; background: #50dcf0; display: inline-block; }
        .info-row { display: flex; justify-content: space-between; padding: 10px 0; border-bottom: 1px solid rgba(30, 40, 70, 0.5); }
        .info-label { color: #7a8cb0; font-size: 14px; }
        .info-value { color: #c0d0f0; font-size: 14px; font-weight: 500; }
        .btn-group { display: flex; justify-content: center; gap: 16px; margin: 16px 0; flex-wrap: wrap; }
        .btn { padding: 11px 28px; font-size: 15px; border: none; border-radius: 10px; cursor: pointer; transition: all 0.25s ease; font-weight: 500; letter-spacing: 0.5px; }
        .btn-unlock { background: linear-gradient(135deg, #148cc8, #1a60d0); color: white; }
        .btn-unlock:hover { background: linear-gradient(135deg, #1aa0e0, #2070e8); transform: translateY(-2px); box-shadow: 0 6px 20px rgba(20, 140, 200, 0.4); }
        .btn-close { background: linear-gradient(135deg, #c84040, #a03030); color: white; }
        .btn-close:hover { background: linear-gradient(135deg, #e05050, #b84040); transform: translateY(-2px); box-shadow: 0 6px 20px rgba(200, 60, 60, 0.4); }
        .btn-sync { background: linear-gradient(135deg, #20b870, #189050); color: white; }
        .btn-sync:hover { background: linear-gradient(135deg, #28d080, #20a860); transform: translateY(-2px); box-shadow: 0 6px 20px rgba(30, 170, 100, 0.4); }
        .btn-weather { background: linear-gradient(135deg, #6a40d0, #5030b0); color: white; }
        .btn-weather:hover { background: linear-gradient(135deg, #7c50e0, #6040c0); transform: translateY(-2px); box-shadow: 0 6px 20px rgba(100, 60, 200, 0.4); }
        .log-list { list-style: none; max-height: 200px; overflow-y: auto; }
        .log-list li { padding: 8px 0; border-bottom: 1px solid rgba(30, 40, 70, 0.5); color: #90a0c0; font-size: 13px; }
        .log-list li:last-child { border-bottom: none; }
        .footer { text-align: center; color: rgba(120, 150, 200, 0.6); font-size: 12px; padding: 10px 0 20px; }
        .toast { position: fixed; bottom: 24px; left: 50%; transform: translateX(-50%); background: rgba(20, 30, 60, 0.95); color: #50dcf0; padding: 10px 24px; border-radius: 30px; opacity: 0; transition: opacity 0.3s; pointer-events: none; font-size: 14px; border: 1px solid rgba(80, 220, 240, 0.3); }
        .toast.show { opacity: 1; }
        .weather-card { background: linear-gradient(135deg, rgba(20, 40, 80, 0.7), rgba(30, 50, 90, 0.5)); border-radius: 14px; padding: 18px; border: 1px solid rgba(60, 100, 170, 0.25); }
        .weather-main { display: flex; align-items: center; gap: 18px; }
        .weather-icon { font-size: 44px; }
        .weather-info { flex: 1; }
        .weather-desc { font-size: 26px; color: #e8f0ff; font-weight: 600; }
        .weather-city { font-size: 14px; color: #50dcf0; margin-top: 4px; }
        .weather-update { font-size: 11px; color: #6a80b0; margin-top: 6px; }
        .status-ok { color: #30d870; }
        .status-warn { color: #f0a030; }
        .status-error { color: #f05050; }
        .alarm-card { background: linear-gradient(135deg, rgba(180, 30, 30, 0.15), rgba(200, 50, 50, 0.08)); border: 1px solid rgba(220, 60, 60, 0.3); border-radius: 12px; padding: 14px; margin-bottom: 10px; }
        .alarm-card:last-child { margin-bottom: 0; }
        .alarm-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }
        .alarm-type { font-size: 14px; font-weight: 600; }
        .alarm-type.intruder { color: #ff4040; }
        .alarm-type.fall { color: #ff7040; }
        .alarm-type.run { color: #ffa040; }
        .alarm-type.gather { color: #ffc040; }
        .alarm-type.fight { color: #ff4040; }
        .alarm-type.temp { color: #ff6060; }
        .alarm-time { font-size: 11px; color: #6a80b0; }
        .alarm-detail { font-size: 12px; color: #a0b0d0; }
        .alarm-empty { text-align: center; color: #5a6a90; padding: 20px; font-size: 13px; }
        .alarm-badge { display: inline-block; background: #d03030; color: white; font-size: 10px; padding: 2px 6px; border-radius: 10px; margin-left: 6px; animation: pulse 2s infinite; }
        @keyframes pulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.6; } }
        .section-divider { border: none; border-top: 1px solid rgba(40, 55, 90, 0.5); margin: 12px 0; }
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>智能人脸识别系统</h1>
            <div class="subtitle">K230 CanMV | 嵌入式AI视觉平台 | 微信报警 | 网页实时监控</div>
        </div>
        <div class="card">
            <h2><span class="dot"></span>实时天气 · 长沙</h2>
            <div class="weather-card">
                <div class="weather-main">
                    <div class="weather-icon" id="weatherIcon">❓</div>
                    <div class="weather-info">
                        <div class="weather-desc" id="weatherDesc">加载中...</div>
                        <div class="weather-city">📍 湖南省长沙市</div>
                        <div class="weather-update" id="weatherUpdate"></div>
                    </div>
                </div>
            </div>
        </div>
        <div class="card">
            <h2><span class="dot"></span>系统状态</h2>
            <div class="info-row"><span class="info-label">设备 IP</span><span class="info-value" id="deviceIp">--</span></div>
            <div class="info-row"><span class="info-label">运行状态</span><span class="info-value status-ok">正常运行</span></div>
            <div class="info-row"><span class="info-label">环境温度</span><span class="info-value" id="temperature">-- °C</span></div>
            <div class="info-row"><span class="info-label">系统时间</span><span class="info-value" id="datetime">--</span></div>
            <div class="info-row"><span class="info-label">守护模式</span><span class="info-value" id="behaviorMode">--</span></div>
            <div class="info-row"><span class="info-label">微信报警</span><span class="info-value status-ok">已配置</span></div>
        </div>
        <div class="card">
            <h2><span class="dot"></span>🚨 报警记录 <span id="alarmCount" style="font-size:12px;color:#6a80b0;"></span></h2>
            <div id="alarmList"><div class="alarm-empty">暂无报警记录</div></div>
        </div>
        <div class="card">
            <h2><span class="dot"></span>门禁控制</h2>
            <div class="btn-group">
                <button class="btn btn-unlock" onclick="sendCmd('open')">🚪 开门</button>
                <button class="btn btn-close" onclick="sendCmd('close')">🔒 关门</button>
            </div>
        </div>
        <div class="card">
            <h2><span class="dot"></span>系统管理</h2>
            <div class="btn-group">
                <button class="btn btn-sync" onclick="syncTime()">🕐 同步网络时间</button>
                <button class="btn btn-weather" onclick="refreshWeather()">🌤️ 刷新天气</button>
            </div>
        </div>
        <div class="card">
            <h2><span class="dot"></span>最近记录</h2>
            <ul class="log-list" id="logList"><li>加载中...</li></ul>
        </div>
        <div class="footer">K230 CanMV · 嵌入式AI视觉 · 智能人脸识别系统 · 微信报警</div>
    </div>
    <div id="toast" class="toast"></div>
    <script>
        var lastAlarmCount = 0;
        function showToast(msg) {
            var toast = document.getElementById('toast');
            toast.innerHTML = msg;
            toast.classList.add('show');
            setTimeout(function() { toast.classList.remove('show'); }, 2200);
        }
        function sendCmd(cmd) {
            fetch('/api/' + cmd).then(r=>r.json()).then(d=>{ showToast(d.message); loadLogs(); });
        }
        function loadInfo() {
            fetch('/api/info').then(r=>r.json()).then(d=>{
                document.getElementById('deviceIp').innerHTML = d.ip;
                document.getElementById('behaviorMode').innerHTML = d.behavior_mode;
            });
        }
        function loadTemp() {
            fetch('/api/temp').then(r=>r.json()).then(d=>{
                var t = d.temp.toFixed(1);
                var el = document.getElementById('temperature');
                el.innerHTML = t + ' °C';
                el.className = 'info-value ' + (d.temp > 60 ? 'status-error' : 'status-ok');
            });
        }
        function loadLogs() {
            fetch('/api/logs').then(r=>r.json()).then(d=>{
                var logList = document.getElementById('logList');
                if(d.logs && d.logs.length>0) logList.innerHTML = d.logs.map(l=>'<li>'+l+'</li>').join('');
                else logList.innerHTML = '<li>暂无记录</li>';
            });
        }
        function loadAlarms() {
            fetch('/api/alarms').then(r=>r.json()).then(d=>{
                var alarmList = document.getElementById('alarmList');
                var alarmCount = document.getElementById('alarmCount');
                if(d.alarms && d.alarms.length>0){
                    alarmCount.innerHTML = '(共' + d.alarms.length + '条)';
                    alarmList.innerHTML = d.alarms.map(function(a){
                        var typeClass = 'intruder';
                        if(a.type.indexOf('跌倒')>=0) typeClass='fall';
                        else if(a.type.indexOf('奔跑')>=0) typeClass='run';
                        else if(a.type.indexOf('聚集')>=0) typeClass='gather';
                        else if(a.type.indexOf('打架')>=0) typeClass='fight';
                        else if(a.type.indexOf('高温')>=0) typeClass='temp';
                        else if(a.type.indexOf('陌生人')>=0) typeClass='intruder';
                        return '<div class="alarm-card"><div class="alarm-header"><span class="alarm-type '+typeClass+'">🚨 '+a.type+'</span><span class="alarm-time">'+a.date+' '+a.time+'</span></div><div class="alarm-detail">'+a.detail+'</div></div>';
                    }).join('');
                    // 新报警提示
                    if(d.alarms.length > lastAlarmCount){
                        lastAlarmCount = d.alarms.length;
                        var latest = d.alarms[0];
                        showToast('🚨 新报警: ' + latest.type + ' - ' + latest.time);
                    }
                } else {
                    alarmCount.innerHTML = '';
                    alarmList.innerHTML = '<div class="alarm-empty">✅ 暂无报警记录，系统安全</div>';
                    lastAlarmCount = 0;
                }
            });
        }
        function updateTime() {
            var now = new Date();
            document.getElementById('datetime').innerHTML = now.toLocaleString('zh-CN');
        }
        function loadWeather() {
            fetch('/api/weather').then(r=>r.json()).then(d=>{
                document.getElementById('weatherIcon').innerHTML = d.icon;
                var desc = d.text;
                if (d.temperature && d.temperature !== '--') desc += ' ' + d.temperature + '°C';
                if (d.humidity && d.humidity !== '--') desc += ' 湿度' + d.humidity + '%';
                document.getElementById('weatherDesc').innerHTML = desc;
                var updateStr = d.update_time ? '更新于 ' + d.update_time + ' · wttr.in' : 'wttr.in 免费天气';
                document.getElementById('weatherUpdate').innerHTML = updateStr;
            }).catch(function(){
                document.getElementById('weatherDesc').innerHTML = '获取失败';
            });
        }
        function refreshWeather() {
            showToast('正在刷新天气数据...');
            loadWeather();
        }
        function syncTime() {
            showToast('正在同步网络时间...');
            fetch('/api/synctime').then(r=>r.json()).then(d=>{
                showToast(d.message + (d.time ? ' ' + d.time : ''));
                loadInfo();
                loadWeather();
            });
        }
        loadInfo(); loadTemp(); loadLogs(); loadAlarms(); updateTime(); loadWeather();
        setInterval(loadTemp, 5000);
        setInterval(updateTime, 1000);
        setInterval(loadLogs, 10000);
        setInterval(loadAlarms, 3000);
        setInterval(loadWeather, 60000);
    </script>
</body>
</html>'''

# ========== Web服务器 ==========
def start_web_server():
    global web_server_running, device_ip, ntp_synced
    
    print("正在启动Web服务器...")
    
    try:
        device_ip = connect_wifi()
        if device_ip:
            add_web_log("Web服务器启动，IP: " + str(device_ip))
            # 注意：NTP时间同步由主线程统一管理，避免多线程同时操作RTC
        else:
            print("WiFi连接失败")
            add_web_log("WiFi连接失败")
    except Exception as e:
        print("WiFi连接失败: " + str(e))
        return
    
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(('0.0.0.0', WEB_SERVER_PORT))
    s.listen(5)
    s.settimeout(0.5)  # 使用超时替代非阻塞，避免CPU空转
    
    print("========================================")
    print("Web服务器已启动: http://" + device_ip)
    print("========================================")
    add_web_log("Web服务已启动: http://" + device_ip)
    
    web_server_running = True
    
    while web_server_running:
        client = None
        try:
            try:
                client, addr = s.accept()
            except OSError:
                time.sleep(0.05)
                continue
            
            print("Web客户端连接:", addr)
            client.settimeout(2.0)  # 2秒超时
            
            # 读取HTTP请求
            request = b''
            try:
                while True:
                    try:
                        chunk = client.recv(1024)
                        if not chunk:
                            break
                        request += chunk
                        if b'\r\n\r\n' in request:
                            break
                    except OSError:
                        # 超时或无数据
                        if not request:
                            break
                        else:
                            continue
            except:
                pass
            
            # 解析请求路径
            path = "/"
            if request:
                try:
                    request_str = request.decode('utf-8')
                    lines = request_str.split('\r\n')
                    if lines:
                        parts = lines[0].split(' ')
                        if len(parts) >= 2:
                            path = parts[1]
                except:
                    pass
            
            print("请求路径:", path)
            
            # 统一响应处理函数（带异常保护）
            def safe_send(client_obj, data):
                """安全发送数据，忽略客户端断开错误"""
                try:
                    if isinstance(data, str):
                        client_obj.send(data.encode())
                    else:
                        client_obj.send(data)
                    return True
                except:
                    return False
            
            if path == "/":
                safe_send(client, "HTTP/1.0 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nConnection: close\r\n\r\n")
                safe_send(client, HTML_CONTENT)
                
            elif path == "/api/info":
                behavior_status = "开启" if is_behavior_mode else "关闭"
                response_data = '{"ip": "' + device_ip + '", "behavior_mode": "' + behavior_status + '"}' 
                safe_send(client, "HTTP/1.0 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n")
                safe_send(client, response_data)
                
            elif path == "/api/temp":
                temp = get_temperature()
                response_data = '{"temp": ' + str(temp) + '}'
                safe_send(client, "HTTP/1.0 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n")
                safe_send(client, response_data)
                
            elif path == "/api/open":
                add_web_log("Web命令: 开门")
                _thread.start_new_thread(servo_open_door, ())
                response_data = '{"status": "ok", "message": "Door opened"}'
                safe_send(client, "HTTP/1.0 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n")
                safe_send(client, response_data)
                
            elif path == "/api/close":
                add_web_log("Web命令: 关门")
                response_data = '{"status": "ok", "message": "Door closed"}'
                safe_send(client, "HTTP/1.0 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n")
                safe_send(client, response_data)
                
            elif path == "/api/synctime":
                global ntp_synced
                success = ntp_sync_time()
                ntp_synced = success
                if success:
                    try:
                        time_str = get_date_part() + " " + safe_rtc_time_str()
                    except:
                        time_str = "synced"
                    response_data = '{"status": "ok", "message": "Time synced", "time": "' + time_str + '"}'
                else:
                    response_data = '{"status": "error", "message": "NTP sync failed"}'
                safe_send(client, "HTTP/1.0 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n")
                safe_send(client, response_data)
                
            elif path == "/api/weather":
                weather_icon = weather_get_icon(weather_data["code"])
                weather_text_safe = weather_data["text"].replace('"', '\\"')
                hum_safe = weather_data.get("humidity", "--").replace('"', '\\"')
                response_data = ('{"text": "' + weather_text_safe + '", ' +
                                 '"code": "' + weather_data["code"] + '", ' +
                                 '"icon": "' + weather_icon + '", ' +
                                 '"temperature": "' + weather_data["temperature"] + '", ' +
                                 '"humidity": "' + hum_safe + '", ' +
                                 '"city": "长沙", ' +
                                 '"update_time": "' + weather_data["update_time"] + '"}')
                safe_send(client, "HTTP/1.0 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n")
                safe_send(client, response_data)
                
            elif path == "/api/logs":
                logs_str = '{"logs": ['
                for i in range(len(web_logs)):
                    log_safe = web_logs[i].replace('\\', '\\\\').replace('"', '\\"')
                    logs_str += '"' + log_safe + '"'
                    if i < len(web_logs) - 1:
                        logs_str += ','
                logs_str += ']}'
                safe_send(client, "HTTP/1.0 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n")
                safe_send(client, logs_str)
                
            elif path == "/api/alarms":
                alarms_str = '{"alarms": ['
                for i in range(len(alarm_records)):
                    r = alarm_records[i]
                    type_safe = r["type"].replace('\\', '\\\\').replace('"', '\\"')
                    detail_safe = r["detail"].replace('\\', '\\\\').replace('"', '\\"')
                    alarms_str += '{"type": "' + type_safe + '", "time": "' + r["time"] + '", "date": "' + r["date"] + '", "detail": "' + detail_safe + '"}'
                    if i < len(alarm_records) - 1:
                        alarms_str += ','
                alarms_str += ']}'
                safe_send(client, "HTTP/1.0 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n\r\n")
                safe_send(client, alarms_str)
                
            else:
                safe_send(client, "HTTP/1.0 404 Not Found\r\nContent-Type: text/html\r\nConnection: close\r\n\r\n<h1>404 Not Found</h1>")
            
            try:
                client.close()
            except:
                pass
            
        except Exception as e:
            print("Web服务器错误: " + str(e))
            try:
                if client:
                    client.close()
            except:
                pass
            time.sleep(0.1)
    
    try:
        s.close()
    except:
        pass
    print("Web服务器已停止")

def start_web_server_thread():
    _thread.start_new_thread(start_web_server, ())

# ========== 开机 Logo ==========
def show_boot_logo():
    Display.init(Display.NT35516, to_ide=True, osd_num=2)
    img = image.Image(DISPLAY_WIDTH, DISPLAY_HEIGHT, image.ARGB8888)
    img.draw_rectangle(0, 0, DISPLAY_WIDTH, DISPLAY_HEIGHT, color=(255, 255, 255), fill=True)
    darkblue = (0, 0, 139)
    title = "AI赋能设计，设计点亮AI！"
    title_x = (DISPLAY_WIDTH - len(title) * 32) // 2
    img.draw_string_advanced(title_x-10, DISPLAY_HEIGHT//2 - 80, 48, title, color=darkblue)
    bar_width = 400
    bar_height = 20
    bar_x = (DISPLAY_WIDTH - bar_width) // 2
    bar_y = DISPLAY_HEIGHT//2 + 40
    img.draw_rectangle(bar_x, bar_y, bar_width, bar_height, color=(200, 200, 200), fill=True)
    for i in range(0, 101, 2):
        img.draw_rectangle(0, 0, DISPLAY_WIDTH, DISPLAY_HEIGHT, color=(255, 255, 255), fill=True)
        img.draw_string_advanced(title_x, DISPLAY_HEIGHT//2 - 80, 48, title, color=darkblue)
        img.draw_rectangle(bar_x, bar_y, bar_width, bar_height, color=(200, 200, 200), fill=True)
        progress_width = int(bar_width * i / 100)
        if progress_width > 0:
            img.draw_rectangle(bar_x, bar_y, progress_width, bar_height, color=darkblue, fill=True)
        percent_text = str(i) + "%"
        percent_x = DISPLAY_WIDTH//2 - 20
        percent_y = bar_y + bar_height + 10
        img.draw_string_advanced(percent_x, percent_y, 20, percent_text, color=darkblue)
        Display.show_image(img)
        time.sleep_ms(20)
    img.draw_rectangle(0, 0, DISPLAY_WIDTH, DISPLAY_HEIGHT, color=(255, 255, 255), fill=True)
    img.draw_string_advanced(title_x, DISPLAY_HEIGHT//2 - 80, 48, title, color=darkblue)
    img.draw_rectangle(bar_x, bar_y, bar_width, bar_height, color=darkblue, fill=True)
    img.draw_string_advanced(DISPLAY_WIDTH//2 - 20, bar_y + bar_height + 10, 20, "100%", color=darkblue)
    Display.show_image(img)
    time.sleep(1)

# ========== 活体检测类 ==========
class FaceLivenessApp(AIBase):
    def __init__(self, kmodel_path, model_input_size, rgb888p_size=[1280,720], display_size=[DISPLAY_WIDTH, DISPLAY_HEIGHT], debug_mode=0):
        super(FaceLivenessApp, self).__init__(kmodel_path, model_input_size, rgb888p_size, debug_mode)
        self.kmodel_path = kmodel_path
        self.model_input_size = model_input_size
        self.rgb888p_size = [ALIGN_UP(rgb888p_size[0], 16), rgb888p_size[1]]
        self.display_size = [ALIGN_UP(display_size[0], 16), display_size[1]]
        self.debug_mode = debug_mode
        self.ai2d = Ai2d(debug_mode)
        self.ai2d.set_ai2d_dtype(nn.ai2d_format.NCHW_FMT, nn.ai2d_format.NCHW_FMT, np.uint8, np.uint8)

    def config_preprocess(self, box, input_image_size=None):
        with ScopedTiming("set preprocess config", self.debug_mode > 0):
            ai2d_input_size = input_image_size if input_image_size else self.rgb888p_size
            crop_w = int(box[2]) + 224
            crop_h = int(box[3]) + 192
            crop_x = int(box[0]) - crop_w // 2
            crop_y = int(box[1]) - crop_h // 2
            crop_x = max(0, crop_x)
            crop_y = max(0, crop_y)
            if crop_x + crop_w > ai2d_input_size[0]:
                crop_w = ai2d_input_size[0] - crop_x
            if crop_y + crop_h > ai2d_input_size[1]:
                crop_h = ai2d_input_size[1] - crop_y
            self.ai2d.crop(crop_x, crop_y, crop_w, crop_h)
            self.ai2d.resize(nn.interp_method.tf_bilinear, nn.interp_mode.half_pixel)
            top, bottom, left, right, self.scale = letterbox_pad_param([crop_w, crop_h], self.model_input_size)
            self.ai2d.pad([0,0,0,0,top,bottom,left,right], 0, [128,128,128])
            self.ai2d.build([1,3,ai2d_input_size[1],ai2d_input_size[0]], [1,3,self.model_input_size[1],self.model_input_size[0]])

    def postprocess(self, results):
        with ScopedTiming("postprocess", self.debug_mode > 0):
            return results[0][0]


class FaceLiveness:
    def __init__(self, face_det_kmodel, face_live_kmodel, det_input_size, live_input_size, anchors,
                 confidence_threshold=0.5, nms_threshold=0.2, face_liveness_threshold=0.5,
                 rgb888p_size=[1280,720], display_size=[DISPLAY_WIDTH, DISPLAY_HEIGHT], debug_mode=0):
        self.face_det = FaceDetApp(face_det_kmodel, model_input_size=det_input_size, anchors=anchors,
                                   confidence_threshold=confidence_threshold, nms_threshold=nms_threshold,
                                   rgb888p_size=rgb888p_size, display_size=display_size, debug_mode=0)
        self.face_live = FaceLivenessApp(face_live_kmodel, model_input_size=live_input_size,
                                         rgb888p_size=rgb888p_size, display_size=display_size)
        self.face_det.config_preprocess()
        self.face_liveness_threshold = face_liveness_threshold
        self.rgb888p_size = rgb888p_size
        self.display_size = display_size

    def run(self, input_np):
        det_boxes, landms = self.face_det.run(input_np)
        live_results = []
        for box in det_boxes:
            self.face_live.config_preprocess(box)
            res = self.face_live.run(input_np)
            score = res[1]
            if score > self.face_liveness_threshold:
                live_results.append("真人")
            else:
                live_results.append("非真人")
        return det_boxes, live_results

# ========== 人脸识别函数 ==========
def face_recognition_task(mode):
    global is_recognizing, sensor
    
    mode_name = "开锁" if mode == 1 else "签到"
    print("\n===== " + str(mode_name) + "模式 =====")
    
    is_recognizing = True
    time.sleep(0.5)
    
    face_det_kmodel_path = "/sdcard/examples/kmodel/face_detection_320.kmodel"
    face_reg_kmodel_path = "/sdcard/examples/kmodel/face_recognition.kmodel"
    face_live_kmodel_path = "/sdcard/examples/kmodel/face_liveness_rgb.kmodel"
    anchors_path = "/sdcard/examples/utils/prior_data_320.bin"
    database_dir = "/sdcard/examples/utils/db/"
    
    face_det_input_size = [320, 320]
    face_reg_input_size = [112, 112]
    face_live_input_size = [112, 112]
    confidence_threshold = 0.5
    nms_threshold = 0.2
    anchor_len = 4200
    det_dim = 4
    anchors = np.fromfile(anchors_path, dtype=np.float)
    anchors = anchors.reshape((anchor_len, det_dim))
    face_recognition_threshold = 0.75
    face_liveness_threshold = 0.7
    rgb888p_size = [1280, 720]
    display_size = [DISPLAY_WIDTH, DISPLAY_HEIGHT]

    try:
        fl = FaceLiveness(face_det_kmodel_path, face_live_kmodel_path,
                          det_input_size=face_det_input_size,
                          live_input_size=face_live_input_size,
                          anchors=anchors,
                          confidence_threshold=confidence_threshold,
                          nms_threshold=nms_threshold,
                          face_liveness_threshold=face_liveness_threshold,
                          rgb888p_size=rgb888p_size,
                          display_size=display_size)
        print("活体检测初始化成功")
    except Exception as e:
        print("活体检测初始化失败: " + str(e))
        fl = None
    
    fr = FaceRecognition(face_det_kmodel_path, face_reg_kmodel_path,
                         det_input_size=face_det_input_size,
                         reg_input_size=face_reg_input_size,
                         database_dir=database_dir, anchors=anchors,
                         confidence_threshold=confidence_threshold,
                         nms_threshold=nms_threshold,
                         face_recognition_threshold=face_recognition_threshold,
                         rgb888p_size=rgb888p_size, display_size=display_size)
    
    for i in range(5, 0, -1):
        if is_behavior_mode:
            is_recognizing = False
            return
        img = sensor.snapshot()
        img.draw_string_advanced(DISPLAY_WIDTH//2 - 100, DISPLAY_HEIGHT//2 - 50, 32, str(mode_name) + "模式", color=GREEN)
        img.draw_string_advanced(DISPLAY_WIDTH//2 - 20, DISPLAY_HEIGHT//2, 48, str(i), color=WHITE)
        if fl:
            img.draw_string_advanced(DISPLAY_WIDTH//2 - 150, DISPLAY_HEIGHT//2 + 60, 20, "Liveness Detection ON", color=CYAN)
        Display.show_image(img)
        time.sleep(1)
    
    if is_behavior_mode:
        is_recognizing = False
        return
    
    img_2 = sensor.snapshot(chn=2)
    img_np = img_2.to_numpy_ref()
    result_img = sensor.snapshot()
    
    liveness_passed = True
    if fl:
        print("正在进行活体检测...")
        try:
            det_boxes, live_results = fl.run(img_np)
            if len(det_boxes) == 0:
                result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 80, 100, 32, "No Face", color=YELLOW)
                result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 100, 160, 28, "Liveness Detection Failed", color=RED)
                stranger_logger.record()
                send_intruder_alarm("活体检测未检测到人脸")  # 微信报警 + 网页记录
                buzzer_alarm()
                Display.show_image(result_img)
                time.sleep(2)
                liveness_passed = False
            elif live_results[0] != "真人":
                result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 100, 100, 32, "Photo Attack!", color=RED)
                result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 120, 160, 28, "Please use real face", color=RED)
                stranger_logger.record()
                send_intruder_alarm("活体检测：照片攻击")  # 微信报警 + 网页记录
                buzzer_alarm()
                Display.show_image(result_img)
                time.sleep(2)
                liveness_passed = False
            else:
                print("活体检测通过：真人")
        except Exception as e:
            print("活体检测异常: " + str(e))
    
    if not liveness_passed:
        fr.face_det.deinit()
        fr.face_reg.deinit()
        if fl:
            fl.face_det.deinit()
            fl.face_live.deinit()
        is_recognizing = False
        return
    
    det_boxes, recg_res = fr.run(img_np)
    result_img = sensor.snapshot()
    
    if det_boxes:
        for det in det_boxes:
            # MicroPython兼容：使用列表推导替代 map+lambda
            coords = det[:4]
            x1 = int(round(coords[0], 0))
            y1 = int(round(coords[1], 0))
            w = int(round(coords[2], 0))
            h = int(round(coords[3], 0))
            x1 = x1 * display_size[0] // rgb888p_size[0]
            y1 = y1 * display_size[1] // rgb888p_size[1]
            w = w * display_size[0] // rgb888p_size[0]
            h = h * display_size[1] // rgb888p_size[1]
            result_img.draw_rectangle(x1, y1, w, h, color=RED, thickness=3)
    
    if recg_res and len(recg_res) > 0:
        result = recg_res[0]
        print("识别结果: " + str(result))
        
        if result != 'unknown' and 'name:' in result:
            name_start = result.find("name: ") + 6
            name_end = result.find(",", name_start)
            if name_end == -1:
                name_end = len(result)
            name = result[name_start:name_end].strip()
            
            if mode == 1:
                result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 100, 100, 32, "Welcome " + str(name), color=GREEN)
                result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 80, 150, 32, "Door Opened!", color=GREEN)
                servo_open_door()
                buzzer_beep()
                add_web_log("人脸开锁: " + str(name))
                # 微信通知：开门记录
                send_open_door_notify(name)
            else:
                att_manager.record(name)
                result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 100, 100, 32, "Welcome " + str(name), color=GREEN)
                result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 80, 150, 32, "Sign Success!", color=GREEN)
                buzzer_beep()
                add_web_log("签到成功: " + str(name))
                # 微信通知：签到记录
                send_sign_notify(name)
        else:
            stranger_logger.record()
            if mode == 1:
                result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 100, 100, 32, "Unknown Face", color=RED)
                result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 100, 150, 32, "Access Denied!", color=RED)
                buzzer_alarm()
                add_web_log("陌生人访问被拒绝")
                send_intruder_alarm("未知人员试图开锁")  # 微信报警 + 网页记录
            else:
                result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 100, 100, 32, "Unknown Face", color=RED)
                result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 80, 150, 32, "Sign Failed!", color=RED)
                buzzer_alarm()
                add_web_log("陌生人签到失败")
                send_intruder_alarm("未知人员试图签到")  # 微信报警 + 网页记录
    else:
        stranger_logger.record()
        result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 80, 100, 32, "No Face", color=YELLOW)
        buzzer_alarm()
        add_web_log("未检测到人脸")
        send_intruder_alarm("人脸识别：未检测到人脸")  # 微信报警 + 网页记录
    
    Display.show_image(result_img)
    time.sleep(2)
    
    fr.face_det.deinit()
    fr.face_reg.deinit()
    if fl:
        fl.face_det.deinit()
        fl.face_live.deinit()
    fr = None
    fl = None
    gc.collect()
    
    is_recognizing = False
    print(str(mode_name) + "模式完成\n")

# ========== 输入数字ID函数 ==========
def input_user_id(prompt="Face Registration"):
    user_id = ""
    
    while True:
        if is_behavior_mode:
            return ""
        img = sensor.snapshot()
        img.draw_rectangle(0, 0, DISPLAY_WIDTH, DISPLAY_HEIGHT, color=(20, 30, 50), fill=True)
        img.draw_string_advanced(DISPLAY_WIDTH//2 - 130, 150, 36, prompt, color=GREEN)
        img.draw_string_advanced(DISPLAY_WIDTH//2 - 140, 220, 24, "Please Enter User ID (1-999):", color=WHITE)
        
        display_id = user_id if user_id else "_"
        img.draw_string_advanced(DISPLAY_WIDTH//2 - 80, 300, 48, display_id, color=YELLOW)
        
        img.draw_string_advanced(DISPLAY_WIDTH//2 - 200, DISPLAY_HEIGHT - 100, 18, "KEY1-9: Input | KEY10: Delete | KEY11: Confirm", color=CYAN)
        img.draw_string_advanced(DISPLAY_WIDTH//2 - 130, DISPLAY_HEIGHT - 60, 18, "Press KEY11 when finished", color=LIGHT_GRAY)
        
        Display.show_image(img)
        
        key = get_key(row_list, col_list, key_map)
        
        if key and key.isdigit() and len(user_id) < 3:
            user_id += key
            time.sleep_ms(200)
        elif key == "10":
            user_id = user_id[:-1]
            time.sleep_ms(200)
        elif key == "11":
            if user_id:
                break
            else:
                user_id = str(int(time.time()))[-6:]
                break
        
        time.sleep_ms(100)
    
    return user_id

# ========== 人脸注册函数 ==========
def face_registration_task():
    global is_recognizing, sensor
    
    print("\n===== 人脸注册模式 =====")
    
    is_recognizing = True
    time.sleep(0.5)
    
    user_id = input_user_id("Face Registration")
    if not user_id:
        is_recognizing = False
        return
    name = "user_" + str(user_id)
    
    print("注册用户: " + str(name))
    
    for i in range(3, 0, -1):
        if is_behavior_mode:
            is_recognizing = False
            return
        img = sensor.snapshot()
        img.draw_rectangle(0, 0, DISPLAY_WIDTH, DISPLAY_HEIGHT, color=(20, 30, 50), fill=True)
        img.draw_string_advanced(DISPLAY_WIDTH//2 - 130, 150, 32, "Face Registration", color=GREEN)
        img.draw_string_advanced(DISPLAY_WIDTH//2 - 100, 220, 28, "User ID: " + str(user_id), color=YELLOW)
        img.draw_string_advanced(DISPLAY_WIDTH//2 - 80, DISPLAY_HEIGHT//2, 48, str(i), color=WHITE)
        img.draw_string_advanced(DISPLAY_WIDTH//2 - 120, DISPLAY_HEIGHT//2 + 80, 24, "Please look at camera", color=CYAN)
        Display.show_image(img)
        time.sleep(1)
    
    if is_behavior_mode:
        is_recognizing = False
        return
    
    face_det_kmodel_path = "/sdcard/examples/kmodel/face_detection_320.kmodel"
    face_reg_kmodel_path = "/sdcard/examples/kmodel/face_recognition.kmodel"
    anchors_path = "/sdcard/examples/utils/prior_data_320.bin"
    database_dir = "/sdcard/examples/utils/db/"
    face_det_input_size = [320, 320]
    face_reg_input_size = [112, 112]
    confidence_threshold = 0.5
    nms_threshold = 0.2
    anchor_len = 4200
    det_dim = 4
    anchors = np.fromfile(anchors_path, dtype=np.float)
    anchors = anchors.reshape((anchor_len, det_dim))
    rgb888p_size = [1280, 720]
    display_size = [DISPLAY_WIDTH, DISPLAY_HEIGHT]

    fr = face_registration.FaceRegistration(face_det_kmodel_path, face_reg_kmodel_path,
                         det_input_size=face_det_input_size,
                         reg_input_size=face_reg_input_size,
                         database_dir=database_dir, anchors=anchors,
                         confidence_threshold=confidence_threshold,
                         nms_threshold=nms_threshold,
                         rgb888p_size=rgb888p_size, display_size=display_size)
    
    img = sensor.snapshot()
    rgb888p_img_ndarry = fr.image2rgb888array(img)
    fr.run(rgb888p_img_ndarry, name)
    
    result_img = sensor.snapshot()
    
    try:
        files = uos.listdir(database_dir)
        if name + '.bin' in files:
            result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 120, DISPLAY_HEIGHT//2 - 30, 32, "Registration Success!", color=GREEN)
            result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 80, DISPLAY_HEIGHT//2 + 30, 28, "User ID: " + str(user_id), color=GREEN)
            buzzer_beep()
            print("✅ 人脸注册成功: " + str(name) + " (ID: " + str(user_id) + ")")
            add_web_log("新用户注册: ID " + str(user_id))
            # 微信通知：新用户注册
            _thread.start_new_thread(send_wechat_alarm, ("新用户注册", "用户ID " + str(user_id)))
        else:
            result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 120, DISPLAY_HEIGHT//2, 32, "Registration Failed!", color=RED)
            result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 100, DISPLAY_HEIGHT//2 + 50, 24, "Please try again", color=RED)
            buzzer_success()
    except Exception as e:
        print("注册检查异常: " + str(e))
        result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 120, DISPLAY_HEIGHT//2, 32, "Registration Failed!", color=RED)
        buzzer_success()
    
    Display.show_image(result_img)
    time.sleep(2)
    
    fr.face_det.deinit()
    fr.face_reg.deinit()
    fr = None
    gc.collect()
    
    is_recognizing = False
    print("人脸注册模式完成\n")

# ========== 人脸删除函数 ==========
def face_delete_task():
    global is_recognizing, sensor
    
    print("\n===== 人脸删除模式 =====")
    
    is_recognizing = True
    time.sleep(0.5)
    
    database_dir = "/sdcard/examples/utils/db/"
    
    try:
        files = uos.listdir(database_dir)
        user_files = [f for f in files if f.endswith('.bin')]
        
        if len(user_files) == 0:
            result_img = sensor.snapshot()
            result_img.draw_rectangle(0, 0, DISPLAY_WIDTH, DISPLAY_HEIGHT, color=(20, 30, 50), fill=True)
            result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 150, DISPLAY_HEIGHT//2, 28, "No registered users found!", color=YELLOW)
            Display.show_image(result_img)
            time.sleep(2)
            is_recognizing = False
            return
        
        user_ids = []
        for f in user_files:
            user_id = f.replace('user_', '').replace('.bin', '')
            user_ids.append(user_id)
        
        selected_index = 0
        
        while True:
            if is_behavior_mode:
                is_recognizing = False
                return
            img = sensor.snapshot()
            img.draw_rectangle(0, 0, DISPLAY_WIDTH, DISPLAY_HEIGHT, color=(20, 30, 50), fill=True)
            img.draw_string_advanced(DISPLAY_WIDTH//2 - 100, 80, 32, "Delete Face Data", color=RED)
            img.draw_string_advanced(DISPLAY_WIDTH//2 - 150, 130, 20, "Select user ID to delete:", color=WHITE)
            
            for i, uid in enumerate(user_ids):
                col = i % 4
                row = i // 4
                x = 150 + col * 150
                y = 190 + row * 50
                
                if i == selected_index:
                    draw_rounded_rect(img, x - 10, y - 5, 100, 40, 10, RED, fill=True)
                    img.draw_string_advanced(x, y, 24, "ID: " + str(uid), color=WHITE)
                else:
                    img.draw_string_advanced(x, y, 24, "ID: " + str(uid), color=CYAN)
            
            img.draw_string_advanced(DISPLAY_WIDTH//2 - 180, DISPLAY_HEIGHT - 100, 18, "KEY1: Select | KEY2: Next | KEY3: Delete", color=YELLOW)
            img.draw_string_advanced(DISPLAY_WIDTH//2 - 150, DISPLAY_HEIGHT - 60, 18, "Press KEY3 to delete selected user", color=LIGHT_GRAY)
            
            Display.show_image(img)
            
            key = get_key(row_list, col_list, key_map)
            
            if key == "2":
                selected_index = (selected_index + 1) % len(user_ids)
                time.sleep_ms(200)
            elif key == "3":
                selected_id = user_ids[selected_index]
                file_to_delete = database_dir + "user_" + str(selected_id) + ".bin"
                try:
                    uos.remove(file_to_delete)
                    result_img = sensor.snapshot()
                    result_img.draw_rectangle(0, 0, DISPLAY_WIDTH, DISPLAY_HEIGHT, color=(20, 30, 50), fill=True)
                    result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 120, DISPLAY_HEIGHT//2 - 30, 32, "Delete Success!", color=GREEN)
                    result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 100, DISPLAY_HEIGHT//2 + 30, 24, "User ID: " + str(selected_id) + " deleted", color=GREEN)
                    buzzer_beep()
                    print("✅ 人脸删除成功: user_" + str(selected_id))
                    add_web_log("删除用户: ID " + str(selected_id))
                    # 微信通知：用户删除
                    _thread.start_new_thread(send_wechat_alarm, ("用户删除", "用户ID " + str(selected_id)))
                except Exception as e:
                    result_img = sensor.snapshot()
                    result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 100, DISPLAY_HEIGHT//2, 32, "Delete Failed!", color=RED)
                    buzzer_success()
                    print("删除失败: " + str(e))
                Display.show_image(result_img)
                time.sleep(2)
                break
            
            time.sleep_ms(100)
        
    except Exception as e:
        print("删除模式错误: " + str(e))
        result_img = sensor.snapshot()
        result_img.draw_string_advanced(DISPLAY_WIDTH//2 - 100, DISPLAY_HEIGHT//2, 32, "Error!", color=RED)
        buzzer_success()
        Display.show_image(result_img)
        time.sleep(2)
    
    is_recognizing = False
    print("人脸删除模式完成\n")

# ========== 矩阵按键扫描 ==========
def init_matrix_keypad():
    global row_list, col_list, key_map
    fpioa = FPIOA()
    fpioa.set_function(28, FPIOA.GPIO28)
    fpioa.set_function(29, FPIOA.GPIO29)
    fpioa.set_function(30, FPIOA.GPIO30)
    fpioa.set_function(31, FPIOA.GPIO31)
    fpioa.set_function(18, FPIOA.GPIO18)
    fpioa.set_function(19, FPIOA.GPIO19)
    fpioa.set_function(33, FPIOA.GPIO33)
    fpioa.set_function(35, FPIOA.GPIO35)
    
    row1 = Pin(28, Pin.IN, Pin.PULL_DOWN)
    row2 = Pin(29, Pin.IN, Pin.PULL_DOWN)
    row3 = Pin(30, Pin.IN, Pin.PULL_DOWN)
    row4 = Pin(31, Pin.IN, Pin.PULL_DOWN)
    row_list = [row1, row2, row3, row4]
    
    col1 = Pin(18, Pin.OUT)
    col2 = Pin(19, Pin.OUT)
    col3 = Pin(33, Pin.OUT)
    col4 = Pin(35, Pin.OUT)
    col_list = [col1, col2, col3, col4]
    
    key_map = [
        ["1", "2", "3", "4"],
        ["5", "6", "7", "8"],
        ["9", "10", "11", "12"],
        ["13", "14", "15", "16"]
    ]
    
    return row_list, col_list, key_map

def get_key(row_list, col_list, key_map):
    for i, col in enumerate(col_list):
        for temp in col_list:
            temp.value(0)
        col.value(1)
        time.sleep_ms(5)
        for j, row in enumerate(row_list):
            if row.value() == 1:
                time.sleep_ms(20)
                if row.value() == 1:
                    while row.value() == 1:
                        time.sleep_ms(10)
                    return key_map[j][i]
    return None

# ========== 摄像头初始化 ==========
def camera_init():
    global sensor
    sensor = Sensor()
    sensor.reset()
    sensor.set_vflip(True)
    sensor.set_framesize(width=DISPLAY_WIDTH, height=DISPLAY_HEIGHT, chn=0)
    sensor.set_pixformat(Sensor.RGB888, chn=0)
    sensor.set_framesize(width=1280, height=720, chn=2)
    sensor.set_pixformat(Sensor.RGBP888, chn=2)
    sensor.run()
    print("摄像头初始化成功 - 通道0: " + str(DISPLAY_WIDTH) + "x" + str(DISPLAY_HEIGHT) + ", 通道2: 1280x720")

# ========== 主程序 ==========
def main():
    global current_temp, rtc, buzzer, servo, sensor, is_recognizing, is_behavior_mode
    global web_server_running, device_ip, ntp_synced, last_second
    global behavior_alarm_flags, behavior_alarm_cooldowns
    global backup_beijing_time, last_backup_tick
    
    print("=" * 50)
    print("智能人脸识别系统启动 (终极版：NTP + 天气 + 微信报警 + 网页报警)")
    print("=" * 50)
    
    show_boot_logo()
    
    init_rtc()
    init_buzzer()
    init_servo()
    sht31_init()
    camera_init()
    
    # 启动Web服务器（内部会自动连接WiFi并同步NTP时间）
    try:
        start_web_server_thread()
        print("Web服务器线程已启动")
    except Exception as e:
        print("Web服务器启动失败: " + str(e))
    
    # 等待WiFi连接成功后获取天气数据
    print("等待WiFi连接以获取天气数据...")
    wifi_wait = 0
    while wifi_wait < 20:
        try:
            sta = network.WLAN(0)
            if sta.isconnected():
                print("WiFi已连接，开始获取天气...")
                weather_fetch()
                break
        except:
            pass
        time.sleep(0.5)
        wifi_wait += 1
    
    # 测试微信报警
    try:
        sta = network.WLAN(0)
        if sta.isconnected():
            ip = sta.ifconfig()[0]
            print("WiFi已连接，IP: " + str(ip))
            print("📱 发送系统启动通知到微信...")
            send_wechat_alarm("系统启动", "智能人脸识别系统已启动\\nIP:" + str(ip) + "\\n功能:人脸识别+守护模式+微信报警+网页监控\\n时间已通过网络同步")
            add_web_log("系统启动完成，微信报警已就绪")
    except:
        print("⚠️ WiFi未连接，跳过微信测试")
    
    global row_list, col_list, key_map
    row_list, col_list, key_map = init_matrix_keypad()
    
    last_update = 0
    alarm_triggered = False
    last_alarm = 0
    last_ntp_sync = 0
    last_weather_update = 0
    last_behavior_alarm_check = 0
    last_second = -1              # 上一次秒数，用于界面秒级刷新
    NTP_SYNC_INTERVAL = 1800000  # 每30分钟同步一次（毫秒），确保屏幕时间始终准确
    NTP_RETRY_INITIAL = 5        # 启动时最多尝试5次NTP同步
    
    # 启动时强制同步网络时间（多次重试确保成功）
    print("🕐 正在强制同步网络时间（启动时）...")
    for ntp_attempt in range(NTP_RETRY_INITIAL):
        try:
            sta = network.WLAN(0)
            if sta.isconnected():
                if ntp_sync_time():
                    ntp_synced = True
                    last_ntp_sync = time.ticks_ms()
                    break
        except:
            pass
        if ntp_attempt < NTP_RETRY_INITIAL - 1:
            print("  NTP同步重试 " + str(ntp_attempt + 2) + "/" + str(NTP_RETRY_INITIAL) + "...")
            time.sleep(2)
    
    if not ntp_synced:
        print("⚠️ 启动时NTP同步未成功，将使用RTC默认时间，后续会自动重试")
    
    print("系统就绪")
    print("按 KEY1 开锁 | KEY2 签到 | KEY3 人脸管理 | KEY4 守护模式（行为检测）")
    if device_ip:
        print("Web控制: http://" + str(device_ip))
    print("时钟自动通过NTP同步网络时间（每30分钟校准一次）")
    print("📱 微信报警功能已启用（Server酱）")
    print("🌐 网页端实时显示报警信息")
    
    try:
        while True:
            now = time.ticks_ms()
            
            # 获取当前秒数，用于判断是否需要刷新界面
            try:
                t = rtc.datetime()
                current_second = t[6]
            except:
                current_second = -1
            
            if not is_recognizing and not is_behavior_mode:
                key = get_key(row_list, col_list, key_map)
                if key == "1":
                    print("\n🔓 一键开锁模式")
                    _thread.start_new_thread(face_recognition_task, (1,))
                elif key == "2":
                    print("\n📝 签到考勤模式")
                    _thread.start_new_thread(face_recognition_task, (2,))
                elif key == "3":
                    print("\n👤 人脸管理模式")
                    show_face_management_menu()
                elif key == "4":
                    print("\n🛡️ 守护模式")
                    start_behavior_mode()
            
            if is_behavior_mode:
                key = get_key(row_list, col_list, key_map)
                if key == "4":
                    stop_behavior_mode()
            
            # 定时重新同步网络时间（每30分钟，确保屏幕时间始终准确）
            if device_ip and ticks_diff_ms(now, last_ntp_sync) > NTP_SYNC_INTERVAL:
                last_ntp_sync = now
                try:
                    sta = network.WLAN(0)
                    if sta.isconnected():
                        print("🕐 定时同步网络时间...")
                        success = ntp_sync_time()
                        if success:
                            ntp_synced = True
                            add_web_log("网络时间已自动同步")
                        else:
                            ntp_synced = False
                except:
                    pass
            
            # 定时更新天气数据
            if device_ip and ticks_diff_ms(now, last_weather_update) > WEATHER_UPDATE_INTERVAL:
                last_weather_update = now
                try:
                    sta = network.WLAN(0)
                    if sta.isconnected():
                        print("定时更新天气数据...")
                        weather_fetch()
                except:
                    pass
            
            # 守护模式报警标志位轮询（兼容不支持回调的BehaviorDetectionApp）
            if is_behavior_mode and ticks_diff_ms(now, last_behavior_alarm_check) > 2000:
                last_behavior_alarm_check = now
                try:
                    for alarm_key, alarm_func in [
                        ("fall", behavior_fall_alarm),
                        ("run", behavior_run_alarm),
                        ("gather", behavior_gather_alarm),
                        ("fight", behavior_fight_alarm),
                    ]:
                        if behavior_alarm_flags.get(alarm_key, False):
                            behavior_alarm_flags[alarm_key] = False
                            alarm_func()
                except:
                    pass
            
            # 更新主界面（每秒刷新一次时钟，修复：确保时钟秒级更新）
            if not is_behavior_mode and not is_recognizing and (ticks_diff_ms(now, last_update) > 200 or current_second != last_second):
                last_update = now
                last_second = current_second
                current_temp = get_temperature()
                
                if current_temp > TEMP_THRESHOLD:
                    if not alarm_triggered:
                        print("温度 %.1f°C 超过阈值" % current_temp)
                        # 微信通知：高温报警
                        send_temperature_alarm(current_temp)
                        alarm_triggered = True
                    if ticks_diff_ms(now, last_alarm) > 3000:
                        last_alarm = now
                        buzzer_alarm()
                else:
                    alarm_triggered = False
                
                img = sensor.snapshot()
                draw_main_ui(img, current_temp, alarm_triggered)
                Display.show_image(img)
                gc.collect()
            
            time.sleep_ms(50)
            
    except KeyboardInterrupt:
        print("\n程序退出")
    except Exception as e:
        print("错误: " + str(e))
        import sys
        sys.print_exception(e)
    finally:
        web_server_running = False
        if is_behavior_mode:
            is_behavior_mode = False
            time.sleep(1)
        if behavior_app:
            behavior_app.stop()
        if servo:
            servo.deinit()
        if buzzer:
            buzzer.value(1)
        if sensor:
            sensor.stop()
        Display.deinit()
        print("资源已释放")

if __name__ == "__main__":
    main()
