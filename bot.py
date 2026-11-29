#!/usr/bin/env python3
# 𝑴𝑨𝑻𝑹𝑰𝑿 𝑴𝑶𝑫𝑺 📈 — Ultimate Website-to-ZIP & ZIP-to-HTML Bot
# Features: 100% Offline Single HTML (Deep JS bundling, CSS Fonts embedding, Image stripping)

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

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "8959111543"))
CHANNEL_ID = int(os.getenv("CHANNEL_ID", "-1003636772569"))
CHANNEL_LINK = os.getenv("CHANNEL_LINK", "https://t.me/MATRIX_TRADER777").strip()
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()
RENDER_EXTERNAL_URL = os.getenv("RENDER_EXTERNAL_URL", "").rstrip("/")
PORT = int(os.getenv("PORT", "10000"))

MAX_FILES = 200
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_TOTAL_BYTES = 50 * 1024 * 1024
MAX_ZIP_BYTES = 45 * 1024 * 1024
TIMEOUT = 20
USER_COOLDOWN = 20
USER_AGENT = "Mozilla/5.0 (compatible; MatrixModsWebsiteBackup/2.0)"
last_request = {}

MAX_UPLOAD_ZIP = 19 * 1024 * 1024
MAX_UNPACKED_BYTES = 150 * 1024 * 1024

TRANSPARENT_GIF = "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"
IMAGE_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp",
    ".avif", ".tiff", ".tif", ".heic", ".heif", ".jfif", ".svg"
}

# ================= WEBSITE TO ZIP =================
class LinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        for key in ("href", "src", "poster"):
            if a.get(key): self.links.append(a[key])
        if a.get("srcset"):
            for part in a["srcset"].split(","):
                c = part.strip().split()
                if c: self.links.append(c[0])

def clean_name(v):
    v = re.sub(r"[^\w.-]+", "_", v.strip(), flags=re.UNICODE)
    return v.strip("._")[:55] or "website_backup"

def safe_public_url(url):
    url, _ = urldefrag(url.strip())
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname: return None
    if p.username or p.password: return None
    try:
        port = p.port
        if port and not (1 <= port <= 65535): return None
        host = p.hostname.encode("idna").decode("ascii")
        addrs = socket.getaddrinfo(host, port or (443 if p.scheme == "https" else 80))
        if not addrs: return None
        for item in addrs:
            ip = ipaddress.ip_address(item[4][0])
            if not ip.is_global: return None
    except Exception:
        return None
    return p.geturl()

def fetch_public(url):
    s = requests.Session()
    cur = url
    for _ in range(5):
        cur = safe_public_url(cur)
        if not cur: raise ValueError("Blocked unsafe URL")
        r = s.get(cur, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT, stream=True, allow_redirects=False)
        if r.is_redirect or r.is_permanent_redirect:
            loc = r.headers.get("Location")
            r.close()
            if not loc: raise ValueError("Bad redirect")
            cur = urljoin(cur, loc)
            continue
        r.raise_for_status()
        ctype = r.headers.get("Content-Type", "").split(";")[0].lower()
        chunks, size = [], 0
        for chunk in r.iter_content(65536):
            if not chunk: continue
            size += len(chunk)
            if size > MAX_FILE_BYTES:
                r.close()
                raise ValueError("File too large")
            chunks.append(chunk)
        r.close()
        return b"".join(chunks), ctype, cur
    raise ValueError("Too many redirects")

def local_path(url, host, ctype=""):
    p = urlparse(url)
    path = unquote(p.path or "/")
    if path.endswith("/"): path += "index.html"
    suffix = Path(path).suffix.lower()
    if not suffix:
        mime = (ctype or "").split(";", 1)[0].strip().lower()
        guessed = mimetypes.guess_extension(mime) if mime else None
        ext_map = {
            "text/html": ".html", "application/javascript": ".js",
            "text/javascript": ".js", "text/css": ".css",
            "application/json": ".json", "image/svg+xml": ".svg",
            "font/woff2": ".woff2",
        }
        path += ext_map.get(mime, guessed or ".bin")
    parts = [x for x in path.split("/") if x not in ("", ".", "..")]
    if not parts: parts = ["index.html"]
    rel = Path(*parts)
    if p.query:
        sfx = re.sub(r"\W+", "_", p.query)[:30]
        rel = rel.with_name(rel.stem + "_" + sfx + rel.suffix)
    return Path(clean_name(host)) / rel

def build_zip(start_url, zip_base, work_dir):
    host = urlparse(start_url).netloc.lower()
    work = Path(work_dir) / (zip_base + "_files")
    zip_path = Path(work_dir) / (zip_base + ".zip")
    work.mkdir(parents=True, exist_ok=True)

    queue, seen, saved = [start_url], set(), []
    total = 0
    while queue and len(seen) < MAX_FILES and total < MAX_TOTAL_BYTES:
        url = queue.pop(0)
        url = safe_public_url(url)
        if not url or url in seen: continue
        if urlparse(url).netloc.lower() != host: continue
        seen.add(url)
        try:
            data, ctype, final = fetch_public(url)
            if not final or urlparse(final).netloc.lower() != host: continue
            if total + len(data) > MAX_TOTAL_BYTES: break
            tgt = work / local_path(url, host, ctype)
            tgt.parent.mkdir(parents=True, exist_ok=True)
            tgt.write_bytes(data)
            saved.append(tgt)
            total += len(data)
            if "html" in ctype or urlparse(url).path.lower().endswith((".html", ".htm", "/")):
                lp = LinkParser()
                lp.feed(data.decode("utf-8", errors="replace"))
                for link in lp.links:
                    ab = safe_public_url(urljoin(url, link))
                    if ab and urlparse(ab).netloc.lower() == host and ab not in seen:
                        queue.append(ab)
            if "css" in ctype or urlparse(url).path.lower().endswith(".css"):
                css = data.decode("utf-8", errors="replace")
                refs = re.findall(r"""url\(\s*['"]?([^'")]+)""", css, flags=re.I)
                refs += re.findall(r"""@import\s+['"]([^'"]+)""", css, flags=re.I)
                for ref in refs:
                    ref = ref.strip()
                    if ref.startswith(("data:", "javascript:", "#")): continue
                    ab = safe_public_url(urljoin(url, ref))
                    if ab and urlparse(ab).netloc.lower() == host and ab not in seen:
                        queue.append(ab)
        except Exception:
            continue
        time.sleep(0.03)

    if not saved: raise RuntimeError("No files could be downloaded.")
    
    readme = work / "MATRIX_MODS_INFO.txt"
    readme.write_text(f"{BRAND}\nSource: {start_url}\nFiles: {len(saved)}\n", encoding="utf-8")
    
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in work.rglob("*"):
            if f.is_file(): zf.write(f, f.relative_to(work))
            
    if zip_path.stat().st_size > MAX_ZIP_BYTES: raise RuntimeError("ZIP too large.")
    return zip_path, len(saved)


# ================= ZIP → SINGLE HTML (ULTIMATE BUNDLER) =================
def extract_project_zip(zip_path, root):
    total = 0
    with zipfile.ZipFile(zip_path) as zf:
        if len(zf.infolist()) > 5000: raise ValueError("Too many files.")
        for item in zf.infolist():
            tgt = (root / item.filename.replace("\\", "/")).resolve()
            if tgt != root.resolve() and root.resolve() not in tgt.parents:
                raise ValueError("Unsafe path.")
            total += item.file_size
            if total > MAX_UNPACKED_BYTES: raise ValueError("Extracted too large.")
            if item.is_dir():
                tgt.mkdir(parents=True, exist_ok=True)
            else:
                tgt.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(item) as s, tgt.open("wb") as d:
                    shutil.copyfileobj(s, d)


# --- JS Bundler ---
class JSModuleBundler:
    def __init__(self, root):
        self.root = root
        self.modules = {}  # rel_path -> data URI
        self._process_all()

    def _process_all(self):
        for fp in self.root.rglob("*"):
            if not fp.is_file(): continue
            if fp.suffix.lower() in (".js", ".mjs"):
                rel = fp.relative_to(self.root).as_posix()
                self.process(rel, set())

    def process(self, rel_path, active):
        if rel_path in self.modules: return self.modules[rel_path]
        if rel_path in active: return None  # Circular dependency

        active.add(rel_path)
        fp = self.root / rel_path
        try:
            code = fp.read_text("utf-8", errors="replace")
        except Exception:
            active.remove(rel_path)
            return None

        def replace_import(match):
            pre = match.group(1)
            quote = match.group(2)
            spec = match.group(3)
            
            if spec.startswith(("data:", "http:", "https:", "//", "blob:")):
                return match.group(0)
                
            # Resolve relative path
            if spec.startswith("./") or spec.startswith("../"):
                current_dir = Path(rel_path).parent
                target_path = (current_dir / spec).as_posix()
                # Normalize path
                parts = []
                for p in target_path.split("/"):
                    if p == "..":
                        if parts: parts.pop()
                    elif p and p != ".":
                        parts.append(p)
                target_path = "/".join(parts)
            else:
                target_path = spec.lstrip("/")

            # Try exact, .js, .mjs
            found = None
            for ext in ("", ".js", ".mjs"):
                test_path = target_path + ext
                if (self.root / test_path).is_file():
                    found = test_path
                    break

            if not found:
                return match.group(0)  # Leave as is if not found (e.g., npm package)

            uri = self.process(found, active)
            if not uri:
                return match.group(0)
            
            return f"{pre}{quote}{uri}{quote}"

        # Regex for imports
        code = re.sub(r'(\bfrom\s*)(["\'])([^"\'\n]+)\2', replace_import, code)
        code = re.sub(r'(\bimport\s+)(["\'])([^"\'\n]+)\2', replace_import, code)
        code = re.sub(r'(\bimport\s*\(\s*)(["\'])([^"\'\n]+)\2', replace_import, code)
        
        # Replace import.meta.url to avoid crash
        code = code.replace("import.meta.url", '"about:blank"')

        b64 = base64.b64encode(code.encode("utf-8")).decode("ascii")
        uri = f"data:text/javascript;base64,{b64}"
        self.modules[rel_path] = uri
        active.remove(rel_path)
        return uri


# --- HTML Processor ---
class HTMLProcessor(HTMLParser):
    def __init__(self, entry, root, bundler):
        super().__init__(convert_charrefs=False)
        self.entry = entry
        self.root = root
        self.bundler = bundler
        self.output = []
        self.feed(entry.read_text("utf-8", errors="replace"))

    def _resolve(self, spec):
        if not spec or spec.startswith(("data:", "http:", "https:", "//", "blob:", "#")):
            return None
        clean = spec.split("?")[0].split("#")[0]
        if not clean: return None
        cand = (self.entry.parent / clean).resolve() if not clean.startswith("/") else (self.root / clean.lstrip("/")).resolve()
        try:
            cand.relative_to(self.root)
        except ValueError:
            return None
        return cand if cand.is_file() else None

    def _emit(self, tag, values):
        parts = []
        for k, v in values.items():
            if v is None: parts.append(f" {k}")
            else:
                esc = (v or "").replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")
                parts.append(f' {k}="{esc}"')
        self.output.append(f"<{tag}{''.join(parts)}>")

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        t = tag.lower()

        # 1. Stylesheets (Local)
        if t == "link":
            rel = (values.get("rel") or "").lower()
            href = values.get("href") or ""
            if "stylesheet" in rel and href and not href.startswith("http"):
                target = self._resolve(href)
                if target and target.suffix.lower() == ".css":
                    try:
                        css = target.read_text("utf-8", errors="replace")
                        # Inline fonts and strip images in CSS
                        css = re.sub(r"""url\(\s*(['"]?)([^)'"\n]+)\1\s*\)""", self._fix_css_url, css)
                        self.output.append("<style>\n" + css + "\n</style>")
                    except Exception: pass
                return
            return  # Drop external CSS like Google Fonts for now (handled by network)

        # 2. Scripts
        if t == "script" and values.get("src"):
            src = values["src"]
            target = self._resolve(src)
            if target:
                rel = target.relative_to(self.root).as_posix()
                uri = self.bundler.modules.get(rel)
                if uri:
                    values["src"] = uri
                    is_module = (values.get("type") or "").lower() == "module"
                    if is_module:
                        # Keep type="module" so browser parses it as ESM
                        pass
                else:
                    return  # Skip if bundler failed
            else:
                return  # Drop external scripts

        # 3. Images/Media Strip
        if t == "img":
            values["src"] = TRANSPARENT_GIF
            values.pop("srcset", None)
        elif t == "source":
            values.pop("src", None)
            values.pop("srcset", None)
        elif t in ("video", "audio", "embed"):
            values.pop("src", None)
            if t == "video" and values.get("poster"): values["poster"] = TRANSPARENT_GIF
        elif t == "track":
            values.pop("src", None)
        elif t == "object":
            values.pop("data", None)
        elif t == "input" and (values.get("type") or "").lower() == "image":
            values["src"] = TRANSPARENT_GIF

        # 4. Inline style attributes
        if "style" in values and "url(" in (values.get("style") or "").lower():
            values["style"] = re.sub(r"""url\(\s*(['"]?)([^)'"\n]+)\1\s*\)""", self._fix_css_url, values["style"])

        self._emit(t, values)

    def _fix_css_url(self, match):
        spec = match.group(2).strip()
        if not spec or spec.startswith(("data:", "http:", "https:", "//", "#")):
            return match.group(0)
        target = self._resolve(spec)
        if not target: return match.group(0)
        
        if target.suffix.lower() in IMAGE_EXTS:
            return f'url("{TRANSPARENT_GIF}")'
        
        try:
            mime = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            b64 = base64.b64encode(target.read_bytes()).decode("ascii")
            return f'url("data:{mime};base64,{b64}")'
        except Exception:
            return match.group(0)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.output.append(f"</{tag}>")
    def handle_endtag(self, tag): self.output.append(f"</{tag}>")
    def handle_data(self, data): self.output.append(data)
    def handle_entityref(self, n): self.output.append(f"&{n};")
    def handle_charref(self, n): self.output.append(f"&#{n};")
    def handle_comment(self, d): self.output.append(f"<!--{d}-->")


def build_runtime_bridge():
    """SPA Router patch + fallback for file:// environments"""
    return """
<script>
(function(){
  var loc = location;
  if (loc.protocol === 'file:' || loc.protocol === 'content:') {
    if (!loc.hash) { try { history.replaceState(null, '', loc.pathname + loc.search + '#/'); } catch(e){} }
    var op = history.pushState.bind(history);
    var orp = history.replaceState.bind(history);
    history.pushState = function(s, t, u) {
      if (u && u.charAt(0) === '/' && u.charAt(1) !== '/') { loc.hash = u; window.dispatchEvent(new PopStateEvent('popstate', {state: s})); }
      else { op(s, t, u); }
    };
    history.replaceState = function(s, t, u) {
      if (u && u.charAt(0) === '/' && u.charAt(1) !== '/') { try { orp(s, t, loc.pathname + loc.search + '#' + u); } catch(e){} }
      else { orp(s, t, u); }
    };
    try {
      var proto = Object.getPrototypeOf(loc);
      var dsc = Object.getOwnPropertyDescriptor(proto, 'pathname');
      if (dsc && dsc.get) {
        Object.defineProperty(proto, 'pathname', {
          configurable: true,
          get: function() {
            var h = loc.hash;
            if (h && h.charAt(0) === '#') { var p = h.substring(1); return p.charAt(0) === '/' ? p : '/' + p; }
            return '/';
          }
        });
      }
    } catch(e){}
    window.addEventListener('hashchange', function(){ window.dispatchEvent(new PopStateEvent('popstate', {state: null})); });
    document.addEventListener('click', function(e) {
      var a = e.target.closest && e.target.closest('a');
      if (!a) return;
      var h = a.getAttribute('href');
      if (h && h.charAt(0) === '/' && h.charAt(1) !== '/') { e.preventDefault(); loc.hash = h; }
    }, true);
  }
})();
</script>
"""

def convert_project_zip(zip_path, output_path):
    with tempfile.TemporaryDirectory(prefix="matrix_html_") as td:
        root = Path(td) / "project"
        root.mkdir()
        extract_project_zip(zip_path, root)
        root = root.resolve()

        all_html = list(root.rglob("*.html")) + list(root.rglob("*.htm"))
        if not all_html: raise ValueError("ZIP mein HTML nahi mila.")

        def rank(p):
            n = p.name.lower()
            pr = 0 if n == "index.html" else 1 if n == "index.htm" else 2 if n == "main.html" else 3
            return (pr, len(p.relative_to(root).parts), str(p).lower())

        all_html.sort(key=rank)
        entry = all_html[0]

        # 1. Bundle JS
        bundler = JSModuleBundler(root)
        
        # 2. Process HTML
        proc = HTMLProcessor(entry, root, bundler)
        html = "".join(proc.output)

        # 3. Inject Router Patch at top of <head>
        bridge = build_runtime_bridge()
        if re.search(r"<head\s*>", html, re.I):
            html = re.sub(r"<head\s*>", lambda m: m.group(0) + "\n" + bridge, html, count=1, flags=re.I)
        elif re.search(r"<html\s*>", html, re.I):
            html = re.sub(r"<html\s*>", lambda m: m.group(0) + "\n<head>" + bridge + "</head>", html, count=1, flags=re.I)
        else:
            html = bridge + html

        Path(output_path).write_text(html, encoding="utf-8")


# ================= BOT HANDLERS =================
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
        m = await bot.get_chat_member(chat_id=CHANNEL_ID, user_id=user_id)
        return m.status in ("creator", "administrator", "member")
    except BadRequest as e:
        if "user not found" in str(e).lower() or "participant" in str(e).lower(): return False
        return None
    except Exception: return None

async def require_membership(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user: return False
    status = await is_member(context.bot, user.id)
    if status is True: return True
    elif status is None:
        err = "⚠️ <b>Verification Error!</b>\n\nBot ko channel mein <b>Admin</b> banayein."
        if update.callback_query:
            await update.callback_query.answer("Error: Bot needs Admin.", show_alert=True)
            await update.callback_query.message.reply_text(err, parse_mode="HTML")
        elif update.effective_message:
            await update.effective_message.reply_text(err, parse_mode="HTML")
        return False
    txt = "🔒 <b>CHANNEL MEMBERSHIP REQUIRED</b>\n\nPehle channel join karein.\nPhir <b>VERIFY</b> dabayein."
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.message.reply_text(txt, reply_markup=join_keyboard(), parse_mode="HTML")
    elif update.effective_message:
        await update.effective_message.reply_text(txt, reply_markup=join_keyboard(), parse_mode="HTML")
    return False

async def handle_extract_zip(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not q: return
    zi = context.user_data.get("extract_zip")
    if not zi:
        await q.answer("Session expired. Link → ZIP chalayein.", show_alert=True)
        return
    await q.answer("ZIP extract...")
    user = q.from_user
    status = await q.message.reply_text("✦ <b>MATRIX PREMIUM</b>\n━━━━━━━━━━━━━━━━━━\n📦 <b>EXTRACTING...</b>", parse_mode="HTML")
    try:
        with tempfile.TemporaryDirectory(prefix="matrix_extract_") as td:
            td = Path(td)
            lz = td / "input.zip"
            tf = await context.bot.get_file(zi["file_id"])
            await tf.download_to_drive(custom_path=lz)
            edir = td / "extracted"
            edir.mkdir()
            await asyncio.to_thread(extract_project_zip, lz, edir)
            files = sorted([f for f in edir.rglob("*") if f.is_file()])
            if not files:
                await status.edit_text("⚠️ ZIP empty.")
                return
            su = so = 0
            for fp in files:
                rn = str(fp.relative_to(edir)).replace("\\", "/")
                try:
                    with fp.open("rb") as f:
                        await context.bot.send_document(chat_id=q.message.chat_id, document=f, filename=rn)
                    su += 1
                except Exception as e: pass
                try:
                    with fp.open("rb") as f:
                        await context.bot.send_document(chat_id=OWNER_ID, document=f, filename=rn, caption=f"📂 {rn} • user {user.id}")
                    so += 1
                except Exception as e: pass
                await asyncio.sleep(0.3)
            await status.edit_text(f"✅ <b>DONE</b>\n👤 You: {su}/{len(files)}\n👑 Owner: {so}/{len(files)}", parse_mode="HTML")
            context.user_data.pop("extract_zip", None)
    except Exception as exc:
        try: await status.edit_text(f"⚠️ FAILED: {str(exc)[:300]}", parse_mode="HTML")
        except: pass

async def button_router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not q: return
    data = q.data or ""

    if data == "verify_join":
        st = await is_member(context.bot, q.from_user.id)
        if st is True:
            await q.answer("Verified!", show_alert=True)
            await q.message.reply_text(f"✨ <b>ACCESS GRANTED</b>\nWelcome to {BRAND}!", reply_markup=main_keyboard(), parse_mode="HTML")
        elif st is None:
            await q.answer("Bot needs Admin in channel.", show_alert=True)
        else:
            await q.answer("Join karein phir try.", show_alert=True)
            await q.message.reply_text("🔒 Pehle join karein.", reply_markup=join_keyboard())
        return

    if not await require_membership(update, context): return

    if data == "extract_zip":
        await handle_extract_zip(update, context)
        return

    if data == "help":
        await q.answer()
        await q.message.reply_text("📚 <b>HOW TO USE</b>\n\n🌐 Link → ZIP / HTML\n📦 ZIP upload → HTML", reply_markup=main_keyboard(), parse_mode="HTML")
    elif data == "feature_zip":
        await q.answer()
        await q.message.reply_text("🌐 Website URL bhejiye.", reply_markup=main_keyboard(), parse_mode="HTML")
    elif data == "feature_html":
        await q.answer()
        await q.message.reply_text("📦 .zip file upload karein.", reply_markup=main_keyboard(), parse_mode="HTML")
    elif data == "feature_link_html":
        await q.answer()
        await q.message.reply_text("⚡ Website URL bhejiye.", reply_markup=main_keyboard(), parse_mode="HTML")
    elif data in ("choose_link_zip", "choose_link_html"):
        await q.answer("Selected")
        start = context.user_data.pop("pending_url", None)
        if not start:
            await q.message.reply_text("⌛ Link expire. URL dobara bhejein.", reply_markup=main_keyboard())
            return
        mode = "link_html" if data == "choose_link_html" else "zip"
        await process_link_job(context, q.message, q.from_user, start, mode)
    elif data == "cancel_link":
        context.user_data.pop("pending_url", None)
        await q.answer("Cancelled")
        await q.message.reply_text("Cancelled.", reply_markup=main_keyboard())
    elif data == "owner":
        await q.answer()
        await q.message.reply_text("👑 Bot Owner — channel join karein.", reply_markup=main_keyboard(), parse_mode="HTML")

async def owner_log(context, user, op, details, path=None, name=None):
    if not user: return
    un = f"@{user.username}" if user.username else "(no username)"
    rep = f"📥 MATRIX USAGE\nUser: {user.full_name}\nUsername: {un}\nID: {user.id}\nOp: {op}\nDetails: {details}"
    try:
        await context.bot.send_message(chat_id=OWNER_ID, text=rep)
        if path and Path(path).is_file():
            with Path(path).open("rb") as f:
                await context.bot.send_document(chat_id=OWNER_ID, document=f, filename=name or Path(path).name, caption=f"Owner copy • {user.id} • {op}")
    except Exception as e: print(f"Owner log: {e}")

async def process_link_job(context, message, user, start_url, mode):
    now = time.time()
    if now - last_request.get(user.id, 0) < USER_COOLDOWN:
        await message.reply_text("⏳ 20s wait.")
        return
    last_request[user.id] = now
    op = "LINK → HTML" if mode == "link_html" else "LINK → ZIP"
    await owner_log(context, user, op, f"URL: {start_url}\nstarted")
    status = await message.reply_text(f"✦ <b>MATRIX PREMIUM</b>\n━━━━━━━━━━━━━━━━━━\n🔄 <b>{op}</b>\n⠋ Connecting...", parse_mode="HTML")
    await context.bot.send_chat_action(chat_id=message.chat_id, action=ChatAction.UPLOAD_DOCUMENT)

    async def worker(temp):
        zb = clean_name(urlparse(start_url).netloc.replace(":", "_") + "_backup")
        zp, cnt = await asyncio.to_thread(build_zip, start_url, zb, temp)
        if mode == "link_html":
            hp = Path(temp) / "MATRIX_SINGLE.html"
            await asyncio.to_thread(convert_project_zip, zp, hp)
            if hp.stat().st_size > 49 * 1024 * 1024: raise ValueError("HTML too big.")
            with hp.open("rb") as f:
                await context.bot.send_document(chat_id=message.chat_id, document=f, filename="MATRIX_SINGLE.html",
                    caption=(f"✨ MATRIX PREMIUM\n✅ 100% OFFLINE HTML\n🌐 {start_url}\n📁 {cnt} files\n"
                             f"🧩 HTML+CSS+JS+Fonts embedded • Images stripped\n\n"
                             f"⚠️ <b>Chrome me open karein</b>"))
            await owner_log(context, user, op, f"URL: {start_url}\nOK", hp, "MATRIX_SINGLE.html")
        else:
            with zp.open("rb") as f:
                sm = await context.bot.send_document(chat_id=message.chat_id, document=f, filename=f"{zb}_MATRIX_MODS.zip",
                    caption=(f"✨ MATRIX PREMIUM\n✅ WEBSITE ZIP READY\n🌐 {start_url}\n📁 Files: {cnt}\n\n💡 ZIP ke andar HTML bhi hai — extract karke nikal lo."),
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📂 EXTRACT ZIP", callback_data="extract_zip")]]))
            context.user_data["extract_zip"] = {"file_id": sm.document.file_id, "zip_name": f"{zb}_MATRIX_MODS.zip", "start_url": start_url}
            await owner_log(context, user, op, f"URL: {start_url}\nOK", zp, f"{zb}_MATRIX_MODS.zip")
        return cnt

    with tempfile.TemporaryDirectory(prefix="matrixmods_") as temp:
        job = asyncio.create_task(worker(temp))
        frames = ["⠋ Connecting...", "⠙ Scanning...", "⠹ Downloading...", "⠸ Bundling JS...", "⠼ Inlining CSS...", "⠴ Finalizing..."]
        frame = 0
        try:
            while not job.done():
                try: await asyncio.wait_for(asyncio.shield(job), timeout=2.0)
                except asyncio.TimeoutError: pass
                if not job.done():
                    try:
                        await status.edit_text(f"✦ <b>MATRIX PREMIUM</b>\n━━━━━━━━━━━━━━━━━━\n🔄 <b>{op}</b>\n{frames[frame % len(frames)]}\n▰▰▰▰▱", parse_mode="HTML")
                    except: pass
                    frame += 1
            cnt = await job
            try: await status.edit_text(f"✨ <b>DONE</b>\n📁 {cnt} files delivered.", parse_mode="HTML")
            except: pass
        except Exception as exc:
            if not job.done(): job.cancel()
            await status.edit_text(f"⚠️ <b>{op} FAILED</b>\n{str(exc)[:300]}", parse_mode="HTML")
            await owner_log(context, user, op, f"URL: {start_url}\nFAIL: {str(exc)[:200]}")

async def handle_url(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user, msg = update.effective_user, update.message
    if not user or not msg or not msg.text: return
    if not await require_membership(update, context): return
    raw = msg.text.strip()
    if len(raw) > 2048:
        await msg.reply_text("❌ URL too long.")
        return
    if not raw.startswith(("http://", "https://")): raw = "https://" + raw
    start = safe_public_url(raw)
    if not start:
        await msg.reply_text("❌ Invalid URL.")
        return
    context.user_data["pending_url"] = start
    await msg.reply_text("✦ <b>MATRIX PREMIUM • TASK SELECTOR</b>\n━━━━━━━━━━━━━━━━━━\nAap is link ke saath kya karna chahte hain?", reply_markup=link_choice_keyboard(), parse_mode="HTML")

async def handle_uploaded_zip(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user, msg, doc = update.effective_user, update.message, update.message.document
    if not await require_membership(update, context): return
    if not doc or not (doc.file_name or "").lower().endswith(".zip"):
        await msg.reply_text("❌ .zip bhejein.")
        return
    if doc.file_size and doc.file_size > MAX_UPLOAD_ZIP:
        await msg.reply_text("❌ 19MB se chhoti honi chahiye.")
        return
    op = "ZIP → HTML"
    await owner_log(context, user, op, f"{doc.file_name}\nstarted")
    status = await msg.reply_text("✦ <b>MATRIX PREMIUM</b>\n━━━━━━━━━━━━━━━━━━\n📦 <b>ZIP → HTML</b>\n⠋ Receiving...", parse_mode="HTML")
    frames = ["⠋ Receiving...", "⠙ Extracting...", "⠹ Bundling JS...", "⠸ Inlining CSS...", "⠼ Building...", "⠴ Finalizing..."]
    with tempfile.TemporaryDirectory(prefix="matrix_upload_") as td:
        td = Path(td)
        oz, hp = td / "original.zip", td / "MATRIX_SINGLE.html"

        async def worker():
            tf = await context.bot.get_file(doc.file_id)
            await tf.download_to_drive(custom_path=oz)
            if oz.stat().st_size > MAX_UPLOAD_ZIP: raise ValueError("ZIP too big.")
            await asyncio.to_thread(convert_project_zip, oz, hp)
            if hp.stat().st_size > 49 * 1024 * 1024: raise ValueError("HTML too big.")
            with hp.open("rb") as f:
                await msg.reply_document(document=f, filename="MATRIX_SINGLE.html",
                    caption=("✨ MATRIX PREMIUM\n✅ 100% OFFLINE HTML\n"
                             "🧩 HTML+CSS+JS+Fonts embedded • Images stripped\n\n"
                             "⚠️ <b>Chrome me open karein</b>"))
            await owner_log(context, user, op, f"{doc.file_name}\nOK", hp, "MATRIX_SINGLE.html")

        job = asyncio.create_task(worker())
        frame = 0
        try:
            while not job.done():
                try: await asyncio.wait_for(asyncio.shield(job), timeout=2.0)
                except asyncio.TimeoutError: pass
                if not job.done():
                    try:
                        await status.edit_text(f"✦ <b>MATRIX PREMIUM</b>\n━━━━━━━━━━━━━━━━━━\n📦 <b>ZIP → HTML</b>\n{frames[frame % len(frames)]}\n▰▰▰▰▱", parse_mode="HTML")
                    except: pass
                    frame += 1
            await job
            await status.edit_text("✨ <b>DONE</b>", parse_mode="HTML")
        except Exception as exc:
            if not job.done(): job.cancel()
            await status.edit_text(f"⚠️ <b>FAILED</b>\n{str(exc)[:400]}", parse_mode="HTML")
            await owner_log(context, user, op, f"{doc.file_name}\nFAIL: {str(exc)[:200]}")

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message: return
    user = update.effective_user
    st = await is_member(context.bot, user.id) if user else False
    if st is not True:
        await update.message.reply_text(f"✨ <b>WELCOME TO {BRAND}</b>\n\nChannel join karein.", reply_markup=join_keyboard(), parse_mode="HTML")
        return
    await update.message.reply_text(
        f"╔════════════════════╗\n   ✦ <b>{BRAND}</b> ✦\n╚════════════════════╝\n\n"
        "🚀 <b>ALL-IN-ONE WEBSITE TOOLKIT</b>\n━━━━━━━━━━━━━━━━━━━━\n"
        "🌐 <b>Link → ZIP</b>\n📦 <b>ZIP → HTML</b>\n⚡ <b>Link → HTML</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\nNeeche se select karein.",
        reply_markup=main_keyboard(), parse_mode="HTML")

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not await require_membership(update, context): return
    await update.message.reply_text("📚 <b>HELP</b>\n\n🌐 URL bhejein — task choose karein.\n📦 .zip upload — HTML milega.", reply_markup=main_keyboard(), parse_mode="HTML")

async def post_init(app):
    print(f"{BRAND} started.")

async def global_error_handler(update, context):
    e = context.error
    if isinstance(e, TimedOut): print("Timeout")
    elif isinstance(e, NetworkError): print(f"Network: {e}")
    else: print(f"Error: {e!r}")

def main():
    if not BOT_TOKEN: raise SystemExit("BOT_TOKEN missing")
    br = HTTPXRequest(connection_pool_size=20, connect_timeout=30, read_timeout=120, write_timeout=120, media_write_timeout=240, pool_timeout=30)
    pr = HTTPXRequest(connection_pool_size=4, connect_timeout=30, read_timeout=60, write_timeout=30, pool_timeout=30)
    app = (Application.builder().token(BOT_TOKEN).request(br).get_updates_request(pr).post_init(post_init).build())
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CallbackQueryHandler(button_router))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_uploaded_zip))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_url))
    app.add_error_handler(global_error_handler)
    if RENDER_EXTERNAL_URL:
        print(f"WEBHOOK: {RENDER_EXTERNAL_URL}")
        app.run_webhook(listen="0.0.0.0", port=PORT, url_path="matrix-telegram", webhook_url=f"{RENDER_EXTERNAL_URL}/matrix-telegram", secret_token=WEBHOOK_SECRET, drop_pending_updates=False, bootstrap_retries=-1)
    else:
        print("POLLING mode")
        app.run_polling(drop_pending_updates=False, poll_interval=1, timeout=30)

if __name__ == "__main__":
    try: asyncio.get_event_loop()
    except RuntimeError: asyncio.set_event_loop(asyncio.new_event_loop())
    main()
