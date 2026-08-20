#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DSH vision helper: read_pdf (text extraction, auto-render scanned) + analyze_image (cloud vision).

The dynamic Cordis plugin reads file bytes sandbox-safe in the host (ctx.fs),
base64-encodes them, and pipes a JSON request on STDIN. This helper never opens
a path supplied by the model, so the DSH read sandbox stays the single gate.

stdin JSON request:
  { "mode": "read_pdf" | "analyze_image",
    "data": "<base64 file bytes>",
    "mime": "application/pdf" | "image/png" | "image/jpeg" | ...,
    "prompt": "...",          # analyze_image only
    "pages": "1-5",           # read_pdf only, optional
    "render_dir": "/abs/dir"  # read_pdf only: where to render scanned pages
  }

Vision API config (apiBase/apiKey/model) is read from vision_config.json next
to this script. apiKey falls back to the VISION_API_KEY environment variable so
the secret does not need to live on disk. A manual-test path mode (--path)
reads the file from disk for convenience only; the plugin does not use it.
"""
import sys
import os
import json
import base64
import argparse
import urllib.request
import urllib.error

try:
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
except Exception:
    pass

MAX_RENDER_PAGES = 10
RENDER_DPI = 150


def eprint(*a):
    print(*a, file=sys.stderr, flush=True)


def load_config(cfg_path):
    if cfg_path:
        if not os.path.exists(cfg_path):
            raise SystemExit('config not found: %s' % cfg_path)
        with open(cfg_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    here = os.path.dirname(os.path.abspath(__file__))
    p = os.path.join(here, 'vision_config.json')
    if os.path.exists(p):
        with open(p, 'r', encoding='utf-8') as f:
            return json.load(f)
    raise SystemExit('no vision_config.json next to helper and no --config given')


def key_from_dsh_credentials():
    """Read the harness credentials store for a Z.ai / Zhipu key.

    The harness keeps `ZAI_CODING_CN_API_KEY` / `ZHIPU_API_KEY` in
    ~/.dsh/.credentials.yaml (not in the process env), so this is the no-disk
    fallback that lets the helper reuse the user's existing key. Never prints
    the value."""
    p = os.path.expanduser(os.path.join('~', '.dsh', '.credentials.yaml'))
    if not os.path.exists(p):
        return ''
    try:
        with open(p, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#') or ':' not in line:
                    continue
                k, _, v = line.partition(':')
                k = k.strip()
                if k in ('ZAI_CODING_CN_API_KEY', 'ZHIPU_API_KEY'):
                    return v.strip().strip('"').strip("'")
    except Exception:
        pass
    return ''


# ---------------------------------------------------------------- PDF ------
def parse_pages(spec, n):
    """'1-5' | '1,3,7' | '2-' | '-3' -> sorted list of 0-based page indices."""
    result = set()
    for part in spec.split(','):
        part = part.strip()
        if not part:
            continue
        if '-' in part:
            a, b = part.split('-', 1)
            lo = int(a) if a.strip() else 1
            hi = int(b) if b.strip() else n
            for p in range(lo, hi + 1):
                if 0 <= p - 1 < n:
                    result.add(p - 1)
        else:
            p = int(part)
            if 0 <= p - 1 < n:
                result.add(p - 1)
    return sorted(result)


def render_pages(doc, indices, render_dir):
    """Render selected 0-based pages to PNG, return list of written paths."""
    os.makedirs(render_dir, exist_ok=True)
    paths = []
    for i in indices:
        pix = doc[i].get_pixmap(dpi=RENDER_DPI)
        p = os.path.join(render_dir, 'page-%03d.png' % (i + 1))
        pix.save(p)
        paths.append(p)
    return paths


def pdf_text(data, pages, max_pages):
    """Return (text, scanned_flag) for PDF bytes. scanned=True when no text layer."""
    try:
        import fitz  # PyMuPDF
    except ImportError:
        eprint('PyMuPDF is not installed; run: pip install pymupdf')
        raise SystemExit('PyMuPDF missing')
    doc = fitz.open(stream=data, filetype='pdf')
    try:
        n = doc.page_count
        idx = parse_pages(pages, n) if pages else list(range(n))
        idx = idx[:max_pages]
        out = []
        total = 0
        for i in idx:
            t = doc[i].get_text().strip()
            if t:
                out.append('--- Page %d ---\n%s' % (i + 1, t))
                total += len(t)
        return ('\n\n'.join(out), total == 0)
    finally:
        doc.close()


def pdf_pages(data, pages):
    """Return list of 0-based page indices to render for a scanned PDF."""
    try:
        import fitz
    except ImportError:
        return []
    doc = fitz.open(stream=data, filetype='pdf')
    try:
        n = doc.page_count
        idx = parse_pages(pages, n) if pages else list(range(n))
        return idx[:MAX_RENDER_PAGES]
    finally:
        doc.close()


# -------------------------------------------------------------- vision -----
def analyze_image(data, mime, prompt, cfg, model_override=None, max_tokens_override=None):
    b64 = base64.b64encode(data).decode('ascii')
    data_url = 'data:%s;base64,%s' % (mime, b64)

    base = str(cfg.get('apiBase', '')).strip().rstrip('/')
    if not base:
        raise SystemExit('config apiBase is empty')
    endpoint = base if base.endswith('/chat/completions') else base + '/chat/completions'
    model = (model_override or str(cfg.get('model', ''))).strip()
    if not model:
        raise SystemExit('config model is empty')
    # apiKey in the config file wins; env vars, then the harness credentials
    # store, are the no-disk fallbacks so the user's existing key is reused.
    api_key = (str(cfg.get('apiKey', '')).strip()
               or os.environ.get('VISION_API_KEY', '').strip()
               or os.environ.get('ZHIPU_API_KEY', '').strip()
               or os.environ.get('ZAI_CODING_CN_API_KEY', '').strip()
               or key_from_dsh_credentials())

    body = json.dumps({
        'model': model,
        'messages': [{'role': 'user', 'content': [
            {'type': 'text', 'text': prompt or 'Describe this image in detail.'},
            {'type': 'image_url', 'image_url': {'url': data_url}},
        ]}],
        'max_tokens': max_tokens_override or int(cfg.get('maxTokens', 1024)),
        'temperature': float(cfg.get('temperature', 0.2)),
    }).encode('utf-8')

    headers = {'Content-Type': 'application/json'}
    if api_key:
        headers['Authorization'] = 'Bearer ' + api_key
    req = urllib.request.Request(endpoint, data=body, headers=headers, method='POST')
    timeout = float(cfg.get('timeoutSec', 90))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            resp = json.load(r)
    except urllib.error.HTTPError as e:
        detail = e.read().decode('utf-8', 'replace')[:500]
        raise SystemExit('vision API HTTP %d: %s' % (e.code, detail))
    except Exception as e:
        raise SystemExit('vision API error: %s' % e)

    try:
        content = resp['choices'][0]['message']['content']
    except (KeyError, IndexError, TypeError):
        raise SystemExit('unexpected vision response: %s' % json.dumps(resp)[:500])
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, dict) and p.get('type') == 'text':
                parts.append(p.get('text', ''))
            elif isinstance(p, str):
                parts.append(p)
        content = '\n'.join(parts)
    return str(content).strip()


OCR_PROMPT = (
    '请逐字精确识别图中的所有文字，保持原始排版（段落、换行）。'
    '表格用 Markdown 表格输出。不要添加解释、总结或省略任何内容，只输出识别到的文字。'
)


MIME_BY_EXT = {
    'png': 'image/png', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg',
    'gif': 'image/gif', 'webp': 'image/webp', 'bmp': 'image/bmp',
    'tif': 'image/tiff', 'tiff': 'image/tiff',
}


def mime_for(path):
    return MIME_BY_EXT.get(os.path.splitext(path)[1].lower().lstrip('.'), 'image/png')


def run_read_pdf(data, pages, render_dir):
    text, scanned = pdf_text(data, pages, 100)
    if not scanned:
        if not text:
            print('(PDF has no extractable text)')
        else:
            print(text)
        return

    # Scanned: render pages to PNG (if a render_dir was supplied) so the agent
    # can follow up with analyze_image on each page.
    if render_dir:
        idx = pdf_pages(data, pages)
        paths = render_pages_from_bytes(data, idx, render_dir)
        print('SCANNED_PDF: no extractable text layer (scanned image PDF). '
              'Rendered %d page(s) to PNG for OCR:\n%s\n\n'
              'Call analyze_image on each PNG path to read the content.'
              % (len(paths), '\n'.join(paths)))
    else:
        print('SCANNED_PDF: no extractable text layer (scanned image PDF). '
              'Render the pages to PNG and use analyze_image on each page, or run OCR.')


def render_pages_from_bytes(data, indices, render_dir):
    import fitz
    doc = fitz.open(stream=data, filetype='pdf')
    try:
        return render_pages(doc, indices, render_dir)
    finally:
        doc.close()


def run(mode, data, mime, prompt, pages, render_dir, cfg):
    if mode == 'read_pdf':
        run_read_pdf(data, pages, render_dir)
    elif mode == 'analyze_image':
        print(analyze_image(data, mime, prompt, cfg))
    elif mode == 'ocr_image':
        ocr_model = str(cfg.get('ocrModel', '')).strip() or str(cfg.get('model', '')).strip()
        ocr_max = int(cfg.get('ocrMaxTokens', 4096))
        print(analyze_image(data, mime, prompt or OCR_PROMPT, cfg, ocr_model, ocr_max))
    else:
        raise SystemExit('unknown mode: %s' % mode)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('mode', nargs='?', choices=['read_pdf', 'analyze_image', 'ocr_image'])
    ap.add_argument('--stdin', action='store_true')
    ap.add_argument('--path', default=None)
    ap.add_argument('--pages', default=None)
    ap.add_argument('--prompt-b64', default=None)
    ap.add_argument('--config', default=None)
    args = ap.parse_args()

    cfg = load_config(args.config)

    if args.stdin:
        req = json.loads(sys.stdin.buffer.read().decode('utf-8'))
        mode = req['mode']
        data = base64.b64decode(req['data'])
        mime = req.get('mime', 'application/pdf')
        prompt = req.get('prompt', '')
        pages = req.get('pages')
        render_dir = req.get('render_dir')
    else:
        if args.mode not in ('read_pdf', 'analyze_image', 'ocr_image') or not args.path:
            raise SystemExit('use --stdin (plugin path) or pass mode + --path (manual test)')
        with open(args.path, 'rb') as f:
            data = f.read()
        mime = mime_for(args.path) if args.mode in ('analyze_image', 'ocr_image') else 'application/pdf'
        prompt = ''
        if args.prompt_b64:
            prompt = base64.b64decode(args.prompt_b64).decode('utf-8', 'replace')
        pages = args.pages
        render_dir = None

    run(mode, data, mime, prompt, pages, render_dir, cfg)


if __name__ == '__main__':
    main()
