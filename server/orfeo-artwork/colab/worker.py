#!/usr/bin/env python3
"""Ultra-fast multi-GPU Orfeo render worker for Google Colab (T4) and Kaggle (T4 x2).

Key upgrades over v1:
  - Auto-detects all NVIDIA GPUs via nvidia-smi and launches one Chrome pool per GPU.
  - Auto-scales parallel album slots to 3 * GPU count (6 concurrent albums on Kaggle T4 x2).
  - Renders square (1080x1080) and tall (1080x1440) CONCURRENTLY in parallel pages.
  - Uses zero-VSync canvas batch JPEG capture (window.__frameBatch) or fast CDP fallback.
  - Pipelines captured frames through a bounded asyncio.Queue into h264_nvenc (-preset p2 -tune hq -gpu <idx>).
  - Downloads task assets and uploads outputs concurrently, with ETag-cached scene.html.

Env: ORFEO_FACTORY (.../artwork/v1), ORFEO_RENDER_TOKEN / ORFEO_RENDER_TOKEN_FILE,
ORFEO_PARALLEL (auto: 3 * GPUs), ORFEO_CAPTURE_MODE (auto|canvas|cdp),
ORFEO_BATCH_FRAMES (default 4), ORFEO_IDLE_EXIT_MIN (default 3), ORFEO_MAX_WAIT_MIN (default 30).
"""
import asyncio
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlencode

FACTORY = os.environ.get('ORFEO_FACTORY', '').rstrip('/')
TOKEN = os.environ.get('ORFEO_RENDER_TOKEN', '')
if not TOKEN and os.environ.get('ORFEO_RENDER_TOKEN_FILE'):
    with open(os.environ['ORFEO_RENDER_TOKEN_FILE'], encoding='utf-8') as _f:
        TOKEN = _f.read().strip()
CAPTURE_MODE_ENV = os.environ.get('ORFEO_CAPTURE_MODE', 'auto').strip().lower()
RENDER_TRIES = 3
RENDER_LIMIT = float(os.environ.get('ORFEO_RENDER_LIMIT_MIN', '30')) * 60   # one album, one try
CPU_ENCODER = ['-c:v', 'libx264', '-preset', 'fast', '-crf', '20']
BATCH_FRAMES = max(1, int(os.environ.get('ORFEO_BATCH_FRAMES', '4')))
IDLE_EXIT = float(os.environ.get('ORFEO_IDLE_EXIT_MIN', '3')) * 60
MAX_WAIT = float(os.environ.get('ORFEO_MAX_WAIT_MIN', '30')) * 60
WORK = os.environ.get('ORFEO_WORK', '/content/orfeo-render')
BEAT = os.environ.get('ORFEO_BEAT', '')      # set by vast/rent.py: the machine is paid for only while it beats
BEAT_GONE = float(os.environ.get('ORFEO_BEAT_GONE_MIN', '4')) * 60
BEAT_GRACE = 10 * 60                         # for the covers already being rendered and uploaded
NAME = f'gpu-{socket.gethostname()}-{os.getpid()}'

ORPHANED = threading.Event()
_scene_cache = {'etag': None, 'body': None}
_stats = {'done': 0, 'failed': 0, 'started_at': time.time()}


def log(*a):
    print(time.strftime('%H:%M:%S'), *a, flush=True)


def sh(cmd, check=True):
    return subprocess.run(cmd, shell=True, check=check, capture_output=True, text=True)


def parse_gpu_indices(nvidia_smi_stdout):
    """Parse GPU indices from `nvidia-smi --query-gpu=index --format=csv,noheader`."""
    gpus = []
    for line in (nvidia_smi_stdout or '').splitlines():
        s = line.strip()
        if s.isdigit():
            gpus.append(int(s))
    return gpus


def detect_gpus():
    if not shutil.which('nvidia-smi'):
        return []
    r = sh('nvidia-smi --query-gpu=index --format=csv,noheader', check=False)
    if r.returncode != 0:
        return []
    return parse_gpu_indices(r.stdout)


def default_parallel_for_gpus(gpus):
    env_val = os.environ.get('ORFEO_PARALLEL')
    if env_val and str(env_val).strip().isdigit() and int(env_val) > 0:
        return int(env_val)
    return 3 * max(1, len(gpus))


def pick_gpu_index(slot_index, gpus):
    if not gpus:
        return None
    return gpus[slot_index % len(gpus)]


def encoder_args_for_gpu(base_enc, gpu_idx):
    if base_enc and base_enc[1] == 'h264_nvenc' and gpu_idx is not None:
        return [*base_enc, '-gpu', str(gpu_idx)]
    return list(base_enc)


# ---------- setup

def setup(gpus):
    """Install Playwright + Chrome/Chromium + ffmpeg and choose the fastest working H.264 encoder."""
    if not shutil.which('ffmpeg'):
        sh('apt-get -qq update && apt-get -qq install -y ffmpeg')
    try:
        import playwright  # noqa: F401
    except ImportError:
        sh(f'{sys.executable} -m pip -q install playwright')

    channel = 'chrome'
    r = sh(f'{sys.executable} -m playwright install --with-deps chrome', check=False)
    if r.returncode != 0:
        log('chrome install failed, using chromium (video layers transcode to WebM)', r.stderr[-300:])
        sh(f'{sys.executable} -m playwright install --with-deps chromium')
        channel = None

    enc = list(CPU_ENCODER)
    if gpus:
        # Prefer ultra-fast high-quality NVENC preset p2; fall back to p4/p5 for older ffmpeg builds.
        candidates = [
            ['-c:v', 'h264_nvenc', '-preset', 'p2', '-tune', 'hq', '-rc', 'vbr', '-cq', '20', '-b:v', '0'],
            ['-c:v', 'h264_nvenc', '-preset', 'p4', '-rc', 'vbr', '-cq', '20', '-b:v', '0'],
            ['-c:v', 'h264_nvenc', '-preset', 'p5', '-rc', 'vbr', '-cq', '20', '-b:v', '0'],
        ]
        for cand in candidates:
            cmd = (
                'ffmpeg -hide_banner -loglevel error -f lavfi -i testsrc=size=1080x1440:rate=30 -frames:v 30 '
                + ' '.join(cand) + f' -gpu {gpus[0]} -pix_fmt yuv420p -f null -'
            )
            t = sh(cmd, check=False)
            if t.returncode == 0:
                enc = cand
                break

    log('gpus:', gpus or 'none (CPU)', '| encoder:', ' '.join(enc[:4]), '| browser:', channel or 'chromium')
    return channel, enc


# ---------- factory API (blocking; run in threads)

def api(method, path, data=None, raw=False, timeout=120, extra_headers=None):
    headers = {'Authorization': 'Bearer ' + TOKEN} if TOKEN else {}
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(FACTORY + path, method=method, data=data, headers=headers)
    if data is not None and not raw:
        req.add_header('Content-Type', 'application/json')
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        etag = r.headers.get('ETag')
    if raw:
        return (body, etag) if extra_headers is not None else body
    return json.loads(body or b'{}')


def api_retry(method, path, data=None, raw=False, tries=4, timeout=120, extra_headers=None):
    err = None
    for i in range(tries):
        try:
            return api(method, path, data, raw, timeout, extra_headers=extra_headers)
        except urllib.error.HTTPError as e:
            if e.code == 304:
                return (None, extra_headers.get('If-None-Match') if extra_headers else None)
            if e.code in (400, 401, 404, 409, 413):
                raise
            err = e
        except Exception as e:
            err = e
        time.sleep(3 * (i + 1))
    raise err


def fetch_scene_html_cached(cache=_scene_cache):
    """Fetch scene.html using ETag If-None-Match so unchanged toolboxes never re-download."""
    hdrs = {}
    if cache.get('etag'):
        hdrs['If-None-Match'] = cache['etag']
    body, etag = api_retry('GET', '/render/scene.html', raw=True, extra_headers=hdrs)
    if body is None and cache.get('body') is not None:
        return cache['body'], False
    cache['body'] = body
    cache['etag'] = etag
    return body, True


def q(worker=NAME, **kw):
    return '?' + urlencode({'worker': worker, **kw})


def put_file(task_id, name, path):
    with open(path, 'rb') as f:
        data = f.read()
    return api_retry('PUT', f'/render/tasks/{task_id}/out/{name}{q()}', data=data, raw=True, timeout=300)


def watch_owner(orphaned, poll=30):
    """Sets `orphaned` when the renting script has been quiet too long, and ends a worker that stays busy."""
    last = time.time()
    while time.time() - last <= BEAT_GONE:
        time.sleep(poll)
        try:
            age = api('GET', f'/render/beat/{BEAT}', timeout=15).get('age')
            if age is not None:
                last = max(last, time.time() - age)
        except Exception as e:
            log('cannot check the heartbeat:', str(e)[:120])
    log('the script that rented this machine is gone: no new covers, stopping when the running ones are in')
    orphaned.set()
    time.sleep(BEAT_GRACE)
    log('still busy: stopping now')
    os._exit(3)


def pair():
    global TOKEN
    p = api_retry('POST', f'/render/pair{q()}', b'')
    log(f'PAIRING CODE: {p["code"]}  (approve: artworkctl pair {p["code"]})')
    until = time.time() + p.get('expiresIn', 900)
    while time.time() < until:
        time.sleep(5)
        if ORPHANED.is_set():
            sys.exit('nobody is waiting for this machine')
        r = api_retry('GET', f'/render/pair/{p["id"]}')
        if r.get('state') == 'approved':
            TOKEN = r['token']
            log('paired')
            return
    sys.exit('pairing code expired')


# ---------- browser pool + capture benchmark

async def launch_browser(pw, channel, gpu_idx):
    base_args = [
        '--allow-file-access-from-files',
        '--autoplay-policy=no-user-gesture-required',
        '--mute-audio',
        '--hide-scrollbars',
        '--no-sandbox',
        '--disable-dev-shm-usage',
        '--disable-background-timer-throttling',
        '--disable-renderer-backgrounding',
        # The scene page is made of local files: the browser that draws it gets no way out.
        '--proxy-server=127.0.0.1:9',
        '--proxy-bypass-list=<-loopback>',
        '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
    ]
    env = dict(os.environ)
    if gpu_idx is not None:
        env['CUDA_VISIBLE_DEVICES'] = str(gpu_idx)
        gpu_args = base_args + ['--use-gl=angle', '--use-angle=vulkan', '--enable-features=Vulkan', '--ignore-gpu-blocklist']
        try:
            b = await (
                pw.chromium.launch(channel=channel, headless=True, args=gpu_args, env=env)
                if channel else pw.chromium.launch(headless=True, args=gpu_args, env=env)
            )
            page = await b.new_page(viewport={'width': 64, 'height': 64})
            await page.close()
            return b
        except Exception as e:
            log(f'gpu {gpu_idx} vulkan browser launch fell back to default ({str(e)[:120]})')
    return await (
        pw.chromium.launch(channel=channel, headless=True, args=base_args, env=env)
        if channel else pw.chromium.launch(headless=True, args=base_args, env=env)
    )


class Slot:
    """One album at a time in its own browser, so a GPU process that restarts costs one album and not all of them."""

    def __init__(self, pw, channel, gpu_idx):
        self.pw, self.channel, self.gpu_idx = pw, channel, gpu_idx
        self.browser = None

    async def restart(self):
        await self.close()
        self.browser = await launch_browser(self.pw, self.channel, self.gpu_idx)

    async def close(self):
        if self.browser:
            try:
                await self.browser.close()
            except Exception as e:
                log('closing a browser failed', str(e)[:120])


async def benchmark_capture(browser):
    """Benchmark canvas toDataURL batch vs fast CDP captureScreenshot on a synthetic canvas."""
    if CAPTURE_MODE_ENV in ('canvas', 'cdp'):
        log('capture mode forced:', CAPTURE_MODE_ENV)
        return CAPTURE_MODE_ENV
    page = await browser.new_page(viewport={'width': 540, 'height': 540})
    try:
        await page.set_content(
            '<html><body style="margin:0"><canvas id="c" width="540" height="540"></canvas>'
            '<script>const ctx=c.getContext("2d",{alpha:false});'
            'window.__draw=(t)=>{const g=ctx.createLinearGradient(0,0,540,540);'
            'g.addColorStop(0,"#112");g.addColorStop(1,`hsl(${(t*60)%360},70%,50%)`);'
            'ctx.fillStyle=g;ctx.fillRect(0,0,540,540);};'
            'window.__batch=(ts)=>ts.map(t=>{__draw(t);return c.toDataURL("image/jpeg",0.92).slice(23);});'
            '</script></body></html>'
        )
        ts = [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7]
        t0 = time.monotonic()
        await page.evaluate('ts => __batch(ts)', ts)
        canvas_dt = time.monotonic() - t0

        cdp = await page.context.new_cdp_session(page)
        t1 = time.monotonic()
        for t in ts:
            await page.evaluate('t => __draw(t)', t)
            await cdp.send('Page.captureScreenshot', {
                'format': 'jpeg', 'quality': 92, 'optimizeForSpeed': True,
                'clip': {'x': 0, 'y': 0, 'width': 540, 'height': 540, 'scale': 1},
            })
        cdp_dt = time.monotonic() - t1
        mode = 'canvas' if canvas_dt <= cdp_dt else 'cdp'
        log(f'capture bench: canvas_batch={canvas_dt*1000:.0f}ms vs cdp_fast={cdp_dt*1000:.0f}ms -> {mode}')
        return mode
    except Exception as e:
        log('capture bench failed, defaulting to canvas:', str(e)[:120])
        return 'canvas'
    finally:
        await page.close()


# ---------- one album (concurrent square + tall, pipelined ffmpeg queue)

class CanvasLost(RuntimeError):
    """The browser's GPU process restarted: every canvas went blank and the rest of the video would be a still."""


class EncoderDied(RuntimeError):
    """ffmpeg stopped before the end. NVENC does this when the card's limit of videos encoded at once is reached."""


# A lost canvas ignores all drawing without an error, and Chrome hands it back empty a few frames later, so the loss
# has to be remembered from the event. Runs before the page's own code, so every canvas it makes is watched.
WATCH_CANVASES = '''(() => {
  window.__canvasLost = false;
  const get = HTMLCanvasElement.prototype.getContext, seen = new WeakSet();
  HTMLCanvasElement.prototype.getContext = function (...a) {
    const ctx = get.apply(this, a);
    if (ctx && !seen.has(this)) {
      seen.add(this);
      this.addEventListener('contextlost', () => { window.__canvasLost = true; });
    }
    return ctx;
  };
})();'''


async def check_canvases(page, name, f):
    if await page.evaluate('() => window.__canvasLost || outCtx.isContextLost()'):
        raise CanvasLost(f'{name}: the GPU dropped the canvases near frame {f}')


async def spawn_encoder(path, fps, enc_args):
    return await asyncio.create_subprocess_exec(
        'ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'image2pipe', '-framerate', str(fps),
        '-c:v', 'mjpeg', '-i', '-', *enc_args, '-pix_fmt', 'yuv420p', '-profile:v', 'high', '-movflags', '+faststart',
        '-an', path, stdin=subprocess.PIPE, stderr=subprocess.PIPE,
    )


async def render_size(browser, scene_url, base_scene, name, w, h, fps, frames, out_path, poster_path,
                      enc_args, capture_mode, on_frame):
    page = await browser.new_page(viewport={'width': w, 'height': h})
    cdp = await page.context.new_cdp_session(page)
    await page.add_init_script(WATCH_CANVASES)
    await page.goto(scene_url)
    await page.wait_for_function("typeof window.__load === 'function'", timeout=60_000)
    await page.set_viewport_size({'width': w, 'height': h})
    info = await page.evaluate('s => __load(s)', {**base_scene, 'width': w, 'height': h})
    if info and info.get('errors'):
        await page.close()
        raise RuntimeError('code layer does not compile: ' + '; '.join(info['errors']))

    use_canvas = (
        capture_mode == 'canvas'
        and bool(info and info.get('fastCapture'))
        and not bool(info and info.get('hasVideo'))
    )
    proc = await spawn_encoder(out_path, fps, enc_args)
    frame_q = asyncio.Queue(maxsize=24)

    async def feed_ffmpeg():
        while True:
            item = await frame_q.get()
            if item is None:
                break
            proc.stdin.write(item)
            await proc.stdin.drain()
        proc.stdin.close()

    feeder = asyncio.create_task(feed_ffmpeg())

    async def put(item):
        # Nobody empties the queue once ffmpeg is gone, so a plain put() would wait forever.
        putting = asyncio.ensure_future(frame_q.put(item))
        await asyncio.wait({putting, feeder}, return_when=asyncio.FIRST_COMPLETED)
        if not putting.done():
            putting.cancel()
            err = await proc.stderr.read()
            raise EncoderDied(f'ffmpeg ({name}): {err.decode()[-300:] or feeder.exception()!r}')

    try:
        f = 0
        while f < frames:
            if use_canvas:
                n = min(BATCH_FRAMES, frames - f)
                times = [(f + i) / fps for i in range(n)]
                try:
                    b64_list = await page.evaluate('ts => __frameBatch(ts, 0.92)', times)
                except Exception as e:
                    if 'SecurityError' in str(e) or 'tainted' in str(e).lower() or '__frameBatch' in str(e):
                        log(f'{name}: canvas export fell back to cdp ({str(e)[:80]})')
                        use_canvas = False
                        continue
                    raise
                await check_canvases(page, name, f)
                for i, b64 in enumerate(b64_list):
                    jpg = base64.b64decode(b64)
                    if poster_path and f + i == 0:
                        with open(poster_path, 'wb') as fh:
                            fh.write(jpg)
                    await put(jpg)
                    on_frame()
                f += n
            else:
                await page.evaluate('t => __frame(t)', f / fps)
                res = await cdp.send('Page.captureScreenshot', {
                    'format': 'jpeg', 'quality': 92, 'optimizeForSpeed': True,
                    'clip': {'x': 0, 'y': 0, 'width': w, 'height': h, 'scale': 1},
                })
                await check_canvases(page, name, f)
                jpg = base64.b64decode(res['data'])
                if poster_path and f == 0:
                    with open(poster_path, 'wb') as fh:
                        fh.write(jpg)
                await put(jpg)
                on_frame()
                f += 1

        # The event arrives a moment after the loss: one last look before this video counts as good.
        await asyncio.sleep(0.3)
        await check_canvases(page, name, f)
        await put(None)
        await asyncio.wait({feeder})
        err = await proc.stderr.read()
        if await proc.wait() != 0 or feeder.exception():
            raise EncoderDied(f'ffmpeg ({name}): {err.decode()[-300:] or feeder.exception()!r}')
    except BaseException:
        feeder.cancel()
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        raise
    finally:
        await page.close()


async def render_task(slot, task, enc_args, channel, capture_mode, gpu_idx):
    tid = task['id']
    d = os.path.join(WORK, f'task-{tid}')
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d)

    # Download task files and ETag-checked scene.html concurrently.
    async def fetch_asset(name):
        data = await asyncio.to_thread(api_retry, 'GET', f'/render/tasks/{tid}/files/{name}', None, True)
        with open(os.path.join(d, name), 'wb') as fh:
            fh.write(data)

    scene_bytes, _ = await asyncio.to_thread(fetch_scene_html_cached)
    await asyncio.gather(*(fetch_asset(n) for n in task['files']))
    scene_path = os.path.join(d, 'scene.html')
    with open(scene_path, 'wb') as fh:
        fh.write(scene_bytes)
    scene_url = f'file://{scene_path}'

    scene = task['scene']
    for l in scene['layers']:
        if l.get('src') and channel is None and l.get('type') == 'video' and not l['src'].endswith('.webm'):
            webm = l['src'].rsplit('.', 1)[0] + '.webm'
            await asyncio.to_thread(
                sh,
                f'ffmpeg -loglevel error -y -i "{d}/{l["src"]}" -an -c:v libvpx-vp9 -crf 24 -b:v 0 '
                f'-deadline realtime -cpu-used 8 "{d}/{webm}"',
            )
            l['src'] = webm

    base = {
        **scene,
        'cover': f'file://{d}/{scene["cover"]}',
        'layers': [{**l, **({'src': f'file://{d}/{l["src"]}'} if l.get('src') else {})} for l in scene['layers']],
    }
    fps = task['fps']
    frames = round(scene['loop'] * fps)
    total = frames * len(task['sizes'])
    progress = {'done': 0, 'p': 0.0}
    sizes = task['sizes'].items()

    def on_frame():
        progress['done'] += 1
        progress['p'] = progress['done'] / total

    async def beat():
        while True:
            await asyncio.sleep(30)
            try:
                await asyncio.to_thread(
                    api, 'POST', f'/render/tasks/{tid}/heartbeat{q(progress=round(progress["p"], 3))}', b''
                )
            except Exception as e:
                log(f'task {tid}: heartbeat failed', e)

    hb = asyncio.create_task(beat())
    t_render0 = time.monotonic()
    try:
        for attempt in range(1, RENDER_TRIES + 1):
            progress['done'] = 0
            # Wait for both sizes even when one fails: a retry must not share the files with a leftover render.
            sized = asyncio.gather(*(
                render_size(
                    slot.browser, scene_url, base, name, w, h, fps, frames, os.path.join(d, f'{name}.mp4'),
                    os.path.join(d, 'poster.jpg') if name == 'square' else None,
                    enc_args, capture_mode, on_frame,
                ) for name, (w, h) in sizes
            ), return_exceptions=True)
            try:
                results = await asyncio.wait_for(sized, RENDER_LIMIT)
            except asyncio.TimeoutError:
                await slot.restart()
                raise RuntimeError(f'stuck: not rendered in {RENDER_LIMIT / 60:.0f} min') from None
            errors = [e for e in results if isinstance(e, BaseException)]
            if not errors:
                break
            if all(isinstance(e, EncoderDied) for e in errors) and enc_args[1] != CPU_ENCODER[1] and attempt < RENDER_TRIES:
                log(f'task {tid}: {errors[0]}; rendering it again with the CPU encoder')
                enc_args = CPU_ENCODER
                continue
            lost = next((e for e in errors if isinstance(e, CanvasLost)), None)
            if (not lost and slot.browser.is_connected()) or attempt == RENDER_TRIES:
                raise lost or errors[0]
            log(f'task {tid}: {lost or "the browser died"}; rendering it again in a new browser ({attempt + 1}/{RENDER_TRIES})')
            await slot.restart()
        render_s = time.monotonic() - t_render0

        t_up0 = time.monotonic()
        await asyncio.gather(*(
            asyncio.to_thread(put_file, tid, n, os.path.join(d, n))
            for n in ('square.mp4', 'tall.mp4', 'poster.jpg')
        ))
        upload_s = time.monotonic() - t_up0

        await asyncio.to_thread(api_retry, 'POST', f'/render/tasks/{tid}/done{q()}', json.dumps({'ok': True}).encode())
        _stats['done'] += 1
        hrs = max(1e-6, (time.time() - _stats['started_at']) / 3600)
        eff_fps = total / max(0.01, render_s)
        log(
            f'task {tid} ({task.get("album")}) done on gpu={gpu_idx} mode={capture_mode}: '
            f'render={render_s:.1f}s ({eff_fps:.1f} fps) upload={upload_s:.1f}s '
            f'| rate={_stats["done"] / hrs:.1f} albums/hr'
        )
    finally:
        hb.cancel()
        shutil.rmtree(d, ignore_errors=True)


async def run_one(slot, task, enc_args, channel, capture_mode, gpu_idx):
    t0 = time.time()
    try:
        await render_task(slot, task, enc_args, channel, capture_mode, gpu_idx)
    except Exception as e:
        _stats['failed'] += 1
        log(f'task {task["id"]} FAILED (gpu={gpu_idx}, {time.time() - t0:.0f}s)', repr(e)[:400])
        try:
            await asyncio.to_thread(
                api_retry,
                'POST',
                f'/render/tasks/{task["id"]}/done{q()}',
                json.dumps({'ok': False, 'error': repr(e)[:300]}).encode(),
            )
        except Exception as e2:
            log('could not report failure (claim will lapse and requeue)', e2)


# ---------- main loop

async def main():
    if not FACTORY:
        sys.exit('set ORFEO_FACTORY')
    os.makedirs(WORK, exist_ok=True)
    if BEAT:
        threading.Thread(target=watch_owner, args=(ORPHANED,), daemon=True).start()
    if not TOKEN:
        pair()

    gpus = detect_gpus()
    parallel = default_parallel_for_gpus(gpus)
    channel, base_enc = setup(gpus)
    await asyncio.to_thread(fetch_scene_html_cached)

    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        slots = [Slot(pw, channel, pick_gpu_index(i, gpus)) for i in range(parallel)]
        await asyncio.gather(*(s.restart() for s in slots))
        capture_mode = await benchmark_capture(slots[0].browser)
        free = list(slots)
        running = set()
        last_work = time.time()
        empty_since = None
        log(f'{NAME} ready: {parallel} parallel slots, one browser each, gpus={gpus or ["cpu"]} mode={capture_mode}')
        try:
            while True:
                running = {t for t in running if not t.done()}
                got = None
                if ORPHANED.is_set() and not running:
                    break
                if free and not ORPHANED.is_set():
                    try:
                        got = await asyncio.to_thread(api_retry, 'GET', f'/render/next{q()}')
                    except Exception as e:
                        log('poll failed', e)
                if got and got.get('task'):
                    task = got['task']
                    slot = free.pop(0)
                    enc_args = encoder_args_for_gpu(base_enc, slot.gpu_idx)
                    log(f'task {task["id"]}: {task.get("album")} - {task.get("artist")} -> gpu={slot.gpu_idx} ({parallel - len(free)}/{parallel})')
                    job = asyncio.create_task(run_one(slot, task, enc_args, channel, capture_mode, slot.gpu_idx))
                    job.add_done_callback(lambda _, s=slot: free.append(s))
                    running.add(job)
                    last_work, empty_since = time.time(), None
                    continue
                if running:
                    last_work = time.time()
                elif got is not None:
                    if got.get('pending', 0) == 0:
                        empty_since = empty_since or time.time()
                        if time.time() - empty_since > IDLE_EXIT:
                            log(f'factory queue is empty: done ({_stats["done"]} ok, {_stats["failed"]} failed)')
                            break
                    else:
                        empty_since = None
                    if time.time() - last_work > MAX_WAIT:
                        log(f'no task for {MAX_WAIT / 60:.0f} min: stopping')
                        break
                await asyncio.sleep(5)
        finally:
            for s in slots:
                await s.close()


if __name__ == '__main__':
    asyncio.run(main())
