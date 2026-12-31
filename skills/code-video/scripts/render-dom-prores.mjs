#!/usr/bin/env node
/**
 * Stepped JavaScript clock for DOM/SVG/WebGL video and transparent ProRes 4444.
 *
 * Complements `render-canvas.mjs` (without modifying it) when exporting arbitrary HTML/CSS/SVG/GSAP/Three.js
 * overlays or full scenes with:
 *   1. Deterministic virtual clock (`mulberry32` seeded RNG, frozen `performance.now`/`Date`,
 *      intercepted `requestAnimationFrame` & `setTimeout`, stepped via `window.__stepFrame(dtMs)`).
 *   2. Optional macOS Metal backend. Drive CSS animations explicitly from renderAt(t).
 *   3. Native transparent alpha export (`--codec prores4444` -> `yuva444p10le`, `-alpha_bits 16`),
 *      plus high-quality H.264 / H.265 and optional audio muxing.
 *
 * Usage:
 *   node render-dom-prores.mjs --html <page.html> --out <out.mov|mp4>
 *     (--dependency-root <dir-with-puppeteer-or-playwright> | --puppeteer-module <path> | --playwright-module <path>)
 *     [--chrome <path>] [--duration 3.0] [--fps 24] [--width 1920] [--height 1080]
 *     [--codec prores4444|h264|h265] [--alpha] [--unpremultiply] [--seed 20261206]
 *     [--audio <audio.wav>] [--overwrite]
 */
import fs from 'node:fs/promises';
import http from 'node:http';
import path from 'node:path';
import { execFile, spawn } from 'node:child_process';
import { promisify } from 'node:util';
import { pipeline } from 'node:stream/promises';
import { once } from 'node:events';
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';

const DEFAULT_CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';

const VIRTUAL_CLOCK_INIT = `
(() => {
  const seedInit = (typeof window.__RENDER_SEED__ === 'number' ? window.__RENDER_SEED__ : __SEED__) >>> 0;
  let s = seedInit;
  Math.random = function mulberry32() {
    s = (s + 0x6D2B79F5) >>> 0;
    let t = Math.imul(s ^ (s >>> 15), 1 | s);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };

  const baseEpoch = 1700000000000;
  let virtualNow = 0;
  const OrigDate = window.Date;
  class VirtualDate extends OrigDate {
    constructor(...args) {
      if (args.length === 0) super(baseEpoch + Math.floor(virtualNow));
      else super(...args);
    }
    static now() { return baseEpoch + Math.floor(virtualNow); }
  }
  window.Date = VirtualDate;
  Object.defineProperty(window.performance, 'now', {
    configurable: true,
    value: () => virtualNow,
  });

  let nextRafId = 1;
  let rafQueue = new Map();
  window.requestAnimationFrame = (cb) => {
    const id = nextRafId++;
    rafQueue.set(id, cb);
    return id;
  };
  window.cancelAnimationFrame = (id) => {
    rafQueue.delete(id);
  };

  let nextTimerId = 1;
  const timers = new Map();
  const origSetTimeout = window.setTimeout.bind(window);
  window.setTimeout = (fn, delay = 0, ...args) => {
    const id = nextTimerId++;
    timers.set(id, { fn, args, due: virtualNow + Math.max(0, Number(delay) || 0) });
    return id;
  };
  window.clearTimeout = (id) => {
    timers.delete(id);
  };

  window.__virtualNow = () => virtualNow;
  window.__stepFrame = async (dtMs) => {
    virtualNow += Number(dtMs) || 0;
    // Drain due setTimeout callbacks
    for (const [id, item] of Array.from(timers.entries())) {
      if (item.due <= virtualNow) {
        timers.delete(id);
        if (typeof item.fn === 'function') await item.fn(...item.args);
      }
    }
    // Drain current rAF snapshot
    const snapshot = Array.from(rafQueue.entries());
    rafQueue = new Map();
    for (const [, cb] of snapshot) {
      await cb(virtualNow);
    }
    // Optional deterministic page hook (e.g. GSAP tl.seek(t) or custom renderAt(t))
    if (typeof window.__afterStep === 'function') {
      await window.__afterStep(virtualNow / 1000);
    } else if (typeof window.renderAt === 'function') {
      await window.renderAt(virtualNow / 1000);
    }
    // Allow microtasks / layout flush via original setTimeout(0)
    await new Promise((r) => origSetTimeout(r, 0));
    return virtualNow;
  };
})();
`;

function parseArgs(argv) {
  const flags = new Set(['alpha', 'unpremultiply', 'overwrite', 'help']);
  const vals = new Set([
    'html', 'out', 'chrome', 'dependency-root', 'puppeteer-module', 'playwright-module',
    'resource-root', 'duration', 'fps', 'width', 'height', 'codec', 'seed', 'audio', 'ready-timeout',
  ]);
  const out = {};
  for (let i = 0; i < argv.length; i++) {
    const raw = argv[i];
    if (!raw.startsWith('--')) throw new Error(`Unexpected arg: ${raw}`);
    const k = raw.slice(2);
    if (flags.has(k)) out[k] = true;
    else if (vals.has(k)) {
      if (!argv[i + 1] || argv[i + 1].startsWith('--')) throw new Error(`Missing value for --${k}`);
      out[k] = argv[++i];
    } else throw new Error(`Unknown option: ${raw}`);
  }
  return out;
}

const MIME = new Map(Object.entries({
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
  '.json': 'application/json', '.png': 'image/png', '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg', '.svg': 'image/svg+xml', '.webp': 'image/webp',
  '.woff2': 'font/woff2', '.woff': 'font/woff', '.ttf': 'font/ttf', '.wasm': 'application/wasm',
}));

function inside(root, file) {
  const rel = path.relative(root, file);
  return rel === '' || (!rel.startsWith(`..${path.sep}`) && rel !== '..' && !path.isAbsolute(rel));
}

async function startStaticServer(rootDir) {
  const root = await fs.realpath(path.resolve(rootDir));
  const server = http.createServer(async (req, res) => {
    try {
      const u = new URL(req.url, 'http://127.0.0.1');
      if (u.pathname === '/favicon.ico') { res.writeHead(204); res.end(); return; }
      const target = await fs.realpath(path.resolve(root, `.${decodeURIComponent(u.pathname)}`));
      if (!inside(root, target) || !(await fs.stat(target)).isFile()) throw new Error('forbidden');
      const data = await fs.readFile(target);
      res.writeHead(200, {
        'Content-Type': MIME.get(path.extname(target).toLowerCase()) || 'application/octet-stream',
        'Content-Length': data.length,
        'Cache-Control': 'no-store',
      });
      res.end(data);
    } catch {
      res.writeHead(404);
      res.end('Not found');
    }
  });
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  return { server, origin: `http://127.0.0.1:${server.address().port}`, root };
}

async function loadBrowserDriver(args) {
  const tryImport = async (modPath) => {
    const resolved = path.resolve(modPath);
    const stat = await fs.stat(resolved).catch(() => null);
    if (!stat) return null;
    if (stat.isDirectory()) {
      const req = createRequire(path.join(resolved, 'package.json'));
      return req(resolved);
    }
    return import(pathToFileURL(resolved).href);
  };

  if (args['playwright-module']) {
    const mod = await tryImport(args['playwright-module']);
    if (!mod) throw new Error(`Playwright module not found: ${args['playwright-module']}`);
    return { kind: 'playwright', mod: mod.default || mod };
  }
  if (args['puppeteer-module']) {
    const mod = await tryImport(args['puppeteer-module']);
    if (!mod) throw new Error(`Puppeteer module not found: ${args['puppeteer-module']}`);
    return { kind: 'puppeteer', mod: mod.default || mod };
  }
  if (args['dependency-root']) {
    const depRoot = path.resolve(args['dependency-root']);
    for (const [kind, pkg] of [['playwright', 'playwright'], ['playwright', 'playwright-core'], ['puppeteer', 'puppeteer-core'], ['puppeteer', 'puppeteer']]) {
      const candidate = path.join(depRoot, 'node_modules', pkg);
      const mod = await tryImport(candidate);
      if (mod) return { kind, mod: mod.default || mod };
    }
    throw new Error(`No playwright or puppeteer found under ${depRoot}/node_modules`);
  }
  throw new Error('Provide --dependency-root, --puppeteer-module, or --playwright-module');
}

function buildFfmpegArgs({ fps, codec, alpha, unpremultiply, audioPath, outPath }) {
  const args = ['-y', '-v', 'error', '-f', 'image2pipe', '-vcodec', 'png', '-r', String(fps), '-i', 'pipe:0'];
  if (audioPath) args.push('-i', path.resolve(audioPath));

  const vfParts = [];
  if (alpha && unpremultiply) vfParts.push('unpremultiply=inplace=1');
  if (vfParts.length) args.push('-vf', vfParts.join(','));

  if (codec === 'prores4444') {
    args.push('-c:v', 'prores_ks', '-profile:v', '4444', '-pix_fmt', alpha ? 'yuva444p10le' : 'yuv444p10le', '-vendor', 'apl0');
    if (alpha) args.push('-alpha_bits', '16');
  } else if (codec === 'h265') {
    args.push('-c:v', 'libx265', '-preset', 'slow', '-crf', '16', '-pix_fmt', 'yuv420p', '-tag:v', 'hvc1');
  } else {
    args.push('-c:v', 'libx264', '-preset', 'slow', '-crf', '14', '-pix_fmt', 'yuv420p', '-movflags', '+faststart');
  }

  if (audioPath) {
    args.push('-map', '0:v:0', '-map', '1:a:0', '-c:a', codec === 'prores4444' ? 'pcm_s16le' : 'aac', '-ar', '48000');
  }
  args.push(path.resolve(outPath));
  return args;
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  if (args.help || !args.html || !args.out) {
    console.log('Usage: node render-dom-prores.mjs --html <page.html> --out <out.mov|mp4> --dependency-root <dir> [--duration 3] [--fps 24] [--width 1920] [--height 1080] [--codec prores4444|h264|h265] [--alpha] [--unpremultiply] [--audio <wav>] [--overwrite]');
    process.exit(args.help ? 0 : 1);
  }

  const htmlFile = await fs.realpath(path.resolve(args.html));
  const outPath = path.resolve(args.out);
  const audioPath = args.audio ? await fs.realpath(args.audio) : null;
  const existing = await fs.lstat(outPath).catch(err => {
    if (err.code !== 'ENOENT') throw err;
  });
  if (existing) {
    if (!args.overwrite) throw new Error(`Output already exists (use --overwrite): ${outPath}`);
    if (!existing.isFile() || [htmlFile, audioPath].includes(await fs.realpath(outPath)))
      throw new Error('Output must be a regular file distinct from inputs');
  }
  const codec = args.codec || (outPath.toLowerCase().endsWith('.mov') ? 'prores4444' : 'h264');
  const alpha = codec === 'prores4444';
  const ext = path.extname(outPath).toLowerCase();
  if (!['prores4444', 'h264', 'h265'].includes(codec) || !['.mov', '.mp4'].includes(ext) || (alpha && ext !== '.mov'))
    throw new Error('Use prores4444 with .mov or h264/h265 with .mov/.mp4');
  if (!alpha && (args.alpha || args.unpremultiply)) throw new Error('Alpha requires prores4444');
  const fps = Number(args.fps ?? 24);
  const duration = Number(args.duration ?? 3);
  const width = Number(args.width ?? 1920);
  const height = Number(args.height ?? 1080);
  const timeout = Number(args['ready-timeout'] ?? 30000);
  if (!(fps > 0 && fps <= 120 && duration > 0 && duration <= 3600 && timeout > 0 && Number.isFinite(timeout)))
    throw new Error('Invalid fps, duration or ready-timeout');
  if (![width, height].every(n => Number.isInteger(n) && n > 0 && n <= 8192 && n % 2 === 0))
    throw new Error('Expected positive even dimensions up to 8192 pixels');
  const seed = Number(args.seed || 20261206) >>> 0;
  const totalFrames = Math.max(1, Math.round(duration * fps));
  const chromePath = args.chrome || DEFAULT_CHROME;
  const resourceRoot = await fs.realpath(args['resource-root'] || path.dirname(htmlFile));
  if (!inside(resourceRoot, htmlFile) || !(await fs.stat(htmlFile)).isFile())
    throw new Error('resource-root must contain the HTML file');

  const driver = await loadBrowserDriver(args);
  const { server, origin, root } = await startStaticServer(resourceRoot);
  const relHtml = path.relative(root, htmlFile).split(path.sep).map(encodeURIComponent).join('/');
  const pageUrl = `${origin}/${relHtml}`;
  const initScript = VIRTUAL_CLOCK_INIT.replace('__SEED__', String(seed));

  const launchArgs = process.platform === 'darwin' ? ['--use-angle=metal'] : [];

  let browser;
  let temporary;
  try {
    let page;
    if (driver.kind === 'playwright') {
      browser = await driver.mod.chromium.launch({ executablePath: chromePath, chromiumSandbox: true, headless: true, args: launchArgs });
      const ctx = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: 1 });
      await ctx.addInitScript(initScript);
      page = await ctx.newPage();
    } else {
      browser = await driver.mod.launch({ executablePath: chromePath, headless: 'new', args: launchArgs, defaultViewport: { width, height, deviceScaleFactor: 1 } });
      page = await browser.newPage();
      await page.evaluateOnNewDocument(initScript);
    }

    let pageError;
    page.on('pageerror', err => { pageError ??= err; });
    page.on('requestfailed', req => { pageError ??= new Error('Request failed: ' + req.url()); });
    page.on('response', res => {
      if (res.status() >= 400) pageError ??= new Error('HTTP ' + res.status() + ': ' + res.url());
    });
    await page.goto(pageUrl, {
      waitUntil: driver.kind === 'playwright' ? 'networkidle' : 'networkidle0',
      timeout,
    });
    if (alpha) {
      await page.addStyleTag({ content: 'html, body { background: transparent !important; }' });
    }
    // A page waiting for a virtual timer before the first frame cannot advance by itself.
    async function bounded(work) {
      let timer;
      try {
        return await Promise.race([work, new Promise((_, reject) => {
          timer = setTimeout(() => reject(new Error('Page readiness or frame timeout')), timeout);
        })]);
      } finally { clearTimeout(timer); }
    }
    await bounded(page.evaluate(async () => {
      if (document.fonts?.ready) await document.fonts.ready;
      if (window.__ready && typeof window.__ready.then === 'function') await window.__ready;
    }));
    if (pageError) throw pageError;

    await fs.mkdir(path.dirname(outPath), { recursive: true });
    temporary = await fs.mkdtemp(path.join(path.dirname(outPath), '.dom-render-'));
    const pending = path.join(temporary, 'pending' + ext);
    const ffArgs = buildFfmpegArgs({
      fps,
      codec,
      alpha,
      unpremultiply: Boolean(args.unpremultiply),
      audioPath,
      outPath: pending,
    });
    const ff = spawn('ffmpeg', ffArgs, { stdio: ['pipe', 'ignore', 'pipe'] });
    let ffStderr = '';
    ff.stderr.on('data', (chunk) => { ffStderr += chunk.toString(); });

    async function* frames() {
      for (let f = 0; f < totalFrames; f++) {
        await bounded(page.evaluate((dt) => window.__stepFrame(dt), f === 0 ? 0 : 1000 / fps));
        const png = await bounded(page.screenshot({ type: 'png', omitBackground: alpha }));
        if (pageError) throw pageError;
        yield png;
      }
    }
    const closed = once(ff, 'close');
    try {
      const [[code]] = await Promise.all([closed, pipeline(frames(), ff.stdin)]);
      if (code !== 0) throw new Error('FFmpeg exited with code ' + code);
    } catch (err) {
      ff.kill();
      await closed.catch(() => {});
      throw new Error(err.message + ' ' + ffStderr.slice(-1500));
    }
    const { stdout } = await promisify(execFile)('ffprobe', ['-v', 'error', '-show_streams', '-of', 'json', pending]);
    const { streams } = JSON.parse(stdout);
    const video = streams.find(s => s.codec_type === 'video');
    const audio = streams.find(s => s.codec_type === 'audio');
    if (Number(video?.nb_frames) !== totalFrames || video.width !== width || video.height !== height ||
        (alpha && !video.pix_fmt.startsWith('yuva')) ||
        (audioPath && !(Math.abs(Number(audio?.duration) - totalFrames / fps) <= 1 / fps + 0.001)))
      throw new Error('Encoded frame count, dimensions, alpha or audio duration mismatch');
    if (pageError) throw pageError;
    if (args.overwrite) await fs.rename(pending, outPath);
    else await fs.link(pending, outPath);

    console.log(JSON.stringify({
      ok: true,
      out: outPath,
      codec,
      alpha,
      width,
      height,
      fps,
      frames: totalFrames,
      duration_s: Number((totalFrames / fps).toFixed(4)),
    }, null, 2));
  } finally {
    if (browser) await browser.close().catch(() => {});
    server.close();
    if (temporary) await fs.rm(temporary, { recursive: true, force: true });
  }
}

main().catch((err) => {
  console.error(err?.stack || String(err));
  process.exit(1);
});
