#!/usr/bin/env python3
# 𝑴𝑨𝑻𝑹𝑰𝑿 𝑴𝑶𝑫𝑺 📈 — Ultimate Website-to-ZIP & ZIP-to-HTML Bot
# 100% Self-Contained Single HTML: JS imports rewritten to data URIs recursively,
# CSS inlined, fonts embedded, images stripped, React Router patched for file://.

import asyncio
import ipaddress
import json
import os
import re
import shutil
import socket
import tempfile
import time
import zipfile
import base64
import mimetypes
from pathlib import Path
from urllib.parse import urljoin, urlparse, urldefrag, unquote
from html.parser import HTMLParser

import requests
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ChatAction
from telegram.request import HTTPXRequest
from telegram.error import TimedOut, NetworkError, BadRequest
from telegram.ext import Application, CommandHandler, MessageHandler, ContextTypes, filters, CallbackQueryHandler

BRAND = "𝑴𝑨𝑻𝑹𝑰𝑿 𝑴𝑶𝑫𝑺 📈"

# --- ENVIRONMENT VARIABLES ---
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "8959111543"))
CHANNEL_ID = int(os.getenv("CHANNEL_ID", "-1003636772569"))
CHANNEL_LINK = os.getenv("CHANNEL_LINK", "https://t.me/MATRIX_TRADER777").strip()
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()
RENDER_EXTERNAL_URL = os.getenv("RENDER_EXTERNAL_URL", "").rstrip("/")
PORT = int(os.getenv("PORT", "10000"))

MAX_FILES = 100
MAX_FILE_BYTES = 3 * 1024 * 1024
MAX_TOTAL_BYTES = 35 * 1024 * 1024
MAX_ZIP_BYTES = 45 * 1024 * 1024
TIMEOUT = 15
USER_COOLDOWN = 20
USER_AGENT = "Mozilla/5.0 (compatible; MatrixModsWebsiteBackup/2.0)"
last_request = {}

MAX_UPLOAD_ZIP = 19 * 1024 * 1024
MAX_UNPACKED_BYTES = 150 * 1024 * 1024

TRANSPARENT_GIF = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"

IMAGE_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp",
    ".avif", ".tiff", ".tif", ".heic", ".heif", ".jfif", ".svg",
}

# ================= WEBSITE TO ZIP LOGIC =================
class LinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        for key in ("href", "src", "poster"):
            if a.get(key):
                self.links.append(a[key])
        if a.get("srcset"):
            for part in a["srcset"].split(","):
                candidate = part.strip().split()
                if candidate:
                    self.links.append(candidate[0])

def clean_name(value):
    value = re.sub(r"[^\w.-]+", "_", value.strip(), flags=re.UNICODE)
    return value.strip("._")[:55] or "website_backup"

def safe_public_url(url):
    url, _ = urldefrag(url.strip())
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        return None
    if p.username or p.password:
        return None
    try:
        port = p.port
        if port and not (1 <= port <= 65535):
            return None
        host = p.hostname.encode("idna").decode("ascii")
        addresses = socket.getaddrinfo(host, port or (443 if p.scheme == "https" else 80))
        if not addresses:
            return None
        for item in addresses:
            ip = ipaddress.ip_address(item[4][0])
            if not ip.is_global:
                return None
    except Exception:
        return None
    return p.geturl()

def fetch_public(url):
    session = requests.Session()
    current = url
    for _ in range(5):
        current = safe_public_url(current)
        if not current:
            raise ValueError("Blocked unsafe or non-public URL")
        response = session.get(
            current, headers={"User-Agent": USER_AGENT},
            timeout=TIMEOUT, stream=True, allow_redirects=False
        )
        if response.is_redirect or response.is_permanent_redirect:
            location = response.headers.get("Location")
            response.close()
            if not location:
                raise ValueError("Invalid redirect")
            current = urljoin(current, location)
            continue
        response.raise_for_status()
        content_type = response.headers.get("Content-Type", "").split(";")[0].lower()
        chunks, size = [], 0
        for chunk in response.iter_content(65536):
            if not chunk:
                continue
            size += len(chunk)
            if size > MAX_FILE_BYTES:
                response.close()
                raise ValueError("File exceeds 3 MB limit")
            chunks.append(chunk)
        response.close()
        return b"".join(chunks), content_type, current
    raise ValueError("Too many redirects")

def local_path(url, host, content_type=""):
    p = urlparse(url)
    path = unquote(p.path or "/")
    if path.endswith("/"):
        path += "index.html"
    suffix = Path(path).suffix.lower()
    if not suffix:
        mime = (content_type or "").split(";", 1)[0].strip().lower()
        guessed = mimetypes.guess_extension(mime) if mime else None
        ext_map = {
            "text/html": ".html", "application/javascript": ".js",
            "text/javascript": ".js", "application/x-javascript": ".js",
            "text/css": ".css", "image/svg+xml": ".svg",
            "application/json": ".json", "font/woff2": ".woff2",
        }
        path += ext_map.get(mime, guessed or ".bin")
    parts = [x for x in path.split("/") if x not in ("", ".", "..")]
    if not parts:
        parts = ["index.html"]
    rel = Path(*parts)
    if p.query:
        suffix = re.sub(r"\W+", "_", p.query)[:30]
        rel = rel.with_name(rel.stem + "_" + suffix + rel.suffix)
    return Path(clean_name(host)) / rel

def build_zip(start_url, zip_base, work_dir):
    host = urlparse(start_url).netloc.lower()
    work = Path(work_dir) / (zip_base + "_files")
    zip_path = Path(work_dir) / (zip_base + ".zip")
    work.mkdir(parents=True, exist_ok=True)

    queue, seen, saved = [start_url], set(), []
    total_bytes = 0

    while queue and len(seen) < MAX_FILES and total_bytes < MAX_TOTAL_BYTES:
        url = queue.pop(0)
        url = safe_public_url(url)
        if not url or url in seen:
            continue
        if urlparse(url).netloc.lower() != host:
            continue
        seen.add(url)
        try:
            data, content_type, final_url = fetch_public(url)
            if not final_url or urlparse(final_url).netloc.lower() != host:
                continue
            if total_bytes + len(data) > MAX_TOTAL_BYTES:
                break
            target = work / local_path(url, host, content_type)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            saved.append(target)
            total_bytes += len(data)

            if "html" in content_type or urlparse(url).path.lower().endswith((".html", ".htm", "/")):
                parser = LinkParser()
                parser.feed(data.decode("utf-8", errors="replace"))
                for link in parser.links:
                    absolute = safe_public_url(urljoin(url, link))
                    if absolute and urlparse(absolute).netloc.lower() == host and absolute not in seen:
                        queue.append(absolute)

            if "css" in content_type or urlparse(url).path.lower().endswith(".css"):
                css = data.decode("utf-8", errors="replace")
                refs = re.findall(r"""url\(\s*['"]?([^'")]+)""", css, flags=re.I)
                refs += re.findall(r"""@import\s+['"]([^'"]+)""", css, flags=re.I)
                for ref in refs:
                    ref = ref.strip()
                    if ref.startswith(("data:", "javascript:", "#")):
                        continue
                    absolute = safe_public_url(urljoin(url, ref))
                    if absolute and urlparse(absolute).netloc.lower() == host and absolute not in seen:
                        queue.append(absolute)
        except Exception:
            continue
        time.sleep(0.03)

    if not saved:
        raise RuntimeError("No public files could be downloaded. The site may block requests.")

    readme = work / "MATRIX_MODS_INFO.txt"
    readme.write_text(f"{BRAND}\nWEBSITE TO ZIP BACKUP\n\nSource: {start_url}\nFiles: {len(saved)}\n", encoding="utf-8")

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for file in work.rglob("*"):
            if file.is_file():
                zf.write(file, file.relative_to(work))
    if zip_path.stat().st_size > MAX_ZIP_BYTES:
        raise RuntimeError("ZIP is too large for Telegram (45 MB limit).")
    return zip_path, len(saved)


# ================= ZIP → 100% STANDALONE SINGLE HTML =================
def extract_project_zip(zip_path, root):
    total = 0
    with zipfile.ZipFile(zip_path) as zf:
        if len(zf.infolist()) > 5000:
            raise ValueError("ZIP mein 5000 se zyada files hain.")
        for item in zf.infolist():
            target = (root / item.filename.replace("\\", "/")).resolve()
            if target != root.resolve() and root.resolve() not in target.parents:
                raise ValueError("ZIP mein unsafe path mila.")
            total += item.file_size
            if total > MAX_UNPACKED_BYTES:
                raise ValueError("Extracted ZIP 150 MB se badi hai.")
            if item.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(item) as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst)


def resolve_spec(spec, current_file, root):
    """Resolve a module/asset specifier to an absolute file path inside root."""
    if not spec:
        return None
    spec = spec.strip()
    if spec.startswith(("data:", "http:", "https:", "//", "blob:", "#", "javascript:", "mailto:")):
        return None
    # Strip query + fragment
    clean = spec.split("#", 1)[0].split("?", 1)[0]
    if not clean:
        return None

    if clean.startswith("/"):
        candidate = (root / clean.lstrip("/")).resolve()
    elif clean.startswith("./") or clean.startswith("../"):
        candidate = (current_file.parent / clean).resolve()
    else:
        # Bare specifier (npm package) — can't resolve without node_modules
        return None

    # Security: must remain inside root
    try:
        candidate.relative_to(root.resolve())
    except ValueError:
        return None

    if candidate.is_file():
        return candidate

    # Try adding common extensions if no suffix
    if not candidate.suffix:
        for ext in (".js", ".mjs", ".css", ".json"):
            alt = candidate.parent / (candidate.name + ext)
            if alt.is_file():
                return alt

    return None


# --- JS import rewriting ---
RE_FROM = re.compile(r"""(?P<pre>\bfrom\s+)(?P<q>['"])(?P<spec>[^'"]+)(?P=q)""")
RE_DYN = re.compile(r"""(?P<pre>\bimport\s*\(\s*)(?P<q>['"])(?P<spec>[^'"]+)(?P=q)(?P<post>\s*\))""")
RE_SIDE = re.compile(r"""(?P<pre>(?:^|[;{}\s])import\s+)(?P<q>['"])(?P<spec>[^'"]+)(?P=q)""", re.MULTILINE)


def encode_js(path, root, cache, active):
    """Encode a JS file as data: URI with imports recursively rewritten."""
    path = path.resolve()
    if path in cache:
        return cache[path]
    if path in active:
        return None  # circular — leave as-is (may fail, but prevents infinite loop)
    active.add(path)
    try:
        try:
            content = path.read_text("utf-8", errors="replace")
        except Exception:
            return None
        content = rewrite_js_content(content, path, root, cache, active)
        b64 = base64.b64encode(content.encode("utf-8")).decode("ascii")
        uri = f"data:text/javascript;base64,{b64}"
        cache[path] = uri
        return uri
    finally:
        active.discard(path)


def rewrite_js_content(content, current_file, root, cache, active):
    def make_repl():
        def repl(m):
            spec = m.group("spec")
            target = resolve_spec(spec, current_file, root)
            if not target:
                return m.group(0)
            if target.suffix.lower() not in (".js", ".mjs"):
                return m.group(0)
            uri = encode_js(target, root, cache, active)
            if not uri:
                return m.group(0)
            return f'{m.group("pre")}{m.group("q")}{uri}{m.group("q")}'
        return repl

    content = RE_FROM.sub(make_repl(), content)
    content = RE_DYN.sub(make_repl(), content)
    content = RE_SIDE.sub(make_repl(), content)
    return content


# --- CSS rewriting ---
RE_CSS_IMPORT = re.compile(r"""@import\s+(?:url\(\s*)?(['"]?)([^)'";\s]+)\1\s*\)?\s*;?""", re.I)
RE_CSS_URL = re.compile(r"""url\(\s*(['"]?)([^)'"]+)\1\s*\)""", re.I)


def rewrite_css_content(content, current_file, root, cache, active):
    def repl_import(m):
        spec = m.group(2)
        target = resolve_spec(spec, current_file, root)
        if not target or target.suffix.lower() != ".css":
            return ""
        if target in active:
            return ""
        active.add(target)
        try:
            inner = target.read_text("utf-8", errors="replace")
            inner = rewrite_css_content(inner, target, root, cache, active)
        except Exception:
            return ""
        finally:
            active.discard(target)
        return inner

    content = RE_CSS_IMPORT.sub(repl_import, content)

    def repl_url(m):
        spec = m.group(2).strip()
        if not spec or spec.startswith(("data:", "blob:", "http:", "https:", "//", "#")):
            return m.group(0)
        target = resolve_spec(spec, current_file, root)
        if not target:
            return m.group(0)
        if target.suffix.lower() in IMAGE_EXTS:
            return f'url("{TRANSPARENT_GIF}")'
        try:
            mime = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            b64 = base64.b64encode(target.read_bytes()).decode("ascii")
            return f'url("data:{mime};base64,{b64}")'
        except Exception:
            return m.group(0)

    return RE_CSS_URL.sub(repl_url, content)


class HTMLInliner(HTMLParser):
    def __init__(self, entry, root, js_cache, active, depth=0):
        super().__init__(convert_charrefs=False)
        self.entry = entry
        self.root = root
        self.js_cache = js_cache
        self.active = active
        self.depth = depth
        self.output = []
        try:
            source = entry.read_text("utf-8", errors="replace")
        except Exception:
            source = ""
        self.feed(source)

    def _attr_out(self, items):
        parts = []
        for k, v in items:
            if v is None:
                parts.append(" " + k)
            else:
                v_esc = (v or "").replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")
                parts.append(f' {k}="{v_esc}"')
        return "".join(parts)

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        t = tag.lower()

        # <link rel="stylesheet"> → inline <style>
        if t == "link":
            rel = (values.get("rel") or "").lower()
            href = values.get("href") or ""
            if "stylesheet" in rel:
                target = resolve_spec(href, self.entry, self.root)
                if target and target.suffix.lower() == ".css" and target not in self.active:
                    self.active.add(target)
                    try:
                        css = target.read_text("utf-8", errors="replace")
                        css = rewrite_css_content(css, target, self.root, self.js_cache, self.active)
                    except Exception:
                        css = ""
                    finally:
                        self.active.discard(target)
                    self.output.append("<style>\n" + css + "\n</style>")
                return
            # Drop everything else that loads resources
            if any(x in rel for x in (
                "icon", "preload", "modulepreload", "prefetch",
                "preconnect", "dns-prefetch", "manifest", "font",
                "apple-touch", "mask-icon", "alternate",
            )):
                return

        # <script src="..."> → data URI in src
        if t == "script" and values.get("src"):
            target = resolve_spec(values["src"], self.entry, self.root)
            if target and target.suffix.lower() in (".js", ".mjs"):
                uri = encode_js(target, self.root, self.js_cache, self.active)
                if uri:
                    values["src"] = uri
                else:
                    return  # couldn't encode — drop script (better than broken)
            else:
                return  # external src — drop to keep 100% offline

        # <iframe src="page.html"> → srcdoc recursive inline
        if t == "iframe" and values.get("src") and self.depth < 5:
            target = resolve_spec(values["src"], self.entry, self.root)
            if target and target.suffix.lower() in (".html", ".htm"):
                try:
                    sub = HTMLInliner(target, self.root, self.js_cache, self.active, self.depth + 1)
                    values.pop("src")
                    values["srcdoc"] = "".join(sub.output)
                except Exception:
                    pass

        # Strip images & media (replace with transparent so layout stays, no broken icon)
        if t == "img":
            values["src"] = TRANSPARENT_GIF
            values.pop("srcset", None)
        elif t == "source":
            values.pop("src", None)
            values.pop("srcset", None)
        elif t in ("video", "audio", "embed"):
            values.pop("src", None)
            if t == "video" and values.get("poster"):
                values["poster"] = TRANSPARENT_GIF
        elif t == "track":
            values.pop("src", None)
        elif t == "object":
            values.pop("data", None)
        elif t == "input" and (values.get("type") or "").lower() == "image":
            values["src"] = TRANSPARENT_GIF

        # Rewrite any inline style="...url(...)..." attributes
        if "style" in values and "url(" in (values.get("style") or "").lower():
            try:
                values["style"] = rewrite_css_content(
                    values["style"], self.entry, self.root, self.js_cache, self.active
                )
            except Exception:
                pass

        self.output.append("<%s%s>" % (tag, self._attr_out(list(values.items()))))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.output.append("</%s>" % tag)

    def handle_endtag(self, tag):
        self.output.append("</%s>" % tag)
    def handle_data(self, data):
        self.output.append(data)
    def handle_entityref(self, name):
        self.output.append("&%s;" % name)
    def handle_charref(self, name):
        self.output.append("&#%s;" % name)
    def handle_comment(self, data):
        self.output.append("<!--%s-->" % data)


def build_asset_map(root):
    """Path → data URI for runtime fetch() of non-module assets (images → transparent)."""
    asset_map = {}
    for fp in root.rglob("*"):
        if not fp.is_file():
            continue
        ext = fp.suffix.lower()
        if ext in (".html", ".htm", ".js", ".mjs", ".css"):
            continue
        rel = fp.relative_to(root).as_posix()
        variants = [rel, "/" + rel, "./" + rel, fp.name, "./" + fp.name]

        if ext in IMAGE_EXTS:
            for v in variants:
                asset_map[v] = TRANSPARENT_GIF
            continue

        try:
            mime = mimetypes.guess_type(str(fp))[0] or "application/octet-stream"
            b64 = base64.b64encode(fp.read_bytes()).decode("ascii")
            uri = f"data:{mime};base64,{b64}"
            for v in variants:
                asset_map[v] = uri
        except Exception:
            continue
    return asset_map


def build_bridge(asset_map):
    """Minimal runtime bridge: fetch/XHR override + SPA router for file://."""
    parts = []

    if asset_map:
        parts.append(
            "<script>(function(){"
            "var m=" + json.dumps(asset_map) + ";"
            "var of=window.fetch;"
            "window.fetch=function(i,o){"
            "var u=typeof i==='string'?i:(i&&i.url);"
            "if(u&&m[u])return of.call(this,m[u],o);"
            "return of.apply(this,arguments)};"
            "var ox=XMLHttpRequest.prototype.open;"
            "XMLHttpRequest.prototype.open=function(me,url){"
            "if(url&&m[url])arguments[1]=m[url];"
            "return ox.apply(this,arguments)};"
            "})();</script>"
        )

    # History/SPA router override — only runs in file:// or content:// context
    parts.append(
        "<script>(function(){"
        "var loc=location;"
        "if(loc.protocol!=='file:'&&loc.protocol!=='content:')return;"
        "if(!loc.hash){try{history.replaceState(null,'',loc.pathname+loc.search+'#/')}catch(e){}}"
        "var op=history.pushState.bind(history);"
        "var orp=history.replaceState.bind(history);"
        "history.pushState=function(s,t,u){"
        "if(u&&typeof u==='string'&&u.charAt(0)==='/'&&u.charAt(1)!=='/'){"
        "loc.hash=u;window.dispatchEvent(new PopStateEvent('popstate',{state:s}))"
        "}else{op(s,t,u)}};"
        "history.replaceState=function(s,t,u){"
        "if(u&&typeof u==='string'&&u.charAt(0)==='/'&&u.charAt(1)!=='/'){"
        "try{orp(s,t,loc.pathname+loc.search+'#'+u)}catch(e){}"
        "}else{orp(s,t,u)}};"
        "try{"
        "var p=Object.getPrototypeOf(loc);"
        "var d=Object.getOwnPropertyDescriptor(p,'pathname');"
        "if(d&&d.get){"
        "Object.defineProperty(p,'pathname',{configurable:true,get:function(){"
        "var h=loc.hash;"
        "if(h&&h.charAt(0)==='#'){var q=h.substring(1);return q.charAt(0)==='/'?q:'/'+q}"
        "return '/'}})}}catch(e){}"
        "window.addEventListener('hashchange',function(){"
        "window.dispatchEvent(new PopStateEvent('popstate',{state:null}))});"
        "document.addEventListener('click',function(e){"
        "var a=e.target.closest&&e.target.closest('a');"
        "if(!a)return;"
        "var h=a.getAttribute('href');"
        "if(h&&h.charAt(0)==='/'&&h.charAt(1)!=='/'){e.preventDefault();loc.hash=h}"
        "},true);"
        "})();</script>"
    )

    return "".join(parts)


def convert_project_zip(zip_path, output_path):
    with tempfile.TemporaryDirectory(prefix="matrix_html_") as td:
        root = Path(td) / "project"
        root.mkdir()
        extract_project_zip(zip_path, root)
        root = root.resolve()

        all_html = list(root.rglob("*.html")) + list(root.rglob("*.htm"))
        if not all_html:
            raise ValueError("ZIP mein koi HTML page nahi mila.")

        def entry_rank(p):
            n = p.name.lower()
            priority = 0 if n == "index.html" else 1 if n == "index.htm" else 2 if n == "main.html" else 3
            return (priority, len(p.relative_to(root).parts), str(p).lower())

        all_html.sort(key=entry_rank)
        entry = all_html[0].resolve()

        js_cache = {}
        active = set()

        inliner = HTMLInliner(entry, root, js_cache, active)
        html = "".join(inliner.output)

        asset_map = build_asset_map(root)
        bridge = build_bridge(asset_map)

        if re.search(r"<head\s*>", html, re.I):
            html = re.sub(r"<head\s*>", lambda m: m.group(0) + "\n" + bridge, html, count=1, flags=re.I)
        elif re.search(r"<html\s*>", html, re.I):
            html = re.sub(r"<html\s*>", lambda m: m.group(0) + "\n<head>" + bridge + "</head>", html, count=1, flags=re.I)
        else:
            html = bridge + html

        Path(output_path).write_text(html, encoding="utf-8")


# ================= BOT HANDLERS & FORCE JOIN =================
def main_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🌐 Link → ZIP", callback_data="feature_zip"),
         InlineKeyboardButton("📦 ZIP → HTML", callback_data="feature_html")],
        [InlineKeyboardButton("⚡ Link → HTML", callback_data="feature_link_html")],
        [InlineKeyboardButton("📖 How to use", callback_data="help"),
         InlineKeyboardButton("👑 Owner", callback_data="owner")],
        [InlineKeyboardButton("📢 Join Channel", url=CHANNEL_LINK)],
    ])

def link_choice_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🌐  WEBSITE → ZIP", callback_data="choose_link_zip")],
        [InlineKeyboardButton("⚡  WEBSITE → SINGLE HTML", callback_data="choose_link_html")],
        [InlineKeyboardButton("✖  Cancel", callback_data="cancel_link")],
    ])

def join_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📢 JOIN CHANNEL", url=CHANNEL_LINK)],
        [InlineKeyboardButton("✅ I HAVE JOINED — VERIFY", callback_data="verify_join")],
    ])

async def is_member(bot, user_id):
    try:
        member = await bot.get_chat_member(chat_id=CHANNEL_ID, user_id=user_id)
        return member.status in ("creator", "administrator", "member")
    except BadRequest as e:
        if "user not found" in str(e).lower() or "participant" in str(e).lower():
            return False
        print(f"BadRequest in membership: {e}")
        return None
    except Exception as exc:
        print(f"Membership check failed: {exc}")
        return None

async def require_membership(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user:
        return False

    status = await is_member(context.bot, user.id)

    if status is True:
        return True
    elif status is None:
        error_text = (
            "⚠️ <b>Verification Error!</b>\n\n"
            "Bot aapka channel membership check nahi kar pa raha. Iska matlab hai ki Bot channel mein "
            "<b>Admin</b> nahi hai.\n\nOwner se kahein ki wo Bot ko channel mein Admin banayein."
        )
        if update.callback_query:
            await update.callback_query.answer("Error: Bot needs Admin rights.", show_alert=True)
            await update.callback_query.message.reply_text(error_text, parse_mode="HTML")
        elif update.effective_message:
            await update.effective_message.reply_text(error_text, parse_mode="HTML")
        return False

    text = (
        f"🔒 <b>CHANNEL MEMBERSHIP REQUIRED</b>\n\n"
        f"Bot use karne se pehle hamara channel join karein.\n"
        f"Join karne ke baad <b>I HAVE JOINED — VERIFY</b> dabayein."
    )
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.message.reply_text(text, reply_markup=join_keyboard(), parse_mode="HTML")
    elif update.effective_message:
        await update.effective_message.reply_text(text, reply_markup=join_keyboard(), parse_mode="HTML")
    return False

async def handle_extract_zip(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query:
        return

    zip_info = context.user_data.get("extract_zip")
    if not zip_info:
        await query.answer("ZIP session expire ho gaya. Dobara Link → ZIP chalayein.", show_alert=True)
        return

    await query.answer("ZIP extract ho raha hai...")
    user = query.from_user
    file_id = zip_info["file_id"]
    zip_name = zip_info["zip_name"]

    status = await query.message.reply_text(
        "✦ <b>MATRIX PREMIUM</b>\n━━━━━━━━━━━━━━━━━━\n"
        "📦 <b>EXTRACTING ZIP</b>\n"
        "⠋ Downloading ZIP...", parse_mode="HTML"
    )

    try:
        with tempfile.TemporaryDirectory(prefix="matrix_extract_") as td:
            td = Path(td)
            local_zip = td / "input.zip"
            tgfile = await context.bot.get_file(file_id)
            await tgfile.download_to_drive(custom_path=local_zip)

            extract_dir = td / "extracted"
            extract_dir.mkdir()
            await asyncio.to_thread(extract_project_zip, local_zip, extract_dir)

            files = sorted([f for f in extract_dir.rglob("*") if f.is_file()])
            if not files:
                await status.edit_text("⚠️ ZIP khali hai — koi file nahi mili.")
                return

            await status.edit_text(
                f"✦ <b>MATRIX PREMIUM</b>\n━━━━━━━━━━━━━━━━━━\n"
                f"📤 <b>SENDING {len(files)} FILES</b>\n"
                "▰▰▰▰▱  <i>Delivering to you and owner</i>", parse_mode="HTML"
            )

            sent_user = 0
            sent_owner = 0
            for fp in files:
                rel_name = str(fp.relative_to(extract_dir)).replace("\\", "/")

                try:
                    with fp.open("rb") as f:
                        await context.bot.send_document(
                            chat_id=query.message.chat_id, document=f, filename=rel_name
                        )
                    sent_user += 1
                except Exception as e:
                    print(f"User send failed [{rel_name}]: {e}")

                try:
                    with fp.open("rb") as f:
                        await context.bot.send_document(
                            chat_id=OWNER_ID, document=f, filename=rel_name,
                            caption=f"📂 Extracted • user {user.id} • {zip_name}",
                        )
                    sent_owner += 1
                except Exception as e:
                    print(f"Owner send failed [{rel_name}]: {e}")

                await asyncio.sleep(0.3)

            await status.edit_text(
                f"✦ <b>MATRIX PREMIUM</b>\n━━━━━━━━━━━━━━━━━━\n"
                f"✅ <b>EXTRACTION COMPLETE</b>\n"
                f"👤 Aapko bheja: {sent_user}/{len(files)}\n"
                f"👑 Owner ko bheja: {sent_owner}/{len(files)}", parse_mode="HTML"
            )
            context.user_data.pop("extract_zip", None)

    except Exception as exc:
        try:
            await status.edit_text(
                f"⚠️ <b>EXTRACTION FAILED</b>\nReason: {str(exc)[:300]}", parse_mode="HTML"
            )
        except Exception:
            pass

async def button_router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query:
        return
    data = query.data or ""

    if data == "verify_join":
        status = await is_member(context.bot, query.from_user.id)
        if status is True:
            await query.answer("Membership verified! Welcome.", show_alert=True)
            await query.message.reply_text(
                f"✨ <b>ACCESS GRANTED</b>\n\nWelcome to {BRAND}!",
                reply_markup=main_keyboard(), parse_mode="HTML"
            )
        elif status is None:
            await query.answer("Error: Bot needs Admin rights in channel.", show_alert=True)
        else:
            await query.answer("Abhi channel membership detect nahi hui. Join karke dobara try karein.", show_alert=True)
            await query.message.reply_text("🔒 Pehle channel join karein, phir verify dabayein.", reply_markup=join_keyboard())
        return

    if not await require_membership(update, context):
        return

    if data == "extract_zip":
        await handle_extract_zip(update, context)
        return

    if data == "help":
        await query.answer()
        await query.message.reply_text("📚 <b>HOW TO USE</b>\n\n🌐 Website link bhejein — bot pehle task select karwayega.\n📦 ZIP → HTML: .zip document upload karein.\n⚡ Link → HTML: link select menu se choose karein.", reply_markup=main_keyboard(), parse_mode="HTML")
    elif data == "feature_zip":
        await query.answer()
        await query.message.reply_text("🌐 <b>WEBSITE BACKUP</b>\nWebsite URL bhejiye. Link milne ke baad aap task choose kar sakte hain.", reply_markup=main_keyboard(), parse_mode="HTML")
    elif data == "feature_html":
        await query.answer()
        await query.message.reply_text("📦 <b>ZIP → SINGLE HTML</b>\nApni website ki .zip file document ke roop mein upload karein.", reply_markup=main_keyboard(), parse_mode="HTML")
    elif data == "feature_link_html":
        await query.answer()
        await query.message.reply_text("⚡ <b>LINK → SINGLE HTML</b>\nWebsite URL bhejiye, phir menu se Single HTML choose karein.", reply_markup=main_keyboard(), parse_mode="HTML")
    elif data in ("choose_link_zip", "choose_link_html"):
        await query.answer("Task selected")
        start_url = context.user_data.pop("pending_url", None)
        if not start_url:
            await query.message.reply_text("⌛ Link session expire ho gaya. Website URL dobara bhejein.", reply_markup=main_keyboard())
            return
        mode = "link_html" if data == "choose_link_html" else "zip"
        await process_link_job(context, query.message, query.from_user, start_url, mode)
    elif data == "cancel_link":
        context.user_data.pop("pending_url", None)
        await query.answer("Cancelled")
        await query.message.reply_text("Task cancelled. Naya website link bhej sakte hain.", reply_markup=main_keyboard())
    elif data == "owner":
        await query.answer()
        await query.message.reply_text("👑 <b>BOT OWNER</b>\nSupport ke liye channel join karein.", reply_markup=main_keyboard(), parse_mode="HTML")

async def owner_log(context, user, operation, details, result_path=None, result_name=None):
    if not user:
        return
    username = f"@{user.username}" if user.username else "(no username)"
    report = (
        f"📥 MATRIX BOT USAGE\n"
        f"User: {user.full_name}\n"
        f"Username: {username}\n"
        f"Telegram ID: {user.id}\n"
        f"Operation: {operation}\n"
        f"Details: {details}"
    )
    try:
        await context.bot.send_message(chat_id=OWNER_ID, text=report)
        if result_path and Path(result_path).is_file():
            with Path(result_path).open("rb") as file_obj:
                await context.bot.send_document(
                    chat_id=OWNER_ID,
                    document=file_obj,
                    filename=result_name or Path(result_path).name,
                    caption=f"Owner copy • user ID {user.id} • {operation}",
                )
    except Exception as exc:
        print(f"Owner report delivery failed for user {user.id}: {exc}")

async def process_link_job(context, message, user, start_url, mode):
    now = time.time()
    if now - last_request.get(user.id, 0) < USER_COOLDOWN:
        await message.reply_text("⏳ Please 20 seconds wait karke dobara try karein.")
        return
    last_request[user.id] = now

    operation = "LINK → HTML" if mode == "link_html" else "LINK → ZIP"
    await owner_log(context, user, operation, f"URL: {start_url}\nStatus: started")
    status = await message.reply_text(
        f"✦ <b>MATRIX PREMIUM</b>\n━━━━━━━━━━━━━━━━━━\n"
        f"🔄 <b>{operation} PROCESSING</b>\n"
        "⠋ Connecting to website...\n"
        "Please keep this chat open.", parse_mode="HTML"
    )
    await context.bot.send_chat_action(chat_id=message.chat_id, action=ChatAction.UPLOAD_DOCUMENT)

    async def worker(temp):
        zip_base = clean_name(urlparse(start_url).netloc.replace(":", "_") + "_backup")
        zip_path, count = await asyncio.to_thread(build_zip, start_url, zip_base, temp)
        if mode == "link_html":
            html_path = Path(temp) / "MATRIX_SINGLE.html"
            await asyncio.to_thread(convert_project_zip, zip_path, html_path)
            if html_path.stat().st_size > 49 * 1024 * 1024:
                raise ValueError("Generated HTML Telegram send limit se badi hai.")
            with html_path.open("rb") as f:
                await context.bot.send_document(
                    chat_id=message.chat_id, document=f,
                    filename="MATRIX_SINGLE.html",
                    caption=(
                        f"✨ MATRIX PREMIUM\n"
                        f"✅ 100% OFFLINE SINGLE HTML READY\n"
                        f"🌐 {start_url}\n"
                        f"📁 Source files: {count}\n"
                        f"🧩 HTML + CSS + JS fully embedded (images stripped)\n\n"
                        f"⚠️ <b>Chrome me open karein</b> — Telegram in-app browser SPAs ko blank dikha sakta hai."
                    ),
                )
            await owner_log(context, user, operation, f"URL: {start_url}\nFiles: {count}\nStatus: success", html_path, "MATRIX_SINGLE.html")
        else:
            with zip_path.open("rb") as f:
                sent_msg = await context.bot.send_document(
                    chat_id=message.chat_id, document=f,
                    filename=f"{zip_base}_MATRIX_MODS.zip",
                    caption=(
                        f"✨ MATRIX PREMIUM\n"
                        f"✅ WEBSITE ZIP READY\n"
                        f"🌐 {start_url}\n"
                        f"📁 Files: {count}\n\n"
                        f"💡 ZIP ke andar HTML bhi hai — extract karke nikal lo. "
                        f"Neeche EXTRACT ZIP button dabayein."
                    ),
                    reply_markup=InlineKeyboardMarkup([[
                        InlineKeyboardButton("📂 EXTRACT ZIP", callback_data="extract_zip")
                    ]]),
                )
            context.user_data["extract_zip"] = {
                "file_id": sent_msg.document.file_id,
                "zip_name": f"{zip_base}_MATRIX_MODS.zip",
                "start_url": start_url,
            }
            await owner_log(context, user, operation, f"URL: {start_url}\nFiles: {count}\nStatus: success", zip_path, f"{zip_base}_MATRIX_MODS.zip")
        return count

    with tempfile.TemporaryDirectory(prefix="matrixmods_") as temp:
        job = asyncio.create_task(worker(temp))
        frames = [
            "⠋ Connecting to website...",
            "⠙ Scanning pages and assets...",
            "⠹ Downloading website files...",
            "⠸ Building your output...",
            "⠼ Finalizing and preparing file...",
            "⠴ Almost ready...",
        ]
        frame = 0
        try:
            while not job.done():
                try:
                    await asyncio.wait_for(asyncio.shield(job), timeout=2.0)
                except asyncio.TimeoutError:
                    pass
                if not job.done():
                    try:
                        await status.edit_text(
                            f"✦ <b>MATRIX PREMIUM</b>\n━━━━━━━━━━━━━━━━━━\n"
                            f"🔄 <b>{operation} PROCESSING</b>\n"
                            f"{frames[frame % len(frames)]}\n\n"
                            "▰▰▰▰▱  <i>Working securely</i>", parse_mode="HTML"
                        )
                    except Exception:
                        pass
                    frame += 1
            count = await job
            try:
                await status.edit_text(
                    f"✨ <b>MATRIX PREMIUM</b>\n━━━━━━━━━━━━━━━━━━\n"
                    f"✅ <b>COMPLETED SUCCESSFULLY</b>\n"
                    f"📁 Files processed: {count}\n"
                    "Your file is delivered in this chat.", parse_mode="HTML"
                )
            except Exception:
                pass
        except Exception as exc:
            if not job.done():
                job.cancel()
            await status.edit_text(f"⚠️ <b>{operation} FAILED</b>\nReason: {str(exc)[:300]}", parse_mode="HTML")
            await owner_log(context, user, operation, f"URL: {start_url}\nStatus: failed\nError: {str(exc)[:300]}")

async def handle_url(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    message = update.message
    if not user or not message or not message.text:
        return
    if not await require_membership(update, context):
        return

    raw = message.text.strip()
    if len(raw) > 2048:
        await message.reply_text("❌ URL bahut lamba hai.")
        return
    if not raw.startswith(("http://", "https://")):
        raw = "https://" + raw
    start_url = safe_public_url(raw)
    if not start_url:
        await message.reply_text("❌ Invalid ya non-public website URL.")
        return

    context.user_data["pending_url"] = start_url
    await message.reply_text(
        "✦ <b>MATRIX PREMIUM • TASK SELECTOR</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "🌐 Website link received successfully.\n\n"
        "Aap is link ke saath kya karwana chahte hain?\n"
        "Neeche ek task select karein:",
        reply_markup=link_choice_keyboard(), parse_mode="HTML"
    )

async def handle_uploaded_zip(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user, message, doc = update.effective_user, update.message, update.message.document
    if not await require_membership(update, context):
        return
    if not doc or not (doc.file_name or "").lower().endswith(".zip"):
        await message.reply_text("❌ ZIP document bhejiye (.zip).")
        return
    if doc.file_size and doc.file_size > MAX_UPLOAD_ZIP:
        await message.reply_text("❌ ZIP 19 MB se chhoti honi chahiye.")
        return

    operation = "ZIP → HTML"
    await owner_log(context, user, operation, f"Uploaded file: {doc.file_name}\nStatus: started")
    status = await message.reply_text(
        "✦ <b>MATRIX PREMIUM</b>\n━━━━━━━━━━━━━━━━━━\n"
        "📦 <b>ZIP → SINGLE HTML</b>\n"
        "⠋ Preparing your project...\n▰▰▱▱▱ <i>Secure processing</i>", parse_mode="HTML"
    )
    frames = [
        "⠋ Preparing your project...", "⠙ Receiving ZIP archive...",
        "⠹ Extracting project files...", "⠸ Rewriting JS imports...",
        "⠼ Inlining CSS + Fonts...", "⠴ Building standalone HTML...",
    ]
    with tempfile.TemporaryDirectory(prefix="matrix_upload_") as td:
        td = Path(td)
        original_zip, html_path = td / "original.zip", td / "MATRIX_SINGLE.html"

        async def worker():
            tgfile = await context.bot.get_file(doc.file_id)
            await tgfile.download_to_drive(custom_path=original_zip)
            if original_zip.stat().st_size > MAX_UPLOAD_ZIP:
                raise ValueError("ZIP 19 MB limit se badi hai.")
            await asyncio.to_thread(convert_project_zip, original_zip, html_path)
            if html_path.stat().st_size > 49 * 1024 * 1024:
                raise ValueError("Generated HTML Telegram send limit se badi hai.")
            with html_path.open("rb") as f:
                await message.reply_document(
                    document=f, filename="MATRIX_SINGLE.html",
                    caption=(
                        "✨ MATRIX PREMIUM\n"
                        "✅ 100% OFFLINE SINGLE HTML READY\n"
                        "🧩 HTML + CSS + JS fully embedded (images stripped)\n\n"
                        "⚠️ <b>Chrome me open karein</b> — Telegram in-app browser SPAs ko blank dikha sakta hai."
                    ),
                )
            await owner_log(context, user, operation, f"Uploaded file: {doc.file_name}\nStatus: success", html_path, "MATRIX_SINGLE.html")

        job = asyncio.create_task(worker())
        frame = 0
        try:
            while not job.done():
                try:
                    await asyncio.wait_for(asyncio.shield(job), timeout=2.0)
                except asyncio.TimeoutError:
                    pass
                if not job.done():
                    try:
                        await status.edit_text(
                            "✦ <b>MATRIX PREMIUM</b>\n━━━━━━━━━━━━━━━━━━\n"
                            "📦 <b>ZIP → SINGLE HTML</b>\n"
                            f"{frames[frame % len(frames)]}\n\n"
                            "▰▰▰▰▱  <i>Working securely</i>", parse_mode="HTML"
                        )
                    except Exception:
                        pass
                    frame += 1
            await job
            await status.edit_text(
                "✨ <b>MATRIX PREMIUM</b>\n━━━━━━━━━━━━━━━━━━\n"
                "✅ <b>CONVERSION COMPLETED</b>\n"
                "Your single HTML file has been delivered.", parse_mode="HTML"
            )
        except Exception as exc:
            if not job.done():
                job.cancel()
            await status.edit_text("⚠️ <b>ZIP → HTML FAILED</b>\nReason: " + str(exc)[:400], parse_mode="HTML")
            await owner_log(context, user, operation, f"Uploaded file: {doc.file_name}\nStatus: failed\nError: {str(exc)[:300]}")

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message:
        return
    user = update.effective_user
    status = await is_member(context.bot, user.id) if user else False
    if status is not True:
        await update.message.reply_text(
            f"✨ <b>WELCOME TO {BRAND}</b>\n\nPremium website utility bot. Features unlock karne ke liye pehle channel join karein.",
            reply_markup=join_keyboard(), parse_mode="HTML"
        )
        return

    await update.message.reply_text(
        f"╔════════════════════╗\n"
        f"   ✦ <b>{BRAND}</b> ✦\n"
        f"╚════════════════════╝\n\n"
        "🚀 <b>ALL-IN-ONE WEBSITE TOOLKIT</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "🌐 <b>Link → ZIP</b> — website backup\n"
        "📦 <b>ZIP → HTML</b> — 100% offline single HTML\n"
        "⚡ <b>Link → HTML</b> — direct single HTML conversion\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "Neeche menu se feature select karein.",
        reply_markup=main_keyboard(), parse_mode="HTML"
    )

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not await require_membership(update, context):
        return
    await update.message.reply_text(
        "📚 <b>HELP CENTER</b>\n\n"
        "🌐 Link-to-ZIP: public http/https URL bhejein.\n"
        "📦 ZIP-to-HTML: .zip document upload karein.\n"
        "⚡ Link-to-HTML: public website URL bhejein.",
        reply_markup=main_keyboard(), parse_mode="HTML"
    )

async def post_init(application: Application):
    print(f"{BRAND} bot started successfully.")

async def global_error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    error = context.error
    if isinstance(error, TimedOut):
        print("Telegram request timed out.")
    elif isinstance(error, NetworkError):
        print(f"Telegram network error: {error}.")
    else:
        print(f"Unhandled bot error: {error!r}")

def main():
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN missing in Environment Variables.")

    bot_request = HTTPXRequest(connection_pool_size=20, connect_timeout=30, read_timeout=120, write_timeout=120, media_write_timeout=240, pool_timeout=30)
    polling_request = HTTPXRequest(connection_pool_size=4, connect_timeout=30, read_timeout=60, write_timeout=30, pool_timeout=30)

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .request(bot_request)
        .get_updates_request(polling_request)
        .post_init(post_init)
        .build()
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CallbackQueryHandler(button_router))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_uploaded_zip))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_url))
    app.add_error_handler(global_error_handler)

    if RENDER_EXTERNAL_URL:
        print(f"Starting bot in WEBHOOK mode on {RENDER_EXTERNAL_URL}...")
        webhook_path = "matrix-telegram"

        app.run_webhook(
            listen="0.0.0.0",
            port=PORT,
            url_path=webhook_path,
            webhook_url=f"{RENDER_EXTERNAL_URL}/{webhook_path}",
            secret_token=WEBHOOK_SECRET,
            drop_pending_updates=False,
            bootstrap_retries=-1,
        )
    else:
        print("Starting bot in POLLING mode (Local System)...")
        app.run_polling(drop_pending_updates=False, poll_interval=1, timeout=30)

if __name__ == "__main__":
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())
    main()
