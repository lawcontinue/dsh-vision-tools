// dsh-vision-tools — DeepSeek Harness (dsh) vision plugin.
//
// Registers three model-facing tools:
//   read_pdf       PDF text-layer extraction (local PyMuPDF); scanned PDFs are
//                  auto-rendered to PNG and their paths returned for OCR.
//   analyze_image  cloud vision description (default GLM-4.6V via Z.ai).
//   ocr_image      character-precise OCR (same vision model, OCR prompt,
//                  larger token budget).
//
// Self-contained: only node: builtins are imported, so the preset loader can
// reference this file by absolute path without dependency linking. All file
// reads go through ctx.fs (the DSH read sandbox / approval gate); the Python
// helper never opens a model-supplied path. Paths are resolved relative to
// this file, so the directory can live anywhere.
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'

export const name = 'vision-tools'
export const inject = ['tools', 'fs', 'shell']

const HERE = dirname(fileURLToPath(import.meta.url))
const HELPER = join(HERE, 'vision_helper.py')
const RENDER_ROOT = join(HERE, '_render')

const MIME = {
  png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg',
  gif: 'image/gif', webp: 'image/webp', bmp: 'image/bmp',
  tif: 'image/tiff', tiff: 'image/tiff',
}

function mimeFor(path) {
  const ext = String(path).toLowerCase().split('.').pop()
  return MIME[ext] || 'image/png'
}

function renderDirFor(path) {
  const base = String(path).split(/[\\/]/).pop().replace(/\.[^.]+$/, '') || 'pdf'
  const safe = base.replace(/[^A-Za-z0-9_-]/g, '_').slice(0, 40)
  return RENDER_ROOT.replace(/\\/g, '/') + '/' + safe + '_' + Date.now()
}

export function apply(ctx) {
  async function runHelper(stdinJson) {
    const spec = ctx.shell.resolve({
      command: 'python "' + HELPER.replace(/\\/g, '/') + '" --stdin',
      workdir: HERE,
      timeoutMs: 150000,
      stdoutMaxBytes: 2000000,
      stdin: stdinJson,
    })
    const result = await ctx.shell.run(spec)
    if (result.exitCode !== 0) {
      const err = (result.stderr && result.stderr.text) || ''
      throw new Error('vision helper failed (exit ' + result.exitCode + '): ' + err.slice(0, 2000))
    }
    const out = (result.stdout && result.stdout.text) || ''
    if (result.stdout && result.stdout.truncated) {
      return out + '\n\n[WARNING: output was truncated. Re-run read_pdf with a pages range, or use a smaller file.]'
    }
    return out
  }

  ctx.tools.register({
    name: 'read_pdf',
    description: 'Extract the text layer from a PDF file and return it as plain text. Use this to read text-based PDFs. If the PDF is scanned (no text layer), it automatically renders the pages to PNG images and returns their paths so you can follow up with analyze_image on each page.',
    parameters: {
      type: 'object',
      properties: {
        path: { type: 'string', description: 'Path to the PDF file to read.' },
        pages: { type: 'string', description: 'Optional page selector like "1-5" or "1,3,7". Omit to read all pages (capped at 100).' },
      },
      required: ['path'],
    },
    output: {
      schema: { type: 'string' },
      render(_args, value) { return [{ type: 'text', text: value }] },
    },
    async execute(args) {
      const target = await ctx.fs.resolve(args.path)
      const bytes = await ctx.fs.readBytes(target, undefined, 50 * 1024 * 1024)
      const req = { mode: 'read_pdf', data: Buffer.from(bytes).toString('base64'), mime: 'application/pdf', render_dir: renderDirFor(args.path) }
      if (args.pages) req.pages = String(args.pages)
      return await runHelper(JSON.stringify(req))
    },
  })

  ctx.tools.register({
    name: 'analyze_image',
    description: 'Analyze an image file with the configured cloud vision model and return a text description. Use this whenever you need to know what is in an image, screenshot, photo, or a scanned page. You cannot see images yourself; this tool turns an image into words.',
    parameters: {
      type: 'object',
      properties: {
        path: { type: 'string', description: 'Path to the image file to analyze (PNG/JPEG/WebP/GIF/BMP/TIFF).' },
        prompt: { type: 'string', description: 'What to ask the vision model about the image. Defaults to a general description.' },
      },
      required: ['path'],
    },
    output: {
      schema: { type: 'string' },
      render(_args, value) { return [{ type: 'text', text: value }] },
    },
    async execute(args) {
      const target = await ctx.fs.resolve(args.path)
      const bytes = await ctx.fs.readBytes(target, undefined, 20 * 1024 * 1024)
      const req = { mode: 'analyze_image', data: Buffer.from(bytes).toString('base64'), mime: mimeFor(args.path) }
      if (args.prompt) req.prompt = String(args.prompt)
      return await runHelper(JSON.stringify(req))
    },
  })

  ctx.tools.register({
    name: 'ocr_image',
    description: 'Extract text from an image with OCR precision (character-by-character, preserving layout). Use this when you need exact text: small print, tables, receipts, documents, or code in a screenshot. Returns only the recognized text, no commentary.',
    parameters: {
      type: 'object',
      properties: {
        path: { type: 'string', description: 'Path to the image file to OCR (PNG/JPEG/WebP/GIF/BMP/TIFF).' },
      },
      required: ['path'],
    },
    output: {
      schema: { type: 'string' },
      render(_args, value) { return [{ type: 'text', text: value }] },
    },
    async execute(args) {
      const target = await ctx.fs.resolve(args.path)
      const bytes = await ctx.fs.readBytes(target, undefined, 20 * 1024 * 1024)
      const req = { mode: 'ocr_image', data: Buffer.from(bytes).toString('base64'), mime: mimeFor(args.path) }
      return await runHelper(JSON.stringify(req))
    },
  })
}
