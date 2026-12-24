"""Local configuration and a small OpenAI-compatible Images client."""
import base64
import binascii
from contextlib import contextmanager
import ctypes as ct
import http.client
import ipaddress
import json
import re
import socket
import ssl
import sys
import threading
from urllib.parse import urlsplit

DEFAULT_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-image-2.6-flare"
MAX_IMAGE = 25 * 1024**2


def keychain(action, value=None, *, service=b"local.framecanvas.image-api"):
    """One generic-password item in the user's default macOS Keychain. No CLI secrets."""
    if sys.platform != "darwin":
        if action == "save":
            raise ValueError("只有 macOS 支持保存到钥匙串")
        return None
    security = ct.CDLL("/System/Library/Frameworks/Security.framework/Security")
    cf = ct.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    account = b"image-provider" if service == b"local.framecanvas.image-api" else b"video-provider"
    query = (None, len(service), service, len(account), account)
    size, data, item = ct.c_uint32(), ct.c_void_p(), ct.c_void_p()
    result = security.SecKeychainFindGenericPassword(
        *query, ct.byref(size), ct.byref(data), ct.byref(item))
    try:
        if result != 0 and result != -25300:  # errSecItemNotFound
            raise ValueError("无法读取登录钥匙串，请检查系统权限")
        if action == "read":
            if not item.value:
                return None
            return json.loads(ct.string_at(data, size.value))
        if action == "clear":
            if item.value and security.SecKeychainItemDelete(item):
                raise ValueError("无法删除钥匙串中的配置")
            return
        raw = json.dumps(value).encode()
        if item.value:
            result = security.SecKeychainItemModifyAttributesAndData(item, None, len(raw), raw)
        else:
            result = security.SecKeychainAddGenericPassword(*query, len(raw), raw, None)
        if result:
            raise ValueError("写入钥匙串失败，请取消勾选后使用临时配置")
    finally:
        if data.value:
            security.SecKeychainItemFreeContent(None, data)
        if item.value:
            cf.CFRelease.restype = None
            cf.CFRelease(item)


def base_url(raw):
    if not isinstance(raw, str) or not raw.isascii() or len(raw) > 512 or re.search(r"[\s\\?#@]", raw):
        raise ValueError("请填写不含密钥、参数或片段的 API 地址")
    url = raw.rstrip("/").removesuffix("/images/generations")
    try:
        address = urlsplit(url)
        if not address.hostname or address.port == 0 or not re.fullmatch(r"[A-Za-z0-9./_~-]*", address.path):
            raise ValueError
    except ValueError:
        raise ValueError("API 地址格式不正确") from None
    if address.scheme != "https" and not (address.scheme == "http" and address.hostname in (
            "127.0.0.1", "localhost", "::1")):
        raise ValueError("远程 API 需要 HTTPS，本机可用 http://127.0.0.1")
    return url


class Credentials:
    """Never serialize credentials to task records or return them to the browser."""
    def __init__(self):
        self.lock = threading.Lock()
        self.current = None
        self.saved = False

    def public(self):
        with self.lock:
            data = self.current or {}
            return dict(url=data.get("url", DEFAULT_URL), model=data.get("model", DEFAULT_MODEL),
                        configured=bool(data), saved=self.saved, keychain=sys.platform == "darwin")

    def configure(self, params):
        if not isinstance(params, dict):
            raise ValueError("请检查图片 API 配置")
        with self.lock:
            action = params.get("action")
            if action == "clear":
                keychain("clear")
                self.current, self.saved = None, False
            else:
                if action == "load":
                    params = keychain("read")
                    if not params:
                        raise ValueError("钥匙串中未找到图片 API 配置")
                elif action != "save":
                    raise ValueError("未知配置操作")
                url = base_url(params.get("url"))
                model = params.get("model")
                if not isinstance(model, str) or not re.fullmatch(r"[\w./:@+-]{1,150}", model):
                    raise ValueError("请填写服务商提供的模型 ID")
                key = params.get("key")
                if key == "" and self.current and url == self.current["url"]:
                    key = self.current["key"]
                if not isinstance(key, str) or not re.fullmatch(r"[!-~]{1,2048}", key):
                    raise ValueError("请填写 API Key，更换地址后需重新输入")
                if key in url or key == model:
                    raise ValueError("请勿把密钥填入地址或模型名")
                data = dict(url=url, model=model, key=key)
                remember = action == "load" or params.get("remember") is True
                if action == "save":
                    if remember:
                        keychain("save", data)
                    elif self.saved:
                        keychain("clear")
                self.current, self.saved = data, remember
        return self.public()

    def snapshot(self, url, model):
        with self.lock:
            if not self.current or self.current["url"] != url or self.current["model"] != model:
                raise ValueError("请先保存当前 API 配置，再确认服务地址和模型")
            return self.current.copy()


def read_limited(response, limit):
    blob = response.read(limit + 1)
    if len(blob) > limit:
        raise ValueError("图片服务返回的数据过大，单图上限 25 MB")
    return blob


@contextmanager
def public_media(url):
    """Open a public HTTPS result without forwarding credentials or following redirects."""
    if not isinstance(url, str) or not url.isascii() or len(url) > 8192:
        raise ValueError("图片链接无效")
    parts = urlsplit(url)
    host = parts.hostname
    if not host or parts.scheme != "https" or parts.username is not None or parts.port not in (None, 443):
        raise ValueError("仅支持公开的 HTTPS 图片链接，请优先使用 Base64 返回格式")
    conn = http.client.HTTPSConnection(host, timeout=60)
    # Pin the address checked here. TLS still verifies the original hostname.
    address = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)[0][4][0]
    ip = ipaddress.ip_address(address)
    if not ip.is_global or ip.is_multicast or getattr(ip, "ipv4_mapped", None):
        raise ValueError("图片链接不能指向本机或内网")
    try:
        with socket.create_connection((address, 443), timeout=60) as sock:
            conn.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
            conn.request("GET", parts.path + ("?" + parts.query if parts.query else ""))
            res = conn.getresponse()
            if res.status != 200:
                raise ValueError("下载生成图片失败，请检查服务商返回的链接")
            yield res
    finally:
        conn.close()


def fetch_image(url):
    with public_media(url) as res:
        return read_limited(res, MAX_IMAGE)


def generate(config, job):
    url = urlsplit(base_url(config["url"]))
    client = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    conn = client(url.hostname, url.port, timeout=300)
    body = dict(model=config["model"], prompt=job["prompt"], size=job["size"], n=1)
    try:
        conn.request("POST", url.path + "/images/generations", json.dumps(body).encode(),
                     {"Authorization": "Bearer " + config["key"], "Content-Type": "application/json"})
        res = conn.getresponse()
        if res.status != 200:
            hint = {400: "检查模型、尺寸和提示词", 401: "请检查 API Key", 403: "请检查模型访问权限",
                    404: "请检查服务地址和模型 ID", 429: "请检查额度或稍后再试"}.get(res.status, "请检查服务商状态")
            raise ValueError(f"图片 API 返回 HTTP {res.status}，{hint}")
        try:
            item = json.loads(read_limited(res, 36 * 1024**2))["data"][0]
            if item.get("b64_json"):
                raw = base64.b64decode(item["b64_json"], validate=True)
                if len(raw) > MAX_IMAGE:
                    raise ValueError("生成图片超过 25 MB")
                return raw
            return fetch_image(item["url"])
        except (KeyError, IndexError, AttributeError, TypeError, json.JSONDecodeError, binascii.Error):
            raise ValueError("图片 API 需要返回 data[0].b64_json 或 data[0].url") from None
    finally:
        conn.close()
